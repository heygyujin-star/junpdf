"""Tables move as one: lines, colours, text, pictures and notes."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pymupdf
import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import pdf_editor.app as appmod
from pdf_editor import tables
from pdf_editor.document import PdfDocument
from pdf_editor.pagetools import _to_display

MALGUN = r"C:\Windows\Fonts\malgun.ttf"
WAYS = ["lines", "boxes", "one path", "clips", "dashes"]


def make(path, way="lines", rotation=0, crop=False):
    """A table of 3 x 3 at (100, 200)-(400, 290) as displayed, with text around it."""
    d = pymupdf.open()
    page = d.new_page(width=600, height=600)
    if crop:
        page.set_cropbox(pymupdf.Rect(20, 30, 590, 580))
    page.set_rotation(rotation)
    back = page.derotation_matrix
    font = pymupdf.Font(fontfile=MALGUN)

    def P(x, y):
        return pymupdf.Point(x, y) * back

    def text(x, y, words):
        tw = pymupdf.TextWriter(page.rect)
        tw.append(P(x, y), words, font=font, fontsize=11)
        tw.write_text(page, morph=(P(x, y), pymupdf.Matrix(rotation)))

    def R(*r):
        return (pymupdf.Rect(r) * back).normalize()
    with_rotation = page.rotation
    page.set_rotation(0)
    page.draw_rect(R(100, 200, 400, 230), color=None, fill=(0.8, 0.9, 1))
    xs, ys = (100, 200, 300, 400), (200, 230, 260, 290)
    if way in ("lines", "dashes", "clips"):
        for y in ys:
            page.draw_line(P(100, y), P(400, y), width=0.7, dashes="[3 2] 0" if way == "dashes" else None)
        for x in xs:
            page.draw_line(P(x, 200), P(x, 290), width=1.2, color=(1, 0, 0))
    elif way == "boxes":
        for x in xs[:3]:
            for y in ys[:3]:
                page.draw_rect(R(x, y, x + 100, y + 30), width=0.5)
    else:  # all lines of the page, also those outside, painted at once
        s = page.new_shape()
        for y in (*ys, 120, 400):
            s.draw_line(P(100, y), P(400, y))
        for x in xs:
            s.draw_line(P(x, 200), P(x, 290))
        s.finish(width=0.8, color=(0, 0, 1))
        s.commit()
    page.draw_line(P(90, 450), P(450, 450), width=2)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), 0)
    pix.clear_with(120)
    page.insert_image(R(330, 235, 350, 255), pixmap=pix)  # in a cell
    page.insert_image(R(130, 470, 170, 510), pixmap=pix)
    for i, x in enumerate(xs[:3]):
        for j, y in enumerate(ys[:3]):
            text(x + 8, y + 20, f"칸{j}{i}")
    text(100, 100, "표 위의 글")
    text(100, 350, "표 아래의 글")
    page.set_rotation(with_rotation)
    if way == "clips":  # everything of the page cut to the table with a margin
        page.clean_contents()
        x = page.get_contents()[0]
        r = R(98, 198, 402, 292) * page.transformation_matrix if not crop else None
        if r is not None:
            r = pymupdf.Rect(r).normalize()
            d.update_stream(x, b"q %f %f %f %f re W n\n" % (r.x0, r.y0, r.width, r.height) + d.xref_stream(x) + b"\nQ")
    page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(105, 235, 150, 255), "uri": "https://example.com"})
    raw = pymupdf.Rect(105, 235, 150, 255) * ~_to_display(page)
    link = next(x for x, *_ in page.annot_xrefs() if d.xref_get_key(x, "Subtype")[1] == "/Link")
    d.xref_set_key(link, "Rect", "[%f %f %f %f]" % tuple(raw.normalize()))
    page.add_highlight_annot(R(205, 235, 240, 255))
    d.save(path)
    return path


def ink(d):
    p = d.doc[0].get_pixmap(dpi=144, colorspace=pymupdf.csGRAY)
    return 255 - np.frombuffer(p.samples, np.uint8).reshape(p.height, p.width).astype(int)


@pytest.mark.parametrize("way,rotation,crop", [*((w, 0, False) for w in WAYS), ("lines", 90, False), ("boxes", 270, True),
                                               ("one path", 180, True), ("clips", 90, False)])
def test_moves_as_one(tmp_path, way, rotation, crop):
    d = PdfDocument()
    d.open(make(tmp_path / "a.pdf", way, rotation, crop))
    t, = tables.tables(d.doc[0])
    assert tuple(t.rect) == pytest.approx((100, 200, 400, 290), abs=1.5)
    before = ink(d)
    d.arrange(0, [], [], [(t, 50, 25)])
    after = ink(d)
    y, x = slice(392, 588), slice(192, 808)  # two dots a point
    want = before.copy()
    want[y, x] = 0
    want[y.start + 50:y.stop + 50, x.start + 100:x.stop + 100] = before[y, x]
    assert (np.abs(after - want) > 90).mean() < 0.0004
    n, = tables.tables(d.doc[0])
    assert tuple(n.rect) == pytest.approx((150, 225, 450, 315), abs=1.5)
    page = d.doc[0]
    xref = next(x for x, kind, _ in page.annot_xrefs() if d.doc.xref_get_key(x, "Subtype")[1] == "/Link")
    raw = [float(v) for v in d.doc.xref_get_key(xref, "Rect")[1].strip("[]").split()]
    link = (pymupdf.Rect(raw) * _to_display(page)).normalize()
    assert (link.x0, link.y0) == pytest.approx((155, 260), abs=0.5)
    assert d.doc[0].get_text().count("칸") == 9
    d.undo()
    assert (ink(d) == before).all() and not d.can_undo()
    d.close()


def test_what_is_no_table():
    d = pymupdf.open()
    p = d.new_page(width=600, height=600)
    p.draw_rect(pymupdf.Rect(20, 20, 580, 580))  # a frame around the page
    p.draw_line((100, 100), (300, 100))
    p.draw_line((100, 120), (300, 120))
    p.draw_rect(pymupdf.Rect(400, 400, 450, 450), color=None, fill=(1, 0, 0))
    assert tables.tables(p) == []
    p.draw_rect(pymupdf.Rect(100, 200, 300, 240))  # a box around a remark
    assert len(tables.tables(p)) == 1


def test_a_watermark_stays():
    d = pymupdf.open()
    p = d.new_page(width=600, height=600)
    for y in (100, 130, 160):
        p.draw_line((100, y), (400, y))
    for x in (100, 250, 400):
        p.draw_line((x, 100), (x, 160))
    t, = tables.tables(p)
    assert t.holds_picture(pymupdf.Rect(110, 105, 140, 125)) and not t.holds_picture(pymupdf.Rect(200, 105, 300, 155))


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def w(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(appmod, "QSettings", lambda *a: QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    win = appmod.MainWindow()

    def fail(ex):
        raise ex
    win.error = fail
    win.resize(1300, 1000)
    win.show()
    win.open_file(str(make(tmp_path / "a.pdf")))
    win.set_tool("edit")
    qapp.processEvents()
    yield win
    for t in win.tabs:
        t.pdf.modified = False
    win.close()


def find(w, text):
    return next(i for i in w.viewer.items(0) if i.kind == "text" and text in w.viewer.page_boxes(0)[i.index][0].text)


def drag(w, text, mod=Qt.KeyboardModifier.NoModifier):
    page = w.viewer.pages[0]
    at = w.viewer._shown(find(w, text).rect).center().toPoint()
    k = w.viewer.scale
    to = at + QPoint(round(40 * k), round(30 * k))
    QTest.mousePress(page, Qt.MouseButton.LeftButton, mod, at)
    for p in ((at + to) / 2, to):  # QTest.mouseMove has no keys
        from PySide6.QtCore import QEvent, QPointF
        from PySide6.QtGui import QMouseEvent
        page.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, QPointF(p), page.mapToGlobal(QPointF(p)),
                                        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, mod))
        page.repaint()
    QTest.mouseRelease(page, Qt.MouseButton.LeftButton, mod, to)


def place(w):
    return tuple(tables.tables(w.pdf.page(0))[0].rect)[:2]


def test_drag_a_cell(w):
    drag(w, "칸11")
    assert place(w) == pytest.approx((140, 230), abs=1)
    assert find(w, "칸00").rect.x0 == pytest.approx(148, abs=1.5) and find(w, "칸22").rect.x0 == pytest.approx(348, abs=1.5)
    assert find(w, "표 위").rect.x0 == pytest.approx(100, abs=1) and not w.viewer.group
    w.undo()
    assert place(w) == pytest.approx((100, 200), abs=1) and not w.pdf.can_undo()
    drag(w, "칸11", Qt.KeyboardModifier.AltModifier)  # the text only
    assert place(w) == pytest.approx((100, 200), abs=1)
    assert find(w, "칸11").rect.x0 == pytest.approx(248, abs=1.5) and find(w, "칸00").rect.x0 == pytest.approx(108, abs=1.5)


def test_line_up_a_table(w):
    v = w.viewer
    v.choose(0, [find(w, "칸00").key])
    w.arrange_bar.base.setCurrentIndex(2)
    w.arrange("center")
    assert place(w)[0] == pytest.approx(150, abs=1)
    assert len(v.chosen_items()[1]) == 1
    v.choose(0, [find(w, "칸00").key, find(w, "표 위").key])
    w.arrange_bar.base.setCurrentIndex(0)
    w.arrange("left")
    assert place(w)[0] == pytest.approx(find(w, "표 위").rect.x0, abs=1)


def test_line_up_inside_of_a_table(w):
    w.move_items(0, [(find(w, "칸10").key, 12, 0)], "")
    w.viewer.choose(0, [find(w, t).key for t in ("칸00", "칸10", "칸20")])
    w.arrange("left")
    assert place(w) == pytest.approx((100, 200), abs=1)
    assert find(w, "칸10").rect.x0 == pytest.approx(find(w, "칸00").rect.x0, abs=0.2)
    everything = [i.key for i in w.viewer.in_table(0, w.viewer.page_tables(0)[0])]
    assert len(everything) == 10
    w.viewer.choose(0, everything)  # all of it is the table itself
    assert "1개" in w.arrange_bar.count.text()
    w.arrange_bar.base.setCurrentIndex(2)
    w.arrange("right")
    assert place(w)[0] == pytest.approx(300, abs=1) and len(w.viewer.chosen_items()[1]) == 10


# ---------------------------------------------------------------------- columns and rows
def plan_for(d, axis, at, push):
    page = d.doc[0]
    t, = tables.tables(page)
    held = [r for s in d.spans(0) if t.holds(r := (pymupdf.Rect(s.bbox) * page.rotation_matrix).normalize())]
    return tables.Resize(t, axis, at, push, held, page.rect)


CASES = [*((w, 0, False) for w in WAYS), ("lines", 90, False), ("boxes", 270, True), ("one path", 180, True),
         ("clips", 90, False)]


@pytest.mark.parametrize("way,rotation,crop", CASES)
def test_row_height(tmp_path, way, rotation, crop):
    d = PdfDocument()
    d.open(make(tmp_path / "a.pdf", way, rotation, crop))
    plan = plan_for(d, 1, 230.4, True)
    assert len(plan.cells) == 9
    before = ink(d)
    d.resize_table(0, plan, 20)
    t, = tables.tables(d.doc[0])
    assert tables.grid(t, 1) == pytest.approx([200, 250, 280, 310], abs=0.6)
    after = ink(d)
    x = slice(192, 808)
    want = before.copy()
    want[456:640, x] = 0
    want[456 + 40:592 + 40, x] = before[456:592, x]  # the rows below, moved
    rows = np.r_[0:398, 503:len(want)]  # without the row that grew
    assert (np.abs(after - want)[rows] > 90).mean() < 0.0004
    turn = d.doc[0].rotation_matrix
    y = {s.text.strip(): (pymupdf.Rect(s.bbox) * turn).normalize().y0 for s in d.spans(0)}
    assert crop or y["칸10"] - y["칸00"] == pytest.approx(40, abs=1.5)  # the first is in the middle of its row
    d.undo()
    assert (ink(d) == before).all() and not d.can_undo()
    d.close()


@pytest.mark.parametrize("way,rotation,crop", CASES)
@pytest.mark.parametrize("push", [False, True])
def test_column_width(tmp_path, way, rotation, crop, push):
    d = PdfDocument()
    d.open(make(tmp_path / "a.pdf", way, rotation, crop))
    before = ink(d)
    turn = d.doc[0].rotation_matrix

    def places():
        return {s.text.strip(): (pymupdf.Rect(s.bbox) * turn).normalize().x0 for s in d.spans(0)}
    was = places()
    d.resize_table(0, plan_for(d, 0, 200, push), -40)
    t, = tables.tables(d.doc[0])
    assert tables.grid(t, 0) == pytest.approx([100, 160, 260, 360] if push else [100, 160, 300, 400], abs=0.6)
    assert tables.grid(t, 1) == pytest.approx([200, 230, 260, 290], abs=0.6)
    now = places()
    assert [now[c] - was[c] for c in ("칸00", "칸01", "칸02")] == pytest.approx([0, -40, -40 if push else 0], abs=1)
    after = ink(d)
    out = np.ones(after.shape, bool)
    out[392:588, 192:808] = False  # nothing changes outside of the table
    assert (np.abs(after - before)[out] > 90).sum() == 0
    # the colour of the first row follows
    assert after[405, 330] and bool(after[405, 700]) and bool(after[405, 760]) != push
    d.close()


def test_contents_limit_a_column(tmp_path):
    d = PdfDocument()
    d.open(make(tmp_path / "a.pdf"))
    plan = plan_for(d, 0, 200, False)
    assert -75 < plan.least < -55 and 55 < plan.most < 75
    d.resize_table(0, plan, -500)
    t, = tables.tables(d.doc[0])
    assert tables.grid(t, 0)[1] == pytest.approx(200 + plan.least, abs=0.6)
    assert plan_for(d, 0, 100, True).push is False  # the first border moves alone
    d.close()


def test_merged_cells_and_sides():
    d = pymupdf.open()
    p = d.new_page(width=600, height=600)
    for y in (100, 140, 180):
        p.draw_line((100, y), (400, y))
    for x in (100, 400):
        p.draw_line((x, 100), (x, 180))
    p.draw_line((250, 140), (250, 180))
    t, = tables.tables(p)
    R = pymupdf.Rect
    held = [R(230, 112, 270, 126), R(160, 152, 190, 166), R(360, 152, 398, 166)]
    plan = tables.Resize(t, 0, 250, True, held, p.rect)
    assert sorted(tuple(round(v) for v in c) for c in plan.cells) == [
        (100, 100, 400, 140), (100, 140, 250, 180), (250, 140, 400, 180)]
    assert [plan.shift_of(r, 30) for r in held] == [(15, 0), (15, 0), (30, 0)]
    plan = tables.Resize(t, 0, 250, False, held, p.rect)
    assert [plan.shift_of(r, 30) for r in held] == [None, (15, 0), None]  # the last keeps to the right


def test_a_column_is_lined_up_as_one():
    d = pymupdf.open()
    p = d.new_page(width=600, height=600)
    for y in (100, 130, 160, 190, 220):
        p.draw_line((100, y), (300, y))
    for x in (100, 200, 300):
        p.draw_line((x, 100), (x, 220))
    t, = tables.tables(p)

    def sides(*ends):
        held = [pymupdf.Rect(a, 108 + 30 * i, b, 122 + 30 * i) for i, (a, b) in enumerate(ends)]
        plan = tables.Resize(t, 0, 200, True, held, p.rect)
        return [plan.sides[plan.cell_of(r)] for r in held]
    assert sides((120, 180), (120, 150), (120, 195), (140, 160)) == [0, 0, 0, 0.5]
    assert sides((120, 180), (150, 180), (104, 180)) == [1, 1, 1]
    assert sides((117, 190), (117, 190), (117, 190)) == [0.5] * 3  # spread out, nearly in the middle
    assert sides((104, 150), (150, 196)) == [0, 1]


def pull(w, start, by, mod=Qt.KeyboardModifier.NoModifier):
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent
    page, k = w.viewer.pages[0], w.viewer.scale
    a, b = (QPointF(x * k, y * k) for x, y in (start, (start[0] + by[0], start[1] + by[1])))
    left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    for kind, at, one, held in ((QEvent.Type.MouseButtonPress, a, left, left), (QEvent.Type.MouseMove, (a + b) / 2, none, left),
                                (QEvent.Type.MouseMove, b, none, left), (QEvent.Type.MouseButtonRelease, b, left, none)):
        ev = QMouseEvent(kind, at, page.mapToGlobal(at), one, held, mod)
        {QEvent.Type.MouseButtonPress: page.mousePressEvent, QEvent.Type.MouseMove: page.mouseMoveEvent,
         QEvent.Type.MouseButtonRelease: page.mouseReleaseEvent}[kind](ev)
        page.repaint()


@pytest.mark.parametrize("start,by,shift,axis,want", [
    ((200, 275), (30, 5), False, 0, [100, 230, 300, 400]), ((200, 275), (30, 5), True, 0, [100, 230, 330, 430]),
    ((190, 260), (3, 20), False, 1, [200, 230, 280, 310]), ((190, 230), (3, 4), True, 1, [200, 234, 260, 290]),
    ((400, 275), (50, 0), False, 0, [100, 200, 300, 450]), ((100, 275), (-30, 0), False, 0, [70, 200, 300, 400])])
def test_drag_a_border(w, start, by, shift, axis, want):
    pull(w, start, by, Qt.KeyboardModifier.ShiftModifier if shift else Qt.KeyboardModifier.NoModifier)
    t, = tables.tables(w.pdf.page(0))
    assert tables.grid(t, axis) == pytest.approx(want, abs=1)
    w.undo()
    assert not w.pdf.can_undo()


def test_border_under_the_mouse(w):
    from PySide6.QtCore import QPointF
    v, k = w.viewer, w.viewer.scale
    assert v.border_at(0, QPointF(200 * k, 275 * k))[1] == 0
    assert v.border_at(0, QPointF(290 * k, 260 * k))[1] == 1
    assert v.border_at(0, QPointF(250 * k, 285 * k)) is None and v.border_at(0, QPointF(200 * k, 330 * k)) is None
    assert v.border_at(0, QPointF(200 * k, 275 * k), Qt.KeyboardModifier.ControlModifier) is None
    pull(w, (200, 275), (0, 0))  # only a click
    assert not w.pdf.can_undo()
