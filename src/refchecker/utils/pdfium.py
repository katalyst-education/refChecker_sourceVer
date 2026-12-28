"""Page images and text of PDFs with PDFium.

PDFium must not be used by two threads at once, and a prepared file can make it run forever. All calls go,
one after the other, to one helper process (pdfium_worker.py), which is ended when a call takes too long.
Every failure is a PdfiumError.
"""

import pickle
import subprocess
import sys
import threading
from contextlib import suppress
from pathlib import Path
from typing import NamedTuple, Tuple

TIMEOUT_SECONDS = 10  # The slowest of 330 real pages took 1.5.
_QUEUE_SECONDS = 60
MAX_PIXELS = 40_000_000

_LOCK = threading.Lock()
_worker = None


class PdfiumError(Exception):
    """The file is damaged or protected, or takes too much time or memory."""


class PageView(NamedTuple):
    """The visible part of a page in PDF units, and how it is turned for display."""
    box: Tuple[float, float, float, float]  # left, bottom, right, top
    rotation: int

    def to_page(self, x, y):
        """PDF position of a point given as a share of the page image, from the top left."""
        x, y = {0: (x, y), 90: (y, 1 - x), 180: (1 - x, 1 - y), 270: (1 - y, x)}[self.rotation]
        left, bottom, right, top = self.box
        return left + x * (right - left), top - y * (top - bottom)


def page_count(source):
    return _call("page_count", source)


def page_view(source, index):
    return PageView(*_call("page_view", source, index))


def render_page(source, index, width):
    """RGB image of a page in the given width, smaller only for extremely tall pages; None if there is no such page."""
    from PIL import Image

    result = _call("render_page", source, index, width, MAX_PIXELS)
    if result is None:
        return None
    width, height, stride, pixels = result
    return Image.frombytes("RGB", (width, height), pixels, "raw", "BGR", stride)


def read_pages(source, start=0, stop=sys.maxsize, max_chars=sys.maxsize, seconds=2):
    """(text, boxes) per page from start on, at least one page, then as many as fit into the limits.

    boxes has four numbers per character: x0, y0, x1, y1 as a share of the page image, from the top left.
    """
    return _call("read_pages", source, start, stop, max_chars, seconds)


def extract_text(source, start=0, stop=sys.maxsize, max_chars=sys.maxsize):
    """Text of the pages, a little longer than max_chars or cut off after some seconds."""
    pages = read_pages(source, start, stop, max_chars, seconds=TIMEOUT_SECONDS / 2)
    return "\n".join(text.strip() for text, _boxes in pages).strip()


def _call(name, *arguments):
    global _worker
    if not _LOCK.acquire(timeout=_QUEUE_SECONDS):
        raise PdfiumError("PDFium is busy")
    try:
        if _worker is None or _worker.poll() is not None:
            _worker = _start_worker()
        worker, retire = _worker, True
        timer = threading.Timer(TIMEOUT_SECONDS, worker.kill)
        timer.daemon = True
        timer.start()
        try:
            pickle.dump((name, arguments), worker.stdin)
            worker.stdin.flush()
            done, value, retire = pickle.load(worker.stdout)
        except (OSError, EOFError, pickle.UnpicklingError) as error:
            raise PdfiumError(f"PDFium was stopped during {name}") from error
        finally:
            timer.cancel()
            if retire:
                _end(worker)
                _worker = None
    except OSError as error:
        raise PdfiumError(f"PDFium could not be started: {error}") from error
    finally:
        _LOCK.release()
    if not done:
        raise PdfiumError(value)
    return value


def _start_worker():
    if getattr(sys, "frozen", False):  # The desktop app; see server_entry.py.
        command = [sys.executable, "--pdfium-worker"]
    else:  # -P: modules next to the script must not hide others.
        command = [sys.executable, "-P", str(Path(__file__).with_name("pdfium_worker.py"))]
    return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _end(worker):
    worker.kill()
    worker.wait()
    for stream in (worker.stdin, worker.stdout):
        with suppress(OSError):
            stream.close()
