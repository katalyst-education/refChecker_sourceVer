"""Citation-context neighbours and de-duplication (synthetic text, no provider/network)."""
import asyncio
import json

from backend.refchecker_wrapper import (
    NEIGHBOUR_CHARS,
    NEIGHBOUR_SENTENCES,
    ProgressRefChecker,
    _attach_citation_contexts,
    _clip_after,
    _clip_before,
    _context_window,
    _title_phrase_contexts,
)

LONG_PREV = "Opening words introduce the example " + "filler " * 45 + "and these closing words lead straight into the citation."
OVERLONG_PREV = "Opening words " + "filler " * NEIGHBOUR_CHARS + "lead straight into the citation."
TABLE_ROW = "Table 2 Age 75 [69, 82] (50-99) Female 1125 (64.9) Male 608 (35.1) Total 1733 (100)."
HEADER = "Page 3 of 9 Smith et al. BMC Medicine (2024) 22:118"


def _refs(count=3):
    return [{"index": i + 1, "title": f"Paper {i + 1}", "authors": ["X Y"], "year": 2020} for i in range(count)]


def test_clip_before_keeps_the_end_with_a_leading_ellipsis():
    clipped = _clip_before(OVERLONG_PREV)
    assert clipped.startswith("…")
    assert clipped.endswith("lead straight into the citation.")
    assert "Opening words" not in clipped
    assert len(clipped) <= NEIGHBOUR_CHARS + 1
    assert _clip_before("  Short sentence.  ") == "Short sentence."
    assert _clip_before("x" * NEIGHBOUR_CHARS) == "x" * NEIGHBOUR_CHARS
    assert _clip_before("") == ""


def test_clip_after_keeps_the_start_with_a_trailing_ellipsis():
    clipped = _clip_after(OVERLONG_PREV)
    assert clipped.startswith("Opening words") and clipped.endswith("…")
    assert len(clipped) <= NEIGHBOUR_CHARS + 1
    assert _clip_after("  Short sentence.  ") == "Short sentence."
    assert _clip_after("x" * NEIGHBOUR_CHARS) == "x" * NEIGHBOUR_CHARS
    assert _clip_after(None) == ""


def _plain(sentences):
    return lambda j: sentences[j] if 0 <= j < len(sentences) else ""


def test_window_is_two_sentences_on_each_side():
    assert NEIGHBOUR_SENTENCES == 2
    s = [f"Sentence {n}." for n in range(7)]
    assert _context_window(s, 3, _plain(s)) == ("Sentence 1. Sentence 2.", "Sentence 4. Sentence 5.")


def test_window_is_shorter_at_the_document_start_and_end():
    s = [f"Sentence {n}." for n in range(4)]
    assert _context_window(s, 0, _plain(s)) == ("", "Sentence 1. Sentence 2.")
    assert _context_window(s, 1, _plain(s)) == ("Sentence 0.", "Sentence 2. Sentence 3.")
    assert _context_window(s, 3, _plain(s)) == ("Sentence 1. Sentence 2.", "")
    assert _context_window(["Only."], 0, _plain(["Only."])) == ("", "")


def test_window_skips_noise_without_reaching_further():
    s = ["Far before.", "Near before.", "NOISE", "Citing [1].", "NOISE", "Near after.", "Far after."]
    text = lambda j: "" if not 0 <= j < len(s) or s[j] == "NOISE" else s[j]
    assert _context_window(s, 3, text) == ("Near before.", "Near after.")


def test_numeric_pass_uses_two_neighbours_each_side():
    references = _refs()
    paper_text = "Alpha one. Beta two. Gamma three. The method follows the design [1]. Delta four. Epsilon five. Zeta six."

    _attach_citation_contexts(references, paper_text)

    ctx = references[0]["citation_contexts"][0]
    assert ctx["before"] == "Beta two. Gamma three."
    assert ctx["after"] == "Delta four. Epsilon five."


def test_numeric_pass_lists_a_sentence_once_per_reference():
    references = _refs()
    paper_text = "Intro sentence here. Both [1] and later [1] agree, see also [1-2]. Separate claim [1]."

    _attach_citation_contexts(references, paper_text)

    first = [ctx["sentence"] for ctx in references[0]["citation_contexts"]]
    assert len(first) == len(set(first)) == 2
    assert references[0]["citation_count"] == 2
    assert [ctx["sentence"] for ctx in references[1]["citation_contexts"]] == [first[0]]


