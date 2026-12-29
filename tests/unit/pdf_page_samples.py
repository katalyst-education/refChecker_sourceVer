"""Small PDFs with exact geometry, for the tests of page images, search and annotations."""

import io
import struct

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject, NumberObject,
                           RectangleObject, TextStringObject)


def _literal(line):
    return "(" + line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ")"


def text_at(x, y, *lines, size=11):
    """Content stream: lines of Helvetica, the first baseline starts at x, y."""
    shown = " ".join(f"{_literal(line)} Tj T*" for line in lines)
    return f"BT /F1 {size} Tf {size * 1.3:.2f} TL {x} {y} Td {shown} ET\n"


def pdf(*contents, size=(612, 792), rotate=0, cropbox=None):
    """A PDF with one page per content stream."""
    writer = PdfWriter()
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica"),
                             NameObject("/Encoding"): NameObject("/WinAnsiEncoding")})
    for content in contents:
        page = writer.add_blank_page(*size)
        stream = DecodedStreamObject()
        stream.set_data(content.encode("cp1252"))
        page[NameObject("/Contents")] = writer._add_object(stream)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        if rotate:
            page[NameObject("/Rotate")] = NumberObject(rotate)
        if cropbox:
            page[NameObject("/CropBox")] = RectangleObject(cropbox)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def without_page(data, index):
    """The page tree still lists the page, but its object is missing."""
    writer, out = PdfWriter(io.BytesIO(data)), io.BytesIO()
    writer._objects[writer.pages[index].indirect_reference.idnum - 1] = None
    writer.write(out)
    return out.getvalue()


def with_object_stream(first, second, hybrid=False):
    """Two pages, the first one in an object stream, and an XRef stream.

    A hybrid file also has a table without the first page, for readers of PDF 1.4. PDFium then does not find that page.
    """
    def stream(entries, data):
        return b"<<%s/Length %d>>\nstream\n%s\nendstream" % (entries, len(data), data)

    page = (b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents %d 0 R/Resources<</Font<</F1"
            b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>>>>>>>")
    objects = {1: b"<</Type/Catalog/Pages 2 0 R>>", 2: b"<</Type/Pages/Count 2/Kids[3 0 R 4 0 R]>>", 4: page % 6,
               5: stream(b"", first.encode()), 6: stream(b"", second.encode()),
               7: stream(b"/Type/ObjStm/N 1/First 4", b"3 0 " + page % 5)}
    data, places = b"%PDF-1.5\n", {}
    for number, item in objects.items():
        places[number] = len(data)
        data += b"%d 0 obj\n%s\nendobj\n" % (number, item)
    hidden = places[8] = len(data)
    entries = [struct.pack(">BIH", *((1, places[n], 0) if n in places else (2, 7, 0))) for n in range(1, 9)]
    data += b"8 0 obj\n%s\nendobj\n" % stream(b"/Type/XRef/Size 9/W[1 4 2]/Root 1 0 R/Index" + (b"[3 1]" if hybrid else b"[1 8]"),
                                             entries[2] if hybrid else b"".join(entries))
    if not hybrid:
        return data + b"startxref\n%d\n%%%%EOF\n" % hidden
    table = len(data)
    rows = {number: b"%010d 00000 n \n" % place for number, place in places.items()}
    data += b"xref\n0 3\n0000000000 65535 f \n" + rows[1] + rows[2] + b"4 5\n" + b"".join(rows[n] for n in range(4, 9))
    return data + b"trailer\n<</Size 9/Root 1 0 R/XRefStm %d>>\nstartxref\n%d\n%%%%EOF\n" % (hidden, table)


def filled_form(rect=(100, 400, 200, 450)):
    """A page with a form field that shows a red box."""
    writer = PdfWriter(io.BytesIO(pdf("")))
    left, bottom, right, top = rect
    look = DecodedStreamObject()
    look.set_data(f"1 0 0 rg 0 0 {right - left} {top - bottom} re f".encode())
    look.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Form"),
                 NameObject("/BBox"): RectangleObject((0, 0, right - left, top - bottom))})
    field = writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Annot"), NameObject("/Subtype"): NameObject("/Widget"),
        NameObject("/FT"): NameObject("/Tx"), NameObject("/T"): TextStringObject("name"), NameObject("/F"): NumberObject(4),
        NameObject("/Rect"): RectangleObject(rect),
        NameObject("/AP"): DictionaryObject({NameObject("/N"): writer._add_object(look)})}))
    writer.pages[0][NameObject("/Annots")] = ArrayObject([field])
    writer._root_object[NameObject("/AcroForm")] = DictionaryObject({NameObject("/Fields"): ArrayObject([field])})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def in_form(content, bbox, matrix=(1, 0, 0, 1, 0, 0), before=""):
    """A page that shows the content through a form with the visible area bbox."""
    writer = PdfWriter(io.BytesIO(pdf(f"q {before} /X Do Q")))
    page = writer.pages[0]
    form = DecodedStreamObject()
    form.set_data(content.encode("cp1252"))
    form.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Form"),
                 NameObject("/BBox"): RectangleObject(bbox), NameObject("/Resources"): page["/Resources"].clone(writer),
                 NameObject("/Matrix"): ArrayObject([FloatObject(value) for value in matrix])})
    page["/Resources"][NameObject("/XObject")] = DictionaryObject({NameObject("/X"): writer._add_object(form)})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def nested_forms(levels=12, fan=10):
    """A few KB that draw a text fan ** levels times: endless work for a PDF engine."""
    writer = PdfWriter()
    page = writer.add_blank_page(612, 792)
    inner = None
    for _ in range(levels):
        form = DecodedStreamObject()
        form.set_data(b"/X Do " * fan if inner else b"0 0 1 1 re f")
        resources = {NameObject("/XObject"): DictionaryObject({NameObject("/X"): inner})} if inner else {}
        form.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Form"),
                     NameObject("/BBox"): ArrayObject([FloatObject(value) for value in (0, 0, 612, 792)]),
                     NameObject("/Resources"): DictionaryObject(resources)})
        inner = writer._add_object(form)
    content = DecodedStreamObject()
    content.set_data(b"/X Do")
    page[NameObject("/Contents")] = writer._add_object(content)
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/XObject"): DictionaryObject({NameObject("/X"): inner})})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def annotations(path):
    """All annotation dictionaries of a PDF as (page index, dictionary)."""
    return [(index, entry.get_object()) for index, page in enumerate(PdfReader(path).pages)
            for entry in page.get("/Annots") or []]
