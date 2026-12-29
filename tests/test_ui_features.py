"""The commands of the tool panels, run through the main window with answered dialogs."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox

from pdf_editor import app as appmod
from pdf_editor import ocr
from pdf_editor.dialogs import FormDialog
from pdf_editor.document import PdfDocument


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def w(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path / "out"))
    monkeypatch.setattr(FormDialog, "run", lambda self: True)
    monkeypatch.setattr(appmod, "QSettings",
                        lambda *a: QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    (tmp_path / "out").mkdir()
    win = appmod.MainWindow()
    win.told = []
    monkeypatch.setattr(win, "_done", lambda text, path: win.told.append(text))

    def fail(ex):
        raise ex
    win.error = fail
    win.show()
    d = pymupdf.open()
    for i in range(4):
        d.new_page().insert_text((72, 100), f"Page {i + 1} secret 안녕하세요", fontsize=14, fontname="ko",
                                 fontfile=r"C:\Windows\Fonts\malgun.ttf")
    d.save(tmp_path / "in.pdf")
    win.open_file(str(tmp_path / "in.pdf"))
    qapp.processEvents()
    yield win
    for t in win.tabs:
        t.pdf.modified = False
    win.close()


def save_to(monkeypatch, path):
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))


@pytest.mark.parametrize("command,name", [("export_word", "a.docx"), ("export_hangul", "a.hwp"), ("export_excel", "a.xlsx"),
                                          ("export_text", "a.txt")])
def test_saves_a_file(w, tmp_path, monkeypatch, command, name):
    save_to(monkeypatch, tmp_path / name)
    getattr(w, command)()
    assert (tmp_path / name).stat().st_size > 100 and w.told
    assert not w.pdf.modified


def test_images_and_split(w, tmp_path):
    w.export_images()
    assert len(list((tmp_path / "out").glob("*.png"))) == 4
    w.split_pdf()
    assert len(list((tmp_path / "out").glob("*.pdf"))) == 4


def test_combine_and_compare(w, tmp_path, monkeypatch):
    f = str(tmp_path / "in.pdf")
    assert w._joined([f, f], "합친 문서")
    assert w.pdf.page_count == 8 and w.tab.title == "합친 문서" and w.pdf.modified
    w.tab_bar.setCurrentIndex(1)
    with pymupdf.open(f) as d:
        d[1].insert_text((72, 200), "added words")
        d.save(tmp_path / "new.pdf")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(tmp_path / "new.pdf"), ""))
    w.compare_pdf()
    assert w.tab.title == "비교 결과" and w.pdf.page_count >= 4 and not w.pdf.modified


def test_whole_document_edits_undo_in_one_step(w):
    before = w.pdf.page(0).get_pixmap().samples
    for command in (w.watermark_dialog, w.header_dialog):
        command()
        assert w.pdf.page(0).get_pixmap().samples != before
        w.undo()
        assert w.pdf.page(0).get_pixmap().samples == before and not w.pdf.can_undo()


def test_redact_text(w, monkeypatch):
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("secret", True))
    w.redact_text_dialog()
    text = "".join(p.get_text() for p in w.pdf.doc)
    assert "secret" not in text and text.count("안녕하세요") == 4
    w.on_tool_action("redact", 0, {"rect": (60, 80, 400, 110)})
    assert not w.pdf.page(0).get_text().strip()


def test_failed_edit_leaves_the_document_alone(w):
    errors = []
    w.error = errors.append

    def work(doc):
        doc.delete_page(0)
        raise ValueError("x")
    assert not w._change(work)
    assert errors and w.pdf.page_count == 4 and not w.pdf.can_undo() and not w.pdf.can_redo()


def test_password_from_the_menu(w, tmp_path):
    w.pdf.protect("열쇠", "")
    w.save()
    assert PdfDocument.needs_password(tmp_path / "in.pdf")
    w.unprotect()
    w.save()
    assert not PdfDocument.needs_password(tmp_path / "in.pdf")


@pytest.mark.skipif(not ocr.available(), reason="no OCR in this Windows")
def test_ocr_makes_a_scan_searchable(w):
    px = w.pdf.page(0).get_pixmap(dpi=200)
    page = w.pdf.doc.new_page(pno=0)
    page.insert_image(page.rect, pixmap=px)
    w.reload_all(0)
    w.ocr_all()
    assert w.pdf.search("안녕하세요") and w.pdf.page(0).search_for("Page")
    w.undo()
    assert not w.pdf.page(0).get_text().strip()


def test_compress(w, tmp_path, monkeypatch):
    save_to(monkeypatch, tmp_path / "small.pdf")
    w.pdf.save()  # already as small as it gets
    w.compress_pdf()
    assert not (tmp_path / "small.pdf").exists() and not w.told
    noise = pymupdf.Pixmap(pymupdf.csRGB, 1500, 1500, os.urandom(1500 * 1500 * 3), False)
    page = w.pdf.doc.new_page()
    page.insert_image(pymupdf.Rect(0, 0, 200, 200), pixmap=noise)
    w.pdf.save()
    w.compress_pdf()
    assert (tmp_path / "small.pdf").stat().st_size < (tmp_path / "in.pdf").stat().st_size / 5 and w.told


def test_office_file_becomes_pages(w, tmp_path, monkeypatch):
    from pdf_editor import convert

    def fake(path, waiting=None):
        d = pymupdf.open()
        d.new_page().insert_text((72, 72), "from office")
        return d
    monkeypatch.setattr(convert, "from_office", fake)
    assert w._joined([str(tmp_path / "in.pdf"), str(tmp_path / "report.docx")], "합친 문서")
    assert w.pdf.page_count == 5 and "from office" in w.pdf.page(4).get_text()
    assert [t[1] for t in w.pdf.doc.get_toc()] == ["in", "report"]


def test_hangul_file_is_joined_opened_and_added(w, tmp_path):
    from pathlib import Path
    three = str(Path(__file__).with_name("data") / "three_sections.hwpx")
    assert w._joined([str(tmp_path / "in.pdf"), three], "합친 문서")
    assert w.pdf.page_count == 7 and "둘째" in w.pdf.page(5).get_text()
    assert [t[1] for t in w.pdf.doc.get_toc()] == ["in", "three_sections"]
    w.add_hangul(three)
    assert w.pdf.page_count == 10
    w.open_file(three)
    assert w.pdf.page_count == 3 and w.pdf.path is None and w.pdf.modified
    assert w.tab.title == "three_sections"


def test_restyle_selected_text(w, monkeypatch):
    from pdf_editor.dialogs import TextDialog
    monkeypatch.setattr(TextDialog, "exec", lambda d: (d.weight.setValue(10), d.angle.setValue(12),
                                                       d._show_preview(), True)[-1])
    before = {s.text for s in w.pdf.spans(0)}
    w.viewer.select_all()
    w.restyle_selection()
    spans = w.pdf.spans(0)
    assert spans and all(s.outline > 0.03 and s.slant > 0.15 for s in spans)
    assert {s.text.strip() for s in spans} == {t.strip() for t in before}
    w.pdf.undo()
    assert {s.text for s in w.pdf.spans(0)} == before


def test_text_dialog_starts_as_the_text_is(w, monkeypatch):
    from PySide6.QtGui import QPixmap

    from PySide6.QtGui import QPixmap

    from pdf_editor.dialogs import TextDialog
    seen = []
    monkeypatch.setattr(TextDialog, "exec", lambda d: seen.append((d.look(), d.changed(), d.note.text())) or False)
    s = w.pdf.spans(0)[0]
    w.on_tool_action("edit", 0, {"span": s})
    from pdf_editor.document import Look
    assert seen[0][0] == Look() and seen[0][1] == {"size": None, "color": None} and "글꼴" in seen[0][2]


def test_edit_window_offers_the_whole_paragraph(qapp):
    from PySide6.QtGui import QPixmap

    from PySide6.QtGui import QPixmap

    from pdf_editor.dialogs import TextDialog
    seen = []

    def preview(text, size, color, family, bold, italic, look, whole, align):
        seen.append((text, whole, align))
        return QPixmap(10, 10), "note"
    d = TextDialog(None, "글자 수정", "둘째 줄", 11, preview=preview, slant=0.0, whole=("첫 줄 둘째 줄", 2, 4), side="center")
    assert d.is_whole() and d.values()[0] == "첫 줄 둘째 줄" and d.edit.textCursor().position() == 4
    assert not d.side.isEnabled() and d.side.itemText(0) == "자동 (가운데)"
    d.edit.setPlainText("고친 문단")
    next(
        b for b in d.findChildren(type(d.whole)) if b is not d.whole).setChecked(True)
    assert not d.is_whole() and d.values()[0] == "둘째 줄" and d.side.isEnabled()
    d.side.setCurrentIndex(3)
    d._show_preview()
    assert seen[-1] == ("둘째 줄", False, "right")
    d.whole.setChecked(True)
    assert d.values()[0] == "고친 문단"
