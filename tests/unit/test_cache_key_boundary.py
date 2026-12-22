"""A source never decides which folder outside its own cache entry is read or written."""

import os
from pathlib import Path

import pytest

from refchecker.core.refchecker import resolve_input_spec
from refchecker.utils.cache_utils import cache_key_for_spec, get_cached_artifact_path
from refchecker.utils.url_utils import extract_arxiv_id_from_url

OPENREVIEW = 'https://openreview.net/'


@pytest.mark.parametrize('spec', [
    OPENREVIEW + 'pdf?id=../../outside', OPENREVIEW + 'forum?id=%2e%2e%2f%2e%2e%2foutside', OPENREVIEW + 'forum?id=x/../../../outside',
    OPENREVIEW + 'pdf?id=..%5c..%5coutside', OPENREVIEW + 'forum?id=/outside', OPENREVIEW + 'forum?id=C:%5coutside',
    OPENREVIEW + 'forum?id=a%00b', OPENREVIEW + 'forum?id=.', OPENREVIEW + 'forum?id=' + 'a' * 300,
    'https://site.example/?u=openreview.net/pdf&id=../../outside', 'openreview.net/forum?id=../../outside',
    'https://arxiv.org/pdf/../../outside', 'arXiv:../../outside', '../../outside', '/outside', '..',
])
def test_every_artifact_stays_in_one_folder_of_the_cache(tmp_path, spec):
    cache = tmp_path / 'cache'
    path = get_cached_artifact_path(str(cache), spec, 'paper.pdf', create_dir=True)
    assert Path(os.path.realpath(path)).parent.parent == cache.resolve() and '\\' not in path
    assert os.listdir(tmp_path) == ['cache']
    assert path == get_cached_artifact_path(str(cache), spec, 'paper.pdf')


def test_two_unusual_identifiers_do_not_share_an_entry():
    assert cache_key_for_spec(OPENREVIEW + 'pdf?id=../a') != cache_key_for_spec(OPENREVIEW + 'pdf?id=../b')


@pytest.mark.parametrize('spec', [
    'https://site.example/openreview.net/pdf?id=H8tismBT3Q', 'https://site.example/?u=openreview.net/forum&id=H8tismBT3Q',
    'https://openreview.net.site.example/forum?id=H8tismBT3Q', 'https://openreview.net@site.example/forum?id=H8tismBT3Q',
    'https://notopenreview.net/forum?id=H8tismBT3Q', 'https://openreview-net.example/forum?id=H8tismBT3Q',
    'https://openreviewxnet/forum?id=H8tismBT3Q',
    # Another file of openreview.net, whatever paper the query names.
    OPENREVIEW + 'pdf/0123abcd.pdf?id=H8tismBT3Q', OPENREVIEW + 'pdfx?id=H8tismBT3Q',
    # A refused id is not looked up under another name either.
    OPENREVIEW + 'pdf?id=a.b&x=arXiv:2312.02091',
    # These name a second paper, which may be the one that is downloaded.
    OPENREVIEW + 'pdf?id=H8tismBT3Q&u=https://arxiv.org/abs/2312.02091', OPENREVIEW + 'pdf?id=H8tismBT3Q&id=other',
    OPENREVIEW + 'pdf?x=1&id=H8tismBT3Q', OPENREVIEW + 'pdf?id=H8tismBT3Q#arxiv.org/abs/2312.02091',
    OPENREVIEW + 'pdf?id=H8tismBT3Q&referrer=arxiv.org', OPENREVIEW + 'pdf?id=H8tismBT3Q&referrer=x:y',
    'https://openrev\u0131ew.net/forum?id=H8tismBT3Q', 'https://openrev\u0130ew.net/forum?id=H8tismBT3Q',
])
def test_another_website_does_not_share_the_entry_of_an_openreview_paper(spec):
    assert cache_key_for_spec(spec).startswith('url_')


@pytest.mark.parametrize('spec', [
    OPENREVIEW + 'forum?id=H8tismBT3Q', OPENREVIEW + 'pdf?id=H8tismBT3Q', OPENREVIEW + 'forum?id=H8tismBT3Q&noteId=x_-1',
    'http://www.openreview.net/pdf?id=H8tismBT3Q', 'https://OpenReview.net/forum/?id=H8tismBT3Q', 'openreview.net/forum?id=H8tismBT3Q', ' ' + OPENREVIEW + 'forum?id=H8tismBT3Q ',
])
def test_openreview_papers_keep_their_entry(spec):
    assert cache_key_for_spec(spec) == 'openreview_H8tismBT3Q'


REFERRER = '&referrer=%5Bthe%20profile%20of%20A%20B%5D(%2Fprofile%3Fid%3D~A_B1)'


