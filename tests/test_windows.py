"""Registration with Windows (in a place of its own in the registry) and passing files on."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import subprocess
import sys
import uuid

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from pdf_editor import assoc, single

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows only")


@pytest.fixture
def base():
    import winreg as reg
    path = rf"Software\PdfEditorTest-{uuid.uuid4().hex}"
    reg.CreateKey(reg.HKEY_CURRENT_USER, path).Close()
    yield path

    def drop(p):
        with reg.OpenKey(reg.HKEY_CURRENT_USER, p) as k:
            names = [reg.EnumKey(k, i) for i in range(reg.QueryInfoKey(k)[0])]
        for n in names:
            drop(rf"{p}\{n}")
        reg.DeleteKey(reg.HKEY_CURRENT_USER, p)
    drop(path)


def test_register_and_take_back(base):
    import winreg as reg
    other = rf"{base}\Classes\.pdf\OpenWithProgids"
    with reg.CreateKey(reg.HKEY_CURRENT_USER, other) as k:
        reg.SetValueEx(k, "Other.App", 0, reg.REG_SZ, "")
    assert not assoc.registered(base)
    assoc.register(base)
    assoc.register(base)
    assert assoc.registered(base)
    with reg.OpenKey(reg.HKEY_CURRENT_USER, rf"{base}\RegisteredApplications") as k:
        cap = reg.QueryValueEx(k, "준PDF")[0]
    with reg.OpenKey(reg.HKEY_CURRENT_USER, rf"{cap}\FileAssociations") as k:
        assert reg.QueryValueEx(k, ".pdf")[0] == assoc.PROG_ID
    assoc.unregister(base)
    assoc.unregister(base)
    assert not assoc.registered(base)
    with reg.OpenKey(reg.HKEY_CURRENT_USER, other) as k:
        assert reg.QueryInfoKey(k)[1] == 1 and reg.QueryValueEx(k, "Other.App")
    with pytest.raises(OSError):
        reg.OpenKey(reg.HKEY_CURRENT_USER, rf"{base}\Classes\{assoc.PROG_ID}")


def test_command_ignores_code_beside_the_document(tmp_path):
    (tmp_path / "json.py").write_text("raise SystemExit('loaded from the document folder')")
    exe, *args = assoc.command().replace('"', "").replace(" %1", "").replace("pythonw.exe", "python.exe").split(" -", 1)
    assert args[0] == "P -m pdf_editor"
    out = subprocess.run([sys.executable, "-P", "-c", "import pdf_editor.single"], cwd=tmp_path,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr


def test_files_go_to_the_open_window(tmp_path):
    app = QApplication.instance() or QApplication([])
    name = f"pdf-editor-test-{uuid.uuid4().hex}"
    assert not single.hand_over(["a.pdf"], name)  # nobody there
    got = []
    r = single.Receiver(name=name)
    r.received.connect(got.append)
    dlg = QDialog()
    dlg.setModal(True)
    dlg.show()
    p = subprocess.Popen([sys.executable, "-c", "import sys; from PySide6.QtCore import QCoreApplication as A;"
                          "a=A([]); from pdf_editor import single;"
                          "sys.exit(not single.hand_over(sys.argv[2:], sys.argv[1]))", name, "한글 이름.pdf"],
                         cwd=tmp_path)
    for _ in range(200):
        QTest.qWait(50)
        if p.poll() is not None:
            break
    assert p.returncode == 0
    QTest.qWait(500)
    assert not got  # a dialog is open
    dlg.close()
    QTest.qWait(500)
    assert got == [[str(tmp_path / "한글 이름.pdf")]]
    r.server.close()
    app.processEvents()


def test_register_replaces_the_old_names(base):
    import winreg as reg
    path = rf"{base}\RegisteredApplications"
    with reg.CreateKey(reg.HKEY_CURRENT_USER, path) as k:
        for old in assoc.OLD_NAMES:
            reg.SetValueEx(k, old, 0, reg.REG_SZ, "x")
    assoc.register(base)
    with reg.OpenKey(reg.HKEY_CURRENT_USER, path) as k:
        assert reg.QueryInfoKey(k)[1] == 1 and reg.QueryValueEx(k, "준PDF")


def test_installer_waits_until_the_window_is_closed():
    app = QApplication.instance() or QApplication([])
    name = f"pdf-editor-test-{uuid.uuid4().hex}"
    assert single.wait_until_closed(lambda: pytest.fail("nothing is open"), name)
    r = single.Receiver(name=name)
    asked = []
    assert not single.wait_until_closed(lambda: asked.append(1), name)  # gives up
    assert single.wait_until_closed(lambda: (asked.append(1), r.server.close()), name)
    assert len(asked) == 2
    app.processEvents()


def test_registered_by_the_installer(base, monkeypatch):
    import winreg as reg
    assert not assoc.by_installer(base)
    monkeypatch.setattr(assoc, "_registered_in", lambda root, b: root == reg.HKEY_LOCAL_MACHINE)
    assert assoc.registered(base) and assoc.by_installer(base)
