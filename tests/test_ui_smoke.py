"""Headless smoke test of the main window: open, draw with each tool, page ops, undo, save."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pymupdf
import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from pdf_editor import app as appmod


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def make_pdf(path):
    d = pymupdf.open()
    for i in range(3):
        p = d.new_page()
        p.insert_text((72, 100), f"Page {i + 1} 안녕하세요", fontsize=14,
                      fontname="ko", fontfile=r"C:\Windows\Fonts\malgun.ttf")
    d.save(path)


@pytest.fixture
def w(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    # never touch the settings of the real program (recent files, window place)
    monkeypatch.setattr(appmod, "QSettings",
                        lambda *a: QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    win = appmod.MainWindow()

    def fail(ex):
        raise ex
    win.error = fail
    win.show()
    make_pdf(tmp_path / "in.pdf")
    win.open_file(str(tmp_path / "in.pdf"))
    qapp.processEvents()
    yield win
    for t in win.tabs:
        t.pdf.modified = False
    win.close()


def test_window_flow(qapp, tmp_path, w):
    assert w.pdf.page_count == 3 and len(w.viewer.pages) == 3 and w.thumbs.count() == 3
    # render pages
    for pw in w.viewer.pages:
        pw.repaint()
    rect = {"rect": (50, 80, 300, 120), "tiny": False, "start": (50, 80), "end": (300, 120),
            "points": [(50, 80), (100, 100), (150, 90)]}
    for tool in ("highlight", "underline", "strikeout", "rect", "ellipse", "arrow", "ink", "whiteout", "erase"):
        w.set_tool(tool)
        w.on_tool_action(tool, 1, dict(rect))
    assert len(list(w.pdf.page(1).annots())) == 7
    w.set_tool("delannot")
    w.on_tool_action("delannot", 1, {"point": (60, 100)})
    assert len(list(w.pdf.page(1).annots())) == 6
    # drag a text box with the edit tool
    w.set_tool("edit")
    w.viewer.go_to_page(0)
    page = w.viewer.pages[0]
    page.repaint()
    span, box = w.viewer.page_boxes(0)[0]
    at = w.viewer._zoomed(box).center().toPoint()
    QTest.mousePress(page, Qt.MouseButton.LeftButton, pos=at)
    QTest.mouseMove(page, at + QPoint(40, 30))
    page.repaint()
    QTest.mouseMove(page, at + QPoint(80, 60))
    QTest.mouseRelease(page, Qt.MouseButton.LeftButton, pos=at + QPoint(80, 60))
    moved = w.pdf.spans(0)[0]
    assert moved.text == span.text
    assert abs(moved.origin.x - span.origin.x - 80 / w.viewer.scale) < 0.1
    assert abs(moved.origin.y - span.origin.y - 60 / w.viewer.scale) < 0.1
    w.undo()
    assert abs(w.pdf.spans(0)[0].origin - span.origin) < 0.01
    # zoom / navigation / search
    w.viewer.set_zoom(150)
    w.viewer.fit_width()
    w.search_edit.setText("Page 3")
    w.search_next()
    assert w.viewer.hits and w.viewer.hits[0][0] == 2
    # page ops
    w.thumbs.setCurrentRow(0)
    w.rotate_pages(90)
    assert w.pdf.page(0).rotation == 90
    w.move_page(1)
    w.insert_blank()
    w.duplicate_page()
    assert w.pdf.page_count == 5
    w.undo(); w.undo()
    assert w.pdf.page_count == 3
    w.redo()
    assert w.pdf.page_count == 4
    w.thumbs.clearSelection()
    w.thumbs.item(3).setSelected(True)
    w.delete_pages()
    assert w.pdf.page_count == 3
    # save
    out = tmp_path / "out.pdf"
    w.pdf.save(out)
    w.update_ui()
    with pymupdf.open(out) as d:
        assert d.page_count == 3
    assert not w.pdf.modified
    w.close()


def drag(page, a, b, **kw):
    QTest.mousePress(page, Qt.MouseButton.LeftButton, pos=a, **kw)
    QTest.mouseMove(page, a + (b - a) / 2)
    QTest.mouseMove(page, b)
    page.repaint()
    QTest.mouseRelease(page, Qt.MouseButton.LeftButton, pos=b, **kw)


def spot(w, pno, rect, x=0.5, y=0.5):
    r = w.viewer._shown(pymupdf.Rect(rect))
    return QPoint(round(r.x() + r.width() * x), round(r.y() + r.height() * y))


def test_select_copy_and_highlight(qapp, w):
    page = w.viewer.pages[0]
    line = w.viewer.page_text(0).lines[0][2]
    drag(page, spot(w, 0, line, 0.0), spot(w, 0, line, 1.0) + QPoint(20, 0))
    assert w.viewer.selected_text() == "Page 1 안녕하세요"
    w.a_copy.trigger()
    assert qapp.clipboard().text() == "Page 1 안녕하세요"
    w.mark_selection("underline")
    assert not w.viewer.selected_text()
    w.set_tool("highlight")
    drag(page, spot(w, 0, line, 0.02), spot(w, 0, line, 0.5))
    assert [m.kind for m in w.viewer.page_marks(0)] == ["Underline", "Highlight"]
    w.set_tool("select")
    QTest.mouseDClick(page, Qt.MouseButton.LeftButton, pos=spot(w, 0, line, 0.9))
    assert w.viewer.selected_text() == "안녕하세요"
    w.select_all()
    assert w.viewer.selected_text().count("Page") == 3


def test_move_resize_and_delete_a_shape(w):
    w.pdf.add_rect(0, pymupdf.Rect(100, 200, 200, 260))
    w.after_edit(0)
    page = w.viewer.pages[0]
    m = w.viewer.page_marks(0)[0]
    a = spot(w, 0, m.shown)
    drag(page, a, a + QPoint(60, 40))
    n = w.viewer.page_marks(0)[0]
    k = w.viewer.scale
    assert abs(n.shown.x0 - m.shown.x0 - 60 / k) < 0.2 and abs(n.shown.y0 - m.shown.y0 - 40 / k) < 0.2
    assert abs(n.shown.width - m.shown.width) < 0.2
    a = spot(w, 0, n.shown, 1, 1)
    drag(page, a, a + QPoint(50, 30))
    big = w.viewer.page_marks(0)[0]
    assert abs(big.shown.width - n.shown.width - 50 / k) < 1.5 and abs(big.shown.x0 - n.shown.x0) < 0.2
    assert w.viewer.picked_mark()
    QTest.keyClick(w.viewer, Qt.Key.Key_Delete)
    assert not w.viewer.page_marks(0)
    w.undo()
    assert w.viewer.page_marks(0)


def test_tabs_keep_their_documents(qapp, tmp_path, w):
    d = pymupdf.open()
    d.new_page().insert_text((72, 72), "second")
    d.save(tmp_path / "b.pdf")
    first = w.tab
    w.open_file(str(tmp_path / "b.pdf"))
    qapp.processEvents()
    assert len(w.tabs) == 2 and w.pdf.page_count == 1 and w.thumbs.count() == 1
    w.pdf.add_rect(0, pymupdf.Rect(10, 10, 50, 50))
    w.after_edit(0)
    assert w.tab_bar.tabText(2).endswith("*") and not first.pdf.modified
    w.open_file(str(tmp_path / "in.pdf"))  # already open: only shown
    assert len(w.tabs) == 2 and w.tab is first and w.thumbs.count() == 3
    w.tab_bar.setCurrentIndex(0)
    assert w.pdf.doc is None and not w.a_save.isEnabled() and not w.a_undo.isEnabled() and w.a_open.isEnabled()
    w.tab_bar.setCurrentIndex(2)
    w.tab.pdf.modified = False
    w.close_file()
    assert len(w.tabs) == 1
    w.close_file()
    assert not w.tabs and w.tab is w.no_tab


def test_every_panel_opens(qapp, w):
    from pdf_editor.panels import CATEGORIES
    for key, *_, entries in CATEGORIES:
        if len(entries) > 1:
            w.open_tools(key)
            qapp.processEvents()
            assert w.left.current == key
    for key in ("comments", "bookmarks", "pages", None):
        w.open_side(key)
        assert w.side.isVisible() == (key is not None)
    for key in w.tool_actions:
        w.set_tool(key)


def test_page_grid(qapp, w):
    w.open_tools("organize")
    qapp.processEvents()
    assert w.thumbs.grid and w.center.currentWidget() is w.grid_page
    w._reselect([1, 2])
    w.rotate_pages(90)
    assert [w.pdf.page(p).rotation for p in range(3)] == [0, 90, 90]
    assert w.selected_pages() == [1, 2]
    w._reselect([2])
    w.move_page(-1)
    assert "Page 3" in w.pdf.page(1).get_text() and w.selected_pages() == [1]
    w._thumb_opened(w.thumbs.item(1))
    qapp.processEvents()
    assert not w.thumbs.grid and w.center.currentWidget() is w.viewer
    assert w.panels["pages"].isAncestorOf(w.thumbs)


def test_stamps_form_and_bookmarks(qapp, w, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    for tool in ("check", "cross", "dot", "date"):
        w.set_tool(tool)
        w.on_tool_action(tool, 0, {"point": (200, 300)})
    assert [m.kind for m in w.viewer.page_marks(0)] == ["Stamp"] * 3
    w.on_tool_action("field_check", 0, {"rect": (100, 400, 115, 415)})
    w.on_tool_action("field_text", 0, {"rect": (100, 430, 300, 450)})
    w.set_tool("select")
    page = w.viewer.pages[0]
    box = w.viewer.page_areas(0)[1][0].shown
    QTest.mouseClick(page, Qt.MouseButton.LeftButton, pos=spot(w, 0, box))
    assert w.viewer.page_areas(0)[1][0].value not in ("", "Off")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("첫 장", True))
    w.add_bookmark()
    w.open_side("bookmarks")
    assert w.bookmark_tree.topLevelItemCount() == 1
    w.bookmark_tree.topLevelItem(0).setText(0, "고친 이름")
    qapp.processEvents()
    assert w.pdf.doc.get_toc()[0][1] == "고친 이름"
    w.bookmark_tree.setCurrentItem(w.bookmark_tree.topLevelItem(0))
    w.bookmark_tree.remove_current()
    qapp.processEvents()
    assert not w.pdf.doc.get_toc()


def test_two_pages_side_by_side(qapp, w):
    w._toggle_two()
    qapp.processEvents()
    a, b, c = (p.geometry() for p in w.viewer.pages)
    assert a.top() == b.top() and b.left() > a.right() and c.top() > a.bottom()
    w.viewer.go_to_page(2)
    w._toggle_two()
    qapp.processEvents()


def test_dialogs_draw(qapp, w):
    from pdf_editor.dialogs import SignatureDialog, StampDialog
    s = StampDialog(w)
    assert not s.picture().isNull()
    g = SignatureDialog(w)
    assert g.picture().isNull()
    drag(g.pad, QPoint(40, 60), QPoint(200, 110))
    assert g.picture().width() > 300
    g.tabs.setCurrentIndex(1)
    g.name.setText("홍길동")
    assert g.picture().width() > 100


def test_move_resize_and_delete_a_picture(qapp, w):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 40), 0)
    pix.clear_with(90)
    w.pdf.page(0).insert_image(pymupdf.Rect(100, 300, 180, 340), pixmap=pix)
    w.after_edit(0)
    w.set_tool("edit")
    page, k = w.viewer.pages[0], w.viewer.scale
    m = w.viewer.page_images(0)[0]
    a = spot(w, 0, m.shown)
    drag(page, a, a + QPoint(60, 40))
    n = w.viewer.page_images(0)[0].shown
    assert abs(n.x0 - 100 - 60 / k) < 0.2 and abs(n.y0 - 300 - 40 / k) < 0.2 and abs(n.width - 80) < 0.1
    a = spot(w, 0, n, 1, 1)  # still chosen: pull a corner, the shape is kept
    drag(page, a, a + QPoint(50, 0))
    b = w.viewer.page_images(0)[0].shown
    assert abs(b.width - 80 - 50 / k) < 1 and abs(b.width / b.height - 2) < 0.01 and abs(b.x0 - n.x0) < 0.1
    a = spot(w, 0, b, 1, 0.5)  # a side stretches
    drag(page, a, a + QPoint(30, 0))
    c = w.viewer.page_images(0)[0].shown
    assert abs(c.width - b.width - 30 / k) < 1 and abs(c.height - b.height) < 0.1
    QTest.keyClick(w.viewer, Qt.Key.Key_Delete)
    assert not w.viewer.page_images(0) and w.pdf.page(0).get_text().strip()
    for _ in range(4):
        w.undo()
    assert abs(w.viewer.page_images(0)[0].shown.x0 - 100) < 0.1


def test_click_on_a_picture_changes_nothing(w):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 40), 0)
    pix.clear_with(90)
    w.pdf.page(0).insert_image(pymupdf.Rect(100, 300, 180, 340), pixmap=pix)
    w.after_edit(0)
    w.set_tool("edit")
    w.pdf.modified = False
    at = spot(w, 0, w.viewer.page_images(0)[0].shown)
    QTest.mouseClick(w.viewer.pages[0], Qt.MouseButton.LeftButton, pos=at)
    assert w.viewer.chosen_image() and not w.pdf.modified
    w.picture_to_front()
    assert w.viewer.chosen_image() and w.pdf.modified
    w.set_tool("select")
    assert not w.viewer.chosen_image()


def test_spine_opens_and_folds_the_tools(qapp, w):
    spine = w.spine
    spine.buttons["comment"].click()
    qapp.processEvents()
    assert w.left.isVisible() and w.left.current == "comment" and spine.buttons["comment"].isChecked()
    spine.buttons["comment"].click()  # the open group folds away
    assert not w.left.isVisible() and not any(b.isChecked() for b in spine.buttons.values())
    spine.buttons["edit"].click()
    assert w.left.isVisible() and w.left.current == "edit"
    spine.home_btn.click()
    qapp.processEvents()
    assert w.tab is w.no_tab and spine.home_btn.isChecked() and not spine.buttons["edit"].isVisible()
    assert not w.commands.isVisible() and spine.menu_btn.menu() is not None


def test_look_card_changes_the_chosen_text(qapp, w):
    w.open_tools("edit")
    w.set_tool("edit")
    card = w.left.look
    w._fill_look()
    assert card.hint.isVisibleTo(card) and not card.changes()
    w.viewer.choose(0, [("text", 0)])
    w._fill_look()
    before = w.viewer.page_boxes(0)[0][0]
    assert card.size.value() == round(before.size, 1) and not card.reset_btn.isEnabled()
    card.size.setValue(20)
    card.color.setColor(QColor(255, 0, 0))
    card.stretch.setValue(120)
    assert not w.pdf.modified
    QTest.qWait(500)  # no button to press
    after = [s for s, _ in w.viewer.page_boxes(0) if s.text == before.text]
    assert len(after) == 1 and abs(after[0].size - 20) < .1 and after[0].color == (1, 0, 0)
    assert [w.viewer.page_boxes(0)[i.index][0].text for i in w.viewer.chosen_items()[1]] == [before.text]
    w._fill_look()
    assert card.stretch.value() == 120  # the same text, still being changed
    wide = after[0].bbox.width
    card.size.setValue(30)
    card.stretch.setValue(110)
    card.send()
    now = next(s for s, _ in w.viewer.page_boxes(0) if s.text == before.text)  # from the start, not on top of it
    assert abs(now.bbox.width / wide - 30 * 110 / (20 * 120)) < .05
    card.reset_btn.click()
    now = next(s for s, _ in w.viewer.page_boxes(0) if s.text == before.text)
    assert abs(now.size - before.size) < .1 and now.color == before.color
    assert not w.pdf.modified and not w.pdf.can_undo() and not w.pdf.can_redo()
    card.bold.setChecked(True)
    card.size.setValue(22)
    card.size.editingFinished.emit()  # Enter, or a click elsewhere
    assert w.viewer.page_boxes(0)[w.viewer.chosen_items()[1][0].index][0].is_bold
    w.undo()  # all of it is one step
    assert abs(w.viewer.page_boxes(0)[0][0].size - before.size) < .1 and not w.pdf.can_undo()


def test_look_card_follows_the_mouse_selection(qapp, w):
    w.set_tool("select")
    w.viewer.select_all()
    w._fill_look()
    assert set(w._look_parts) == {0, 1, 2}
    w.left.look.bold.setChecked(True)
    w.left.look.send()
    assert w.left.look.body.isVisibleTo(w.left.look)
    w.left.look.size.setValue(18)  # goes on with the same text
    w.left.look.send()
    assert all(abs(s.size - 18) < .1 for p in range(3) for s in w.pdf.spans(p) if s.text.strip())
    assert all(s.is_bold for p in range(3) for s in w.pdf.spans(p) if s.text.strip())


def test_shelf_of_recent_files(qapp, tmp_path, w):
    d = pymupdf.open()
    d.new_page()
    d.save(tmp_path / "other.pdf")
    w.home.set_recent([str(tmp_path / "in.pdf"), str(tmp_path / "gone.pdf"), str(tmp_path / "other.pdf")])
    w.tab_bar.setCurrentIndex(0)
    qapp.processEvents()
    shelf = w.home.shelf
    assert [b[0].name for b in shelf.books] == ["in.pdf", "other.pdf"] and w.home.recent.count() == 2
    places = shelf.places()
    assert places[0].right() < places[1].left() and places[-1].right() <= shelf.width()
    QTest.mouseClick(shelf, Qt.MouseButton.LeftButton, pos=places[1].center().toPoint())
    qapp.processEvents()
    assert w.tab.title == "other.pdf"
    shelf.set_books([(tmp_path / f"{i}.pdf", 10 ** 9, shelf.books[0][2]) for i in range(10)])
    shelf.resize(500, 250)
    assert shelf.places()[-1].right() <= 500  # many thick books are squeezed in
    w.home.set_recent([])
    assert not shelf.books and not w.home.recent.isVisibleTo(w.home)


def test_recent_files_can_be_forgotten(qapp, tmp_path, w, monkeypatch):
    files = [tmp_path / f"{n}.pdf" for n in "abcd"]
    for f in files:
        make_pdf(f)
    w.settings.setValue("recent", [str(f) for f in files] + [str(tmp_path / "gone.pdf")])
    w._refresh_recent()
    w.tab_bar.setCurrentIndex(0)
    qapp.processEvents()
    rows, shelf, tabs = w.home.recent, w.home.shelf, len(w.tabs)

    def left():
        return [Path(p).stem for p in w._recent()]
    # the cross of a row takes it off the list, and neither opens nor deletes the file
    cross = rows.itemDelegate().cross(rows.visualItemRect(rows.item(1))).center()
    QTest.mouseClick(rows.viewport(), Qt.MouseButton.LeftButton, pos=cross)
    assert left() == ["a", "c", "d", "gone"] and len(w.tabs) == tabs and files[1].exists()
    rows.setCurrentRow(0)
    QTest.keyClick(rows, Qt.Key.Key_Delete)
    assert left() == ["c", "d", "gone"]
    shelf._point(0)
    QTest.keyClick(shelf, Qt.Key.Key_Delete)
    assert left() == ["d", "gone"] and [b[0].stem for b in shelf.books] == ["d"]
    # the rest of a row still opens the file
    QTest.mouseClick(rows.viewport(), Qt.MouseButton.LeftButton, pos=rows.visualItemRect(rows.item(0)).center())
    assert w.tab.title == "d.pdf"
    # all at once, after a question; a file that is gone goes too
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    w.home.clear_btn.click()
    assert left() == ["d", "gone"]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    w.home.clear_btn.click()
    assert left() == [] and not shelf.books and not w.recent_menu.isEnabled()
    assert not w.home.clear_btn.isVisibleTo(w.home) and all(f.exists() for f in files)


def test_recent_list_of_one_file(w, tmp_path):
    w.settings.setValue("recent", str(tmp_path / "in.pdf"))  # how QSettings gives back a list of one
    w._add_recent(str(tmp_path / "b.pdf"))
    assert w._recent() == [str(tmp_path / "b.pdf"), str(tmp_path / "in.pdf")]


def test_look_set_last_belongs_to_the_text_chosen_before(qapp, w):
    w.pdf.add_text(0, pymupdf.Point(72, 300), "Other", 11)
    w.reload_all(0)
    w.set_tool("edit")
    boxes = [s.text for s, _ in w.viewer.page_boxes(0)]
    first, other = boxes[0], boxes.index("Other")
    w.viewer.choose(0, [("text", 0)])
    w._fill_look()
    w.left.look.size.setValue(25)
    w.viewer.choose(0, [("text", other)])  # before the change was made
    QTest.qWait(500)
    sizes = {s.text: round(s.size) for s, _ in w.viewer.page_boxes(0)}
    assert sizes[first] == 25 and sizes["Other"] == 11
    chosen = [w.viewer.page_boxes(0)[i.index][0].text for i in w.viewer.chosen_items()[1]]
    assert chosen == ["Other"] and w.left.look.size.value() == 11


def test_look_set_just_before_saving_is_saved(qapp, w):
    w.set_tool("edit")
    w.viewer.choose(0, [("text", 0)])
    w._fill_look()
    w.left.look.size.setValue(25)
    assert w.save() is not False
    with pymupdf.open(w.pdf.path) as d:
        assert any(round(s["size"]) == 25 for b in d[0].get_text("dict")["blocks"]
                   for line in b.get("lines", []) for s in line["spans"])