def test_numeric_pass_keeps_a_complete_long_previous_sentence():
    references = _refs()
    paper_text = LONG_PREV + " The method follows the original design [1]."

    _attach_citation_contexts(references, paper_text)

    before = references[0]["citation_contexts"][0]["before"]
    assert before == LONG_PREV


def test_author_year_neighbours_use_the_numeric_noise_filter_and_keep_full_sentences():
    references = [{"index": 1, "title": "First paper", "authors": ["Smith"], "year": 2020}, *_refs(3)[1:]]
    paper_text = " ".join([
        TABLE_ROW, "Smith (2020) introduced the cohort design.", HEADER,
        "Unrelated prose follows here.", LONG_PREV, "Later, Smith (2020) refined the protocol.",
    ])

    _attach_citation_contexts(references, paper_text)

    first, second = references[0]["citation_contexts"]
    # Table row before, page header after: both skipped; the window still reaches
    # the second sentence after (LONG_PREV).
    assert first["before"] == ""
    assert first["after"] == LONG_PREV
    assert "Page 3 of 9" not in first["after"] and "Table 2" not in first["after"]
    assert second["before"] == LONG_PREV
    assert "Page 3 of 9" not in second["before"]


def test_title_mention_keeps_a_complete_long_previous_sentence():
    ref = {"index": 1, "title": "Deep residual learning for image recognition"}
    contexts = _title_phrase_contexts(ref, [LONG_PREV, "Our variant builds on deep residual learning for image recognition."])
    assert contexts[0]["before"] == LONG_PREV


def test_title_mention_uses_two_neighbours_and_skips_table_rows():
    ref = {"index": 1, "title": "Deep residual learning for image recognition"}
    sentences = ["First lead-in.", TABLE_ROW, "Our variant builds on deep residual learning for image recognition.",
                 "Next one.", "Next two.", "Next three."]
    ctx = _title_phrase_contexts(ref, sentences)[0]
    assert ctx["before"] == "First lead-in."
    assert ctx["after"] == "Next one. Next two."


def test_title_mention_skips_running_headers_in_the_neighbours():
    ref = {"index": 1, "title": "Deep residual learning for image recognition"}
    sentences = ["First lead-in.", "Our variant builds on deep residual learning for image recognition.", HEADER, "Next one."]
    ctx = _title_phrase_contexts(ref, sentences, is_header_noise=lambda text: text.startswith("Page "))[0]
    assert ctx["after"] == "Next one."


def test_title_mention_in_paper_drops_running_headers_from_neighbours():
    references = [{"index": 1, "title": "Deep residual learning for image recognition", "authors": ["He"], "year": 2016}]
    paper_text = " ".join([
        "First lead-in sentence for the passage.",
        "Our variant builds on deep residual learning for image recognition in this study.",
        HEADER + ".",
        "The next sentence continues the argument.",
    ])
    _attach_citation_contexts(references, paper_text)
    ctx = references[0]["citation_contexts"][0]
    assert "Page 3 of 9" not in ctx["after"]
    assert "The next sentence continues the argument." in ctx["after"]


class _FakeLlm:
    def __init__(self, response):
        self.response = response

    def _call_llm(self, prompt):
        return self.response


def _checker_with(llm):
    checker = object.__new__(ProgressRefChecker)
    checker.llm = llm
    return checker


def test_llm_sentences_are_deduplicated_and_neighbours_kept_complete():
    quote = "The cohort was followed for ten years overall."
    paper_text = LONG_PREV + " " + quote + " A closing sentence follows the quote."
    sentences = [quote, "  The cohort   was followed for ten years overall.  ", quote]
    llm = _FakeLlm(json.dumps([{"ref_id": "1", "sentences": sentences}]))
    references = [{"index": 1, "title": "Cohort study", "authors": ["Doe"], "year": 2021}]

    asyncio.run(_checker_with(llm)._attach_citation_contexts_via_llm(references, paper_text))

    contexts = references[0]["citation_contexts"]
    assert len(contexts) == references[0]["citation_count"] == 1
    assert contexts[0]["before"] == LONG_PREV
    assert contexts[0]["after"] == "A closing sentence follows the quote."


