"""Lining up text boxes and pictures."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import pdf_editor.app as appmod
from pdf_editor import arrange
from pdf_editor.arrange import Item
from pdf_editor.dialogs import FormDialog, TextDialog

MALGUN = r"C:\Windows\Fonts\malgun.ttf"
PAGE = pymupdf.Rect(0, 0, 600, 800)


def pic(i, *r):
    return Item("image", i, pymupdf.Rect(*r))


def words(i, x0, x1, base, size=10):
    return Item("text", i, pymupdf.Rect(x0, base - size, x1, base + 0.3 * size), size, base)


def moved(groups, shifts):
    return [arrange.box(g) + (dx, dy, dx, dy) for g, (dx, dy) in zip(groups, shifts)]


THREE = [[pic(0, 10, 10, 50, 30)], [pic(1, 100, 100, 200, 180)], [pic(2, 60, 300, 90, 310)]]


@pytest.mark.parametrize("how,edge,want", [
    ("left", lambda r: r.x0, 10), ("right", lambda r: r.x1, 200), ("center", lambda r: (r.x0 + r.x1) / 2, 105),
    ("top", lambda r: r.y0, 10), ("bottom", lambda r: r.y1, 310), ("middle", lambda r: (r.y0 + r.y1) / 2, 160)])
def test_align(how, edge, want):
    assert [edge(r) for r in moved(THREE, arrange.align(THREE, how))] == pytest.approx([want] * 3)
    on_page = {"left": 0, "right": 600, "center": 300, "top": 0, "bottom": 800, "middle": 400}[how]
    assert [edge(r) for r in moved(THREE, arrange.align(THREE, how, PAGE))] == pytest.approx([on_page] * 3)


def test_text_of_different_size_stands_on_one_line():
    g = [[words(0, 10, 50, 100, 10)], [words(1, 80, 150, 120, 30)]]
    assert arrange.align(g, "bottom") == [(0, 20), (0, 0)]


def test_pieces_of_a_line_move_as_one():
    line = [words(0, 10, 50, 100), words(1, 52, 80, 100), words(2, 82, 120, 100)]
    far, below = words(3, 200, 230, 100), words(4, 10, 40, 114)
    assert [[i.index for i in sorted(u, key=lambda i: i.index)] for u in arrange.units([line[2], far, below, *line[:2]])] \
        == [[0, 1, 2], [3], [4]]


def test_equal_distances():
    out = moved(THREE, arrange.distribute(THREE, False))
    assert out[0].y0 == 10 and out[2].y1 == 310
    assert out[1].y0 - out[0].y1 == pytest.approx(out[2].y0 - out[1].y1)
    out = moved(THREE, arrange.distribute(THREE, False, gap=5))
    assert [r.y0 for r in out] == [10, 35, 120]
    out = moved(THREE[:2], arrange.distribute(THREE[:2], True, PAGE))
    assert (out[0].x0, out[1].x1) == (0, 600)
    with pytest.raises(ValueError):
        arrange.distribute(THREE[:2], True)


def test_what_is_side_by_side_stays_so():
    g = [[pic(0, 10, 10, 50, 30)], [pic(1, 100, 11, 150, 31)], [pic(2, 10, 60, 50, 80)], [pic(3, 10, 200, 50, 220)]]
    a, b, c, d = moved(g, arrange.distribute(g, False))
    assert b.y0 - a.y0 == 1 and d.y0 == 200 and c.y0 - b.y1 == pytest.approx(d.y0 - c.y1)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(params=[0, 90])
def w(qapp, tmp_path, monkeypatch, request):
    """Three lines, the first with an underlined bold word, and two pictures."""
    monkeypatch.setattr(appmod, "QSettings", lambda *a: QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    d = pymupdf.open()
    page = d.new_page(width=600, height=600)
    page.set_rotation(request.param)
    turn, back = page.rotation_matrix, page.derotation_matrix
    way = pymupdf.Matrix(request.param)  # text upright as displayed
    for x, y, text, bold in ((100, 100, "공사 계약 ", False), (150, 100, "변경", True), (130, 160, "둘째 줄", False),
                             (90, 250, "셋째 줄 글자", False)):
        tw = pymupdf.TextWriter(page.rect)
        at = pymupdf.Point(x, y) * back
        tw.append(at, text, font=pymupdf.Font(fontfile=r"C:\Windows\Fonts\malgunbd.ttf" if bold else MALGUN), fontsize=12)
        tw.write_text(page, morph=(at, way))
        if bold:
            page.draw_line(pymupdf.Point(x, y + 2) * back, pymupdf.Point(x + 22, y + 2) * back, width=0.7)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 40), 0)
    pix.clear_with(90)
    for r in ((300, 300, 380, 340), (350, 420, 430, 460)):
        page.insert_image((pymupdf.Rect(r) * back).normalize(), pixmap=pix, rotate=request.param)
    d.save(tmp_path / "a.pdf")
    win = appmod.MainWindow()

    def fail(ex):
        raise ex
    win.error = fail
    win.resize(1300, 1000)
    win.show()
    win.open_file(str(tmp_path / "a.pdf"))
    win.set_tool("edit")
    qapp.processEvents()
    win.turn = turn
    yield win
    for t in win.tabs:
        t.pdf.modified = False
    win.close()


def find(w, text):
    return next(i for i in w.viewer.items(0) if i.kind == "text" and text in w.viewer.page_boxes(0)[i.index][0].text)


def images(w):
    return [i for i in w.viewer.items(0) if i.kind == "image"]


def click(w, item, mod=Qt.KeyboardModifier.ControlModifier):
    QTest.mouseClick(w.viewer.pages[0], Qt.MouseButton.LeftButton, mod, w.viewer._shown(item.rect).center().toPoint())


def chosen(w):
    return w.viewer.chosen_items()[1]


def drag(w, a, b, mod=Qt.KeyboardModifier.NoModifier):
    page, k = w.viewer.pages[0], w.viewer.scale
    a, b = (QPoint(round(p[0] * k), round(p[1] * k)) for p in (a, b))
    QTest.mousePress(page, Qt.MouseButton.LeftButton, mod, a)
    QTest.mouseMove(page, (a + b) / 2)
    page.repaint()
    QTest.mouseMove(page, b)
    page.repaint()
    QTest.mouseRelease(page, Qt.MouseButton.LeftButton, mod, b)


def test_choose_with_ctrl_and_line_up(w):
    click(w, find(w, "변경"))
    assert len(chosen(w)) == 2  # the whole line
    click(w, find(w, "둘째"))
    click(w, images(w)[0], Qt.KeyboardModifier.ShiftModifier)
    assert len(chosen(w)) == 4 and w.a_arrange["left"].isEnabled() and w.arrange_bar.isVisible()
    gap = find(w, "변경").rect.x0 - find(w, "공사").rect.x0
    w.a_arrange["left"].trigger()
    assert find(w, "둘째").rect.x0 == pytest.approx(find(w, "공사").rect.x0, abs=0.2)
    assert images(w)[0].rect.x0 == pytest.approx(find(w, "공사").rect.x0, abs=0.2)
    assert find(w, "변경").rect.x0 - find(w, "공사").rect.x0 == pytest.approx(gap, abs=0.1)
    assert len(chosen(w)) == 4  # still chosen, for the next command
    w.arrange("right")
    assert find(w, "변경").rect.x1 == pytest.approx(images(w)[0].rect.x1, abs=0.2)
    line = next(d["rect"] * w.turn for d in w.pdf.page(0).get_drawings()).normalize()
    assert line.x0 == pytest.approx(find(w, "변경").rect.x0, abs=1.5)  # the underline came along
    w.undo()
    w.undo()
    assert not w.pdf.can_undo() and find(w, "둘째").rect.x0 == pytest.approx(130, abs=0.2)
    click(w, find(w, "둘째"))
    click(w, find(w, "둘째"))
    assert not chosen(w)


def test_band_and_equal_distances(w):
    drag(w, (60, 60), (280, 290))
    assert len(chosen(w)) == 4 and len(arrange.units(chosen(w))) == 3
    w.arrange("gap_v")
    a, b, c = (find(w, t).rect for t in ("공사", "둘째", "셋째"))
    assert b.y0 - a.y1 == pytest.approx(c.y0 - b.y1, abs=0.2) and c.y1 > 250
    w._escape()
    assert not chosen(w) and w.current_tool == "edit"
    drag(w, (310, 310), (440, 470), Qt.KeyboardModifier.ControlModifier)  # starts on a picture
    assert [i.kind for i in chosen(w)] == ["image", "image"]
    assert not w.a_arrange["gap_h"].isEnabled()


def test_exact_distance(w, monkeypatch):
    w.viewer.choose(0, [i.key for i in images(w)])
    monkeypatch.setattr(FormDialog, "run", lambda self: True)
    w.arrange("gap_set")
    a, b = (i.rect for i in images(w))
    assert b.y0 - a.y1 == pytest.approx(5 * 72 / 25.4, abs=0.2)


def test_one_alone_goes_by_the_page(w):
    click(w, images(w)[0], Qt.KeyboardModifier.NoModifier)
    assert w.viewer.chosen_image() and w.arrange_bar.base.currentData() == "text"
    w.arrange_bar.base.setCurrentIndex(2)
    w.arrange_bar.base.activated.emit(2)
    w.arrange("center")
    r = images(w)[0].rect
    assert r.x0 + r.x1 == pytest.approx(600, abs=0.3) and w.viewer.chosen_image()
    w.arrange("bottom")
    assert images(w)[0].rect.y1 == pytest.approx(600, abs=0.3)


def test_drag_all_together(w):
    w.viewer.choose(0, [find(w, "둘째").key, images(w)[1].key])
    a = find(w, "둘째").rect
    c = (a.tl + a.br) / 2
    drag(w, (c.x, c.y), (c.x + 40, c.y + 30))
    assert find(w, "둘째").rect.x0 - a.x0 == pytest.approx(40, abs=1)
    assert images(w)[1].rect.y0 == pytest.approx(450, abs=1) and len(chosen(w)) == 2


def test_clicks_still_edit(w, monkeypatch):
    seen = []
    monkeypatch.setattr(TextDialog, "exec", lambda d: seen.append(d.edit.toPlainText()) or False)
    click(w, find(w, "둘째"), Qt.KeyboardModifier.NoModifier)
    w.viewer.choose(0, [find(w, "둘째").key, find(w, "셋째").key])
    click(w, find(w, "셋째"), Qt.KeyboardModifier.NoModifier)
    assert seen == ["둘째 줄", "셋째 줄 글자"] and not chosen(w)


def test_swap_does_not_lose_text(w):
    """A line may land where another one was before that has moved away."""
    a, b = find(w, "둘째"), find(w, "셋째")
    dy = b.base - a.base
    w.move_items(0, [(a.key, 0, dy), (b.key, 0, -dy)], "")
    assert find(w, "둘째").base == pytest.approx(b.base, abs=0.1)
    assert find(w, "셋째").base == pytest.approx(a.base, abs=0.1)
