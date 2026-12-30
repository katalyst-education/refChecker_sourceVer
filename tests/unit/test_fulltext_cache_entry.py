"""The full text behind a DOI is stored under the entry of the address it is loaded from."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.refchecker_wrapper import ProgressRefChecker
from refchecker.utils import url_utils
from refchecker.utils.cache_utils import cache_key_for_spec

PAPER = 'https://openreview.net/pdf?id=H8tismBT3Q'
FOREIGN = [
    'https://site.example/openreview.net/forum?id=H8tismBT3Q', 'https://site.example/a.pdf?u=openreview.net/forum&id=H8tismBT3Q',
    'https://site.example/OpenReview.net/forum/a.pdf?x=1&id=H8tismBT3Q', 'https://site.example/openreview.net/pdf?id=H8tismBT3Q',
    'https://site.example/arxiv.org/pdf/2312.02091.pdf', 'https://site.example/a.pdf',
]


@pytest.mark.parametrize('link', FOREIGN + [PAPER, 'https://openreview.net/forum?id=H8tismBT3Q', 'https://arxiv.org/pdf/2312.02091'])
def test_a_link_from_a_doi_registry_never_fills_the_entry_of_another_paper(tmp_path, monkeypatch, link):
    loaded = []

    def load(url, **kwargs):
        loaded.append(url)
        return SimpleNamespace(status_code=200, content=b'%PDF-' + url.encode(), headers={'Content-Type': 'application/pdf'})

    async def links(self, doi):
        return [link]

    monkeypatch.setattr(url_utils, 'get_public_url', load)
    monkeypatch.setattr(ProgressRefChecker, '_resolve_doi_to_pdf_urls', links)
    monkeypatch.setattr(ProgressRefChecker, '_extract_pdf_text', lambda self, path: Path(path).read_bytes().decode())
    checker = ProgressRefChecker.__new__(ProgressRefChecker)
    checker.cache_dir = str(tmp_path)

    text = asyncio.run(checker._fetch_body_text('10.1000/synthetic'))

    [stored] = tmp_path.rglob('paper_body.pdf')
    entry = stored.relative_to(tmp_path).parent.as_posix()
    assert text == '%PDF-' + loaded[0] and entry == cache_key_for_spec(loaded[0]) == cache_key_for_spec(link)
    assert not entry.startswith(('openreview_', 'arxiv_')) or loaded[0].startswith(('https://openreview.net/pdf?id=', 'https://arxiv.org/'))