def test_llm_neighbour_search_matches_quotes_against_normalized_paper_text():
    paper_text = "First   line of the study\nwith a break inside it. The quoted sentence spans\n two lines of text. End."
    llm = _FakeLlm(json.dumps([{"ref_id": "1", "sentences": ["The quoted sentence spans two lines of text."]}]))
    references = [{"index": 1, "title": "Cohort study", "authors": ["Doe"], "year": 2021}]

    asyncio.run(_checker_with(llm)._attach_citation_contexts_via_llm(references, paper_text))

    ctx = references[0]["citation_contexts"][0]
    assert ctx["before"] == "First line of the study with a break inside it."
    assert ctx["after"] == "End."


def test_llm_displays_uniquely_located_quotes_and_legacy_preview_in_reading_order():
    early = "The opening survey supports the approach."
    late = "A follow-up survey confirmed the approach."
    paper_text = early + " A separate observation intervenes. " + late
    llm = _FakeLlm(json.dumps([{"ref_id": "1", "sentences": [late, early.replace("survey supports", "survey\n supports")]}]))
    references = _refs(1)

    asyncio.run(_checker_with(llm)._attach_citation_contexts_via_llm(references, paper_text))

    assert [context["sentence"] for context in references[0]["citation_contexts"]] == [early, late]
    assert references[0]["citation_context"] == early + " … " + late


def test_llm_leaves_ambiguous_and_missing_quotes_unplaced_without_neighbours():
    repeated = "The control samples behaved as expected."
    early = "The opening survey supports the approach."
    late = "A follow-up survey confirmed the approach."
    missing = "The survey used a completely different method."
    paper_text = " ".join([repeated, early, late, repeated])
    llm = _FakeLlm(json.dumps([{"ref_id": "1", "sentences": [missing, late, repeated, early]}]))
    references = _refs(1)

    asyncio.run(_checker_with(llm)._attach_citation_contexts_via_llm(references, paper_text))

    contexts = references[0]["citation_contexts"]
    assert [context["sentence"] for context in contexts] == [early, late, missing, repeated]
    assert all(ctx["before"] == ctx["after"] == "" for ctx in contexts[2:])


def test_llm_does_not_assign_a_position_to_partial_matches_on_either_edge():
    right_fragment = "We confirmed the results were valid"
    left_fragment = "lan samples were measured in both groups."
    whole_words_only = "The results support the previous approach"
    unicode_quote = "The équipe compared café samples in both groups."
    paper_text = " ".join([
        "We confirmed the results were validated only after review.",
        "The élan samples were measured in both groups.",
        "The results support the previous approach only under load.",
        unicode_quote.replace("café samples", "café\u00a0samples"),
        "A follow-up was planned.",
    ])
    fragments = [right_fragment, left_fragment, whole_words_only]
    llm = _FakeLlm(json.dumps([{"ref_id": "1", "sentences": [*fragments, unicode_quote]}]))
    references = _refs(1)

    asyncio.run(_checker_with(llm)._attach_citation_contexts_via_llm(references, paper_text))

    contexts = references[0]["citation_contexts"]
    assert [context["sentence"] for context in contexts] == [unicode_quote, *fragments]
    assert contexts[0]["after"] == "A follow-up was planned."
    assert all(ctx["before"] == ctx["after"] == "" for ctx in contexts[1:])


def test_mixed_citation_styles_are_listed_in_reading_order():
    references = [{"index": 1, "title": "First paper", "authors": ["Smith"], "year": 2020}, *_refs(3)[1:]]
    paper_text = " ".join([
        "Smith (2020) first described the cohort design.",
        "Unrelated prose follows here.",
        "Later work [1] extended the design to new sites.",
        "Smith (2020) also reported the follow-up.",
    ])

    _attach_citation_contexts(references, paper_text)

    sentences = [ctx["sentence"] for ctx in references[0]["citation_contexts"]]
    assert sentences == [
        "Smith (2020) first described the cohort design.",
        "Later work [1] extended the design to new sites.",
        "Smith (2020) also reported the follow-up.",
    ]
    assert all("_pos" not in ctx for ctx in references[0]["citation_contexts"])
