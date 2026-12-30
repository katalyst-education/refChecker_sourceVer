#!/usr/bin/env python3
"""Show how the numbered PDF text path reads selected bibliography entries.

The probe reuses PDF text extraction, bibliography detection, per-entry
parsing and PDF source grounding, not the full check or GROBID pipeline.
Only ``--llm`` can contact a configured backend LLM provider.

Usage:
    python scripts/extraction_probe.py paper.pdf --refs 1,2,3 [--llm [--llm-config ID]] [--out probe.json]
"""

import argparse
import io
import json
import re
import sqlite3
import sys
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / 'src', ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

FIELDS = (
    'title', 'authors', 'venue', 'journal', 'booktitle', 'year', 'type', 'publisher',
    'institution', 'school', 'host_book', 'chapter', 'edition', 'volume', 'issue', 'pages',
    'article_number', 'series', 'isbn', 'doi', 'arxiv_id', 'url', 'cited_url',
    'thesis_type', 'report_number', 'patent_number',
)
_ENTRY_LABEL = re.compile(r'^\s*\[(\d{1,4})\]')
_NUMBERED_MARKER = re.compile(r'\[(\d{1,4})\]')


def make_checker(llm_provider=None, extraction_mode='cascade'):
    """Create a parsing-only checker like the web backend does."""
    from refchecker.core.refchecker import ArxivReferenceChecker
    from refchecker.llm.base import ReferenceExtractor
    from refchecker.utils.extraction_policy import normalize_extraction_mode

    checker = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    checker.llm_extractor = ReferenceExtractor(llm_provider) if llm_provider else None
    checker.llm_enabled = bool(llm_provider)
    checker.debug_mode = False
    checker.used_regex_extraction = False
    checker.used_unreliable_extraction = False
    checker.fatal_error = False
    checker.fatal_error_message = None
    checker.extraction_mode = normalize_extraction_mode(extraction_mode)
    checker.last_reference_parser_method = None
    checker.last_bibliography_extraction_method = None
    return checker


def configured_llm_provider(config_id=None):
    """Load an explicit or unambiguous default backend LLM configuration."""
    import asyncio

    from backend.database import db
    from refchecker.llm.base import create_llm_provider

    try:
        if config_id is None:
            defaults = [config['id'] for config in asyncio.run(db.get_llm_configs()) if config['is_default']]
            if not defaults:
                raise ValueError('No default LLM configuration found; select an ID with --llm-config.')
            if len(defaults) > 1:
                ids = ', '.join(map(str, sorted(defaults)))
                raise ValueError(f'Multiple default LLM configurations ({ids}); select an ID with --llm-config.')
            config_id = defaults[0]
        config = asyncio.run(db.get_llm_config_by_id(config_id))
    except sqlite3.Error as exc:
        raise ValueError(f'Cannot read LLM configurations from {db.db_path}: {exc}') from exc
    if not config or not config.get('provider'):
        raise ValueError(f'No usable backend LLM configuration for ID {config_id}.')
    settings = {
        key: config[key] for key in (
            'model', 'api_key', 'endpoint', 'reasoning_effort',
            'max_tokens', 'context_length', 'timeout_seconds',
        ) if config.get(key) not in (None, '')
    }
    provider = create_llm_provider(config['provider'], settings)
    if not provider:
        raise ValueError(f"Could not create LLM provider {config['provider']}.")
    return provider


def probe_row(reference):
    provenance = reference.get('extraction_provenance') or {}
    return {
        'entry_number': reference.get('entry_number', provenance.get('entry_number')),
        'pdf_page': provenance.get('pdf_page'),
        'source_text': provenance.get('source_text'),
        'raw_text': reference.get('raw_text'),
        'layout_text': provenance.get('layout_text'),
        'layout_recovered': provenance.get('layout_recovered', False),
        'fields': {field: reference[field] for field in FIELDS if reference.get(field) not in (None, '', [], {})},
        'provenance': {
            'parser': provenance.get('parser'),
            'review': provenance.get('review', {}),
            'changes': provenance.get('repairs', []),
        },
    }


