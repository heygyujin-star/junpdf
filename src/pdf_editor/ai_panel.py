"""The panel for talking with Claude about the open document."""

from __future__ import annotations

import json
import os
import re
from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QPalette
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu, QPlainTextEdit,
                               QPushButton, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from . import assistant, claude_code, docwork
from .common import ACCENT
from .panels import small_button

WIDTH = 384
LANGUAGES = ["한국어", "영어", "일본어", "중국어"]
CHIPS = [
    ("요약", "이 문서를 요약해 줘. 핵심만 다섯 줄 안팎으로, 쪽 번호와 함께."),
    ("맞춤법", "맞춤법과 띄어쓰기, 어색한 문장을 찾아서 하나씩 고쳐 줘."),
    ("번역", None),
    ("표 뽑기", "이 문서의 표를 엑셀 파일로 저장해 줘."),
]
MORE = [
    ("검토해서 표시하기", "이 문서를 꼼꼼히 검토해서 틀렸거나 앞뒤가 안 맞거나 빠진 곳을 찾아 줘. 찾은 곳마다 형광펜을 칠하고 "
                    "왜 그런지 메모를 달아 줘."),
    ("핵심에 형광펜", "이 문서에서 꼭 봐야 할 핵심 문장에 형광펜을 칠해 줘."),
    ("개인정보 가리기", "이 문서에서 주민등록번호, 전화번호, 계좌번호, 주소 같은 개인정보를 찾아서 가려 줘."),
    ("목차(책갈피) 만들기", "이 문서의 제목들을 찾아서 책갈피(목차)를 만들어 줘."),
    ("양식 채우기", "이 문서의 양식 칸을 알려 주고, 내가 말해 주는 내용으로 채워 줘. 먼저 어떤 칸이 있는지 보여 줘."),
    ("쉬운 말로 설명", "선택한 부분(없으면 지금 보는 쪽)을 처음 보는 사람도 알 수 있게 쉬운 말로 설명해 줘."),
    ("날짜·금액·기한 정리", "이 문서에 나오는 날짜, 금액, 기한, 해야 할 일을 쪽 번호와 함께 정리해 줘."),
    ("번역본을 뒤에 붙이기", None),
    ("빈 쪽 지우기", "내용이 없는 빈 쪽을 찾아서 지워 줘."),
    ("글만 파일로 저장", "이 문서의 글을 텍스트 파일로 저장해 줘."),
]
SENT = ("물어본 내용과 문서의 글·쪽 그림이 Anthropic(클로드를 만든 회사)의 서버로 전송됩니다. "
        "주민등록번호나 계좌번호처럼 밖으로 나가면 안 되는 내용이 든 문서에는 쓰지 마세요.\n\n")
NOTICE = {
    "claude": SENT + "클로드 아이디로 로그인해서 쓰며, 쓴 만큼 클로드 요금제(Pro·Max 등)의 사용량에서 나갑니다. "
                     "따로 드는 요금은 없습니다.",
    "api": SENT + "클로드 구독과는 별개인 Anthropic Console 계정의 API 요금이 쓴 만큼 나옵니다. "
                  "쓴 금액은 이 창 아래에 어림값으로 보입니다.",
}
WAYS = [("claude", "클로드 아이디로 쓰기 (구독 사용량)"), ("api", "API 키로 쓰기 (쓴 만큼 요금)")]
LOGIN_HELP = ("‘로그인’을 누르면 브라우저가 열립니다. 평소 쓰는 클로드 아이디로 로그인하고 ‘허용’을 누르세요. "
              "함께 뜨는 검은 창은 로그인이 끝나면 저절로 닫힙니다. 아이디와 비밀번호는 준PDF를 거치지 않습니다.")
INSTALL_HELP = ("클로드 아이디로 쓰려면 이 PC에 ‘클로드 코드’(Anthropic이 만든 프로그램)가 있어야 합니다. "
                "시작 메뉴에서 PowerShell을 열어 아래 명령으로 설치한 뒤 ‘다시 확인’을 누르세요.\n\n" + claude_code.INSTALL)
KEY_HELP = ("Anthropic Console에서 만든 API 키를 붙여 넣으세요. 키는 이 PC의 Windows 자격 증명 관리자에만 "
            "보관됩니다.")
_PAGE = re.compile(r"(?<![\[\w])(\d{1,4})쪽")


