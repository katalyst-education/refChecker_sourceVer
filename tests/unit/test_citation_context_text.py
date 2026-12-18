"""Context text cleanup and word-safe clipping (synthetic text, no provider/network)."""
import asyncio
import json
import re

import backend.refchecker_wrapper as w

# Distinct letter-only words (digits would make the text look like a table row),
# so a partial word at a cut is detectable.
WORDS = [f"token{chr(97 + n // 26)}{chr(97 + n % 26)}" for n in range(200)]
LONG = " ".join(WORDS)


def _tokens(text):
    return text.replace("…", " ").split()


def _whole_words(clipped, source):
    """Every token of ``clipped`` (ellipsis removed) is a whole token of ``source``."""
    allowed = set(source.split())
    return all(token in allowed for token in _tokens(clipped))


def _refs(count=3):
    return [{"index": i + 1, "title": f"Paper {i + 1}", "authors": ["X Y"], "year": 2020} for i in range(count)]


# ---- normalization ---------------------------------------------------------

def test_normalize_repairs_line_break_hyphens_and_whitespace():
    norm = w._normalize_context_text
    assert norm("The protocol was estab- lished in\n 2019.") == "The protocol was established in 2019."
    assert norm("  a\u00a0\tb \r\n c  ") == "a b c"
    assert norm("Über- prüfung und Zusammen-\n fassung") == "Überprüfung und Zusammenfassung"
    assert norm(None) == ""


def test_normalize_keeps_compounds_suspended_hyphens_and_ranges():
    norm = w._normalize_context_text
    # Uppercase continuation: a real compound ("Hilbert-Schmidt"); only whitespace is unified.
    assert norm("the Hilbert-  Schmidt norm") == "the Hilbert- Schmidt norm"
    # Suspended hyphen before a conjunction stays readable.
    assert norm("pre- and post-treatment, pre- or post-op, Vor- und Nachteile") == \
        "pre- and post-treatment, pre- or post-op, Vor- und Nachteile"
    # Digits / spaced dashes are not touched.
    assert norm("pages 12- 15 and x - y") == "pages 12- 15 and x - y"
    assert norm("self-reported outcomes") == "self-reported outcomes"


# ---- neighbour clips -------------------------------------------------------

def test_clip_after_never_ends_in_a_partial_word():
    for offset in range(0, 9):
        text = ("x" * offset + " " + LONG).strip()
        clipped = w._clip_after(text)
        assert clipped.endswith("…")
        assert len(clipped) <= w.NEIGHBOUR_CHARS + 1
        assert _whole_words(clipped, text), clipped[-30:]


def test_clip_before_never_starts_with_a_partial_word():
    for offset in range(0, 9):
        text = (LONG + " " + "x" * offset).strip()
        clipped = w._clip_before(text)
        assert clipped.startswith("…")
        assert len(clipped) <= w.NEIGHBOUR_CHARS + 1
        assert _whole_words(clipped, text), clipped[:30]


def test_clips_omit_a_single_giant_token_instead_of_showing_fragments():
    giant = "y" * (w.NEIGHBOUR_CHARS * 2)
    assert w._clip_after(giant) == "…"
    assert w._clip_before(giant) == "…"
    assert w._clip_after("Short lead " + giant) == "Short lead…"
    assert w._clip_before(giant + " short tail") == "…short tail"
    assert w._clip_sentence(giant, 420) == "…"


def test_sentence_window_preserves_whole_marker_token_and_drops_other_fragments():
    giant = "x" * 500
    text = "Opening " + giant + " As noted [3], see " + giant + " for details."
    assert w._clip_sentence(text, 420, "[3]") == "…As noted [3], see…"
    # Marker fits at the old cut, but its source token also includes a comma.
    head = ("token " * 22).strip()
    text = head + " [4], " + LONG
    clipped = w._clip_sentence(text, len(head) + len(" [4]…"), "[4]")
    assert "[4]," in clipped and _whole_words(clipped, text)


def test_over_budget_marker_is_not_a_partial_marker():
    marker = "[" + "1, " * 200 + "2]"
    sentence, shown = w._context_sentence("Opening " + marker + " closing.", marker)
    assert sentence == "Opening…"
    assert shown == ""


# ---- sentence-boundary neighbour windows -----------------------------------
def _window(before, after):
    sentences = [*before, "Cites [1].", *after]
    return w._context_window(
        sentences, len(before), lambda j: sentences[j] if 0 <= j < len(sentences) else ""
    )


def test_neighbours_keep_two_complete_sentences_per_side_beyond_old_limit():
    before = ["Earlier " + "detail " * 48 + "ends here.", "The closest sentence leads in."]
    after = ["The closest sentence follows.", "Later " + "detail " * 48 + "also ends here."]
    # Exercise the former 320-character limit on both sides, with the longer
    # sentence on the far edge where the old window used to cut it.
    assert _window(before, after) == (" ".join(before), " ".join(after))


