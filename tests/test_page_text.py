"""Text corrected where it stands on the page, with its look in a window of its own."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from pdf_editor import app as appmod
from pdf_editor.document import Look

FONT = r"C:\Windows\Fonts\malgun.ttf"
WORDS = ("The parties agree in good faith to the terms of this contract and sign it twice so that each of them "
         "keeps one copy of the whole text with every page of it stamped by both; what is not said here follows the "
         "law of the land.")
LINES = [""]
for word in WORDS.split():  # broken where a page 450 points wide would
    if pymupdf.get_text_length(LINES[-1] + word, "helv", 11) > 450:
        LINES.append("")
    LINES[-1] += word + " "
LINES[-1] = LINES[-1].strip()
CTRL = Qt.KeyboardModifier.ControlModifier


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def w(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Discard)
    monkeypatch.setattr(appmod, "QSettings",
                        lambda *a: QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    win = appmod.MainWindow()

    def fail(ex):
        raise ex
    win.error = fail
    win.show()
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((72, 80), "공사 금액 12,000원", fontsize=14, fontname="ko", fontfile=FONT)
    for i, text in enumerate(LINES):
        p.insert_text((72, 140 + 16 * i), text, fontsize=11, fontname="helv")
    p.insert_text((72, 300), "아래 줄", fontsize=12, fontname="ko", fontfile=FONT)
    p.insert_text((400, 500), "Turned", fontsize=12, fontname="helv", rotate=90)
    d.save(tmp_path / "in.pdf")
    win.open_file(str(tmp_path / "in.pdf"))
    win.set_tool("edit")
    qapp.processEvents()
    yield win
    win.drop_text()
    for t in win.tabs:
        t.pdf.modified = False
    win.close()


def span(w, text):
    return next(s for s in w.pdf.spans(0) if text in s.text)


def click(w, text, part=0.5):
    """Press on the text, ``part`` of the way along it."""
    r, k = span(w, text).bbox, w.viewer.scale
    QTest.mouseClick(w.viewer.pages[0], Qt.MouseButton.LeftButton,
                     pos=QPoint(round((r.x0 + r.width * part) * k) + (part < 0.5), round((r.y0 + r.y1) / 2 * k)))
    QApplication.processEvents()


def text(w):
    return " ".join(w.pdf.page(0).get_text().split())


def test_typing_goes_where_the_click_was(w):
    click(w, "금액", 0.01)
    f = w.typing.field
    assert f.isVisible() and f.text() == "공사 금액 12,000원" and f.textCursor().position() == 0
    old = w.viewer._shown(span(w, "금액").bbox).translated(w.viewer.pages[0].pos())
    assert f.geometry().adjusted(-1, -1, 1, 1).contains(old.toRect())  # it covers what it stands for
    QTest.keyClicks(f, "New ")
    assert not w.pdf.modified and "New" not in text(w)  # nothing is changed before it is done
    QTest.keyClick(f, Qt.Key.Key_Return, CTRL)
    assert w.typing is None and "New 공사 금액 12,000원" in text(w)
    w.a_undo.trigger()
    assert "New" not in text(w)


def test_escape_and_no_change_leave_the_page_alone(w):
    click(w, "금액")
    QTest.keyClicks(w.typing.field, "xx")
    QTest.keyClick(w.typing.field, Qt.Key.Key_Escape)
    assert w.typing is None and not w.pdf.modified and "xx" not in text(w)
    click(w, "금액")
    assert w.finish_text() and not w.pdf.modified and not w.pdf.can_undo()


def test_a_click_elsewhere_finishes_and_goes_on(w):
    click(w, "금액", 0.01)
    QTest.keyClicks(w.typing.field, "A")
    click(w, "아래", 0.01)
    assert "A공사" in text(w) and w.typing.field.text() == "아래 줄"
    QTest.keyClicks(w.typing.field, "B")
    w.a_rot_r.trigger()  # so does any command
    assert "B아래" in text(w) and w.typing is None and w.pdf.page(0).rotation == 90


def test_keys_of_the_window_are_for_typing_meanwhile(w, qapp):
    click(w, "금액", 0.99)
    f = w.typing.field
    QTest.keyClicks(f, "77")
    QTest.keyClick(f, Qt.Key.Key_Z, CTRL)
    assert w.typing is not None and f.text() == "공사 금액 12,000원"
    QTest.keyClick(f, Qt.Key.Key_Up, CTRL)  # moves a page elsewhere
    QTest.keyClick(f, Qt.Key.Key_A, CTRL)
    assert w.typing is not None and f.textCursor().selectedText() == f.text()


def test_paragraph_or_one_line(w):
    click(w, LINES[1].strip(), 0)
    t = w.typing
    whole, seam = "".join(LINES), LINES[0].split()[-1] + " kept " + LINES[1].split()[0]
    assert t.whole and t.field.text() == whole and t.field.textCursor().position() == len(LINES[0])
    QTest.keyClicks(t.field, "kept ")
    t.scope.setCurrentIndex(1)
    assert t.field.text().strip() == LINES[1].strip()
    t.scope.setCurrentIndex(0)
    assert seam in t.field.text()  # what was typed is still there
    assert w.finish_text()
    assert seam in text(w) and "아래 줄" in text(w)


def test_look_in_its_own_window(w, qapp):
    click(w, "금액", 0.99)
    t = w.typing
    t.show_look()
    d = t.look
    assert d.isVisible() and not d.isModal() and not d.edit.isVisible() and "글꼴" in d.note.text()
    assert not d.is_changed() and d.look() == Look()
    before = t.field.currentCharFormat().fontPointSize()
    d.size.setValue(28)
    d.color.setColor(QColor("#ff0000"))
    d.color.colorChanged.emit(d.color.color())
    f = t.field.currentCharFormat()
    assert f.fontPointSize() == pytest.approx(2 * before, rel=0.01) and f.foreground().color().name() == "#ff0000"
    QTest.keyClicks(t.field, "!")  # typing goes on beside the open window
    assert d.edit.toPlainText() == "공사 금액 12,000원!"
    d.accept()
    assert w.typing is t and not d.isVisible()  # closing it keeps the look
    assert w.finish_text()
    s = span(w, "금액")
    assert s.text == "공사 금액 12,000원!" and s.size == pytest.approx(28, abs=0.1) and s.color == pytest.approx((1, 0, 0))


def test_look_can_go_back(w):
    click(w, "금액")
    w.typing.show_look()
    w.typing.look.size.setValue(40)
    w.typing.look.reset.emit()
    assert not w.typing.look.is_changed() and w.finish_text() and not w.pdf.modified


def test_field_follows_the_zoom(w, qapp):
    click(w, "금액")
    f = w.typing.field
    wide, size = f.width(), f.currentCharFormat().fontPointSize()
    w.viewer.set_zoom(w.viewer.zoom_pct * 2)
    qapp.processEvents()
    assert f.width() > 1.7 * wide and f.currentCharFormat().fontPointSize() == pytest.approx(2 * size, rel=0.05)


def test_turned_text_is_written_level(w):
    click(w, "Turned")
    w.typing.field.selectAll()
    QTest.keyClicks(w.typing.field, "Other")
    assert w.finish_text() and span(w, "Other").dir == pytest.approx((0, -1), abs=0.01)


def press(w, x, y):
    k = w.viewer.scale
    QTest.mouseClick(w.viewer.pages[0], Qt.MouseButton.LeftButton, pos=QPoint(round(x * k), round(y * k)))
    QApplication.processEvents()


@pytest.mark.parametrize("turned", [0, 90])
def test_new_text_is_typed_where_it_goes(w, turned):
    if turned:
        w.pdf.rotate_page(0, turned)
        w.reload_all(0)
    w.set_tool("text")
    press(w, 200, 400)
    f = w.typing.field
    assert f.text() == "" and f.hasFocus() or not w.isActiveWindow()
    QTest.keyClicks(f, "Added")
    QTest.keyClick(f, Qt.Key.Key_Return)
    QTest.keyClicks(f, "below")
    seen, base = f.currentCharFormat().fontPointSize(), f.document().begin().layout().lineAt(0)
    top = f.document().documentLayout().blockBoundingRect(f.document().begin()).y()
    shown = f.y() + 1 + top + base.y() + base.ascent() - w.viewer.pages[0].y()
    assert "Added" not in text(w) and seen > 5
    press(w, 300, 600)  # finishes, and opens no second field
    assert w.typing is None and "Added below" in text(w) and w.current_tool == "text"
    s = span(w, "Added")
    at = s.origin * w.pdf.page(0).rotation_matrix
    assert at.x == pytest.approx(200, abs=1) and at.y * w.viewer.scale == pytest.approx(shown, abs=1.5)
    w.a_undo.trigger()
    assert "Added" not in text(w)


def test_new_text_left_empty_or_dropped(w):
    w.set_tool("text")
    press(w, 200, 400)
    press(w, 200, 500)  # an empty field just moves
    assert w.typing.adding and not w.pdf.modified
    QTest.keyClicks(w.typing.field, "gone")
    QTest.keyClick(w.typing.field, Qt.Key.Key_Escape)
    assert w.typing is None and not w.pdf.modified


def test_look_of_new_text(w):
    w.set_tool("text")
    press(w, 200, 400)
    QTest.keyClicks(w.typing.field, "Big")
    w.size_spin.setValue(20)  # the tool bar is about the text being typed
    w._color_changed(QColor("#0000ff"))
    f = w.typing.field.currentCharFormat()
    assert w.typing.now()[0] == 20 and f.foreground().color().name() == "#0000ff"
    w.typing.show_look()
    d = w.typing.look
    assert d.size.value() == 20 and not d.isModal() and "글꼴" in d.note.text()
    d.bold.setChecked(True)
    d.size.setValue(30)
    assert w.finish_text()
    s = span(w, "Big")
    assert s.size == pytest.approx(30, abs=0.1) and s.color == pytest.approx((0, 0, 1)) and s.is_bold
    assert w.text_font == (None, True, False) and w.size_spin.value() == 30  # offered again
    press(w, 200, 600)
    assert w.typing.now()[0] == 30 and w.typing.now()[3]


def test_unfinished_text_is_saved_and_failure_keeps_it(w, tmp_path, monkeypatch):
    click(w, "금액", 0.01)
    QTest.keyClicks(w.typing.field, "Z")
    said = []
    w.error = said.append
    real = w.pdf.replace_span
    monkeypatch.setattr(w.pdf, "replace_span", lambda *a: (_ for _ in ()).throw(ValueError("no")))
    assert not w.save() and len(said) == 1 and w.typing.field.text().startswith("Z")
    monkeypatch.setattr(w.pdf, "replace_span", real)
    assert w.save() and w.typing is None
    with pymupdf.open(tmp_path / "in.pdf") as d:
        assert "Z공사" in d[0].get_text()
