"""The strip under the tabs that tells of a newer JunPDF and brings it in."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton

from . import __version__, updater


class UpdateBar(QFrame):
    def __init__(self, window):
        super().__init__(window)
        self.window_, self.settings = window, window.settings
        self.release: updater.Release | None = None
        self.work = None      # the thread that asks or fetches
        self.quiet = True     # asked by the program itself: says nothing unless there is news
        self.setObjectName("updateBar")
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 6, 12, 6)
        self.label = QLabel("")
        self.go = QPushButton("업데이트")
        self.go.setObjectName("primary")
        self.later = QPushButton("나중에")
        h.addWidget(self.label, 1)
        h.addWidget(self.go)
        h.addWidget(self.later)
        self.go.clicked.connect(self._go)
        self.later.clicked.connect(self._later)
        self.hide()

    # ---------------------------------------------------------------- asking
    def check_if_due(self):
        if updater.due(self.settings):
            self.check(quiet=True)

    def check(self, quiet: bool = False):
        if self.work is not None:
            if not quiet:
                self.show()
            return
        self.quiet = quiet
        self.work = updater.Check(self)
        self.work.found.connect(self._found)
        self.work.failed.connect(self._failed)
        self.work.finished.connect(self._rest)
        self.work.start()

    def _rest(self):
        self.work = None

    def _found(self, release):
        self.settings.setValue("update/checked", date.today().isoformat())
        if release is not None and updater.newer(release.version):
            self.release = release
            self._offer()
        elif not self.quiet:
            QMessageBox.information(self.window_, "업데이트", f"지금 쓰는 준PDF {__version__}이 가장 새 버전입니다.")

    def _failed(self, text: str):
        if not self.quiet:
            QMessageBox.warning(self.window_, "업데이트", text)

    def _offer(self):
        self.label.setText(f"준PDF {self.release.version}이 나왔습니다. (지금 {__version__})")
        self.go.setText("업데이트")
        self.go.setEnabled(True)
        self.later.setText("나중에")
        self.show()

    # ---------------------------------------------------------------- fetching
    def _go(self):
        if not updater.installed():  # run from the source: there is nothing an installer could replace
            QDesktopServices.openUrl(QUrl(updater.PAGE))
            return
        self.go.setEnabled(False)
        self.later.setText("취소")
        self.label.setText(f"준PDF {self.release.version}을 받는 중…")
        self.work = updater.Fetch(self.release, self)
        self.work.progress.connect(self._progress)
        self.work.done.connect(self._fetched)
        self.work.failed.connect(self._fetch_failed)
        self.work.finished.connect(self._rest)
        self.work.start()

    def _progress(self, done: int, whole: int):
        part = f"{done * 100 // whole}%" if whole else f"{done // 1_000_000}MB"
        self.label.setText(f"준PDF {self.release.version}을 받는 중… {part}")

    def _later(self):
        if isinstance(self.work, updater.Fetch):
            self.work.requestInterruption()
            return
        self.hide()

    def _fetch_failed(self, text: str):
        self._offer()
        QMessageBox.warning(self.window_, "업데이트", text)

    def _fetched(self, path):
        self._offer()
        if path is None:  # stopped
            return
        asked = QMessageBox(QMessageBox.Icon.Question, "업데이트",
                            f"준PDF {self.release.version}을 받았습니다. 지금 설치할까요?", parent=self.window_)
        asked.setInformativeText("준PDF를 닫고 설치합니다. Windows가 허용할지 물으면 ‘예’를 누르세요.\n"
                                 "설치가 끝나면 준PDF가 다시 열립니다.")
        yes = asked.addButton("설치", QMessageBox.ButtonRole.AcceptRole)
        asked.addButton("나중에", QMessageBox.ButtonRole.RejectRole)
        asked.exec()
        if asked.clickedButton() is yes:
            self.install(path)

    def install(self, path):
        if self.window_.close():  # asks about what is not saved; staying open is an answer too
            updater.install(path)

    def stop(self):
        if self.work is not None:
            self.work.requestInterruption()
            self.work.wait(3000)