def test_neighbours_drop_only_the_farther_of_two_very_long_sentences():
    far = "Earlier " + "detail " * 75 + "ends here."
    near = "Closest " + "context " * 69 + "ends here."
    assert _window([far, near], [near, far]) == (near, near)
    short = "Short neighbour."
    assert _window([near, short], [short, near]) == (near + " " + short, short + " " + near)


def test_neighbours_keep_two_complete_sentences_when_only_one_is_very_long():
    short = "Short " + "detail " * 40 + "ends here."
    long = "Long " + "context " * 132 + "ends here."
    assert _window([long, short], [short, long]) == (long + " " + short, short + " " + long)


def test_neighbours_clip_only_an_overlong_sentence_on_the_outer_edge():
    huge = "Opening " + LONG + " and the ending."
    before, after = _window([huge], [huge])
    assert before.startswith("…") and before.endswith("and the ending.")
    assert after.startswith("Opening ") and after.endswith("…")
    assert _whole_words(before, huge) and _whole_words(after, huge)
    assert len(before) > 320 and len(after) > 320
    assert _window(["Far before.", huge], [huge, "Far after."]) == (before, after)
    assert _window([huge, "Near before."], ["Near after.", huge]) == (
        before + " Near before.", "Near after. " + after
    )


# ---- sentence clips --------------------------------------------------------

def test_clip_sentence_short_text_is_unchanged():
    assert w._clip_sentence("Short sentence [1].", 420, "[1]") == "Short sentence [1]."
    assert w._clip_sentence("", 420) == ""


def test_clip_sentence_cuts_on_a_word_boundary_and_keeps_an_early_marker():
    text = "Early citation [7] " + LONG
    clipped = w._clip_sentence(text, 420, "[7]")
    assert len(clipped) <= 420
    assert clipped.startswith("Early citation [7]") and clipped.endswith("…")
    assert _whole_words(clipped, text)


def test_clip_sentence_keeps_a_late_marker_in_view():
    text = LONG + " as shown before [9] and " + LONG
    clipped = w._clip_sentence(text, 420, "[9]")
    assert len(clipped) <= 420
    assert "[9]" in clipped
    assert clipped.startswith("…") and clipped.endswith("…")
    assert _whole_words(clipped, text)


# ---- all four context paths -----------------------------------------------

def test_marker_path_keeps_late_marker_and_whole_words():
    references = _refs()
    paper_text = "Intro sentence. " + LONG + " which supports the claim [2] in full. Next sentence."
    w._attach_citation_contexts(references, paper_text)
    ctx = references[1]["citation_contexts"][0]
    assert ctx["marker"] == "[2]"
    assert "[2]" in ctx["sentence"] and len(ctx["sentence"]) <= 420
    assert _whole_words(ctx["sentence"], paper_text)


def test_marker_path_normalizes_sentence_and_neighbours():
    references = _refs()
    paper_text = ("The cohort was estab- lished early.  Data were col- lected\n monthly by the team. "
                  "This de- sign follows [1] closely. Results were re- ported later.")
    w._attach_citation_contexts(references, paper_text)
    ctx = references[0]["citation_contexts"][0]
    assert ctx["sentence"] == "This design follows [1] closely."
    assert ctx["before"] == "The cohort was established early. Data were collected monthly by the team."
    assert ctx["after"] == "Results were reported later."
    assert references[0]["citation_context"] == "This design follows [1] closely."


def test_author_year_path_keeps_the_marker_a_substring_of_the_sentence():
    references = [{"index": 1, "title": "First paper", "authors": ["Smith"], "year": 2020}]
    paper_text = "Smith (2020) intro- duced the cohort design in detail."
    w._attach_citation_contexts(references, paper_text)
    ctx = references[0]["citation_contexts"][0]
    assert ctx["sentence"] == "Smith (2020) introduced the cohort design in detail."
    assert ctx["marker"] in ctx["sentence"]


def test_title_path_normalizes_and_still_matches_hyphenated_titles():
    ref = {"index": 1, "title": "Self-reported outcomes in large clinical cohort studies"}
    sentences = ["Opening sen- tence here.",
                 "We build on self- reported outcomes in large clinical cohort studies, as de- scribed. " + LONG]
    contexts = w._title_phrase_contexts(ref, sentences)
    assert contexts, "title mention must still match"
    ctx = contexts[0]
    assert ctx["marker"] == "(title mention)"
    assert len(ctx["sentence"]) <= 400 and ctx["sentence"].endswith("…")
    assert "as described." in ctx["sentence"]
    assert ctx["before"] == "Opening sentence here."
    assert _whole_words(ctx["sentence"], w._normalize_context_text(sentences[1]))


