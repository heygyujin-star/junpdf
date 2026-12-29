"""Lets the Claude apps on this computer use the program: the person connects each one here."""

from __future__ import annotations

import json
import shutil
import subprocess

from PySide6.QtWidgets import QDialog, QGridLayout, QLabel, QPushButton, QVBoxLayout

from . import claude_link
from .common import APP_NAME

ABOUT = ("연결하면 클로드에서 “이 PDF 요약해 줘”, “3쪽 날짜를 고쳐 줘”, “표를 엑셀로 뽑아 줘”처럼 말할 때 "
         "클로드가 준PDF의 기능을 씁니다. 클로드가 고친 문서는 원본 옆에 ‘(수정)’이 붙은 새 파일로 저장되고 "
         "원본은 그대로 남습니다.\n\n클로드가 읽은 문서 내용은 클로드를 거쳐 Anthropic 서버로 전송됩니다.")
AFTER = "클로드를 완전히 끈 뒤(작업 표시줄 오른쪽 아이콘에서 종료) 다시 켜면 적용됩니다."


def _claude(*args: str) -> None:
    """Claude Code keeps its own settings: they are changed with its command, as its makers say to."""
    exe = shutil.which("claude")
    if not exe:
        raise claude_link.LinkError("클로드 코드(claude 명령)를 찾지 못했습니다.")
    done = subprocess.run([exe, "mcp", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode:
        raise claude_link.LinkError((done.stderr or done.stdout).strip() or "클로드 코드가 받아 주지 않았습니다.")


def connect(target) -> None:
    if target.kind == claude_link.CODE:
        if target.connected:
            _claude("remove", "-s", "user", claude_link.KEY)
        _claude("add-json", "-s", "user", claude_link.KEY, json.dumps(claude_link.entry(claude_link.CODE)))
    else:
        claude_link.connect(target)


def disconnect(target) -> None:
    if target.kind == claude_link.CODE:
        _claude("remove", "-s", "user", claude_link.KEY)
    else:
        claude_link.disconnect(target)


class LinkDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"클로드 앱에 {APP_NAME} 연결")
        self.setMinimumWidth(460)
        v = QVBoxLayout(self)
        v.setSpacing(12)
        about = QLabel(ABOUT)
        about.setWordWrap(True)
        v.addWidget(about)
        self.grid = QGridLayout()
        self.grid.setColumnStretch(1, 1)
        v.addLayout(self.grid)
        self.told = QLabel("")
        self.told.setObjectName("hint")
        self.told.setWordWrap(True)
        v.addWidget(self.told)
        close = QPushButton("닫기")
        close.clicked.connect(self.accept)
        v.addWidget(close, 0)
        self.fill()

    def fill(self) -> None:
        while self.grid.count():
            self.grid.takeAt(0).widget().deleteLater()
        for row, t in enumerate(claude_link.targets()):
            name = QLabel(t.name)
            name.setObjectName("cardName")
            state = QLabel("연결됨" if t.connected else "연결 안 됨" if t.installed else "이 PC에 없음")
            state.setObjectName("hint")
            b = QPushButton("연결 끊기" if t.connected else "연결")
            if not t.connected:
                b.setObjectName("primary")
            b.setEnabled(t.installed or t.connected)
            b.clicked.connect(lambda _=False, t=t: self.change(t))
            for col, w in enumerate((name, state, b)):
                self.grid.addWidget(w, row, col)

    def change(self, target) -> None:
        try:
            (disconnect if target.connected else connect)(target)
        except (claude_link.LinkError, OSError, subprocess.SubprocessError) as ex:
            self.told.setText(str(ex))
        else:
            self.told.setText("연결을 끊었습니다. " + AFTER if target.connected else "연결했습니다. " + AFTER)
        self.fill()