@pytest.mark.parametrize('query', [
    'id=H8tismBT3Q', 'id=H8tismBT3Q' + REFERRER, 'noteId=abc&id=H8tismBT3Q', 'id=H8tismBT3Q&invitationId=ICLR.cc/2024/-/X',
    'id=H8tismBT3Q&id=other', 'id=H8tismBT3Q&u=https://arxiv.org/abs/2312.02091', 'id=H8tismBT3Q#arxiv.org/abs/2312.02091',
])
@pytest.mark.parametrize('page', ['https://openreview.net/forum', 'https://OpenReview.net/forum/'])
def test_a_forum_address_uses_the_entry_its_download_is_stored_under(page, query):
    """Every download turns a forum address into the PDF of the paper first; the views look it up as given."""
    assert resolve_input_spec(f'{page}?{query}') == (None, OPENREVIEW + 'pdf?id=H8tismBT3Q')
    assert cache_key_for_spec(f'{page}?{query}') == cache_key_for_spec(OPENREVIEW + 'pdf?id=H8tismBT3Q') == 'openreview_H8tismBT3Q'


def test_a_pdf_address_with_the_usual_referrer_keeps_the_entry():
    assert cache_key_for_spec(OPENREVIEW + 'pdf?id=H8tismBT3Q' + REFERRER) == 'openreview_H8tismBT3Q'


@pytest.mark.parametrize('spec', [
    'https://site.example/arxiv.org/pdf/2312.02091.pdf', 'https://site.example/a.pdf?u=https://arxiv.org/abs/2312.02091',
    'https://site.example/arXiv:2312.02091', 'https://site.example/a.pdf#arXiv:2312.02091', 'https://arxiv.org.site.example/abs/2312.02091',
    'https://arxiv.org@site.example/abs/2312.02091', 'https://notarxiv.org/abs/2312.02091',
    'https://site.example/10.48550/arXiv.2312.02091', 'https://doi.org/10.1000/x?u=arXiv:2312.02091',
    'https://doi.org/10.1000/arXiv:2312.02091',
    'https://arxiv.org/pdf/2312.02091?u=arXiv:2401.00001', 'https://arxiv.org/abs/2312.02091#arXiv:2401.00001',
    'https://arxiv.org/abs/2312.02091?u=https://arxiv.org/abs/2401.00001', 'https://arxiv.org/src/2401.00001/anc/arXiv:2312.02091',
    'https://arxiv.org/abs/../pdf/2312.02091', 'https://arxiv.org/a/../abs/2312.02091', 'https://arxiv.org/abs/2312.02091/../../pdf/2401.00001',
    'https://doi.org/10.48550/arXiv.2312.02091/../../10.1000/x', 'https://doi.org/10.48550/%2e%2e/10.1000/arXiv.2312.02091',
    'https://arx\u0131v.org/abs/2312.02091', 'https://arx\u0130v.org/abs/2312.02091', 'https://arxivxorg/abs/2312.02091',
    # Taken for a link to a PDF, so the page itself would be stored as one.
    'https://doi.org/10.48550/arXiv.2312.02091#a.pdf', 'https://doi.org/10.48550/arXiv.2312.02091.pdf',
    'https://arxiv.org/abs/2312.02091#a.pdf', 'https://arxiv.org/html/2312.02091#pdf', 'https://arxiv.org/abs/2312.02091.pdf',
    'https://arxiv.org/abs/2312.02091?context=pdf', 'https://arxiv.org/abs/2312.02091?context=cs.CL&x=1',
    'https://arxiv.org:8443/abs/2312.02091', 'https://doi.org/10.48550/arXiv.hep-th/9901001', 'https://arxiv.org/abs/2312.020910',
])
def test_another_website_does_not_share_the_entry_of_an_arxiv_paper(spec):
    assert cache_key_for_spec(spec).startswith('url_')


@pytest.mark.parametrize('spec, key', [
    ('https://arxiv.org/pdf/2312.02091v3.pdf', 'arxiv_2312.02091'), ('http://export.arxiv.org/pdf/2312.02091v1.pdf', 'arxiv_2312.02091'),
    ('https://www.arxiv.org/html/2312.02091#S1.SS2', 'arxiv_2312.02091'), ('https://arxiv.org/abs/2312.02091?context=cs.CL', 'arxiv_2312.02091'),
    ('https://arxiv.org/pdf/2312.02091?download=1', 'arxiv_2312.02091'), ('https://doi.org/10.48550/arXiv.2312.02091', 'arxiv_2312.02091'),
    ('https://ArXiv.org/abs/2312.02091/', 'arxiv_2312.02091'), ('http://dx.doi.org/10.48550/arxiv.2312.02091', 'arxiv_2312.02091'),
    ('https://arxiv.org/abs/2312.02091v2', 'arxiv_2312.02091'), ('2312.02091v2', 'arxiv_2312.02091v2'),
    ('https://arxiv.org/abs/hep-th/9901001', 'arxiv_hep-th/9901001'),
])
def test_arxiv_papers_keep_their_entry(spec, key):
    assert cache_key_for_spec(spec) == key
    # The download asks for the paper this function finds in the address.
    assert spec.startswith('2312') or key == 'arxiv_' + extract_arxiv_id_from_url(spec)
