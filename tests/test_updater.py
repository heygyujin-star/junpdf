"""Finding a newer JunPDF, fetching it and handing it to Windows. GitHub is played."""

import hashlib
import io
import os
import subprocess
import sys
import time
import tomllib
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

import pdf_editor
from pdf_editor import app as appmod
from pdf_editor import updater

ROOT = Path(__file__).resolve().parents[1]
DATA = b"installer " * 50_000
URL = f"https://github.com/{updater.REPO}/releases/download/v9.0.0/JunPDF-9.0.0.msi"


def told(version="9.0.0", url=URL, data=DATA, **more):
    return {"tag_name": "v" + version, "body": "notes", **more, "assets": [
        {"name": "notes.txt", "browser_download_url": url + ".txt", "size": 3},
        {"name": f"JunPDF-{version}.msi", "browser_download_url": url, "size": len(data),
         "digest": "sha256:" + hashlib.sha256(data).hexdigest()}]}


class Answer(io.BytesIO):
    def __init__(self, data, url="https://release-assets.githubusercontent.com/x"):
        super().__init__(data)
        self.url, self.headers = url, {"Content-Length": str(len(data))}


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "로컬 폴더"))
    return tmp_path


def test_the_version_is_written_once():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert pdf_editor.__version__ == project["version"]


def test_which_version_is_newer():
    assert updater.newer("0.10.0", "0.9.9") and updater.newer("1.0", "0.4.2") and updater.newer("0.4.2.1", "0.4.2")
    assert not updater.newer("0.4.2", "0.4.2") and not updater.newer("0.4.1", "0.4.2") and not updater.newer("", "0.1")


def test_only_an_installer_of_our_own_releases_counts():
    found = updater.read(told())
    assert (found.version, found.url, found.size, found.notes) == ("9.0.0", URL, len(DATA), "notes")
    assert found.sha256 == hashlib.sha256(DATA).hexdigest()
    assert updater.read(told(url="https://github.com/someone/else/releases/download/v9/JunPDF.msi")) is None
    assert updater.read(told(url="http://example.com/JunPDF.msi")) is None
    assert updater.read(told(draft=True)) is None and updater.read(told(prerelease=True)) is None
    assert updater.read({"tag_name": "v9", "assets": []}) is None and updater.read({}) is None


def test_fetching_checks_what_arrived(place, monkeypatch):
    release = updater.read(told())
    asked, steps = [], []
    monkeypatch.setattr(updater, "_get", lambda url: asked.append(url) or Answer(DATA))
    (updater.folder()).mkdir(parents=True)
    (updater.folder() / "JunPDF-1.0.0.msi").write_bytes(b"old")
    path = updater.fetch(release, lambda done, whole: steps.append((done, whole)))
    assert path.read_bytes() == DATA and path.name == "JunPDF-9.0.0.msi" and asked == [URL]
    assert steps[-1] == (len(DATA), len(DATA)) and [p.name for p in updater.folder().iterdir()] == [path.name]
    assert updater.fetch(release) == path and asked == [URL]  # kept: not fetched twice

    path.unlink()
    monkeypatch.setattr(updater, "_get", lambda url: Answer(DATA[:-1] + b"!"))
    with pytest.raises(OSError):
        updater.fetch(release)
    monkeypatch.setattr(updater, "_get", lambda url: Answer(DATA, "https://elsewhere.example/x"))
    with pytest.raises(OSError):
        updater.fetch(release)
    assert list(updater.folder().iterdir()) == []
    monkeypatch.setattr(updater, "_get", lambda url: Answer(DATA))
    assert updater.fetch(release, stopped=lambda: True) is None and list(updater.folder().iterdir()) == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_the_installer_runs_first_and_then_the_program(tmp_path):
    msi = tmp_path / "새 폴더 (1)" / "JunPDF-9.0.0.msi"
    msi.parent.mkdir()
    note = tmp_path / "note.py"
    note.write_text("import sys, time, pathlib\nout = pathlib.Path(sys.argv[1])\ntime.sleep(float(sys.argv[2]))\n"
                    "out.write_text('|'.join(sys.argv[3:]) + '|' + str(time.time()), encoding='utf-8')\n", encoding="utf-8")
    first, second = tmp_path / "first.txt", tmp_path / "second.txt"
    cmd = updater.command(msi, [sys.executable, str(note), str(second), "0", "-P"])
    at = cmd.index("msiexec")
    assert cmd[at:at + 4] == ["msiexec", "/i", str(msi), "/passive"]
    cmd[at:at + 2] = [sys.executable, str(note), str(first), "1"]  # stands in for the installer
    subprocess.run(cmd, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL)
    for _ in range(100):
        if second.exists():
            break
        time.sleep(0.1)
    one, two = first.read_text(encoding="utf-8").split("|"), second.read_text(encoding="utf-8").split("|")
    assert one[:3] == [str(msi), "/passive", "/norestart"] and two[0] == "-P"
    assert float(two[-1]) > float(one[-1])  # waited for the installer


