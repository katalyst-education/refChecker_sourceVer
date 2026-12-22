"""A source never decides which folder outside its own cache entry is read or written."""

import os
from pathlib import Path

import pytest

from refchecker.utils.cache_utils import cache_key_for_spec, get_cached_artifact_path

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
    'https://notopenreview.net/forum?id=H8tismBT3Q',
])
def test_another_website_does_not_share_the_entry_of_an_openreview_paper(spec):
    assert cache_key_for_spec(spec).startswith('url_')


@pytest.mark.parametrize('spec', [
    OPENREVIEW + 'forum?id=H8tismBT3Q', OPENREVIEW + 'pdf?id=H8tismBT3Q', OPENREVIEW + 'forum?id=H8tismBT3Q&noteId=x_-1',
    'http://www.openreview.net/pdf?id=H8tismBT3Q', 'openreview.net/forum?id=H8tismBT3Q', ' ' + OPENREVIEW + 'forum?id=H8tismBT3Q ',
])
def test_openreview_papers_keep_their_entry(spec):
    assert cache_key_for_spec(spec) == 'openreview_H8tismBT3Q'


@pytest.mark.parametrize('spec, key', [
    ('https://arxiv.org/abs/2312.02091v2', 'arxiv_2312.02091'), ('2312.02091v2', 'arxiv_2312.02091v2'),
    ('https://arxiv.org/abs/hep-th/9901001', 'arxiv_hep-th/9901001'),
])
def test_arxiv_papers_keep_their_entry(spec, key):
    assert cache_key_for_spec(spec) == key
