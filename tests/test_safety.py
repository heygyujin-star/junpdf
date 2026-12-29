"""Nothing the user or another program made is lost or loosened without a word."""

import os
import shutil

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox

from pdf_editor import app as appmod
from pdf_editor import recovery
from pdf_editor.document import PdfDocument

PRINT = pymupdf.PDF_PERM_PRINT


def plain(path, text="hello", **kw):
    d = pymupdf.open()
    d.new_page().insert_text((72, 80), text)
    d.save(path, **kw)
    return path


def limited(path, user=""):
    return plain(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="boss", user_pw=user, permissions=PRINT)


def signed(path):
    d = pymupdf.open()
    page = d.new_page()
    w = pymupdf.Widget()
    w.field_type, w.field_name, w.rect = pymupdf.PDF_WIDGET_TYPE_SIGNATURE, "s", pymupdf.Rect(72, 100, 200, 140)
    page.add_widget(w)
    v = d.get_new_xref()
    d.update_object(v, "<</Type/Sig/Filter/Adobe.PPKLite/SubFilter/adbe.pkcs7.detached/ByteRange[0 1 2 3]/Contents<00>>>")
    d.xref_set_key(next(page.widgets()).xref, "V", f"{v} 0 R")
    d.save(path)
    return path


# ---------------------------------------------------------------------- limits
@pytest.mark.parametrize("user", ["", "me"])
def test_limits_stay_through_edit_undo_and_save(tmp_path, user):
    d = PdfDocument()
    d.open(limited(tmp_path / "a.pdf", user), user or None)
    assert d.locked and d.is_protected()
    d.add_text(0, pymupdf.Point(72, 200), "more", 12)
    d.add_text(0, pymupdf.Point(72, 300), "gone", 12)
    d.undo()
    d.save(tmp_path / "b.pdf")
    e = pymupdf.open(tmp_path / "b.pdf")
    assert bool(e.needs_pass) == bool(user)
    if user:
        assert e.authenticate(user) == 2
    assert e.permissions == pymupdf.open(tmp_path / "a.pdf").permissions if not user else e.permissions & PRINT
    assert "more" in e[0].get_text() and "gone" not in e[0].get_text()
    assert pymupdf.open(tmp_path / "b.pdf").authenticate("boss") & 4


def test_limits_come_off_only_with_the_edit_password(tmp_path):
    d = PdfDocument()
    d.open(limited(tmp_path / "a.pdf"))
    assert not d.unlock("wrong") and not d.unlock("") and d.locked
    assert d.unlock("boss") and not d.locked
    d.protect("", "")
    d.save()
    assert not pymupdf.open(tmp_path / "a.pdf").metadata["encryption"]


def test_opened_with_the_edit_password(tmp_path):
    d = PdfDocument()
    d.open(limited(tmp_path / "a.pdf", "me"), "boss")
    assert not d.locked
    d.save()
    e = pymupdf.open(tmp_path / "a.pdf")
    assert e.authenticate("me") == 2


# ---------------------------------------------------------------------- the window
@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(appmod, "QSettings",
                        lambda *a: QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    made = []

    def make(answers=()):
        w = appmod.MainWindow()
        w.asked, w.answers = [], list(answers)

        def ask(text, buttons):
            w.asked.append(text)
            return buttons.index(w.answers.pop(0))

        def fail(ex):
            raise ex
        w.ask, w.error = ask, fail
        w.show()
        made.append(w)
        return w
    yield make
    for w in made:
        for t in w.tabs:
            t.pdf.modified = False
        w.close()


def change(w):
    w.pdf.add_text(0, pymupdf.Point(72, 300), "mine", 12)


def test_file_changed_by_another_program(window, tmp_path, monkeypatch):
    f = plain(tmp_path / "a.pdf")
    w = window(["취소", "다른 이름으로 저장", "그대로 덮어쓰기"])
    w.open_file(str(f))
    change(w)
    assert w.save() and not w.asked  # nobody touched it
    change(w)
    theirs = plain(tmp_path / "b.pdf", "theirs, and longer").read_bytes()
    f.write_bytes(theirs)
    assert not w.save() and w.pdf.modified and f.read_bytes() == theirs
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "c.pdf"), ""))
    assert w.save() and f.read_bytes() == theirs and "mine" in pymupdf.open(tmp_path / "c.pdf")[0].get_text()
    change(w)
    shutil.copy(tmp_path / "b.pdf", tmp_path / "c.pdf")
    assert w.save() and "mine" in pymupdf.open(tmp_path / "c.pdf")[0].get_text()
    assert len(w.asked) == 3
    change(w)
    assert w.save() and len(w.asked) == 3


