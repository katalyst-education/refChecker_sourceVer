"""Correction marks as real PDF annotations: struck-out text and notes."""

import io
import struct
from functools import cached_property
from math import dist
from pathlib import Path
from uuid import uuid4

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, IndirectObject, NameObject,
                           NumberObject, TextStringObject)

from refchecker.utils import pdfium

_PRINT, _FIXED_SIZE_AND_DIRECTION = 4, 24  # annotation flags
_NOTE_SIZE = 16
_NOTE_ICON = b"1 1 0 rg 0 G 0.5 0.5 15 15 re b 0 g 4 11 8 1 re 4 9 8 1 re 4 7 8 1 re 4 5 8 1 re f"


class CorrectionMarks:
    """Adds marks to a copy of a PDF. Rectangles are shares of the page image, as returned by the search."""

    def __init__(self, path):
        self._path = path
        self._commands = []

    def strike_out(self, page, rect):
        self._commands.append(('strike_out', page, tuple(rect)))

    def note(self, page, rect, title, text):
        self._commands.append(('note', page, tuple(rect), title, text))

    def save(self, path):
        target = Path(path)
        temporary = target.with_name(f'.corrections-{uuid4().hex}.pdf')
        try:
            pdfium.write_corrections(self._path, temporary, tuple(self._commands))
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


def _write_corrections(source, output, commands, *, page_view, repair):
    """Called in the PDF worker. Resolve the page coordinates in that same process."""
    writer = _CorrectionWriter(source, page_view, repair)
    methods = {'strike_out': writer.strike_out, 'note': writer.note}
    for kind, *args in commands:
        methods[kind](*args)
    writer.save(output)


class _CorrectionWriter:
    def __init__(self, path, page_view, repair):
        self._path = path
        self._views = {}
        self._page_view = page_view
        self._repair = repair

    @cached_property
    def _writer(self):
        try:
            reader = PdfReader(self._path)
            if not reader.is_encrypted:
                return _Increment(reader)
            reader.decrypt("")
        except Exception:  # noqa: BLE001 - The table of objects is missing or wrong; pypdf then fails in many ways.
            data = self._repair(self._path) or Path(self._path).read_bytes()
            reader = PdfReader(io.BytesIO(data))
        return PdfWriter(clone_from=reader)

    def strike_out(self, page, rect):
        x0, y0, x1, y1 = rect
        corners = [self._point(page, x, y) for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]
        if dist(corners[0], corners[2]) > 1.5 * dist(corners[0], corners[1]):  # The text runs from bottom to top.
            corners = [corners[2], corners[0], corners[3], corners[1]]
        box = _box(corners)
        # As in the usual viewers, a little below the middle, through the small letters.
        (ax, ay), (bx, by) = [(start[0] + 0.57 * (below[0] - start[0]), start[1] + 0.57 * (below[1] - start[1]))
                              for start, below in zip(corners[:2], corners[2:])]
        thickness = min(box[2] - box[0], box[3] - box[1]) / 16
        line = f"1 0 0 RG {thickness:.2f} w {ax:.2f} {ay:.2f} m {bx:.2f} {by:.2f} l S"
        self._add(page, "/StrikeOut", box, (1, 0, 0), _PRINT, self._drawing(line.encode(), box), {
            "/QuadPoints": _numbers(value for corner in corners for value in corner)})

    def note(self, page, rect, title, text):
        """A note at the end of the marked text."""
        x0, y0, x1, y1 = rect
        end = x1, y0
        left, bottom, right, top = _box([self._point(page, x0, y0), self._point(page, x1, y1)])
        if right - left > top - bottom:  # The text is not turned itself, so it turns with the page.
            end = {90: (x1, y1), 180: (x0, y1), 270: (x0, y0)}.get(self._views[page].rotation, end)
        x, y = self._point(page, *end)
        if end == (x0, y0):  # Here the note, which is not turned, would cover the end of the text.
            x += _NOTE_SIZE
        self._add(page, "/Text", (x, y - _NOTE_SIZE, x + _NOTE_SIZE, y), (1, 1, 0), _PRINT | _FIXED_SIZE_AND_DIRECTION,
                  self._drawing(_NOTE_ICON, (0, 0, _NOTE_SIZE, _NOTE_SIZE)), {
                      "/Name": NameObject("/Note"), "/T": TextStringObject(title), "/Contents": TextStringObject(text)})

    def save(self, path):
        self._writer.write(path)

    def _point(self, page, x, y):
        if page not in self._views:
            self._views[page] = pdfium.PageView(*self._page_view(self._path, page))
        return self._views[page].to_page(x, y)

    def _drawing(self, content, box):
        form = DecodedStreamObject()
        form.set_data(content)
        form.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Form"),
                     NameObject("/BBox"): _numbers(box)})
        return self._writer._add_object(form)

    def _add(self, page, kind, box, color, flags, drawing, entries):
        annotation = DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"), NameObject("/Subtype"): NameObject(kind),
            NameObject("/Rect"): _numbers(box), NameObject("/C"): _numbers(color), NameObject("/F"): NumberObject(flags),
            NameObject("/AP"): DictionaryObject({NameObject("/N"): drawing})})
        annotation.update({NameObject(key): value for key, value in entries.items()})
        self._writer.add_annotation(page, annotation)


