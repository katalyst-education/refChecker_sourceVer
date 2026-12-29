"""Page images and text of PDFs with PDFium.

PDFium must not be used by two threads at once, and a prepared file can make it run forever. All calls go,
one after the other, to one helper process (pdfium_worker.py), which is ended when a call takes too long.
Every failure is a PdfiumError.
"""

import hashlib
import os
import pickle
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import NamedTuple, Tuple

TIMEOUT_SECONDS = 10  # The slowest of 330 real pages took 1.5.
_QUEUE_SECONDS = 60
MAX_PIXELS = 12_000_000  # 1600 x 7500, the largest preview of a page up to 4.7 times as tall as wide.

# A call stopped twice is not tried again for a while, nor is a file with several stops.
# The first stop may be due to a slow moment of the computer.
REFUSE_SECONDS = 600
STOPS_PER_CALL = 2
STOPS_PER_FILE = 4

_LOCK = threading.Lock()
_worker = None
_stopped = {}  # file: (time of the last stop, all stopped calls)


class PdfiumError(Exception):
    """The file is damaged or protected, or takes too much time or memory."""


class PdfiumUnavailable(PdfiumError):
    """No answer this time. It says nothing about the file and must not be remembered.

    text is the beginning of the asked text if there was only time for that.
    """

    def __init__(self, message, text=""):
        super().__init__(message)
        self.text = text


class PdfiumStopped(PdfiumUnavailable):
    """The call took too much time or memory, or the helper process ended."""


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

    The second value tells whether pages are missing because time was up.

    boxes has four numbers per character: x0, y0, x1, y1 as a share of the page image, from the top left.
    The text of a page that cannot be read is None.
    """
    return _call("read_pages", source, start, stop, max_chars, seconds)


def extract_text(source, start=0, stop=sys.maxsize, max_chars=sys.maxsize):
    """Text of the pages, or a little more than max_chars of it. PdfiumUnavailable has the text read until time was up."""
    pages, out_of_time = read_pages(source, start, stop, max_chars, seconds=TIMEOUT_SECONDS / 2)
    text = "\n".join((text or "").strip() for text, _boxes in pages).strip()
    if out_of_time:
        raise PdfiumUnavailable(f"only {len(pages)} pages were read in time", text)
    return text


def with_new_end(source):
    """Bytes of a damaged file with a new trailer, for readers that then find its objects; None if that cannot help."""
    return _call("with_new_end", source)


def write_corrections(source, output, commands):
    # The temporary filename changes each time. Do not retain note text in the retry table.
    return _call('write_corrections', source, output, commands, stop_args=())


def _call(name, source, *arguments, stop_args=None):
    file, call = _identity(source), (name, *(arguments if stop_args is None else stop_args))
    if not _LOCK.acquire(timeout=_QUEUE_SECONDS):
        raise PdfiumUnavailable("PDFium is busy")
    try:
        since, calls = _stopped.get(file, (0, ()))
        if time.monotonic() - since < REFUSE_SECONDS and (
                calls.count(call) >= STOPS_PER_CALL or len(calls) >= STOPS_PER_FILE):
            raise PdfiumStopped(f"PDFium was stopped on this file before {name}")
        try:
            return _ask_worker(name, (source, *arguments))
        except PdfiumStopped:
            _remember_stop(file, call)
            raise
    finally:
        _LOCK.release()


def _identity(source):
    if isinstance(source, bytes):
        return hashlib.sha256(source).digest()
    try:
        status = os.stat(source)
        return str(source), status.st_mtime_ns, status.st_size
    except OSError:
        return str(source)


def _remember_stop(file, call):
    now = time.monotonic()
    for other in [other for other, (since, _) in _stopped.items() if now - since >= REFUSE_SECONDS]:
        del _stopped[other]
    _stopped[file] = now, (call, *_stopped.get(file, (now, ()))[1])


def _ask_worker(name, arguments):
    global _worker
    if _worker is None or _worker.poll() is not None:
        try:
            _worker = _start_worker()
        except OSError as error:
            raise PdfiumUnavailable(f"PDFium could not be started: {error}") from error
    worker, retire = _worker, True
    timer = threading.Timer(TIMEOUT_SECONDS, worker.kill)
    timer.daemon = True
    timer.start()
    try:
        pickle.dump((name, arguments), worker.stdin)
        worker.stdin.flush()
        done, value, retire = pickle.load(worker.stdout)
    except (OSError, EOFError, pickle.UnpicklingError) as error:
        raise PdfiumStopped(f"PDFium was stopped during {name}") from error
    finally:
        timer.cancel()
        if retire:
            _end(worker)
            _worker = None
    if not done:
        raise PdfiumError(value)
    return value


def _start_worker():
    environment = None
    if getattr(sys, "frozen", False):  # The desktop app; see server_entry.py.
        command = [sys.executable, "--pdfium-worker"]
    else:  # -P: modules next to the script must not hide others.
        command = [sys.executable, "-P", str(Path(__file__).with_name("pdfium_worker.py"))]
        # The start scripts add the source folders to sys.path. The worker has to find the same packages,
        # but no other modules that happen to lie in the current folder.
        current = os.path.abspath("")
        paths = [path for path in map(os.path.abspath, sys.path) if path != current]
        if os.path.isdir("backend"):
            paths.append(current)
        environment = {**os.environ, "PYTHONPATH": os.pathsep.join(paths)}
    return subprocess.Popen(command, env=environment,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _end(worker):
    worker.kill()
    worker.wait()
    for stream in (worker.stdin, worker.stdout):
        with suppress(OSError):
            stream.close()
