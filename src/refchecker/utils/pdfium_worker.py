"""Helper process that runs PDFium, started by pdfium.py.

A PDF of a few KB can keep PDFium busy forever and fill the memory, and PDFium offers no way to stop it.
So it runs in its own process, which can be ended without harm to the server.

This file is run by its path and imports nothing from refchecker, whose import takes much longer.
"""

import math
import os
import pickle
import re
import sys
import threading
import time
from array import array
from contextlib import closing, contextmanager
from pathlib import Path

import pypdfium2
import pypdfium2.raw as raw

MEMORY_LIMIT = 640 * 1024 * 1024  # Real papers and scans stay below 400 MB.
# The server stops a call much earlier; this is for the case that it has ended itself.
LONGEST_CALL_SECONDS = 60
# A worker that keeps this much after a file is replaced.
RETIRE_ABOVE = 256 * 1024 * 1024
MAX_CHARS_PER_PAGE = 100_000  # The fullest of 11,000 real pages has 77,000.
_HYPHEN = 2  # PDFium's mark for a hyphen at the end of a line; no line break follows.


# ---- operations; a source is a path or the bytes of a file ---------------


def _open(source):
    try:
        return pypdfium2.PdfDocument(source)
    except pypdfium2.PdfiumError:
        completed = with_new_end(source)
        if not completed:
            raise
        return pypdfium2.PdfDocument(completed)


def with_new_end(source):
    """The file with a new trailer, so that a reader looks for the objects itself; None if that cannot help.

    For files that were cut off: they lack the table of objects or the reference to it.
    """
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    roots = re.findall(rb"/Root\s+(\d+\s+\d+)\s+R", data)
    if not roots:
        catalog = data.rfind(b"/Catalog")
        roots = re.findall(rb"(\d+\s+\d+)\s+obj\b", data[max(0, catalog - 2000):max(0, catalog)])
    if not roots or re.search(rb"/Encrypt\b|/Filter\s*/Standard\b", data):  # Its text would be garbage.
        return None
    end = data.rfind(b"endobj") + len(b"endobj")
    return data[:end] + b"\ntrailer\n<</Size 1/Root %s R>>\nstartxref\n0\n%%%%EOF\n" % roots[-1]


@contextmanager
def _open_page(document, index):
    with closing(document[index]) as page:
        if 0 in page.get_size():  # Nothing is visible: the CropBox lies outside the page.
            page.set_cropbox(*page.get_mediabox())
        yield page


def page_count(source):
    with closing(_open(source)) as document:
        return len(document)


def page_view(source, index):
    """Visible box (left, bottom, right, top) and clockwise rotation of a page."""
    with closing(_open(source)) as document, _open_page(document, index) as page:
        return page.get_bbox(), page.get_rotation()


def render_page(source, index, width, max_pixels):
    """Width, height, bytes per row and BGR pixels of a page; None if there is no such page."""
    with closing(_open(source)) as document:
        if not 0 <= index < len(document):
            return None
        document.init_forms()  # Only then filled form fields can be drawn.
        with _open_page(document, index) as page:
            page_width, page_height = page.get_size()
            height = max(1, math.ceil(width * page_height / page_width - 0.001))
            shrink = min(1, math.sqrt(max_pixels / (width * height)))
            width, height = max(1, int(width * shrink)), max(1, int(height * shrink))
            with closing(pypdfium2.PdfBitmap.new_native(width, height, raw.FPDFBitmap_BGR)) as bitmap:
                bitmap.fill_rect((255, 255, 255, 255), 0, 0, width, height)
                raw.FPDF_RenderPageBitmap(bitmap, page, 0, 0, width, height, 0, raw.FPDF_ANNOT)
                if document.formenv:
                    raw.FPDF_FFLDraw(document.formenv, bitmap, page, 0, 0, width, height, 0, raw.FPDF_ANNOT)
                return width, height, bitmap.stride, bytes(bitmap.buffer)


