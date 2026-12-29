"""Finds a newer JunPDF, fetches its installer and starts it.

Releases are kept on GitHub. Only the address of the releases is asked for; nothing about the
person or the documents is sent. The installer is checked against the size and the SHA-256
GitHub tells before it is started."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from . import __version__

REPO = "heygyujin-star/junpdf"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE = f"https://github.com/{REPO}/releases/latest"
FROM = ("https://github.com/", "https://objects.githubusercontent.com/", "https://release-assets.githubusercontent.com/")
TIMEOUT = 20


@dataclass
class Release:
    version: str
    url: str
    size: int
    sha256: str  # "" if GitHub told none
    notes: str


def numbers(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version))


def newer(found: str, mine: str = __version__) -> bool:
    return numbers(found) > numbers(mine)


def installed() -> bool:
    """Whether this runs from an installed copy, which an installer can replace."""
    return Path(sys.executable).name.lower() == "junpdf.exe"


def _get(url: str):
    ask = urllib.request.Request(url, headers={"User-Agent": "JunPDF", "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(ask, timeout=TIMEOUT)


def read(told: dict) -> Release | None:
    """The installer of a release, as GitHub describes it."""
    version = str(told.get("tag_name") or "").lstrip("vV")
    if not numbers(version) or told.get("draft") or told.get("prerelease"):
        return None
    for asset in told.get("assets") or []:
        name, url = str(asset.get("name") or ""), str(asset.get("browser_download_url") or "")
        if name.lower().endswith(".msi") and url.startswith(f"https://github.com/{REPO}/"):
            digest = str(asset.get("digest") or "")
            return Release(version, url, int(asset.get("size") or 0),
                           digest[7:].lower() if digest.startswith("sha256:") else "", str(told.get("body") or "").strip())
    return None


def latest() -> Release | None:
    with _get(LATEST) as answer:
        return read(json.load(answer))


def folder() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "JunPDF" / "updates"


def checked(path: Path, release: Release) -> bool:
    if not path.is_file() or (release.size and path.stat().st_size != release.size):
        return False
    if not release.sha256:
        return True
    found = hashlib.sha256()
    with path.open("rb") as file:
        while part := file.read(1 << 20):
            found.update(part)
    return found.hexdigest() == release.sha256


def fetch(release: Release, progress=lambda done, whole: None, stopped=lambda: False) -> Path | None:
    """The installer of the release, on this computer and checked. None when stopped."""
    target = folder() / f"JunPDF-{release.version}.msi"
    if checked(target, release):
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    for old in target.parent.glob("*"):  # what earlier updates left
        try:
            old.unlink()
        except OSError:
            pass
    part = target.with_suffix(".part")
    with _get(release.url) as answer:
        if not answer.url.startswith(FROM):
            raise OSError("the installer comes from an unexpected place")
        whole, done = release.size or int(answer.headers.get("Content-Length") or 0), 0
        with part.open("wb") as file:
            while not stopped() and (piece := answer.read(1 << 18)):
                file.write(piece)
                done += len(piece)
                progress(done, whole)
    if stopped():
        part.unlink(missing_ok=True)
        return None
    if not checked(part, release):
        part.unlink(missing_ok=True)
        raise OSError("the installer that arrived is not the one that was published")
    part.replace(target)
    return target


def command(msi: Path, program: list[str]) -> list[str]:
    """Installs over this copy, asking only for the approval of Windows, then opens the program again."""
    # the pause lets the closing window go; the program is opened again whatever the installer did
    return ["cmd", "/c", "ping", "-n", "3", "127.0.0.1", "&", "start", "/wait", "", "msiexec", "/i", str(msi),
            "/passive", "/norestart", "&", "start", "", *program]


def install(msi: Path) -> None:
    """Call when the window is about to close: the installer waits until it has."""
    quiet = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(command(msi, [sys.executable, "-P", "-m", "pdf_editor"]), cwd=str(msi.parent), creationflags=quiet,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)


def due(settings) -> bool:
    return settings.value("update/checked", "") != date.today().isoformat()


def problem(error: Exception) -> str:
    return "새 버전을 확인하지 못했습니다. 인터넷 연결을 확인한 뒤 다시 해 보세요.\n\n" + str(error)[:200]


class Check(QThread):
    found = Signal(object)   # Release or None
    failed = Signal(str)

    def run(self):
        try:
            self.found.emit(latest())
        except Exception as e:  # no network, GitHub away: never a reason to disturb
            self.failed.emit(problem(e))


class Fetch(QThread):
    progress = Signal(int, int)
    done = Signal(object)    # Path, or None when stopped
    failed = Signal(str)

    def __init__(self, release: Release, parent=None):
        super().__init__(parent)
        self.release = release

    def run(self):
        try:
            self.done.emit(fetch(self.release, self.progress.emit, self.isInterruptionRequested))
        except Exception as e:
            self.failed.emit("새 버전을 받지 못했습니다. 잠시 뒤에 다시 해 보세요.\n\n" + str(e)[:200])
