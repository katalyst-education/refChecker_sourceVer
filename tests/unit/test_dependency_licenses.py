"""Guard the Python manifests and the dependency graph installed in CI."""

import re
import tomllib
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


_ROOT = Path(__file__).resolve().parents[2]
_BLOCKED = {"fitz", "mupdf", "libmupdf", "pymupdf", "pymupdf-layout", "pymupdf4llm",
            "fuzzywuzzy", "python-levenshtein", "levenshtein", "unidecode"}
_ACL_EXCEPTION = ("acl-anthology", "python-slugify", "unidecode")  # THIRD_PARTY_NOTICES.md
_STRONG_COPYLEFT = re.compile(
    r"\bA?GPL(?:v?\d|\b)|(?:Affero|GNU) General Public License", re.IGNORECASE,
)


def _declared():
    with (_ROOT / "pyproject.toml").open("rb") as manifest:
        project = tomllib.load(manifest)["project"]
    yield from map(Requirement, project["dependencies"])
    for requirements in project["optional-dependencies"].values():
        yield from map(Requirement, requirements)
    for manifest in sorted(_ROOT.glob("requirements*.txt")):
        for line in manifest.read_text(encoding="utf-8").splitlines():
            line = re.split(r"(?:^|\s)#", line, maxsplit=1)[0].strip()
            if line:
                yield Requirement(line)


def _strong_copyleft(dist):
    info = dist.metadata
    expression = info.get("License-Expression")
    if expression:
        return bool(_STRONG_COPYLEFT.search(expression))
    declared = info.get("License") or ""
    if canonicalize_name(info["Name"]) == "text-unidecode" and declared == "Artistic License":
        # This data package is offered under Artistic OR GPL; choose Artistic.
        return False
    classifiers = info.get_all("Classifier") or ()
    return any(_STRONG_COPYLEFT.search(value) for value in [declared, *classifiers])


def test_no_direct_gpl_pdf_or_transliteration_packages():
    blocked = {canonicalize_name(req.name) for req in _declared()} & _BLOCKED
    assert not blocked


def test_installed_dependencies_have_no_new_gpl_or_agpl_packages():
    pending = [(req, (), {""}) for req in _declared()]
    seen = set()
    violations = set()
    while pending:
        requirement, parents, parent_extras = pending.pop()
        if requirement.marker and not any(requirement.marker.evaluate({"extra": extra}) for extra in parent_extras):
            continue
        name = canonicalize_name(requirement.name)
        path = (*parents, name)
        if path == _ACL_EXCEPTION:
            continue
        if name in _BLOCKED:
            violations.add(" -> ".join(path))
            continue
        on_exception_path = _ACL_EXCEPTION[:len(path)] == path
        key = (name, frozenset(requirement.extras), on_exception_path)
        if key in seen:
            continue
        seen.add(key)
        try:
            installed = distribution(name)
        except PackageNotFoundError:
            # Optional groups (e.g. GPU inference) are not installed on all CI jobs.
            continue
        if _strong_copyleft(installed):
            violations.add(" -> ".join(path))
        pending.extend((Requirement(dep), path, {"", *requirement.extras}) for dep in installed.requires or ())
    assert not violations, "Unexpected GPL/AGPL dependencies: " + ", ".join(sorted(violations))