def read_pages(source, start, stop, max_chars, seconds):
    """Text and character boxes of pages; fewer than asked for once there is enough text or time is up."""
    pages, chars, end = [], 0, time.monotonic() + seconds
    with closing(_open(source)) as document:
        for index in range(start, min(stop, len(document))):
            try:
                with _open_page(document, index) as page, closing(page.get_textpage()) as textpage:
                    pages.append(_characters(textpage, page.get_bbox(), page.get_rotation()))
            except (pypdfium2.PdfiumError, ZeroDivisionError):  # One damaged page does not hide the others.
                pages.append(("", array("f")))
            chars += len(pages[-1][0].strip())
            if chars >= max_chars or time.monotonic() > end:
                break
    return pages


def _characters(textpage, bbox, rotation):
    """Visible text, and four numbers per character: its box as a share of the page image, from the top left."""
    left, bottom, right, top = bbox
    width, height = right - left, top - bottom
    text, boxes, rect = [], array("f"), raw.FS_RECTF()
    for index in range(min(textpage.count_chars(), MAX_CHARS_PER_PAGE)):
        code = raw.FPDFText_GetUnicode(textpage, index)
        if code < 32 and code not in (_HYPHEN, 9, 10) or 0xD800 <= code < 0xE000 or code > 0x10FFFF:
            continue
        raw.FPDFText_GetLooseCharBox(textpage, index, rect)
        box = _turned((rect.left - left) / width, (top - rect.top) / height,
                      (rect.right - left) / width, (top - rect.bottom) / height, rotation)
        if box[2] > box[0] and box[3] > box[1]:
            if box[2] <= 0 or box[3] <= 0 or box[0] >= 1 or box[1] >= 1:
                continue
        text.append("-\n" if code == _HYPHEN else chr(code))
        boxes.extend(box)
        if code == _HYPHEN:
            boxes.extend((0, 0, 0, 0))
    return "".join(text), boxes


def _turned(x0, y0, x1, y1, rotation):
    if rotation == 90:
        return 1 - y1, x0, 1 - y0, x1
    if rotation == 180:
        return 1 - x1, 1 - y1, 1 - x0, 1 - y0
    if rotation == 270:
        return y0, 1 - x1, y1, 1 - x0
    return x0, y0, x1, y1


# ---- process -------------------------------------------------------------


def _memory():
    """Memory of this process in bytes; on macOS the highest so far."""
    if sys.platform == "linux":
        with open("/proc/self/statm", "rb") as status:
            return int(status.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        counters = (ctypes.c_size_t * 10)()  # PROCESS_MEMORY_COUNTERS; the third value is the working set.
        process = ctypes.windll.kernel32.GetCurrentProcess
        process.restype = wintypes.HANDLE
        query = ctypes.windll.kernel32.K32GetProcessMemoryInfo
        query.argtypes = (wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD)
        query(process(), counters, ctypes.sizeof(counters))
        return counters[2]
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024


def _watch(call):
    while _memory() < MEMORY_LIMIT and time.monotonic() - call.get("start", math.inf) < LONGEST_CALL_SECONDS:
        time.sleep(0.05)
    os._exit(1)


def main():
    replies = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)  # Nothing else may write between the replies.
    call = {}
    threading.Thread(target=_watch, args=(call,), daemon=True).start()
    operations = {function.__name__: function for function in (
        page_count, page_view, render_page, read_pages, with_new_end)}
    while True:
        try:
            name, arguments = pickle.load(sys.stdin.buffer)
        except EOFError:  # The server has ended.
            return
        call["start"] = time.monotonic()
        try:
            done, value = True, operations[name](*arguments)
        except Exception as error:  # noqa: BLE001 - sent to the caller
            done, value = False, f"{type(error).__name__}: {error}"
        pickle.dump((done, value, _memory() > RETIRE_ABOVE), replies)
        replies.flush()
        call.clear()


if __name__ == "__main__":
    main()