def shown(text: str) -> str:
    """Page numbers in an answer become links to that page."""
    return _PAGE.sub(r"[\1쪽](page:\1)", text)


def gone(w: QWidget) -> None:
    """Take a card out of the conversation at once."""
    w.hide()
    w.setParent(None)
    w.deleteLater()


class Input(QPlainTextEdit):
    """Enter sends, Shift+Enter starts a new line."""

    sent = Signal()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.sent.emit()
            return
        super().keyPressEvent(e)


class Chat:
    """The conversation about one document."""

    def __init__(self):
        self.messages: list = []
        self.used = {"input": 0, "output": 0, "cached": 0, "again": 0}
        self.turn = None  # assistant.Turn or claude_code.CodeTurn
        self.session: str | None = None  # of Claude Code, to go on with the same talk
        self.bubble: QLabel | None = None  # the answer being written
        self.text = ""
        self.all_changes = False  # the person accepted every change of this turn
        self.box = QWidget()
        self.box.setObjectName("plainIn")
        self.lay = QVBoxLayout(self.box)
        self.lay.setContentsMargins(12, 4, 12, 8)
        self.lay.setSpacing(8)
        self.lay.addStretch(1)

    def add(self, w: QWidget) -> QWidget:
        self.lay.insertWidget(self.lay.count() - 1, w)
        return w


