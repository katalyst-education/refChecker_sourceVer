"""Helper process that runs PDFium, started by pdfium.py.

A PDF of a few KB can keep PDFium busy forever and fill the memory, and PDFium offers no way to stop it.
So it runs in its own process, which can be ended without harm to the server.

This file is run by its path; imports specific to PDF annotations are deferred until needed.
"""

import ctypes
import io
import math
import os
import pickle
import re
import sys
import threading
import time
from array import array
from collections import Counter
from contextlib import closing, contextmanager
from functools import cached_property
from pathlib import Path

import pypdfium2
import pypdfium2.raw as raw

MEMORY_LIMIT = 640 * 1024 * 1024  # Real papers and scans stay below 400 MB.
# The server stops a call much earlier; this is for the case that it has ended itself.
LONGEST_CALL_SECONDS = 60
# A worker that keeps this much after a file is replaced.
RETIRE_ABOVE = 256 * 1024 * 1024
MAX_CHARS_PER_PAGE = 100_000  # The fullest of 11,000 real pages has 77,000.
MAX_OBJECTS_PER_PAGE = 100_000  # Whether text beyond them is cut off is not checked.
_HYPHEN = 2  # PDFium's mark for a hyphen at the end of a line; no line break follows.


_SPACE = rb"(?:\s*%[^\r\n]{0,200}[\r\n]){0,5}\s*"  # Comments count as space. The limits keep the search fast.
_START_OF_STREAM = re.compile(rb">>" + _SPACE + rb"stream[\r\n]")
_END_OF_STREAM = re.compile(rb"endstream" + _SPACE + rb"(?=endobj|\d+\s+\d+\s+obj|xref|trailer|startxref)")


# ---- operations; a source is a path or the bytes of a file ---------------


class _Document:
    """A PDF. A page that PDFium cannot load, because it only knows one of the two tables of a hybrid file, comes from pypdf."""

    def __init__(self, source, repair=True):
        self._source = source
        self._repair = repair
        if _is_cut_off_with_attachment(source):
            raise ValueError("The file is cut off. Its pages cannot be told from those of an attached PDF.")
        try:
            self._document = pypdfium2.PdfDocument(source)
        except pypdfium2.PdfiumError:
            completed = with_new_end(source) if repair else None
            if not completed:
                raise
            self._document = pypdfium2.PdfDocument(completed)
            self._repair = False

    def __len__(self):
        return len(self._document)

    @contextmanager
    def page(self, index, forms=False):
        copy = None
        try:
            page = _load_page(self._document, index, forms)
        except pypdfium2.PdfiumError:
            copy = self._copy_of_page(index) if self._repair else None
            if not copy:
                raise
            page = _load_page(copy, 0, forms)
        try:
            with closing(page):
                if 0 in page.get_size():  # Nothing is visible: the CropBox lies outside the page.
                    page.set_cropbox(*page.get_mediabox())
                yield page
        finally:
            if copy:
                copy.close()

    def _copy_of_page(self, index):
        """A document with only this page; None if pypdf cannot read it either."""
        try:
            from pypdf import PdfWriter

            if self._reader is None or len(self._reader.pages) != len(self):
                return None
            writer, out = PdfWriter(), io.BytesIO()
            writer.add_page(self._reader.pages[index])
            writer.write(out)
            return pypdfium2.PdfDocument(out.getvalue())
        except Exception:  # noqa: BLE001 - pypdf reports in many ways what it cannot use.
            return None

    @cached_property
    def _reader(self):
        from pypdf import PdfReader

        # From the open file, so that a large one does not have to fit into the memory.
        self._file = io.BytesIO(self._source) if isinstance(self._source, bytes) else open(self._source, "rb")
        reader = PdfReader(self._file, strict=True)
        return None if reader.is_encrypted else reader

    def close(self):
        self._document.close()
        if "_file" in self.__dict__:
            self._file.close()


def _load_page(document, index, forms):
    if forms:
        document.init_forms()  # Only then filled form fields can be drawn.
    return document[index]


def _is_cut_off_with_attachment(source):
    with io.BytesIO(source) if isinstance(source, bytes) else open(source, "rb") as file:
        file.seek(max(0, file.seek(0, os.SEEK_END) - 2048))
        if re.search(rb"startxref\s+\d+\s+%%EOF", file.read()):
            return False
        file.seek(0)
        return file.read().count(b"%PDF-") > 1


