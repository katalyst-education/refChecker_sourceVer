#!/usr/bin/env python3
"""Show how the production extraction path reads selected bibliography entries.

The probe runs the same steps as a PDF check up to, but excluding,
verification: text extraction, bibliography detection, numbered entry
splitting, parsing of each entry, and source grounding against the PDF.
No network access happens unless ``--llm`` selects the configured LLM
provider of the web backend.

Usage:
    python scripts/extraction_probe.py paper.pdf --refs 1,2,3 [--llm] [--out probe.json]
"""

import argparse
import io
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / 'src', ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from refchecker.utils.extraction_quality import ground_pdf_references  # noqa: E402

FIELDS = (
    'title', 'authors', 'venue', 'journal', 'booktitle', 'year', 'type', 'publisher',
    'institution', 'school', 'host_book', 'chapter', 'edition', 'volume', 'issue', 'pages',
    'article_number', 'series', 'isbn', 'doi', 'arxiv_id', 'url', 'cited_url',
)
_ENTRY_LABEL = re.compile(r'^\s*\[(\d{1,4})\]')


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


def configured_llm_provider():
    """Load the default LLM configuration stored by the web backend."""
    import asyncio

    from backend.database import db
    from refchecker.llm.base import create_llm_provider

    config = asyncio.run(db.get_default_llm_config())
    if not config or not config.get('provider'):
        raise SystemExit('No default LLM configuration found in the backend database.')
    settings = {
        key: config[key] for key in (
            'model', 'api_key', 'endpoint', 'reasoning_effort',
            'max_tokens', 'context_length', 'timeout_seconds',
        ) if config.get(key) not in (None, '')
    }
    provider = create_llm_provider(config['provider'], settings)
    if not provider:
        raise SystemExit(f"Could not create LLM provider {config['provider']}.")
    return provider


def probe_row(reference):
    provenance = reference.get('extraction_provenance') or {}
    return {
        'entry_number': reference.get('entry_number', provenance.get('entry_number')),
        'pdf_page': provenance.get('pdf_page'),
        'source_text': provenance.get('source_text') or reference.get('raw_text'),
        'fields': {field: reference[field] for field in FIELDS if reference.get(field) not in (None, '', [], {})},
        'provenance': {
            'parser': provenance.get('parser'),
            'review': provenance.get('review', {}),
            'changes': provenance.get('repairs', []),
        },
    }


def probe_text(checker, text, *, numbers=None, pdf_path=None):
    """Parse and ground the selected numbered entries of a paper text."""
    bibliography = checker.find_bibliography_section(text)
    if not bibliography:
        return []
    wanted = set(numbers) if numbers else None
    references = []
    for entry in checker._split_numbered_reference_entries(bibliography, include_invalid=True):
        label = _ENTRY_LABEL.match(entry)
        number = int(label[1]) if label else None
        if wanted is not None and number not in wanted:
            continue
        for reference in checker.parse_references(entry) or []:
            if number is not None:
                reference.setdefault('entry_number', number)
            references.append(reference)
    ground_pdf_references(
        references, text, pdf_path=pdf_path, bibliography_text=bibliography,
        extraction_mode=checker.extraction_mode,
        reference_numbers=sorted(wanted) if wanted is not None else None,
    )
    return [probe_row(reference) for reference in references]


def probe_pdf(pdf_path, *, numbers=None, llm=False):
    from refchecker.services.pdf_processor import PDFProcessor

    checker = make_checker(configured_llm_provider() if llm else None)
    with open(pdf_path, 'rb') as handle:
        text = checker.extract_text_from_pdf(io.BytesIO(handle.read()))
    return {
        'pdf': str(pdf_path),
        'paper_title': PDFProcessor().extract_title_from_pdf(str(pdf_path)),
        'references': probe_text(checker, text or '', numbers=numbers, pdf_path=str(pdf_path)),
    }


def parse_numbers(value):
    return [int(part) for part in value.split(',') if part.strip()] if value else None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('pdf')
    parser.add_argument('--refs', type=parse_numbers, help='comma-separated entry numbers')
    parser.add_argument('--llm', action='store_true', help='use the configured backend LLM provider')
    parser.add_argument('--out', help='write JSON to this file instead of stdout')
    args = parser.parse_args(argv)
    result = probe_pdf(args.pdf, numbers=args.refs, llm=args.llm)
    output = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    if args.out:
        Path(args.out).write_text(output + '\n', encoding='utf-8')
    else:
        print(output)


if __name__ == '__main__':
    main()
