"""Copies of unsaved work, so that it is not lost if the program or the PC stops.

Every running window has a folder of its own with a lock in it. A folder whose lock is
free belongs to a window that did not close as it should."""

from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QLockFile

from .document import PdfDocument

EVERY = 30  # seconds between two looks for changes


def base() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "JunPDF" / "recovery"


def _lock(folder: Path) -> QLockFile | None:
    lock = QLockFile(str(folder / "lock"))
    lock.setStaleLockTime(0)  # only free once its program is gone, however old it is
    return lock if lock.tryLock(0) else None


@dataclass
class Lost:
    """Work left behind by a window that did not close."""
    file: Path
    path: Path | None  # where the document was opened from or saved
    name: str
    when: float
    stamp: tuple | None  # state of the file at ``path`` when it was opened


class Keeper:
    """Keeps copies of the changed documents of one window."""

    def __init__(self, folder: Path | None = None):
        self.root = folder or base()
        self.folder = self.root / uuid.uuid4().hex
        self.folder.mkdir(parents=True)
        self.lock = _lock(self.folder)
        self.kept: dict[int, tuple[str, int]] = {}  # document -> its file, the state it holds

    def keep(self, pdf: PdfDocument, name: str) -> bool:
        """Copy the document if it changed since the last copy. True if a copy was written."""
        if pdf.doc is None or not pdf.modified:
            self.forget(pdf)
            return False
        stem, state = self.kept.get(id(pdf), (uuid.uuid4().hex, -1))
        if state == pdf.revision:
            return False
        about = {"path": str(pdf.path) if pdf.path else None, "name": name, "when": time.time(), "stamp": pdf.stamp}
        # passwords stay on: the copy must not be easier to open than the document
        for end, data in ((".pdf", pdf.copy_bytes()), (".json", json.dumps(about).encode())):
            new = self.folder / f"{stem}.new"
            new.write_bytes(data)
            os.replace(new, self.folder / (stem + end))
        self.kept[id(pdf)] = stem, pdf.revision
        return True

    def forget(self, pdf: PdfDocument) -> None:
        """The document was saved or given up."""
        if entry := self.kept.pop(id(pdf), None):
            drop(self.folder / f"{entry[0]}.pdf")

    def close(self) -> None:
        if self.lock:
            self.lock.unlock()
        self.lock = None
        shutil.rmtree(self.folder, ignore_errors=True)

    def lost(self) -> list[Lost]:
        """What other windows left behind, newest first."""
        out = []
        for folder in self.root.iterdir():
            if folder == self.folder or not folder.is_dir():
                continue
            lock = _lock(folder)
            if lock is None:  # still open
                continue
            found = []
            for f in folder.glob("*.json"):
                try:
                    d = json.loads(f.read_bytes())
                    file = f.with_suffix(".pdf")
                    if file.stat().st_size:
                        found.append(Lost(file, Path(d["path"]) if d["path"] else None, d["name"], d["when"],
                                          tuple(d["stamp"]) if d["stamp"] else None))
                except (OSError, ValueError, KeyError, TypeError):
                    continue
            lock.unlock()
            if not found and not any(folder.glob("*.pdf")):
                shutil.rmtree(folder, ignore_errors=True)
            out += found
        return sorted(out, key=lambda x: -x.when)


def drop(file: Path) -> None:
    """Delete a copy, and its folder if that was the last one of a window that is gone."""
    for f in (file, file.with_suffix(".json")):
        f.unlink(missing_ok=True)
