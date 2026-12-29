"""Files opened from the Explorer go to the window that is already open, as a new tab."""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import sys

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication


def channel() -> str:
    return "pdf-editor-" + hashlib.sha256(getpass.getuser().encode()).hexdigest()[:16]


def hand_over(files: list[str], name: str | None = None) -> bool:
    """Give the files to a running window. False if there is none."""
    sock = QLocalSocket()
    sock.connectToServer(name or channel())
    if not sock.waitForConnected(300):
        return False
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # the other window may come to the front
    sock.write(json.dumps([os.path.abspath(f) for f in files]).encode() + b"\n")
    sock.flush()
    return sock.waitForReadyRead(3000) and bytes(sock.readAll()) == b"ok"


def open_documents(name: str | None = None) -> list[dict] | None:
    """What the running window has open: path, name, page, pages, modified, current. None without a window."""
    sock = QLocalSocket()
    sock.connectToServer(name or channel())
    if not sock.waitForConnected(300):
        return None
    sock.write(b'{"ask": "documents"}\n')
    sock.flush()
    data = b""
    while not data.endswith(b"\n") and sock.waitForReadyRead(3000):
        data += bytes(sock.readAll())
    try:
        found = json.loads(data)
    except ValueError:
        return None
    return found if isinstance(found, list) else None


def running(name: str | None = None) -> bool:
    sock = QLocalSocket()
    sock.connectToServer(name or channel())
    return sock.waitForConnected(300)


def wait_until_closed(ask, name: str | None = None) -> bool:
    """For the installer: files in use cannot be replaced. ``ask()`` is False to give up."""
    while running(name):
        if not ask():
            return False
    return True


class Receiver(QObject):
    received = Signal(list)

    def __init__(self, parent=None, name: str | None = None):
        super().__init__(parent)
        self.waiting: list[str] = []
        self.documents = lambda: []  # set by the window: what is open, for open_documents()
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._connected)
        self.server.listen(name or channel())
        self.timer = QTimer(self)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self._deliver)

    def _connected(self):
        while sock := self.server.nextPendingConnection():
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(sock.deleteLater)
            if sock.canReadLine():
                self._read(sock)

    def _read(self, sock):
        if not sock.canReadLine():
            return
        try:
            files = json.loads(bytes(sock.readLine()))
        except ValueError:
            return
        if isinstance(files, dict):  # a question, not files
            answer = self.documents() if files.get("ask") == "documents" else None
            sock.write(json.dumps(answer).encode() + b"\n")
            sock.flush()
            return
        self.waiting += [f for f in files if isinstance(f, str)]
        sock.write(b"ok")
        sock.flush()
        self.timer.start()

    def _deliver(self):
        # not while a dialog works on the current document
        if QApplication.activeModalWidget() is None and QApplication.activePopupWidget() is None:
            self.timer.stop()
            files, self.waiting = self.waiting, []
            self.received.emit(files)


def _ask() -> bool:
    import ctypes
    text = "준PDF가 열려 있습니다.\n\n하던 작업을 저장하고 준PDF 창을 닫은 뒤 [다시 시도]를 누르세요."
    return ctypes.windll.user32.MessageBoxW(None, text, "준PDF 설치", 0x5 | 0x30 | 0x10000 | 0x40000) == 4  # retry


if __name__ == "__main__":  # called by the installer before it changes files
    sys.exit(0 if wait_until_closed(_ask) else 1)