def probe_text(checker, text, *, numbers=None, pdf_path=None):
    """Parse and ground the selected numbered entries of a paper text."""
    from refchecker.utils.extraction_quality import ground_pdf_references

    bibliography = checker.find_bibliography_section(text)
    wanted = set(numbers) if numbers is not None else None
    if not bibliography:
        return {'bibliography_found': False, 'references': [], 'missing_refs': sorted(wanted or ())}

    # The LLM postprocessor can query arXiv for suspicious years. This probe
    # only observes extraction, so suppress that lookup for this parse alone.
    with patch('refchecker.utils.arxiv_utils.get_arxiv_paper_by_id', return_value=None):
        references = parse_selected_entries(checker, bibliography, wanted)
    # Layout repair can replace raw_text or insert a row with no initial parse.
    parser_texts = {id(reference): reference.get('raw_text') for reference in references}
    ground_pdf_references(
        references, text, pdf_path=pdf_path, bibliography_text=bibliography,
        extraction_mode=checker.extraction_mode,
        reference_numbers=sorted(wanted) if wanted is not None else None,
    )
    rows = [dict(probe_row(reference), raw_text=parser_texts.get(id(reference))) for reference in references]
    return {
        'bibliography_found': True,
        'references': rows,
        'missing_refs': sorted((wanted or set()) - {row['entry_number'] for row in rows}),
    }


def parse_selected_entries(checker, bibliography, wanted):
    references = []
    for number, entry in isolated_numbered_entries(checker, bibliography):
        if wanted is not None:
            if number not in wanted:
                continue
            # Do not send an ambiguous joined entry containing a potentially
            # unrequested neighbor when the shared splitter cannot isolate it.
            if any(int(marker[1]) not in wanted for marker in _NUMBERED_MARKER.finditer(entry)):
                continue
        for reference in checker.parse_references(entry) or []:
            reference['entry_number'] = number
            references.append(reference)
    return references


def isolated_numbered_entries(checker, bibliography):
    from refchecker.utils.extraction_quality import _inline_source_entries

    for entry in checker._split_numbered_reference_entries(bibliography, include_invalid=True, allow_partial=True):
        label = _ENTRY_LABEL.match(entry)
        if not label:
            continue
        number = int(label[1])
        parts = _inline_source_entries(number, entry) or {number: entry}
        yield from parts.items()


def probe_pdf(pdf_path, *, numbers=None, llm=False, llm_config=None):
    from refchecker.services.pdf_processor import PDFProcessor

    checker = make_checker()
    with open(pdf_path, 'rb') as handle:
        text = checker.extract_text_from_pdf(io.BytesIO(handle.read()))
    if not text or not text.strip():
        raise ValueError(f'No text could be extracted from PDF: {pdf_path}')
    if llm:
        checker = make_checker(configured_llm_provider(llm_config))
    return {
        'pdf': str(pdf_path),
        'paper_title': PDFProcessor().extract_title_from_pdf(str(pdf_path)),
        **probe_text(checker, text, numbers=numbers, pdf_path=str(pdf_path)),
    }


def parse_numbers(value):
    if value is None:
        return None
    parts = [part.strip() for part in value.split(',')]
    if any(not re.fullmatch(r'[0-9]{1,4}', part) or int(part) == 0 for part in parts):
        raise argparse.ArgumentTypeError('expected comma-separated reference numbers (1–9999)')
    return [int(part) for part in parts]


def ensure_distinct_paths(pdf_path, output_path):
    if output_path.resolve() == pdf_path.resolve():
        raise ValueError(f'Output would overwrite the input PDF: {output_path}')
    try:
        same_file = output_path.samefile(pdf_path)
    except FileNotFoundError:
        return
    if same_file:
        raise ValueError(f'Output would overwrite the input PDF: {output_path}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('pdf')
    parser.add_argument('--refs', type=parse_numbers, help='comma-separated entry numbers')
    parser.add_argument('--llm', action='store_true', help='use a configured backend LLM provider')
    parser.add_argument('--llm-config', type=int, metavar='ID', help='backend LLM configuration ID (requires --llm)')
    parser.add_argument('--out', help='write JSON to this file instead of stdout')
    args = parser.parse_args(argv)
    if args.llm_config is not None and not args.llm:
        parser.error('--llm-config requires --llm')
    try:
        if args.out:
            ensure_distinct_paths(Path(args.pdf), Path(args.out))
        # Import and run the core with stdout redirected: its log handler
        # binds to the current stream at import time.
        with redirect_stdout(sys.stderr):
            result = probe_pdf(args.pdf, numbers=args.refs, llm=args.llm, llm_config=args.llm_config)
    except OSError as exc:
        parser.exit(1, f'{parser.prog}: {exc.filename or args.pdf}: {exc.strerror or exc}\n')
    except ValueError as exc:
        parser.exit(1, f'{parser.prog}: {exc}\n')
    output = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    if args.out:
        try:
            Path(args.out).write_text(output + '\n', encoding='utf-8')
        except OSError as exc:
            parser.exit(1, f'{parser.prog}: {args.out}: {exc.strerror or exc}\n')
    else:
        print(output)


if __name__ == '__main__':
    main()
