"""Every citation-context source shares MAX_CITATION_CONTEXTS (no provider/network)."""
import asyncio
import json

from backend.refchecker_wrapper import (
    MAX_CITATION_CONTEXTS,
    ProgressRefChecker,
    _attach_citation_contexts,
    _title_phrase_contexts,
)

OCCURRENCES = MAX_CITATION_CONTEXTS + 3


def _refs(count=4):
    return [{"index": i + 1, "title": f"Paper {i + 1}", "authors": ["X Y"], "year": 2020} for i in range(count)]


def test_cap_is_twelve():
    assert MAX_CITATION_CONTEXTS == 12


def test_numeric_contexts_are_capped_and_counted():
    references = _refs()
    paper_text = " ".join(f"Finding number {n} supports the claim [1]." for n in range(OCCURRENCES))

    _attach_citation_contexts(references, paper_text)

    contexts = references[0]["citation_contexts"]
    assert len(contexts) == MAX_CITATION_CONTEXTS
    assert references[0]["citation_count"] == MAX_CITATION_CONTEXTS
    assert contexts[0]["before"] == ""
    assert contexts[1]["before"] == "Finding number 0 supports the claim [1]."
    assert contexts[1]["after"] == "Finding number 2 supports the claim [1]. Finding number 3 supports the claim [1]."
    assert contexts[2]["before"] == "Finding number 0 supports the claim [1]. Finding number 1 supports the claim [1]."
    # The legacy single-string field still joins only the first two sentences.
    assert references[0]["citation_context"].count("Finding number") == 2


def test_fewer_occurrences_than_cap_are_counted_exactly():
    references = _refs()
    paper_text = "Alpha is shown [2]. Beta follows [2]. Gamma differs [3]."

    _attach_citation_contexts(references, paper_text)

    assert references[1]["citation_count"] == 2
    assert references[2]["citation_count"] == 1


def test_author_year_contexts_are_capped():
    references = [{"index": 1, "title": "First paper", "authors": ["Smith"], "year": 2020}, *_refs(3)[1:]]
    paper_text = " ".join(f"Smith (2020) reported result number {n}." for n in range(OCCURRENCES))

    _attach_citation_contexts(references, paper_text)

    assert references[0]["citation_count"] == MAX_CITATION_CONTEXTS
    assert len({ctx["sentence"] for ctx in references[0]["citation_contexts"]}) == MAX_CITATION_CONTEXTS


def test_title_mention_contexts_use_the_shared_cap():
    ref = {"index": 1, "title": "Deep residual learning for image recognition"}
    sentences = [f"Variant {n} builds on deep residual learning for image recognition." for n in range(OCCURRENCES)]

    contexts = _title_phrase_contexts(ref, sentences)

    assert len(contexts) == MAX_CITATION_CONTEXTS
    assert contexts[0]["marker"] == "(title mention)"


class _FakeLlm:
    def __init__(self, response):
        self.response = response
        self.prompts = []

    def _call_llm(self, prompt):
        self.prompts.append(prompt)
        return self.response


def _checker_with(llm):
    checker = object.__new__(ProgressRefChecker)
    checker.llm = llm
    return checker


def test_llm_fallback_caps_sentences_and_adds_neighbours():
    body = [f"Observation {n} is described in a separate cohort here." for n in range(OCCURRENCES)]
    paper_text = " ".join(body)
    quoted = ["A paraphrased sentence that never appears verbatim in the paper.", *reversed(body)]
    llm = _FakeLlm(json.dumps([{"ref_id": "1", "sentences": quoted}]))
    references = [{"index": 1, "title": "Cohort study", "authors": ["Doe"], "year": 2021}]

    added = asyncio.run(_checker_with(llm)._attach_citation_contexts_via_llm(references, paper_text))

    assert added == 1
    assert f"up to {MAX_CITATION_CONTEXTS} sentences" in llm.prompts[0]
    contexts = references[0]["citation_contexts"]
    assert references[0]["citation_count"] == len(contexts) == MAX_CITATION_CONTEXTS
    assert [context["sentence"] for context in contexts] == body[:MAX_CITATION_CONTEXTS]
    assert contexts[0] == {"sentence": body[0], "marker": "", "before": "", "after": body[1] + " " + body[2]}
    assert contexts[5]["before"] == body[3] + " " + body[4]
    assert contexts[5]["after"] == body[6] + " " + body[7]


def test_llm_neighbours_stay_empty_when_quote_is_not_found_or_noisy():
    table_row = "Table 2 Age 75 [69, 82] (50-99) Female 1125 (64.9) Male 608 (35.1)."
    paper_text = table_row + " The cohort was followed for ten years overall. Page 3 of 9 Journal."
    quoted = ["The cohort was followed for ten years overall.", "This exact sentence is a paraphrase only."]
    llm = _FakeLlm(json.dumps([{"ref_id": "1", "sentences": quoted}]))
    references = [{"index": 1, "title": "Cohort study", "authors": ["Doe"], "year": 2021}]

    asyncio.run(_checker_with(llm)._attach_citation_contexts_via_llm(references, paper_text))

    found, paraphrase = references[0]["citation_contexts"]
    assert found["before"] == "" and found["after"] == ""
    assert paraphrase["before"] == "" and paraphrase["after"] == ""
