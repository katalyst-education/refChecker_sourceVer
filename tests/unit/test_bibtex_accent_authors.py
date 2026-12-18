"""B17: LaTeX accent macros in .bib fields are decoded before parsing (synthetic names)."""

import pytest

from refchecker.utils.bibtex_parser import parse_bibtex_references


def _parse_one(author="Doe, Jane", title="Synthetic title for decoding checks", extra=""):
    bib = (
        "@article{Synth2024,\n"
        f"  author  = {{{author}}},\n"
        f"  title   = {{{title}}},\n"
        "  journal = {Journal of Fixtures},\n"
        f"{extra}"
        "  year    = {2024}\n"
        "}\n"
    )
    refs = parse_bibtex_references(bib)
    assert len(refs) == 1
    return refs[0]


def test_accented_author_list_keeps_every_author_and_letter():
    # Same macro shapes as the QA fixture, synthetic names.
    author = (r"Pe{\v{s}}ki{\'c}, Jo{\v{z}}e and Lan{\'c}i{\'c}, Ada and Ma{\v{s}}aragin, Bora"
              r" and Medvar, Dina and Cassini, Luca and Jo{\v{s}}evi{\'c}, Nina")
    ref = _parse_one(author=author)
    assert ref["authors"] == [
        "Peškić, Jože", "Lanćić, Ada", "Mašaragin, Bora",
        "Medvar, Dina", "Cassini, Luca", "Jošević, Nina",
    ]


@pytest.mark.parametrize("latex, expected", [
    (r"Kr{\"o}ger, Ana", "Kröger, Ana"),
    (r"M\"uller, Kai", "Müller, Kai"),
    (r"Gro{\ss}e, Lena", "Große, Lena"),
    (r"{\O}rsted, Hans and {\o}stby, Siri", ["Ørsted, Hans", "østby, Siri"]),
    (r"Fran{\c{c}}ois, Luc", "François, Luc"),
    (r"\c{C}elik, Ece", "Çelik, Ece"),
    (r"\c Celik, Ece", "Çelik, Ece"),
    (r"Y{\'{\i}}ldiz, Can", "Yíldiz, Can"),
    (r"G{\`e}rard, Ana", "Gèrard, Ana"),
    (r"Br{\^u}l{\'e}, Rene", "Brûlé, Rene"),
    (r"Nu{\~n}ez, Pia", "Nuñez, Pia"),
    (r"T{\"{u}}rk, Ela", "Türk, Ela"),
    (r"{\v S}imek, Ota", "Šimek, Ota"),
    (r"\v{Z}i\v{z}ek, Sl", "Žižek, Sl"),
])
def test_single_author_accent_forms(latex, expected):
    expected = expected if isinstance(expected, list) else [expected]
    assert _parse_one(author=latex)["authors"] == expected


@pytest.mark.parametrize("author, expected", [
    ("Doe, Jane", ["Doe, Jane"]),
    ("van der Berg, Anna", ["van der Berg, Anna"]),
    ("de la Cruz, Maria", ["de la Cruz, Maria"]),
    ("Garcia Marquez, Gabriel", ["Garcia Marquez, Gabriel"]),
    (r"Kr{\"o}ger, Ana and Doe, Jane", ["Kröger, Ana", "Doe, Jane"]),
    # Literal Unicode in the .bib file follows the same BibTeX name grammar.
    ("Kröger, Ana", ["Kröger, Ana"]),
    ("Müller, Hans", ["Müller, Hans"]),
    ("Østby, Per", ["Østby, Per"]),
    (r"Kr{\"o}ger, A.", ["Kröger, A."]),
    ("Kröger, Ana and Müller, Hans", ["Kröger, Ana", "Müller, Hans"]),
    ("Østby, Per and Doe, Jane and Roe, Ben", ["Østby, Per", "Doe, Jane", "Roe, Ben"]),
])
def test_bibtex_name_count_follows_top_level_and(author, expected):
    assert _parse_one(author=author)["authors"] == expected


@pytest.mark.parametrize("author, count", [
    # Plain ASCII fields that list "First Last, First Last" keep the
    # comma-list reading of parse_authors_with_initials (no regression).
    ("John Smith, Jane Doe", 2),
    ("Wei Li, Ming Zhang", 2),
    # One "Last, First" name stays one person.
    ("Kröger, Ana", 1),
    ("Smith, John", 1),
])
def test_ascii_comma_lists_are_not_merged_into_one_person(author, count):
    assert len(_parse_one(author=author)["authors"]) == count


def test_quoted_field_keeps_nested_diaeresis():
    bib = r'@article{Key, author="Kr{\"o}ger, Ana and Doe, Jane", title="Synthetic approach", year=2020}'
    ref, = parse_bibtex_references(bib)
    assert ref["authors"] == ["Kröger, Ana", "Doe, Jane"]
    assert ref["title"] == "Synthetic approach"


def test_title_and_venue_accents_are_decoded_raw_text_unchanged():
    ref = _parse_one(title=r"Caf{\'e} {\"U}bersicht f{\"u}r Stra{\ss}en",
                     extra="  publisher = {Verlag f{\"u}r Fixtures},\n")
    assert ref["title"] == "Café Übersicht für Straßen"
    assert r"Caf{\'e}" in ref["raw_text"]
