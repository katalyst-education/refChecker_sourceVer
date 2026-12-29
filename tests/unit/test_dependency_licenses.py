"""Guard the Python manifests and the licenses that the installed dependencies state in their metadata."""

import os
import re
import subprocess
import tomllib
from email.message import Message
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from types import SimpleNamespace

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


_ROOT = Path(__file__).resolve().parents[2]
_BLOCKED = {"fitz", "mupdf", "libmupdf", "pymupdf", "pymupdf-layout", "pymupdf4llm",
            "fuzzywuzzy", "python-levenshtein", "levenshtein", "unidecode"}
_STRONG_COPYLEFT = re.compile(
    r"\bA?GPL(?:v?\d|\b)|(?:Affero|GNU) General Public License", re.IGNORECASE,
)


# docutils names its licenses side by side: public domain, BSD and GPL. According to its COPYING file the GPL covers only
# one tool, which the installed package does not contain. Only the documentation is built with it, and it is not shipped.
_ALLOWED = {"pyproject[docs]": {"docutils"}}
_DOCUTILS_GPL_FILE = "tools/editors/emacs/rst.el"


def _declared():
    """The requirements of each manifest and optional group."""
    with (_ROOT / "pyproject.toml").open("rb") as manifest:
        project = tomllib.load(manifest)["project"]
    groups = {"pyproject": project["dependencies"]}
    groups.update((f"pyproject[{extra}]", lines) for extra, lines in project["optional-dependencies"].items())
    for manifest in sorted(_ROOT.glob("requirements*.txt")):
        lines = [re.split(r"(?:^|\s)#", line, maxsplit=1)[0].strip()
                 for line in manifest.read_text(encoding="utf-8").splitlines()]
        groups[manifest.name] = filter(None, lines)
    return {group: [Requirement(line) for line in lines] for group, lines in groups.items()}


def _stated_licenses(dist):
    info = dist.metadata
    if info.get("License-Expression"):
        return [info["License-Expression"]]
    classifiers = [value for value in info.get_all("Classifier") or () if value.startswith("License ::")]
    return list(filter(None, [info.get("License"), *classifiers]))


def _check(requirements, allowed=()):
    """GPL/AGPL packages among the requirements and all they depend on, and what could not be checked."""
    pending = [(req, (), {""}) for req in requirements]
    seen, violations, unchecked = set(), set(), set()
    while pending:
        requirement, parents, parent_extras = pending.pop()
        if requirement.marker and not any(requirement.marker.evaluate({"extra": extra}) for extra in parent_extras):
            continue
        name = canonicalize_name(requirement.name)
        path = (*parents, name)
        if name in _BLOCKED:
            violations.add(" -> ".join(path))
            continue
        key = (name, frozenset(requirement.extras))
        if key in seen:
            continue
        seen.add(key)
        try:
            installed = distribution(name)
        except PackageNotFoundError:
            unchecked.add(" -> ".join(path) + " (not installed)")
            continue
        licenses = _stated_licenses(installed)
        if name not in allowed and any(map(_STRONG_COPYLEFT.search, licenses)):
            violations.add(" -> ".join(path))
        elif not licenses:
            unchecked.add(" -> ".join(path) + " (states no license)")
        known = set(map(canonicalize_name, installed.metadata.get_all("Provides-Extra") or ()))
        unchecked.update(f"{' -> '.join(path)}[{extra}] (no such extra)"
                         for extra in requirement.extras if canonicalize_name(extra) not in known)
        pending.extend((Requirement(dep), path, {"", *requirement.extras}) for dep in installed.requires or ())
    return violations, unchecked


def test_no_direct_gpl_pdf_or_transliteration_packages():
    declared = {canonicalize_name(req.name) for requirements in _declared().values() for req in requirements}
    assert not declared & _BLOCKED


@pytest.mark.parametrize("group", _declared())
def test_dependencies_state_no_gpl_or_agpl_license(group):
    violations, unchecked = _check(_declared()[group], _ALLOWED.get(group, ()))

    assert not violations, "Unexpected GPL/AGPL dependencies: " + ", ".join(sorted(violations))
    if unchecked:
        pytest.skip("The other packages state no GPL/AGPL license. Not checked: " + ", ".join(sorted(unchecked)))


def test_installed_docutils_does_not_contain_its_gpl_file():
    try:
        files = distribution("docutils").files
    except PackageNotFoundError:
        pytest.skip("docutils is not installed")
    copying, = (path.read_text(encoding="utf-8") for path in files if path.name.startswith("COPYING"))

    # The other mention is about math2html.py, whose author gives it to docutils under the BSD license.
    assert len(re.findall(r"`GNU\s+General\s+Public\s+License`_", copying)) == 2
    assert "* tools/editors/emacs/rst.el\n" in copying
    assert "rst.el" not in {path.name for path in files}


def test_what_cannot_be_checked_is_named(monkeypatch):
    def package(*requires, **fields):
        metadata = Message()
        for field, value in fields.items():
            metadata[field.replace("_", "-")] = value
        return SimpleNamespace(metadata=metadata, requires=requires)

    packages = {"app": package("absent; extra == 'more'", "silent", "tainted", License="MIT", Provides_Extra="more"),
                "silent": package(Classifier="Topic :: Utilities"),
                "tainted": package(License="GNU General Public License v3")}

    def installed(name):
        if name not in packages:
            raise PackageNotFoundError(name)
        return packages[name]

    monkeypatch.setitem(globals(), "distribution", installed)

    assert _check([Requirement("app[more,unknown]")]) == ({"app -> tainted"}, {
        "app -> absent (not installed)", "app[unknown] (no such extra)", "app -> silent (states no license)"})
    assert _check([Requirement("tainted")], allowed={"tainted"}) == (set(), set())


@pytest.mark.skipif(os.name == "nt", reason="runs a command of the Dockerfile")
def test_docker_image_leaves_out_the_gpl_font_of_reportlab(tmp_path):
    build, runtime = (_ROOT / "Dockerfile").read_text(encoding="utf-8").split(" AS runtime\n")
    command, = re.findall(r"^RUN (find /opt/venv .*)$", build, re.MULTILINE)
    assert "pip install" not in build.partition(command)[2] + runtime
    fonts = [tmp_path / path for path in distribution("reportlab").files if path.parent.name == "fonts"]
    for path in fonts:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    subprocess.run(["sh", "-c", command.replace("/opt/venv", str(tmp_path))], check=True)

    assert {path.name for path in fonts if not path.exists()} == {
        path.name for path in fonts if "darkgarden" in path.name.lower()}
    assert "Vera.ttf" in {path.name for path in fonts if path.exists()}