class _FakeLlm:
    def __init__(self, response):
        self.response = response

    def _call_llm(self, prompt):
        return self.response


def _checker_with(llm):
    checker = object.__new__(w.ProgressRefChecker)
    checker.llm = llm
    return checker


def test_llm_path_normalizes_and_finds_neighbours_across_line_break_hyphens():
    paper_text = "The first sen- tence opens here. The quoted sen- tence was de- rived from data. Closing re- mark."
    # LLMs often repair hyphenation themselves; the paper text still carries it.
    quote = "The quoted sentence was derived   from data."
    llm = _FakeLlm(json.dumps([{"ref_id": "1", "sentences": [quote, "The quoted sen- tence was de- rived from data."]}]))
    references = [{"index": 1, "title": "Cohort study", "authors": ["Doe"], "year": 2021}]

    asyncio.run(_checker_with(llm)._attach_citation_contexts_via_llm(references, paper_text))

    contexts = references[0]["citation_contexts"]
    assert len(contexts) == 1  # both spellings are one sentence
    ctx = contexts[0]
    assert ctx["sentence"] == "The quoted sentence was derived from data."
    assert ctx["before"] == "The first sentence opens here."
    assert ctx["after"] == "Closing remark."
    assert ctx["marker"] == ""


def test_llm_path_long_quote_is_clipped_on_a_word_boundary():
    quote = "Long quoted passage " + LONG + "."
    llm = _FakeLlm(json.dumps([{"ref_id": "1", "sentences": [quote]}]))
    references = [{"index": 1, "title": "Cohort study", "authors": ["Doe"], "year": 2021}]
    asyncio.run(_checker_with(llm)._attach_citation_contexts_via_llm(references, "Unrelated text only."))
    sentence = references[0]["citation_contexts"][0]["sentence"]
    assert len(sentence) <= 420 and sentence.endswith("…")
    assert _whole_words(sentence, quote)
    legacy = references[0]["citation_context"]
    assert len(legacy) <= 240 and legacy.endswith("…") and _whole_words(legacy, quote)


def test_legacy_marker_preview_keeps_the_marker_and_a_single_join_separator():
    refs = _refs()
    paper = "Lead " + LONG + " first use [1] " + LONG + ". Next use [1] " + LONG + "."
    w._attach_citation_contexts(refs, paper)
    legacy = refs[0]["citation_context"]
    assert isinstance(legacy, str) and len(legacy) <= 483
    assert legacy.count("[1]") == 2 and _whole_words(legacy, paper)
    assert not re.search(r"…\s*…", legacy)


def test_different_markers_for_same_reference_in_long_sentence_do_not_duplicate_it():
    refs = _refs()
    paper = "Earlier use [1] " + LONG + " later reuse [1-2] closes it."
    w._attach_citation_contexts(refs, paper)
    assert refs[0]["citation_count"] == 1
    assert refs[0]["citation_contexts"][0]["marker"] == "[1]"
    assert refs[1]["citation_contexts"][0]["marker"] == "[1-2]"


def test_late_parenthetical_marker_is_anchored_after_identical_volume_issue():
    refs = _refs()
    paper = "A volume 88(1):440 introduced the method and " + LONG + " which supports the specific citation (1) with followup."
    w._attach_citation_contexts(refs, paper)
    ctx = refs[0]["citation_contexts"][0]
    assert ctx["marker"] == "(1)"
    assert "specific citation (1)" in ctx["sentence"]
    assert "88(1):440" not in ctx["sentence"]
    assert "specific citation (1)" in refs[0]["citation_context"]


def test_api_shape_is_unchanged():
    references = _refs()
    w._attach_citation_contexts(references, "Alpha one. The method follows the design [1]. Beta two.")
    ctx = references[0]["citation_contexts"][0]
    assert set(ctx) == {"sentence", "marker", "before", "after"}
    assert all(isinstance(v, str) for v in ctx.values())
    assert ctx["sentence"] == "The method follows the design [1]."
    assert not re.search(r"\s{2,}", ctx["sentence"])


def test_context_sentence_keeps_the_marker_when_hyphen_repair_would_break_it():
    sentence, marker = w._context_sentence("As noted by Ab- cd and others, see [3].", "Ab- cd")
    assert marker == "Ab- cd" and marker in sentence
    assert sentence == "As noted by Ab- cd and others, see [3]."


def test_clip_sentence_does_not_drop_a_marker_glued_to_punctuation_at_the_cut():
    head = " ".join(WORDS)[: 420 - 1 - len(" [4]")]
    head = head[: head.rfind(" ")]
    text = head + " [4], " + LONG
    clipped = w._clip_sentence(text, 420, "[4]")
    assert "[4]" in clipped and len(clipped) <= 420
