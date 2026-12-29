"""Comments, stamps, form fields, links, bookmarks and text selection.

Functions take a ``PdfDocument``; those that change it make their own undo step.
Rectangles named ``shown`` are in display coordinates (page as seen, unzoomed);
others are page coordinates.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import pymupdf

from . import reading
from .document import PdfDocument

KIND_NAMES = {
    "Highlight": "형광펜", "Underline": "밑줄", "StrikeOut": "취소선", "Squiggly": "물결 밑줄",
    "Text": "메모", "FreeText": "글상자", "Square": "사각형", "Circle": "원", "Line": "선",
    "Ink": "펜", "Stamp": "스탬프", "Polygon": "다각형", "PolyLine": "꺾은선", "Caret": "삽입 표시",
    "FileAttachment": "첨부 파일", "Redact": "교정 표시",
}
TEXT_MARKS = {"Highlight", "Underline", "StrikeOut", "Squiggly"}
RESIZABLE = {"Square", "Circle", "Stamp", "FreeText"}
MOVABLE = RESIZABLE | {"Text", "Line", "Ink", "Polygon", "PolyLine"}


# ---------------------------------------------------------------- comments
@dataclass
class Mark:
    pno: int
    xref: int
    kind: str
    shown: pymupdf.Rect
    text: str
    author: str
    color: tuple | None

    @property
    def name(self) -> str:
        return KIND_NAMES.get(self.kind, self.kind)


def marks(pdf: PdfDocument, pno: int) -> list[Mark]:
    page = pdf.page(pno)
    out = []
    for a in page.annots() or []:
        kind = a.type[1]
        if kind in ("Popup", "Link", "Widget"):
            continue
        info = a.info
        out.append(Mark(pno, a.xref, kind, (a.rect * page.rotation_matrix).normalize(),
                        info.get("content", ""), info.get("title", ""),
                        a.colors.get("stroke") or a.colors.get("fill")))
    return out


def has_annots(pdf: PdfDocument, pno: int) -> bool:
    return pdf.doc.xref_get_key(pdf.doc.page_xref(pno), "Annots")[0] != "null"


def _annot(pdf: PdfDocument, pno: int, xref: int):
    page = pdf.page(pno)
    for a in page.annots() or []:
        if a.xref == xref:
            return page, a
    raise ValueError("표시를 찾을 수 없습니다.")


def delete_mark(pdf: PdfDocument, pno: int, xref: int) -> None:
    _annot(pdf, pno, xref)
    pdf.checkpoint()
    page, a = _annot(pdf, pno, xref)
    page.delete_annot(a)


def set_mark_text(pdf: PdfDocument, pno: int, xref: int, text: str) -> None:
    _annot(pdf, pno, xref)
    pdf.checkpoint()
    _page, a = _annot(pdf, pno, xref)
    a.set_info(content=text)
    if a.type[1] in ("FreeText", "Text"):
        a.update()


def place_mark(pdf: PdfDocument, pno: int, xref: int, shown: pymupdf.Rect) -> None:
    """Move (and, where possible, resize) a comment to ``shown``."""
    _page, a = _annot(pdf, pno, xref)
    if a.type[1] not in MOVABLE:
        raise ValueError("글자에 붙은 표시는 옮길 수 없습니다.")
    pdf.checkpoint()
    page, a = _annot(pdf, pno, xref)
    want = (pymupdf.Rect(shown) * page.derotation_matrix).normalize()
    if a.type[1] in RESIZABLE | {"Text"}:
        a.set_rect(want)
        if a.type[1] != "Stamp":
            a.update()
        got = a.rect
        if a.type[1] in ("Square", "Circle") and abs(got.width - want.width) > 0.01:
            # the border is added around the rectangle: take it off again
            a.set_rect(want + (want.x0 - got.x0, want.y0 - got.y0, want.x1 - got.x1, want.y1 - got.y1))
            a.update()
        elif a.type[1] == "Text" and abs(got.tl - want.tl) > 0.01:
            # the icon stays upright, so on a turned page it hangs off another corner
            a.set_rect(want + (want.x0 - got.x0, want.y0 - got.y0) * 2)
            a.update()
        return
    dx, dy = want.x0 - a.rect.x0, want.y0 - a.rect.y0
    for key in ("InkList", "L", "Vertices"):
        kind, value = pdf.doc.xref_get_key(xref, key)
        if kind != "array":
            continue
        n = iter(range(10 ** 9))

        def shift(m):  # x and y take turns; PDF space has y upwards
            return f"{float(m.group()) + (dx if next(n) % 2 == 0 else -dy):.3f}"
        pdf.doc.xref_set_key(xref, key, re.sub(r"-?\d*\.?\d+", shift, value))
    a.update()


def add_text_marks(pdf: PdfDocument, rects: dict[int, list[pymupdf.Rect]], kind: str, color) -> None:
    """Highlight, underline or strike out text given as display rectangles by page."""
    pdf.checkpoint()
    for pno, shown in rects.items():
        page = pdf.page(pno)
        fn = {"highlight": page.add_highlight_annot, "underline": page.add_underline_annot,
              "strikeout": page.add_strikeout_annot}[kind]
        # corners go through the matrix one by one, so the mark follows turned text
        m = page.derotation_matrix
        annot = fn([pymupdf.Quad(r.tl * m, r.tr * m, r.bl * m, r.br * m) for r in shown])
        annot.set_colors(stroke=color)
        annot.update()


def add_stamp(pdf: PdfDocument, pno: int, shown: pymupdf.Rect, png: bytes, name: str = "") -> None:
    """Put a picture (stamp, signature, check mark) on the page as a movable stamp."""
    page = pdf.page(pno)
    if page.rotation:
        png = _turned(png, page.rotation)
    pdf.checkpoint()
    page = pdf.page(pno)
    a = page.add_stamp_annot((pymupdf.Rect(shown) * page.derotation_matrix).normalize(), stamp=png)
    if name:
        a.set_info(content=name)


def _turned(png: bytes, degrees: int) -> bytes:
    """The picture turned so that it is upright on a page rotated by ``degrees``."""
    from PySide6.QtCore import QBuffer, QByteArray
    from PySide6.QtGui import QImage, QTransform
    img = QImage.fromData(png).transformed(QTransform().rotate(-degrees))
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(data)


# ---------------------------------------------------------------- links
def add_link(pdf: PdfDocument, pno: int, rect: pymupdf.Rect, target: str) -> None:
    """``target`` is a web address, or a page number."""
    target = target.strip()
    link = {"from": rect}
    if target.isdigit():
        if not 1 <= int(target) <= pdf.page_count:
            raise ValueError("그런 페이지가 없습니다.")
        link |= {"kind": pymupdf.LINK_GOTO, "page": int(target) - 1, "to": pymupdf.Point(0, 0)}
    else:
        if "@" in target and "://" not in target and not target.startswith("mailto:"):
            target = "mailto:" + target
        elif not re.match(r"(https?://|mailto:)", target, re.I):
            target = "https://" + target
        link |= {"kind": pymupdf.LINK_URI, "uri": target}
    pdf.checkpoint()
    pdf.page(pno).insert_link(link)


def links(pdf: PdfDocument, pno: int) -> list[tuple[pymupdf.Rect, int | str]]:
    """(display rectangle, page index or address)"""
    page = pdf.page(pno)
    out = []
    for ln in page.get_links():
        if ln["kind"] == pymupdf.LINK_URI:
            target = ln.get("uri", "")
        elif ln["kind"] in (pymupdf.LINK_GOTO, pymupdf.LINK_NAMED):
            target = ln.get("page", -1)
            if not isinstance(target, int) or not 0 <= target < pdf.page_count:
                continue
        else:
            continue
        out.append(((ln["from"] * page.rotation_matrix).normalize(), target))
    return out


# ---------------------------------------------------------------- forms
@dataclass
class Field:
    xref: int
    kind: str  # Text, CheckBox, RadioButton, ComboBox, ListBox, Button, Signature
    name: str
    value: str
    shown: pymupdf.Rect
    choices: list
    multiline: bool
    readonly: bool


def fields(pdf: PdfDocument, pno: int) -> list[Field]:
    page = pdf.page(pno)
    out = []
    for w in page.widgets() or []:
        flags = w.field_flags or 0
        choices = [c[1] if isinstance(c, (list, tuple)) else c for c in (w.choice_values or [])]
        out.append(Field(w.xref, w.field_type_string, w.field_name or "",
                         "" if w.field_value is None else str(w.field_value),
                         (w.rect * page.rotation_matrix).normalize(), choices,
                         w.field_type_string == "Text" and bool(flags & pymupdf.PDF_TX_FIELD_IS_MULTILINE),
                         bool(flags & pymupdf.PDF_FIELD_IS_READ_ONLY)))
    return out


def fill_field(pdf: PdfDocument, pno: int, xref: int, value) -> None:
    """Text, choice, or True / False for check boxes and radio buttons."""
    pdf.checkpoint()
    page = pdf.page(pno)
    for w in page.widgets() or []:
        if w.xref == xref:
            w.field_value = value
            w.update()
            return
    raise ValueError("입력란을 찾을 수 없습니다.")


def add_field(pdf: PdfDocument, pno: int, rect: pymupdf.Rect, kind: str) -> None:
    """kind: "text" or "check"."""
    used = {w.field_name for p in pdf.doc for w in (p.widgets() or [])}
    base = "글상자" if kind == "text" else "체크"
    n = next(i for i in range(1, 10 ** 6) if f"{base}{i}" not in used)
    pdf.checkpoint()
    w = pymupdf.Widget()
    w.field_name = f"{base}{n}"
    w.rect = rect
    w.border_color = (0.45, 0.5, 0.58)
    w.border_width = 0.7
    if kind == "text":
        w.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        w.text_fontsize = max(6, min(12, rect.height * 0.6))
        if rect.height > 36:
            w.field_flags = pymupdf.PDF_TX_FIELD_IS_MULTILINE
    else:
        w.field_type = pymupdf.PDF_WIDGET_TYPE_CHECKBOX
        w.field_value = False
    pdf.page(pno).add_widget(w)


# ---------------------------------------------------------------- bookmarks
def bookmarks(pdf: PdfDocument) -> list[list]:
    """[level, title, page number from 1, details]"""
    return pdf.doc.get_toc(simple=False) if pdf.doc else []


def set_bookmarks(pdf: PdfDocument, toc: list[list]) -> None:
    pdf.checkpoint()
    level = 0
    for entry in toc:  # a level may only go one deeper than the one before
        entry[0] = level = min(max(1, entry[0]), level + 1)
    pdf.doc.set_toc(toc)


# ---------------------------------------------------------------- text selection
class PageText:
    """Characters of a page in reading order, with places as displayed."""

    def __init__(self, page: pymupdf.Page):
        self.chars: list[str] = []
        self.boxes: list[pymupdf.Rect] = []
        self.lines: list[tuple[int, int, pymupdf.Rect, bool]] = []  # first, end, box, upright
        m = page.rotation_matrix
        flags = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES
        for line in reading.lines(page, flags):
            first = len(self.chars)
            area = pymupdf.Rect()
            for span in line["spans"]:
                for ch in span["chars"]:
                    r = (pymupdf.Rect(ch["bbox"]) * m).normalize()
                    self.chars.append(ch["c"])
                    self.boxes.append(r)
                    area |= r
            dx, dy = line["dir"]
            across = abs(dx * m.a + dy * m.c) >= abs(dx * m.b + dy * m.d)
            self.lines.append((first, len(self.chars), area, across))

    def at(self, x: float, y: float) -> int | None:
        """Index of the character under the point."""
        p = pymupdf.Point(x, y)
        for first, end, area, _ in self.lines:
            if area.contains(p):
                for i in range(first, end):
                    if self.boxes[i].contains(p):
                        return i
        return None

    def caret(self, x: float, y: float) -> int:
        """Place between characters that is nearest to the point."""
        best = None
        for first, end, a, across in self.lines:
            gap_x = max(a.x0 - x, 0, x - a.x1)
            gap_y = max(a.y0 - y, 0, y - a.y1)
            # the line beside the pointer wins over one that is nearer but above or below
            d = (gap_y * 3 + gap_x) if across else (gap_x * 3 + gap_y)
            if best is None or d < best[0]:
                best = (d, first, end, across)
        if best is None:
            return 0
        _, first, end, across = best
        for i in range(first, end):
            b = self.boxes[i]
            if (x < (b.x0 + b.x1) / 2) if across else (y < (b.y0 + b.y1) / 2):
                return i
        return end

    def word(self, i: int) -> tuple[int, int]:
        first, end = next((f, e) for f, e, *_ in self.lines if f <= i < e)
        if self.chars[i].isspace():
            return i, i + 1
        a = b = i
        while a > first and not self.chars[a - 1].isspace():
            a -= 1
        while b < end and not self.chars[b].isspace():
            b += 1
        return a, b

    def rects(self, a: int, b: int) -> list[pymupdf.Rect]:
        out = []
        for first, end, *_ in self.lines:
            i, j = max(a, first), min(b, end)
            if i < j:
                r = pymupdf.Rect(self.boxes[i])
                for k in range(i + 1, j):
                    r |= self.boxes[k]
                out.append(r)
        return out

    def text(self, a: int, b: int) -> str:
        parts = []
        for first, end, *_ in self.lines:
            i, j = max(a, first), min(b, end)
            if i < j:
                parts.append("".join(self.chars[i:j]).rstrip())
        return "\n".join(parts).replace("\xa0", " ")
