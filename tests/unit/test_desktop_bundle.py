"""The PyInstaller spec of the desktop app collects the files that are opened by their path."""

import io
import pickle
import runpy
import shutil
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from tests.unit.pdf_page_samples import annotations, pdf, text_at

_ROOT = Path(__file__).resolve().parents[2]


def _collect_data_files(package, excludes=()):
    """The fonts of ReportLab, chosen as PyInstaller does: excludes are glob patterns within the package."""
    if package != "reportlab":
        return []
    folder = Path(find_spec(package).origin).parent
    left_out = {path for pattern in excludes for path in folder.glob(pattern)}
    return [(str(path), "reportlab/fonts") for path in (folder / "fonts").iterdir() if path not in left_out]


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    """A folder with the data files, as the app unpacks them."""
    hooks = ModuleType("PyInstaller.utils.hooks")
    for name in ("collect_submodules", "collect_dynamic_libs", "copy_metadata"):
        setattr(hooks, name, lambda *_args, **_options: [])
    hooks.collect_data_files = _collect_data_files
    for name in ("PyInstaller", "PyInstaller.utils"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    monkeypatch.setitem(sys.modules, hooks.__name__, hooks)
    monkeypatch.setenv("REFCHECKER_REPO_ROOT", str(_ROOT))
    collected = {}

    def analysis(*_args, **options):
        collected.update(options)
        return SimpleNamespace(pure=[], scripts=[], binaries=[], datas=[])

    runpy.run_path(str(_ROOT / "tauri-app" / "python" / "refchecker-server.spec"), init_globals={
        "Analysis": analysis, "PYZ": lambda *_args: None, "EXE": lambda *_args, **_options: None})
    for source, folder in collected["datas"]:
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
        shutil.copy(source, tmp_path / folder)
    return tmp_path


def test_report_fonts_are_bundled(bundle):
    fonts = {path.name for path in (_ROOT / "backend" / "report_fonts").iterdir()}

    assert {"DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DroidSansFallback.ttf"} <= fonts
    assert {path.name for path in (bundle / "backend" / "report_fonts").iterdir()} == fonts


def test_gpl_font_of_reportlab_is_not_bundled(bundle):
    bundled = {path.name for path in (bundle / "reportlab" / "fonts").iterdir()}

    assert "Vera.ttf" in bundled
    assert not [name for name in bundled if "darkgarden" in name.lower()]


def test_pdfium_worker_starts_from_the_bundle(bundle):
    start = ("import runpy, sys; sys._MEIPASS, entry = sys.argv.pop(1), sys.argv.pop(1); "
             "runpy.run_path(entry, run_name='__main__')")
    source, target = bundle / 'source.pdf', bundle / 'annotated.pdf'
    source.write_bytes(pdf(text_at(72, 700, 'One'), ''))
    calls = pickle.dumps(('page_count', (source,))) + pickle.dumps((
        'write_corrections', (source, target, (('strike_out', 0, (0.12, 0.1, 0.16, 0.12)),))))

    done = subprocess.run([sys.executable, '-c', start, str(bundle), str(_ROOT / 'tauri-app/python/server_entry.py'),
                           '--pdfium-worker'], input=calls, capture_output=True, timeout=60, check=True)

    replies = io.BytesIO(done.stdout)
    assert pickle.load(replies)[:2] == (True, 2), done.stderr.decode()
    assert pickle.load(replies)[:2] == (True, None), done.stderr.decode()
    assert [entry['/Subtype'] for _, entry in annotations(target)] == ['/StrikeOut']