def with_new_end(source):
    """The file with a new trailer, so that a reader looks for the objects itself; None if that cannot help.

    For files that were cut off: they lack the table of objects or the reference to it. Whether such a file
    is protected can only be guessed from its objects.
    """
    if _is_cut_off_with_attachment(source):
        return None
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    structure = _without_streams(data)
    root = rb"/Root\s+(\d+\s+\d+)\s+R"
    roots = re.findall(root, structure)
    if not roots:
        catalog = structure.rfind(b"/Catalog")
        roots = re.findall(rb"(\d+\s+\d+)\s+obj\b", structure[max(0, catalog - 2000):max(0, catalog)]) or re.findall(root, data)
    protected = re.search(rb"/Encrypt\s*(?:\d+\s+\d+\s+R\b|<<)|/Filter\s*/Standard\b", structure)
    if not roots or protected:  # The text of a protected file would be garbage.
        return None
    end = max(data.rfind(word) + len(word) for word in (b"endobj", b"endstream"))
    return data[:end] + b"\ntrailer\n<</Size 1/Root %s R>>\nstartxref\n0\n%%%%EOF\n" % roots[-1]


def _without_streams(data):
    """The objects and trailers of a file. Its streams and comments can contain any text, also about PDF files."""
    parts, start = [], 0
    for stream in _START_OF_STREAM.finditer(data):
        if stream.start() >= start:
            parts.append(data[start:stream.start() + 2])
            end = _END_OF_STREAM.search(data, stream.end())
            start = end.end() if end else len(data)
    return re.sub(rb"([\r\n][^(%\r\n]*)%[^\r\n]*", rb"\1", b"\n".join([*parts, data[start:]]))


def page_count(source):
    with closing(_Document(source)) as document:
        return len(document)


def page_view(source, index):
    """Visible box (left, bottom, right, top) and clockwise rotation of a page."""
    with closing(_Document(source)) as document, document.page(index) as page:
        return page.get_bbox(), page.get_rotation()


def render_page(source, index, width, max_pixels):
    """Width, height, bytes per row and BGR pixels of a page; None if there is no such page."""
    with closing(_Document(source)) as document:
        if not 0 <= index < len(document):
            return None
        with document.page(index, forms=True) as page:
            page_width, page_height = page.get_size()
            height = max(1, math.ceil(width * page_height / page_width - 0.001))
            shrink = min(1, math.sqrt(max_pixels / (width * height)))
            width, height = max(1, int(width * shrink)), max(1, int(height * shrink))
            with closing(pypdfium2.PdfBitmap.new_native(width, height, raw.FPDFBitmap_BGR)) as bitmap:
                bitmap.fill_rect((255, 255, 255, 255), 0, 0, width, height)
                raw.FPDF_RenderPageBitmap(bitmap, page, 0, 0, width, height, 0, raw.FPDF_ANNOT)
                if page.formenv:
                    raw.FPDF_FFLDraw(page.formenv, bitmap, page, 0, 0, width, height, 0, raw.FPDF_ANNOT)
                return width, height, bitmap.stride, bytes(bitmap.buffer)


def read_pages(source, start, stop, max_chars, seconds):
    """Text (None if unknown) and character boxes of pages, and whether time was up before there was enough text."""
    pages, chars, end = [], 0, time.monotonic() + seconds
    with closing(_Document(source)) as document:
        stop = min(stop, len(document))
        for index in range(start, stop):
            try:
                with document.page(index) as page, closing(page.get_textpage()) as textpage:
                    pages.append(_characters(textpage, page.get_bbox(), page.get_rotation(), _clipped_texts(page)))
            except pypdfium2.PdfiumError:  # One damaged page does not hide the others.
                pages.append((None, array("f")))
            except ZeroDivisionError:  # The page has no area.
                pages.append(("", array("f")))
            chars += len((pages[-1][0] or "").strip())
            if chars >= max_chars:
                break
            if time.monotonic() > end and index + 1 < stop:
                return pages, True
    return pages, False