def test_signed_file_is_not_broken_unasked(window, tmp_path):
    f = signed(tmp_path / "a.pdf")
    before = f.read_bytes()
    w = window(["취소", "취소", "그대로 덮어쓰기"])
    w.open_file(str(f))
    assert w.pdf.signed and "서명" in w.statusBar().currentMessage()
    change(w)
    assert not w.save() and not w.save_as() and f.read_bytes() == before
    assert w.save() and w.asked == [appmod.SIGNED] * 3
    plain(tmp_path / "b.pdf")
    w.open_file(str(tmp_path / "b.pdf"))
    assert not w.pdf.signed


def test_lifting_limits_asks_for_the_password(window, tmp_path, monkeypatch):
    w = window()
    w.open_file(str(limited(tmp_path / "a.pdf")))
    assert "제한" in w.statusBar().currentMessage()
    said = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said.append(a[2]))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("no", True))
    w.unprotect()
    assert said and w.pdf.is_protected()
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("boss", True))
    w.unprotect()
    assert not w.pdf.is_protected()


# ---------------------------------------------------------------------- recovery
def crash(w):
    """The program is gone: nothing is cleaned up, only Windows frees the lock."""
    w._keep_timer.stop()
    w.keeper.lock.unlock()
    w.keeper = None


def test_lost_work_comes_back(window, tmp_path):
    store, f = tmp_path / "r", plain(tmp_path / "a.pdf")
    w = window()
    w.start_keeping(store)
    w.open_file(str(f))
    w.keep_copies()
    assert not list(store.glob("*/*.pdf"))  # nothing changed yet
    change(w)
    w.new_file()
    w.keep_copies()
    assert len(list(store.glob("*/*.pdf"))) == 2
    other = window()
    other.start_keeping(store)  # the first window still runs
    assert not other.asked
    crash(w)
    late = window(["되살리기"])
    late.start_keeping(store)
    assert "a.pdf" in late.asked[0] and len(late.tabs) == 2
    t = next(t for t in late.tabs if t.pdf.path)
    assert t.pdf.path == f and t.pdf.modified and "mine" in t.pdf.doc[0].get_text()
    assert "mine" not in pymupdf.open(f)[0].get_text()
    assert len(list(store.glob("*/*.pdf"))) == 2  # the copies are now those of the new window
    late.tab_bar.setCurrentIndex(late.tabs.index(t) + 1)
    assert late.save() and "mine" in pymupdf.open(f)[0].get_text() and len(late.asked) == 1
    for t in late.tabs:
        t.pdf.modified = False
    late.close()
    other.close()
    assert not list(store.glob("*/*.pdf"))


@pytest.mark.parametrize("answer,left", [("버리기", 0), ("나중에", 1)])
def test_lost_work_can_be_dropped_or_left(window, tmp_path, answer, left):
    w = window()
    w.start_keeping(tmp_path / "r")
    w.new_file()
    w.keep_copies()
    crash(w)
    late = window([answer])
    late.start_keeping(tmp_path / "r")
    assert late.asked and not late.tabs and len(list((tmp_path / "r").glob("*/*.pdf"))) == left


def test_copies_go_when_saved_or_closed(window, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Discard)
    w = window()
    w.start_keeping(tmp_path / "r")
    count = lambda: len(list((tmp_path / "r").glob("*/*.pdf")))  # noqa: E731
    w.open_file(str(plain(tmp_path / "a.pdf")))
    change(w)
    w.keep_copies()
    before = next((tmp_path / "r").glob("*/*.pdf")).stat().st_mtime_ns
    w.keep_copies()
    assert next((tmp_path / "r").glob("*/*.pdf")).stat().st_mtime_ns == before  # nothing new to write
    assert w.save() and count() == 0
    change(w)
    w.keep_copies()
    assert count() == 1
    w.close_file()
    assert count() == 0


def test_copy_of_a_protected_file_needs_its_password(window, tmp_path, monkeypatch):
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("me", True))
    w = window()
    w.start_keeping(tmp_path / "r")
    w.open_file(str(limited(tmp_path / "a.pdf", "me")))
    change(w)
    w.new_file()
    w.pdf.protect("new", "")
    w.keep_copies()
    files = list((tmp_path / "r").glob("*/*.pdf"))
    assert len(files) == 2 and all(PdfDocument.needs_password(f) for f in files)


def test_real_crash_frees_the_lock(tmp_path):
    import subprocess
    import sys
    code = ("import os,sys,pymupdf; from pathlib import Path; from pdf_editor.recovery import Keeper; "
            "from pdf_editor.document import PdfDocument; k=Keeper(Path(sys.argv[1])); d=PdfDocument(); d.new_blank(); "
            "assert k.keep(d,'x'); os._exit(3)")
    assert subprocess.run([sys.executable, "-c", code, str(tmp_path / "r")]).returncode == 3
    k = recovery.Keeper(tmp_path / "r")
    assert [x.name for x in k.lost()] == ["x"]
    k.close()