class AiPanel(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.chats: dict = {}
        self.chat = Chat()  # of the document shown; this one stands in while there is none
        self.pending: str | None = None  # what was asked before the notice or the key
        self.desk = claude_code.Desk(self)
        self._signed = False  # Claude Code said it holds a sign-in
        self._models = None  # the look for new models that is running
        self._poll = QTimer(self)
        self._poll.setInterval(3000)
        self._poll.timeout.connect(self._look)
        self._paint = QTimer(self)
        self._paint.setSingleShot(True)
        self._paint.setInterval(60)
        self._paint.timeout.connect(self._render)

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("plain")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.chat.box)
        v.addWidget(self.scroll, 1)

        row = QHBoxLayout()
        row.setContentsMargins(12, 4, 12, 4)
        row.setSpacing(5)
        self.chips = []
        for name, ask in CHIPS:
            b = QToolButton()
            b.setObjectName("chip")
            b.setText(name)
            b.clicked.connect(lambda _=False, a=ask: self.send(a if a else self._translation()))
            row.addWidget(b)
            self.chips.append(b)
        more = QToolButton()
        more.setObjectName("chip")
        more.setText("더 보기")
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(more)
        for name, ask in MORE:
            menu.addAction(name, lambda a=ask: self.send(a if a else self._translation(attach=True)))
        more.setMenu(menu)
        row.addWidget(more)
        self.chips.append(more)
        row.addStretch(1)
        v.addLayout(row)

        row = QHBoxLayout()
        row.setContentsMargins(12, 2, 12, 4)
        row.setSpacing(6)
        self.input = Input()
        self.input.setObjectName("aiInput")
        self.input.setPlaceholderText("이 문서에 대해 묻거나, 고칠 것을 시키세요")
        self.input.setFixedHeight(66)
        self.input.setTabChangesFocus(True)
        self.input.sent.connect(lambda: self.send())
        row.addWidget(self.input, 1)
        self.go = QPushButton("보내기")
        self.go.setObjectName("primary")
        self.go.setFixedWidth(72)
        self.go.clicked.connect(self._go_clicked)
        row.addWidget(self.go, 0, Qt.AlignmentFlag.AlignBottom)
        v.addLayout(row)
        self.foot = QLabel("")
        self.foot.setObjectName("small")
        self.foot.setContentsMargins(14, 0, 12, 8)
        v.addWidget(self.foot)

        self.new_btn = small_button("plus", "새 대화", self.new_chat, 18)
        self.set_btn = small_button("tools", "로그인 방식 · 모델 · 클로드 앱 연결", None, 18)
        self.set_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(self)
        self.menu.aboutToShow.connect(self._fill_menu)
        self.set_btn.setMenu(self.menu)
        self._intro(self.chat)
        self._sync()

    # ---------------------------------------------------------------- settings
    @property
    def model(self) -> str:
        """The family chosen. Which version that is, is found out when asking, so new releases are used."""
        return assistant.model_info(self.win.settings.value("ai/model", assistant.DEFAULT_MODEL))[0]

    def _known(self) -> dict:
        try:
            return json.loads(self.win.settings.value("ai/models", "{}"))
        except ValueError:
            return {}

    def _model_name(self) -> str:
        _, name, *_ = assistant.model_info(self.model)
        if self.way == "claude":
            return f"{name} 최신"
        return (self._known().get(self.model) or {}).get("name") or f"{name} 최신"

    def _look_for_models(self) -> None:
        """Once a day, with an API key: ask which models there are, so the newest of each family is used."""
        today = date.today().isoformat()
        if self.win.settings.value("ai/models_on", "") == today or self._models is not None:
            return
        self._models = look = assistant.Models(self)

        def found(got: dict):
            self.win.settings.setValue("ai/models", json.dumps(got))
            self.win.settings.setValue("ai/models_on", today)
            self._sync()
        look.found.connect(found)
        look.finished.connect(lambda: setattr(self, "_models", None))
        look.start()

    @property
    def way(self) -> str:
        """How Claude is reached: with the person's Claude account (through Claude Code), or with an API key."""
        way = self.win.settings.value("ai/way", "claude")
        return way if way in ("claude", "api") else "claude"

    @property
    def effort(self) -> str:
        effort = self.win.settings.value("ai/effort", "medium")
        return effort if effort in dict(assistant.EFFORTS) else "medium"

    @property
    def web(self) -> bool:
        return self.win.settings.value("ai/web", False, bool)

    def _choices(self, m: QMenu, items, now, key: str) -> None:
        group = QActionGroup(m)
        for value, name in items:
            a = QAction(name, m)
            a.setCheckable(True)
            a.setChecked(value == now)
            a.triggered.connect(lambda _=False, v=value: self._set(key, v))
            group.addAction(a)
            m.addAction(a)

    def _fill_menu(self) -> None:
        m = self.menu
        m.clear()
        self._choices(m, WAYS, self.way, "ai/way")
        m.addSeparator()
        self._choices(m, [(k, f"{name} 최신 - {good}") for k, name, good, *_ in assistant.MODELS], self.model, "ai/model")
        m.addSeparator()
        self._choices(m.addMenu("생각하는 깊이"), assistant.EFFORTS, self.effort, "ai/effort")
        a = m.addAction("웹에서도 찾아보기")
        a.setCheckable(True)
        a.setChecked(self.web)
        a.triggered.connect(lambda on: self._set("ai/web", on))
        m.addSeparator()
        if self.way == "claude":
            m.addAction("클로드 아이디로 로그인...", lambda: self._login_card(self.chat))
            m.addAction("로그아웃", self._sign_out)
        else:
            m.addAction("API 키 넣기·바꾸기...", lambda: self._key_card(self.chat))
            m.addAction("API 키 지우기", self._forget_key)
        m.addSeparator()
        m.addAction("클로드 앱에 준PDF 연결...", lambda: self.win.claude_link_dialog())

    def _set(self, key: str, value) -> None:
        self.win.settings.setValue(key, value)
        self._sync()

    def _sign_out(self) -> None:
        claude_code.sign_out()
        self._signed = False
        self._note(self.chat, "클로드 아이디에서 로그아웃했습니다.")

    def _forget_key(self) -> None:
        assistant.forget_key()
        self._note(self.chat, "이 PC에 보관한 API 키를 지웠습니다.")

    # ---------------------------------------------------------------- which conversation
    def fill(self) -> None:
        """Show the conversation of the document in front."""
        tab = self.win.tab
        if tab is self.win.no_tab:
            return
        chat = self.chats.get(tab)
        if chat is None:
            chat = self.chats[tab] = Chat()
            self._intro(chat)
        if chat is not self.chat:
            self.scroll.takeWidget()
            self.chat = chat
            self.scroll.setWidget(chat.box)
        self._sync()

    def closing(self, tab) -> None:
        """The document is being closed."""
        chat = self.chats.pop(tab, None)
        if chat is None:
            return
        self._end(chat)
        if chat is self.chat:
            self.scroll.takeWidget()
            self.chat = Chat()
            self.scroll.setWidget(self.chat.box)
        chat.box.deleteLater()

    def stop(self) -> None:
        for chat in self.chats.values():
            self._end(chat)
        if self._models is not None:
            self._models.wait(3000)

    def _end(self, chat: Chat) -> None:
        if chat.turn:
            turn, chat.turn = chat.turn, None
            turn.blockSignals(True)
            turn.stop()
            turn.wait(3000)

    def _tab_of(self, chat: Chat):
        return next((t for t, c in self.chats.items() if c is chat), None)

    def new_chat(self) -> None:
        tab = self._tab_of(self.chat)
        if tab is None:
            return
        self.closing(tab)
        self.fill()
        self.input.setFocus()

    # ---------------------------------------------------------------- what is shown
    def _sync(self) -> None:
        busy = self.chat.turn is not None
        self.go.setText("중지" if busy else "보내기")
        self.go.setObjectName("" if busy else "primary")
        self.go.style().unpolish(self.go)
        self.go.style().polish(self.go)
        for b in self.chips:
            b.setEnabled(not busy)
        name = self._model_name()
        u = self.chat.used
        spent = assistant.cost(self.model, u)
        amount = f"읽은 글 {u['input'] + u['cached'] + u['again']:,} · 쓴 글 {u['output']:,} (토큰)\n"
        if self.way == "claude":
            self.foot.setText(f"클로드 아이디 · {name}")
            self.foot.setToolTip(amount + "클로드 요금제의 사용량에서 나갑니다.")
        else:
            self.foot.setText(f"API 키 · {name}" + (f" · 이 대화 약 ${spent:.3f}" if spent else ""))
            self.foot.setToolTip(amount + "목록 가격으로 어림한 값입니다. 정확한 금액은 Anthropic Console에서 봅니다.")

    def _label(self, text: str, name: str, markdown: bool = False) -> QLabel:
        w = QLabel()
        w.setObjectName(name)
        w.setWordWrap(True)
        w.setTextFormat(Qt.TextFormat.MarkdownText if markdown else Qt.TextFormat.PlainText)
        w.setText(text)
        w.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction if markdown
                                  else Qt.TextInteractionFlag.TextSelectableByMouse)
        if markdown:
            look = w.palette()
            look.setColor(QPalette.ColorRole.Link, QColor(ACCENT))
            w.setPalette(look)
        w.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        w.setMinimumWidth(0)
        return w

    def _intro(self, chat: Chat) -> None:
        chat.add(self._label("문서를 읽고 답하고, 시키는 대로 고치고 표시하고 정리합니다. 문서를 바꿀 때는 먼저 보여 드리고 "
                             "허락을 받습니다.", "hint"))

    def _note(self, chat: Chat, text: str, bad: bool = False) -> None:
        self._render()  # what was written so far, before something else follows it
        chat.bubble = None
        chat.add(self._label(text, "aiError" if bad else "small"))
        self._down(chat)

    def _down(self, chat: Chat) -> None:
        if chat is self.chat:
            bar = self.scroll.verticalScrollBar()
            QTimer.singleShot(30, lambda: bar.setValue(bar.maximum()))

    def _card(self, chat: Chat, title: str, text: str) -> tuple[QFrame, QVBoxLayout]:
        self._render()
        chat.bubble = None
        card = QFrame()
        card.setObjectName("lookCard")
        v = QVBoxLayout(card)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(6)
        t = QLabel(title)
        t.setObjectName("cardTitle")
        v.addWidget(t)
        if text:
            v.addWidget(self._label(text, "small"))
        chat.add(card)
        self._down(chat)
        return card, v

    @staticmethod
    def _buttons(v: QVBoxLayout, *made) -> list[QPushButton]:
        row, out = QHBoxLayout(), []
        row.setSpacing(6)
        for text, primary in made:
            b = QPushButton(text)
            if primary:
                b.setObjectName("primary")
            row.addWidget(b)
            out.append(b)
        row.addStretch(1)
        v.addLayout(row)
        return out

    def _render(self) -> None:
        for chat in self.chats.values():
            if chat.bubble is not None and chat.bubble.property("raw") != chat.text:
                chat.bubble.setProperty("raw", chat.text)
                chat.bubble.setText(shown(chat.text))
                self._down(chat)

    def _follow(self, link: str) -> None:
        if link.startswith("page:"):
            page = int(link[5:])
            if 1 <= page <= self.win.pdf.page_count:
                self.win.viewer.go_to_page(page - 1)
        elif link.startswith(("http://", "https://")):
            QDesktopServices.openUrl(QUrl(link))

    # ---------------------------------------------------------------- before the first question
    def _notice_card(self, chat: Chat) -> None:
        card, v = self._card(chat, "AI 도우미를 쓰기 전에", NOTICE[self.way])
        yes, no = self._buttons(v, ("알겠습니다, 시작", True), ("쓰지 않기", False))

        def agreed():
            self.win.settings.setValue("ai/agreed", True)
            gone(card)
            self._resume()

        def declined():
            self.pending = None
            gone(card)
        yes.clicked.connect(agreed)
        no.clicked.connect(declined)

    def _key_card(self, chat: Chat) -> None:
        card, v = self._card(chat, "API 키", KEY_HELP)
        field = QLineEdit()
        field.setEchoMode(QLineEdit.EchoMode.Password)
        field.setPlaceholderText("sk-ant-...")
        v.addWidget(field)
        save, site, close = self._buttons(v, ("저장", True), ("키 만드는 곳 열기", False), ("닫기", False))

        def keep():
            key = field.text().strip()
            if not key:
                return
            try:
                assistant.save_key(key)
            except OSError as ex:
                self._note(chat, f"키를 보관하지 못했습니다: {ex}", bad=True)
                return
            gone(card)
            self._note(chat, "API 키를 이 PC에 보관했습니다.")
            self._resume()
        save.clicked.connect(keep)
        field.returnPressed.connect(keep)
        site.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(assistant.KEYS_PAGE)))
        close.clicked.connect(lambda: gone(card))
        field.setFocus()

    def _login_card(self, chat: Chat) -> None:
        exe = claude_code.find()
        if not exe:
            self._install_card(chat)
            return
        card, v = self._card(chat, "클로드 아이디로 로그인", LOGIN_HELP)
        go, check, key, close = self._buttons(v, ("로그인", True), ("로그인했어요", False), ("API 키로 쓰기", False),
                                              ("닫기", False))

        def finish() -> bool:
            if not claude_code.signed_in(exe):
                return False
            self._poll.stop()
            self._signed = True
            gone(card)
            self._note(chat, "클로드 아이디로 로그인되었습니다.")
            self._resume()
            return True

        def start():
            claude_code.sign_in(exe)
            self._watch(finish)

        def checked():
            if not finish():
                self._note(chat, "아직 로그인되지 않았습니다. 브라우저에서 로그인을 마친 뒤 다시 눌러 주세요.")

        def leave():
            self._poll.stop()
            gone(card)
        go.clicked.connect(start)
        check.clicked.connect(checked)
        key.clicked.connect(lambda: (leave(), self._set("ai/way", "api"), self._resume()))
        close.clicked.connect(leave)

    def _watch(self, finish) -> None:
        """Look every few seconds whether the sign-in in the browser is done, for five minutes."""
        self._left, self._finish = 100, finish
        self._poll.start()

    def _look(self) -> None:
        self._left -= 1
        if self._left <= 0:
            self._poll.stop()
        else:
            self._finish()

    def _install_card(self, chat: Chat) -> None:
        card, v = self._card(chat, "클로드 코드가 필요합니다", INSTALL_HELP)
        copy, site, again, key = self._buttons(v, ("명령 복사", True), ("설치 안내", False), ("다시 확인", False),
                                               ("API 키로 쓰기", False))
        copy.clicked.connect(lambda: QApplication.clipboard().setText(claude_code.INSTALL))
        site.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(claude_code.SETUP_PAGE)))

        def look():
            if claude_code.find():
                gone(card)
                self._resume() if self.pending is not None else self._login_card(chat)
            else:
                self._note(chat, "아직 클로드 코드를 찾지 못했습니다. 설치한 뒤 준PDF를 껐다 켜고 다시 해 보세요.")
        again.clicked.connect(look)
        key.clicked.connect(lambda: (gone(card), self._set("ai/way", "api"), self._resume()))

    def _ready(self, chat: Chat) -> bool:
        """Whether Claude can be reached now; if not, the card that gets us there is shown."""
        if self.way == "api":
            if assistant.has_credentials():
                return True
            self._key_card(chat)
            return False
        if not claude_code.find():
            self._install_card(chat)
            return False
        if not self._signed:
            self._signed = claude_code.signed_in()
        if not self._signed:
            self._login_card(chat)
        return self._signed

    def _resume(self) -> None:
        if self.pending is not None:
            text, self.pending = self.pending, None
            self.send(text)

    # ---------------------------------------------------------------- asking
    def _translation(self, attach: bool = False) -> str | None:
        lang, ok = QInputDialog.getItem(self, "번역", "어느 말로 옮길까요?", LANGUAGES, 1, False)
        if not ok:
            return None
        if attach:
            return f"이 문서를 {lang}로 번역해서, 번역한 글을 문서 맨 뒤에 새 쪽으로 붙여 줘."
        what = "선택한 부분을" if self.win.viewer.selected_text().strip() else "지금 보는 쪽을"
        return f"{what} {lang}로 번역해 줘."

    def _go_clicked(self) -> None:
        if self.chat.turn:
            self._stopped(self.chat)
        else:
            self.send()

    def _context(self, tab) -> str:
        note = f"<document>\n{docwork.about(tab.pdf)}\ncurrent page: {tab.viewer.current_page() + 1}\n</document>\n"
        chosen = tab.viewer.selected_text().strip()
        if chosen:
            note += f"<selection>\n{chosen[:6000]}\n</selection>\n"
        return note

    def send(self, text: str | None = None) -> None:
        typed = text is None
        text = (self.input.toPlainText() if typed else text or "").strip()
        tab, chat = self._tab_of(self.chat), self.chat
        if not text or tab is None or chat.turn:
            return
        if not self.win.settings.value("ai/agreed", False, bool):
            self.pending = text
            self._notice_card(chat)
        elif not self._ready(chat):
            self.pending = text
        else:
            if typed:
                self.input.clear()
            chat.add(self._label(text, "aiUser"))
            chat.bubble, chat.text, chat.all_changes = None, "", False
            wait = chat.add(self._label("생각하는 중...", "small"))
            asked = self._context(tab) + "\n" + text
            if self.way == "claude":
                turn = claude_code.CodeTurn(self.desk, self.model, asked, assistant.SYSTEM, chat.session,
                                            self.effort, self.web, self)
            else:
                self._look_for_models()
                turn = assistant.Turn(assistant.model_id(self.model, self._known()), chat.messages + [{"role": "user", "content": asked}], self,
                                      self.effort, self.web)
            chat.turn = turn
            turn.text.connect(lambda piece: self._piece(chat, wait, piece))
            turn.wanted.connect(lambda call, name, args: self._tool(chat, turn, wait, call, name, args))
            turn.done.connect(lambda kept, used, note: self._done(chat, turn, wait, kept, used, note))
            turn.failed.connect(lambda told, key: self._failed(chat, turn, wait, told, key))
            turn.start()
            self._down(chat)
        if typed and self.pending is not None:
            self.input.clear()
        self._sync()

    def _piece(self, chat: Chat, wait: QLabel, piece: str) -> None:
        wait.hide()
        if chat.bubble is None:
            chat.text = ""
            chat.bubble = chat.add(self._label("", "aiText", markdown=True))
            chat.bubble.linkActivated.connect(self._follow)
        chat.text += piece
        self._paint.start()

    def _close_turn(self, chat: Chat, turn, wait: QLabel) -> bool:
        """False if the turn is not the running one any more."""
        if chat.turn is not turn:
            return False
        self._render()
        chat.turn, chat.bubble = None, None
        gone(wait)
        turn.wait(3000)
        turn.deleteLater()
        self._sync()
        return True

    def _done(self, chat: Chat, turn, wait, kept: list, used: dict, note: str) -> None:
        if self._close_turn(chat, turn, wait):
            if kept and isinstance(kept[0], dict) and "session" in kept[0]:
                chat.session = kept[0]["session"]
            else:
                chat.messages = kept
            self._spent(chat, used)
            if note:
                self._note(chat, note)

    def _failed(self, chat: Chat, turn, wait, told: str, key: bool) -> None:
        used = dict(turn.used)
        if self._close_turn(chat, turn, wait):
            self._spent(chat, used)
            if told:
                self._note(chat, told, bad=True)
            if key and isinstance(turn, claude_code.CodeTurn):
                self._signed = False
                self._login_card(chat)
            elif key:
                self._key_card(chat)

    def _spent(self, chat: Chat, used: dict) -> None:
        for k, n in used.items():
            chat.used[k] += n
        self._sync()

    def _stopped(self, chat: Chat) -> None:
        turn = chat.turn
        if turn:
            used = dict(turn.used)
            self._end(chat)
            turn.deleteLater()
            chat.bubble = None
            self._spent(chat, used)
            self._note(chat, "중지했습니다." if isinstance(turn, claude_code.CodeTurn)
                       else "중지했습니다. 이번 질문은 대화에서 뺐습니다.")
        self._sync()

    # ---------------------------------------------------------------- what Claude asks of the document
    def _tool(self, chat: Chat, turn, wait: QLabel, call: str, name: str, args: dict) -> None:
        tab = self._tab_of(chat)
        if chat.turn is not turn or tab is None:
            turn.answer(call, "the document was closed", failed=True)
            return
        wait.hide()
        try:
            if name in docwork.CHANGING:
                self._change(chat, turn, tab, call, name, args)
            elif name in docwork.SAVING:
                self._save(chat, turn, tab, call, name, args)
            else:
                turn.answer(call, docwork.run(tab.pdf, name, args))
                self._note(chat, docwork.told(name, args))
        except Exception as ex:  # noqa: BLE001 - told to Claude, which can try another way
            turn.answer(call, str(ex) or ex.__class__.__name__, failed=True)

    def _change(self, chat: Chat, turn, tab, call: str, name: str, args: dict) -> None:
        """Something that changes the document: shown first, done when the person says so."""
        if not self.win.finish_text():  # text being corrected on the page goes in first
            raise ValueError("the user is editing text on the page; try again later")
        plan = docwork.preview(tab.pdf, name, args)  # ValueError when it cannot be done: told to Claude

        def change():
            if self.win.tab is not tab:
                self.win.tab_bar.setCurrentIndex(self.win.tabs.index(tab) + 1)
            try:
                result, note = docwork.change(tab.pdf, name, args)
            except Exception as ex:  # noqa: BLE001
                self.win.reload_all()
                turn.answer(call, f"could not be changed: {ex}", failed=True)
                self._note(chat, f"바꾸지 못했습니다: {ex}", bad=True)
                return
            self.win.reload_all(min(plan.page, tab.pdf.page_count) - 1 if plan.page else None)
            self._note(chat, f"{note} (Ctrl+Z로 되돌립니다)")
            turn.answer(call, result)
        if chat.all_changes:
            change()
            return
        card, v = self._card(chat, plan.title, plan.text)
        if plan.old is not None:
            v.addWidget(self._label(plan.old, "aiOld"))
        if plan.new is not None:
            v.addWidget(self._label(plan.new or "(지움)", "aiNew"))
        yes, every, no = self._buttons(v, ("바꾸기" if plan.old is not None else "하기", True), ("이번엔 모두", False),
                                       ("건너뛰기", False))
        every.setToolTip("이 질문에서 클로드가 하려는 나머지 일도 묻지 않고 적용합니다")
        if plan.page and self.win.tab is tab and 1 <= plan.page <= tab.pdf.page_count:
            self.win.viewer.go_to_page(plan.page - 1)

        def decided(accept: bool, rest: bool = False):
            gone(card)
            if chat.turn is not turn:
                return
            chat.all_changes = rest
            if accept:
                change()
            else:
                self._note(chat, "건너뛰었습니다.")
                turn.answer(call, "the person declined this change; leave it and go on")
        yes.clicked.connect(lambda: decided(True))
        every.clicked.connect(lambda: decided(True, True))
        no.clicked.connect(lambda: decided(False))

    def _save(self, chat: Chat, turn, tab, call: str, name: str, args: dict) -> None:
        """Something that writes a new file: the person says where."""
        stem = tab.pdf.path.stem if tab.pdf.path else "문서"
        path = self.win._save_name("저장할 곳", docwork.save_name(name, args, stem), docwork.SAVING[name][1])
        if not path:
            turn.answer(call, "the person cancelled saving")
            return
        result, note = docwork.save(tab.pdf, name, args, path)
        turn.answer(call, result)
        card, v = self._card(chat, note, str(path))
        show, folder = self._buttons(v, ("파일 열기", False), ("폴더 열기", False))
        show.setVisible(Path(path).exists())
        show.clicked.connect(lambda: os.startfile(path))
        folder.clicked.connect(lambda: os.startfile(str(Path(path).parent)))
