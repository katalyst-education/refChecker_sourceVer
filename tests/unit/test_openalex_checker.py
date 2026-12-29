from unittest.mock import Mock

import pytest

from refchecker.checkers.openalex import OpenAlexReferenceChecker


def test_openalex_search_uses_current_select_fields(monkeypatch):
    checker = OpenAlexReferenceChecker()
    response = Mock()
    response.status_code = 200
    response.json.return_value = {"results": []}
    response.raise_for_status.return_value = None

    def fake_get(_url, *, params, **_kwargs):
        fields = set(params["select"].split(","))
        assert "grants" not in fields
        assert {"awards", "funders"} <= fields
        return response

    monkeypatch.setattr("refchecker.checkers.openalex.requests.get", fake_get)

    assert checker._search_works_uncached("Test paper", 2024) == []


def test_openalex_doi_lookup_uses_current_select_fields(monkeypatch):
    checker = OpenAlexReferenceChecker()
    checker.request_delay = 0
    doi = "10.1234/example"
    work = {"doi": doi}
    response = Mock(status_code=200)
    response.json.return_value = work

    def fake_get(url, *, params, **_kwargs):
        assert url.endswith(f"/works/doi:{doi}")
        fields = set(params["select"].split(","))
        assert "grants" not in fields
        assert {"awards", "funders"} <= fields
        return response

    monkeypatch.setattr("refchecker.checkers.openalex.requests.get", fake_get)

    assert checker._get_work_by_doi_uncached(doi) == work


def test_openalex_exact_title_recovers_culicover_record(monkeypatch):
    checker = OpenAlexReferenceChecker()
    work = {
        "id": "https://openalex.org/W2621351960",
        "doi": None,
        "title": "Paraphrase generation and information retrieval from stored text.",
        "display_name": "Paraphrase generation and information retrieval from stored text.",
        "publication_year": 1968,
        "authorships": [{
            "author": {"display_name": "Peter W. Culicover"},
        }],
        "primary_location": {
            "landing_page_url": "https://www.mt-archive.info/MT-1968-Culicover.pdf",
        },
        "open_access": {"is_oa": False},
        "locations": [],
        "ids": {"openalex": "https://openalex.org/W2621351960"},
    }
    monkeypatch.setattr(checker, "search_works", lambda *_args, **_kwargs: [work])

    data, errors, url = checker.verify_reference({
        "title": "Paraphrase generation and information retrieval from stored text",
        "authors": ["Culicover, Peter W."],
        "year": 1968,
        "venue": "Mech. Transl. Comput. Linguistics",
    })

    assert data is not None
    assert errors == []
    assert url == "https://www.mt-archive.info/MT-1968-Culicover.pdf"


@pytest.mark.parametrize('stored, name', [
    ('JÃ¶rg MÃ¼ller', 'Jörg Müller'),
    ('Ã\x96zlem Weber', 'Özlem Weber'),
    ('Anna WeiÃŸ', 'Anna Weiß'),
    ('Ã\x81lvaro WeiÃŸ', 'Álvaro Weiß'),
    ('Ana MarkoviÄ‡', 'Ana Marković'),
    ('JOSÉ\xa0MUSTER', 'JOSÉ\xa0MUSTER'),
    ('SEPPÄ\xa0Muster', 'SEPPÄ\xa0Muster'),
    ('Ó’Muster', 'Ó’Muster'),
    ('Jörg Müller', 'Jörg Müller'),
    ('JOÃO SÃO', 'JOÃO SÃO'),
    ('Ãngela Ã¶ Müller', 'Ãngela Ã¶ Müller'),
])
@pytest.mark.parametrize('by_doi', [True, False])
def test_openalex_names_read_with_the_wrong_encoding_are_repaired(monkeypatch, stored, name, by_doi):
    """Only a name that is valid UTF-8 as a whole changes; a real "Ã" stays."""
    from refchecker.utils.enrichment import build_enrichment

    checker = OpenAlexReferenceChecker()
    work = {'id': 'https://openalex.org/W1', 'doi': 'https://doi.org/10.1000/a', 'title': 'Economic aspects of widgets',
            'publication_year': 2016, 'authorships': [{'author': {'display_name': stored}, 'raw_author_name': stored}]}
    monkeypatch.setattr(checker, '_get_work_by_doi_uncached', lambda *_args, **_kwargs: work)
    monkeypatch.setattr(checker, '_search_works_uncached', lambda *_args, **_kwargs: [work])
    reference = {'title': work['title'], 'authors': [name.replace('\xa0', ' ')], 'year': 2016, **({'doi': '10.1000/a'} if by_doi else {})}

    data, findings, _url = checker.verify_reference(reference)

    assert findings == []
    assert data['authorships'][0]['author']['display_name'] == name
    assert build_enrichment(data)['authors'][0]['name'] == name
    # Details that are fetched on their own carry the same stored name.
    assert build_enrichment(work)['authors'][0]['name'] == name
