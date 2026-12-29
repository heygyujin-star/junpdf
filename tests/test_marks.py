"""Comments, stamps, forms, links, bookmarks, selection and passwords."""

import pymupdf
import pytest

from pdf_editor import marks
from pdf_editor.document import PdfDocument


def png(w=40, h=20):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), 0)
    pix.set_rect(pix.irect, (255, 255, 255))
    pix.set_rect(pymupdf.IRect(0, 0, w // 2, h), (255, 0, 0))  # red on the left
    return pix.tobytes("png")


@pytest.fixture(params=[0, 90, 180, 270])
def pdf(request):
    d = PdfDocument()
    d.new_blank()
    p = d.page(0)
    p.insert_text((60, 100), "first line of words", fontsize=12)
    p.insert_text((60, 120), "second line here", fontsize=12)
    p.set_rotation(request.param)
    d.doc.new_page()
    return d


def test_every_movable_mark_lands_where_dropped(pdf):
    pdf.add_rect(0, pymupdf.Rect(50, 200, 150, 260))
    pdf.add_line(0, pymupdf.Point(50, 300), pymupdf.Point(150, 340), arrow=True)
    pdf.add_ink(0, [pymupdf.Point(50, 400), pymupdf.Point(100, 450), pymupdf.Point(150, 400)])
    pdf.add_note(0, pymupdf.Point(50, 500), "메모")
    for i in range(4):
        m = marks.marks(pdf, 0)[i]
        for _ in range(2):  # twice: must not grow
            want = m.shown + (30, 20, 30, 20)
            marks.place_mark(pdf, 0, m.xref, want)
            m = marks.marks(pdf, 0)[i]
            assert max(abs(a - b) for a, b in zip(m.shown, want)) < 0.1, m.kind


def test_stamp_is_upright_and_resizable(pdf):
    marks.add_stamp(pdf, 0, pymupdf.Rect(200, 300, 280, 340), png(), "승인")
    m = marks.marks(pdf, 0)[0]
    assert m.kind == "Stamp" and m.text == "승인"

    def left_is_red(r):
        px = pdf.page(0).get_pixmap()
        y = int((r.y0 + r.y1) / 2)
        return (px.pixel(int(r.x0 + r.width / 4), y)[1] < 80 and px.pixel(int(r.x1 - r.width / 4), y)[1] > 200)
    assert left_is_red(m.shown)
    marks.place_mark(pdf, 0, m.xref, pymupdf.Rect(100, 400, 300, 500))
    m = marks.marks(pdf, 0)[0]
    assert abs(m.shown.width - 200) < 0.1 and left_is_red(m.shown)
    marks.delete_mark(pdf, 0, m.xref)
    assert not marks.marks(pdf, 0)


def test_select_text_and_mark_it(pdf):
    t = marks.PageText(pdf.page(0))
    text = "".join(t.chars)
    i = text.index("words")
    c = t.boxes[i]
    assert t.at((c.x0 + c.x1) / 2, (c.y0 + c.y1) / 2) == i
    a, b = t.word(i + 2)
    assert t.text(a, b) == "words"
    assert t.text(a, len(text)) == "words\nsecond line here"
    rects = t.rects(a, len(text))
    assert len(rects) == 2
    marks.add_text_marks(pdf, {0: rects}, "highlight", (1, 1, 0))
    m = marks.marks(pdf, 0)[0]
    assert m.kind == "Highlight"
    px = pdf.page(0).get_pixmap()
    assert px.pixel(int(rects[0].x0) + 1, int(rects[0].y0) + 2)[2] < 120


def test_caret_beside_a_line_and_empty_page(pdf):
    t = marks.PageText(pdf.page(0))
    first, end, area, across = t.lines[0]
    far = (area.x1 + 100, (area.y0 + area.y1) / 2) if across else None
    if far and pdf.page(0).rotation == 0:
        assert t.caret(*far) == end and t.caret(area.x0 - 30, far[1]) == first
    assert marks.PageText(pdf.page(1)).caret(5, 5) == 0


def test_form_fields(pdf):
    marks.add_field(pdf, 0, pymupdf.Rect(60, 500, 260, 525), "text")
    marks.add_field(pdf, 0, pymupdf.Rect(60, 540, 75, 555), "check")
    text, check = marks.fields(pdf, 0)
    assert text.name != check.name
    marks.fill_field(pdf, 0, text.xref, "홍길동 Kim")
    marks.fill_field(pdf, 0, check.xref, True)
    text, check = marks.fields(pdf, 0)
    assert text.value == "홍길동 Kim" and check.value not in ("", "Off", "False")
    marks.fill_field(pdf, 0, check.xref, False)
    assert marks.fields(pdf, 0)[1].value in ("", "Off", "False")


def test_links(pdf):
    marks.add_link(pdf, 0, pymupdf.Rect(60, 90, 160, 105), "example.com")
    marks.add_link(pdf, 0, pymupdf.Rect(60, 110, 160, 125), "2")
    got = marks.links(pdf, 0)
    assert [t for _, t in got] == ["https://example.com", 1]
    with pytest.raises(ValueError):
        marks.add_link(pdf, 0, pymupdf.Rect(1, 1, 9, 9), "77")


def test_bookmarks(pdf):
    marks.set_bookmarks(pdf, [[2, "첫 장", 1], [3, "아래", 2]])
    assert [b[:3] for b in marks.bookmarks(pdf)] == [[1, "첫 장", 1], [2, "아래", 2]]
    pdf.undo()
    assert not marks.bookmarks(pdf)


def test_password_is_set_kept_and_removed(tmp_path):
    d = PdfDocument()
    d.new_blank()
    d.protect("열쇠1", "", pymupdf.PDF_PERM_PRINT)
    f = d.save(tmp_path / "a.pdf")
    assert PdfDocument.needs_password(f)
    e = PdfDocument()
    with pytest.raises(PermissionError):
        e.open(f, "x")
    e.open(f, "열쇠1")
    e.add_note(0, pymupdf.Point(50, 50), "x")
    e.undo()
    e.redo()
    e.save()
    assert PdfDocument.needs_password(f)  # an ordinary save must not drop it
    e.protect("", "")
    e.save()
    assert not PdfDocument.needs_password(f)
