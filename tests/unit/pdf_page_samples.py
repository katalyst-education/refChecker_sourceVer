"""Small PDFs with exact geometry, for the tests of page images, search and annotations."""

import io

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
