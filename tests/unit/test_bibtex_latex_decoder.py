"""Unit tests for the small LaTeX accent decoder used on BibTeX field values (B17)."""

import pytest

from refchecker.utils.bibtex_latex import decode_latex_accents


@pytest.mark.parametrize("latex, expected", [
    (r"Ko{\v{s}}", "Koš"), (r"\v{s}", "š"), (r"\v s", "š"), (r"{\v S}", "Š"),
    (r"{\'c}", "ć"), (r"\'c", "ć"), (r"\'{c}", "ć"), (r"{\'{c}}", "ć"),
    (r'{\"o}', "ö"), (r'\"o', "ö"), (r'\"{o}', "ö"), (r'{\"{u}}', "ü"),
    (r"{\`e}", "è"), (r"\^a", "â"), (r"\~n", "ñ"), (r"{\c{c}}", "ç"), (r"\c c", "ç"),
    (r"{\ss}", "ß"), (r"\ss{}", "ß"), (r"Gro\ss e", "Große"),
    (r"{\o}", "ø"), (r"{\O}", "Ø"), (r"{\aa}", "å"), (r"{\AA}", "Å"), (r"{\l}", "ł"), (r"{\L}", "Ł"),
    (r"{\ae}", "æ"), (r"{\oe}", "œ"),
    (r"\'{\i}", "í"), (r"{\'\i}", "í"), (r"\"\i", "ï"), (r"\i", "ı"),
    (r"{{\v{s}}}", "š"), (r"\={o}", "ō"), (r"\H{o}", "ő"), (r"\k{a}", "ą"), (r"\r{u}", "ů"), (r"\u{g}", "ğ"), (r"\.{z}", "ż"),
])
def test_accent_forms(latex, expected):
    assert decode_latex_accents(latex) == expected


@pytest.mark.parametrize("text", [
    r"\cite{key}", r"\vspace{2pt}", r"\url{https://x.test/a}", r"\ref{fig}", r"\textbf{X}",
    "plain {BERT} text", r"$x_{i}$", r"50\%", "no latex here", "",
])
def test_non_accent_latex_is_left_untouched(text):
    assert decode_latex_accents(text) == text


def test_decoded_text_is_nfc():
    import unicodedata
    out = decode_latex_accents(r"\v{s}\'c\"o")
    assert out == unicodedata.normalize("NFC", out)