def _clipped_texts(page):
    """The visible area of each text object that has a smaller one than the page, by address.

    PDFium's text includes what a clip path hides, such as the rest of a page of which only a part is shown.
    """
    areas, matrix, seen = {}, raw.FS_MATRIX(), 0
    everything = (-math.inf, -math.inf, math.inf, math.inf)
    left, bottom, right, top = page.get_bbox()
    pending = [(raw.FPDFPage_GetObject, page, raw.FPDFPage_CountObjects(page), (1, 0, 0, 1, 0, 0), everything)]
    while pending:
        get, parent, count, to_page, outer = pending.pop()
        for index in range(min(count, MAX_OBJECTS_PER_PAGE - seen)):
            seen += 1
            item = get(parent, index)
            kind = raw.FPDFPageObj_GetType(item)
            if kind not in (raw.FPDF_PAGEOBJ_TEXT, raw.FPDF_PAGEOBJ_FORM):
                continue
            area = _clip_area(item, to_page, outer)
            if kind == raw.FPDF_PAGEOBJ_FORM:
                raw.FPDFPageObj_GetMatrix(item, matrix)
                inner = (matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f)
                pending.append((raw.FPDFFormObj_GetObject, item, raw.FPDFFormObj_CountObjects(item),
                                _combined(inner, to_page), area))
            elif area[0] > left or area[1] > bottom or area[2] < right or area[3] < top:
                areas[ctypes.addressof(item.contents)] = area
    return areas


def _clip_area(item, to_page, outer):
    """The box around the clip paths of an object, in page units, within the outer area."""
    clip, x, y = raw.FPDFPageObj_GetClipPath(item), ctypes.c_float(), ctypes.c_float()
    a, b, c, d, e, f = to_page
    for path in range(raw.FPDFClipPath_CountPaths(clip) if clip else 0):
        xs, ys = [], []
        for index in range(raw.FPDFClipPath_CountPathSegments(clip, path)):
            raw.FPDFPathSegment_GetPoint(raw.FPDFClipPath_GetPathSegment(clip, path, index), x, y)
            xs.append(a * x.value + c * y.value + e)
            ys.append(b * x.value + d * y.value + f)
        if xs:
            outer = max(outer[0], min(xs)), max(outer[1], min(ys)), min(outer[2], max(xs)), min(outer[3], max(ys))
    return outer


def _combined(first, then):
    a, b, c, d, e, f = first
    g, h, i, j, k, m = then
    return a * g + b * i, a * h + b * j, c * g + d * i, c * h + d * j, e * g + f * i + k, e * h + f * j + m


def _characters(textpage, bbox, rotation, clipped):
    """Visible text, and four numbers per character: its box as a share of the page image, from the top left."""
    left, bottom, right, top = bbox
    width, height = right - left, top - bottom
    text, boxes, rect = [], array("f"), raw.FS_RECTF()
    for index in range(min(textpage.count_chars(), MAX_CHARS_PER_PAGE)):
        code = raw.FPDFText_GetUnicode(textpage, index)
        if code < 32 and code not in (_HYPHEN, 9, 10) or 0xD800 <= code < 0xE000 or code > 0x10FFFF:
            continue
        raw.FPDFText_GetLooseCharBox(textpage, index, rect)
        if clipped:
            item = raw.FPDFText_GetTextObject(textpage, index)
            area = clipped.get(ctypes.addressof(item.contents)) if item else None
            if area and (rect.right < area[0] or rect.top < area[1] or rect.left > area[2] or rect.bottom > area[3]):
                continue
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


def write_corrections(source, output, commands):
    # pypdf can also use significant memory. Do not parse the input in the server.
    from backend.pdf_annotations import _write_corrections

    marks = Counter(page for _kind, page, *_ in commands)

    def annotations(document):
        counts = {}
        for index in marks:
            with document.page(index) as page:
                counts[index] = raw.FPDFPage_GetAnnotCount(page)
        return len(document), counts

    with closing(_Document(source)) as document:
        pages, before = annotations(document)

    def check():
        with closing(_Document(output, repair=False)) as document:
            if annotations(document) != (pages, {index: before[index] + count for index, count in marks.items()}):
                raise ValueError("the marked file does not have the pages and marks it should have")

    _write_corrections(source, output, commands, page_view=page_view, repair=with_new_end, check=check)


def _memory():
    """Memory of this process in bytes; on macOS the highest so far."""
    if sys.platform == "linux":
        with open("/proc/self/statm", "rb") as status:
            return int(status.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    if sys.platform == "win32":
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
        page_count, page_view, render_page, read_pages, with_new_end, write_corrections)}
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