class _Increment:
    """Appends new objects and changed pages to the original file, so damage elsewhere in it does not matter.

    The incremental mode of pypdf loads all objects first. That takes more than 1 GB for a tagged book of 7 MB.
    """

    def __init__(self, reader):
        self._pages = list(reader.pages)
        self._original = reader.stream.getvalue()
        self._trailer = {key: reader.trailer.raw_get(key) for key in ("/Root", "/Info", "/ID") if key in reader.trailer}
        self._trailer["/Prev"] = NumberObject(self._original[self._original.rfind(b"startxref"):].split()[1])
        self._size = max(reader.trailer["/Size"], *(number + 1 for table in reader.xref.values() for number in table),
                         *(number + 1 for number in reader.xref_objStm))
        self._objects = {}  # (number, generation): object

    def _add_object(self, item):
        reference = IndirectObject(self._size, 0, self)
        self._objects[self._size, 0] = item
        self._size += 1
        return reference

    def add_annotation(self, index, annotation):
        page = self._pages[index]
        reference = page.indirect_reference
        if (reference.idnum, reference.generation) not in self._objects:
            self._objects[reference.idnum, reference.generation] = page
            page[NameObject("/Annots")] = ArrayObject(page.annotations or ())
        annotation[NameObject("/P")] = reference
        page.annotations.append(self._add_object(annotation))

    def write(self, path):
        numbers = [number for number, _ in self._objects] + [self._size]
        table = DecodedStreamObject()
        table.update({NameObject(key): value for key, value in self._trailer.items()})
        table.update({NameObject("/Type"): NameObject("/XRef"), NameObject("/Size"): NumberObject(self._size + 1),
                      NameObject("/W"): ArrayObject(map(NumberObject, (1, 4, 2))),
                      NameObject("/Index"): ArrayObject(NumberObject(value) for number in numbers for value in (number, 1))})
        entries = []
        with open(path, "wb") as output:
            output.write(self._original)
            output.write(b"\n")
            for (number, generation), item in [*self._objects.items(), ((self._size, 0), table)]:
                start = output.tell()
                entries.append(struct.pack(">BIH", 1, start, generation))
                if item is table:
                    table.set_data(b"".join(entries))
                output.write(b"%d %d obj\n" % (number, generation))
                item.write_to_stream(output)
                output.write(b"\nendobj\n")
            output.write(b"startxref\n%d\n%%%%EOF\n" % start)


def _box(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def _numbers(values):
    return ArrayObject(FloatObject(round(value, 3)) for value in values)