@pytest.fixture
def win(place, monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(appmod, "QSettings", lambda *a: QSettings(str(place / "s.ini"), QSettings.Format.IniFormat))
    w = appmod.MainWindow()
    said = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: said.append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: said.append(a[2]))
    w.said = said
    yield w
    w.updates.stop()
    w.close()


def wait(bar):
    for _ in range(200):
        QApplication.processEvents()
        if bar.work is None:
            return
        time.sleep(0.02)
    raise AssertionError("still working")


def test_the_window_tells_of_a_newer_version(win, monkeypatch):
    bar = win.updates
    assert bar.isHidden() and updater.due(win.settings)
    monkeypatch.setattr(updater, "latest", lambda: updater.read(told(pdf_editor.__version__)))
    bar.check_if_due()
    wait(bar)
    assert bar.isHidden() and win.said == [] and not updater.due(win.settings)  # nothing new: nothing said
    bar.check_if_due()
    assert bar.work is None  # asked once a day
    bar.check()
    wait(bar)
    assert "가장 새 버전" in win.said.pop() and bar.isHidden()

    monkeypatch.setattr(updater, "latest", lambda: updater.read(told()))
    bar.check(quiet=True)
    wait(bar)
    assert not bar.isHidden() and "9.0.0" in bar.label.text() and pdf_editor.__version__ in bar.label.text()
    bar.later.click()
    assert bar.isHidden()


def test_no_network_is_no_news(win, monkeypatch):
    def away():
        raise OSError("no route")
    monkeypatch.setattr(updater, "latest", away)
    win.updates.check(quiet=True)
    wait(win.updates)
    assert win.said == [] and win.updates.isHidden() and updater.due(win.settings)  # asks again next time
    win.updates.check()
    wait(win.updates)
    assert "확인하지 못했습니다" in win.said[0]


def test_update_fetches_and_installs_after_the_window_closed(win, monkeypatch):
    bar = win.updates
    monkeypatch.setattr(updater, "latest", lambda: updater.read(told()))
    monkeypatch.setattr(updater, "installed", lambda: True)
    monkeypatch.setattr(updater, "_get", lambda url: Answer(DATA))
    started = []
    monkeypatch.setattr(updater, "install", lambda path: started.append((path, win.isVisible())))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda self: self.buttons()[0])  # "설치"
    win.show()
    bar.check(quiet=True)
    wait(bar)
    bar.go.click()
    wait(bar)
    assert started == [(updater.folder() / "JunPDF-9.0.0.msi", False)] and started[0][0].read_bytes() == DATA


def test_a_failed_fetch_leaves_the_offer(win, monkeypatch):
    bar = win.updates
    monkeypatch.setattr(updater, "latest", lambda: updater.read(told()))
    monkeypatch.setattr(updater, "installed", lambda: True)
    monkeypatch.setattr(updater, "_get", lambda url: Answer(b"something else"))
    monkeypatch.setattr(updater, "install", lambda path: pytest.fail("must not install"))
    bar.check(quiet=True)
    wait(bar)
    bar.go.click()
    wait(bar)
    assert "받지 못했습니다" in win.said[0] and bar.go.isEnabled() and not bar.isHidden()
    assert list(updater.folder().iterdir()) == []
