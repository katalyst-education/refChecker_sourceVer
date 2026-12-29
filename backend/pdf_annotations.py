"""Correction marks as real PDF annotations: struck-out text and notes."""

import io
import re
import struct
from math import dist
from pathlib import Path
from uuid import uuid4

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (ArrayObject, ByteStringObject, DecodedStreamObject, DictionaryObject, FloatObject,
                           IndirectObject, NameObject, NumberObject, TextStringObject, read_object)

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


def _write_corrections(source, output, commands, *, page_view, repair, check):
    """Called in the PDF worker, which knows the page coordinates and checks the result."""
    views = {page: pdfium.PageView(*page_view(source, page)) for page in {page for _kind, page, *_ in commands}}

    def write(new_writer):
        writer = _CorrectionWriter(new_writer(source), views)
        methods = {'strike_out': writer.strike_out, 'note': writer.note}
        for kind, *args in commands:
            methods[kind](*args)
        writer.save(output)
        check()

    for new_writer in (_Increment, _new_file):
        try:
            return write(new_writer)
        except Exception:  # noqa: BLE001 - pypdf reports in many ways what it cannot use.
            pass
    write(lambda path: _new_file(io.BytesIO(repair(path) or b"")))


class _CorrectionWriter:
    def __init__(self, writer, views):
        self._writer = writer
        self._views = views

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
        x, y = self._within_page(page, x, y)
        self._add(page, "/Text", (x, y - _NOTE_SIZE, x + _NOTE_SIZE, y), (1, 1, 0), _PRINT | _FIXED_SIZE_AND_DIRECTION,
                  self._drawing(_NOTE_ICON, (0, 0, _NOTE_SIZE, _NOTE_SIZE)), {
                      "/Name": NameObject("/Note"), "/T": TextStringObject(title), "/Contents": TextStringObject(text)})

    def save(self, path):
        self._writer.write(path)

    def _within_page(self, page, x, y):
        """The corner of a note moved so that all of it is visible, also at the edge of the page.

        The note goes right and down from its corner, as the page is seen. Some readers turn it with the page, however.
        """
        (left, bottom, right, top), rotation = self._views[page]
        left += _NOTE_SIZE * (rotation in (180, 270))
        top -= _NOTE_SIZE * (rotation in (90, 180))
        return max(left, min(x, right - _NOTE_SIZE)), min(top, max(y, bottom + _NOTE_SIZE))

    def _point(self, page, x, y):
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


def _new_file(source):
    """All objects written anew, for encrypted, unusual and damaged files."""
    reader = PdfReader(source)
    if reader.is_encrypted:
        reader.decrypt("")
    writer = PdfWriter(clone_from=reader)
    writer.pdf_header = "%PDF-1.7"  # The default is 1.3, but the file may use more.
    for page in writer.pages:
        if page.annotations is not None:  # Several pages may share one list.
            page[NameObject("/Annots")] = ArrayObject(page.annotations)
    return writer


class _StrictReader(PdfReader):
    def cache_indirect_object(self, generation, idnum, obj):
        """The table of objects of a later version of the file may have the number of an earlier one."""
        self.resolved_objects.pop((generation, idnum), None)
        return super().cache_indirect_object(generation, idnum, obj)


class _Increment:
    """Appends new objects and changed pages to a plain, intact file. An error for any other file.

    pypdf has to load all objects, in its incremental mode too. That takes more memory than the PDF worker may use
    for a scanned book of 322 MB and for a tagged one of 7 MB.
    """

    _END = re.compile(rb"startxref\s+(\d+)\s+%%EOF\s*\Z")
    _TABLE = re.compile(rb"xref\s+(?:\d+ \d+\s+(?:\d{10} \d{5} [nf](?: \r| \n|\r\n))*)+trailer\s*(?=<<)")
    _STREAM = re.compile(rb"\d+ \d+ obj\s*(?=<<)")

    def __init__(self, path):
        reader = _StrictReader(path, strict=True)
        self._original = reader.stream.getvalue()
        end = self._END.search(self._original, max(0, len(self._original) - 1024))
        if reader.is_encrypted or not end or b"/XRefStm" in self._original:
            raise ValueError("not a plain file")
        self._check(reader, int(end[1]))
        reader.strict = False  # Other mistakes in the file do not matter here.
        self._pages = list(reader.pages)
        self._trailer = {key: reader.trailer.raw_get(key) for key in ("/Root", "/Info") if key in reader.trailer}
        if "/ID" in reader.trailer:  # The first part stays, the second one is new for each version of a file.
            first = ByteStringObject(reader.trailer["/ID"][0].original_bytes)
            self._trailer["/ID"] = ArrayObject([first, ByteStringObject(uuid4().bytes)])
        self._trailer["/Prev"] = NumberObject(end[1])
        self._has_table = self._original.startswith(b"xref", int(end[1]))
        self._size = max(reader.trailer["/Size"], *(number + 1 for table in reader.xref.values() for number in table),
                         *(number + 1 for number in reader.xref_objStm))
        self._objects = {}  # (number, generation): object

    def _check(self, reader, position):
        """An error unless all tables of objects can be read and all objects are where they say."""
        visited = set()
        while position is not None:
            table = self._TABLE.match(self._original, position)
            start = table or self._STREAM.match(self._original, position)
            if position in visited or not start:
                raise ValueError("no table of objects")
            visited.add(position)
            reader.stream.seek(start.end())
            trailer = read_object(reader.stream, reader)
            if not table and trailer.get("/Type") != "/XRef":
                raise ValueError("no table of objects")
            position = trailer.get("/Prev")
        if not all(self._original.startswith(b"%d %d obj" % (number, generation), place)
                   for generation, places in reader.xref.items() for number, place in places.items()):
            raise ValueError("wrong place of an object")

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
        with open(path, "wb") as output:
            output.write(self._original)
            output.write(b"\n")
            entries = []  # (number, place, generation)
            for (number, generation), item in sorted(self._objects.items(), key=lambda entry: entry[0]):
                entries.append((number, output.tell(), generation))
                output.write(b"%d %d obj\n" % (number, generation))
                item.write_to_stream(output)
                output.write(b"\nendobj\n")
            start = output.tell()
            if self._has_table:
                output.write(b"xref\n")
                output.writelines(b"%d 1\n%010d %05d n \n" % entry for entry in entries)
                output.write(b"trailer\n")
                self._tail(DictionaryObject(), self._size).write_to_stream(output)
            else:
                entries.append((self._size, start, 0))
                table = self._tail(DecodedStreamObject(), self._size + 1)
                table.update({NameObject("/Type"): NameObject("/XRef"), NameObject("/W"): _integers((1, 4, 2)),
                              NameObject("/Index"): _integers(value for number, *_ in entries for value in (number, 1))})
                table.set_data(b"".join(struct.pack(">BIH", 1, *entry[1:]) for entry in entries))
                output.write(b"%d 0 obj\n" % self._size)
                table.write_to_stream(output)
                output.write(b"\nendobj")
            output.write(b"\nstartxref\n%d\n%%%%EOF\n" % start)

    def _tail(self, dictionary, size):
        dictionary.update({NameObject(key): value for key, value in self._trailer.items()})
        dictionary[NameObject("/Size")] = NumberObject(size)
        return dictionary


def _box(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def _integers(values):
    return ArrayObject(map(NumberObject, values))


def _numbers(values):
    return ArrayObject(FloatObject(round(value, 3)) for value in values)
