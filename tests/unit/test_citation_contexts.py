import pytest

from backend.refchecker_wrapper import _attach_citation_contexts


@pytest.mark.parametrize(('sentence', 'marker'), [
    ('The synthetic method uses [1].', '[1]'),
    ('The synthetic method follows Smith (2020).', 'Smith (2020)'),
    ('Smith (2020) introduced the synthetic method.', 'Smith (2020)'),
])
def test_context_keeps_prose_after_plain_page_counter(sentence, marker):
    references = [{"index": 1, "title": "First paper", "authors": ["Smith"], "year": 2020}]
    paper_text = 'An earlier observation was recorded. Page 2 of 8 ' + sentence + ' Page 3 of 8'

    _attach_citation_contexts(references, paper_text)

    assert references[0]['citation_contexts'] == [{
        'sentence': sentence, 'marker': marker,
        'before': 'An earlier observation was recorded.', 'after': '',
    }]
    assert references[0]['citation_context'] == sentence


@pytest.mark.parametrize('padding', ['\n', '\r\n'])
def test_context_keeps_prose_after_a_page_counter_on_its_own_line(padding):
    references = [{"index": 1, "title": "First paper", "authors": ["Smith"], "year": 2020}]
    paper_text = padding.join(['RESULTS', 'Page 2 of 8', 'The synthetic method uses [1].'])

    _attach_citation_contexts(references, paper_text)

    assert references[0]['citation_count'] == 1
    assert references[0]['citation_contexts'][0]['sentence'] == 'The synthetic method uses [1].'


@pytest.mark.parametrize('journal', ['BMC Methods', 'Journal of Experimental Methods'])
def test_page_headers_alone_do_not_create_context(journal):
    references = [{"index": 1, "title": "First paper", "authors": ["Smith"], "year": 2020}]
    paper_text = f'Page 2 of 8 Smith (2020) {journal} (2020) 27:194 [1]. Page 3 of 8'

    _attach_citation_contexts(references, paper_text)

    assert not references[0].get('citation_contexts')


def test_page_header_without_trailing_period_does_not_swallow_the_next_line():
    references = [{"index": 1, "title": "First paper", "authors": ["Smith"], "year": 2020}]
    paper_text = 'RESULTS\nPage 2 of 8 Smith (2020) Journal of Experimental Methods (2020) 27:194\nThe report cites Smith (2020).'

    _attach_citation_contexts(references, paper_text)

    assert references[0]['citation_count'] == 1
    assert references[0]['citation_contexts'][0]['sentence'] == 'The report cites Smith (2020).'


def test_author_year_paper_ignores_parenthetical_equation_numbers():
    references = [
        {"index": 1, "title": "First paper", "authors": ["Smith"], "year": 2020},
        {"index": 2, "title": "Second paper", "authors": ["Jones"], "year": 2021},
        {"index": 3, "title": "Third paper", "authors": ["Nguyen"], "year": 2022},
        {
            "index": 4,
            "title": "Automated optimized parameters for t-SNE improve visualization and analysis",
            "authors": ["Anne C. Belkina"],
            "year": 2019,
        },
    ]
    paper_text = "\n".join([
        "This means that P = P / Zp and Q = Q / Zq.",
        "A projective divergence is such that D(P || Q) = D(P || Q) (4) where D is the divergence measure.",
        "Smith (2020) introduced the setup, and Jones (2021) refined the analysis.",
        "Belkina et al. (2019) automated optimized parameters for t-SNE visualizations.",
        "References",
        "Belkina et al. 2019. Automated optimized parameters for t-SNE improve visualization and analysis.",
    ])

    _attach_citation_contexts(references, paper_text)

    assert references[3]["citation_count"] == 1
    assert references[3]["citation_contexts"][0]["marker"] == "Belkina et al. (2019)"
    assert "projective divergence" not in references[3]["citation_context"]


def test_numeric_parenthetical_contexts_still_work_without_author_year_style():
    references = [
        {"index": 1, "title": "First paper", "authors": ["Smith"], "year": 2020},
        {"index": 2, "title": "Second paper", "authors": ["Jones"], "year": 2021},
        {"index": 3, "title": "Third paper", "authors": ["Nguyen"], "year": 2022},
        {"index": 4, "title": "Fourth paper", "authors": ["Belkina"], "year": 2019},
    ]
    paper_text = "This topic was previously studied in detail (4).\nReferences\n[4] Belkina. Fourth paper."

    _attach_citation_contexts(references, paper_text)

    assert references[3]["citation_count"] == 1
    assert references[3]["citation_contexts"][0]["marker"] == "(4)"
