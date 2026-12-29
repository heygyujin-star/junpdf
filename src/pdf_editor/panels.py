"""Parts of the main window: tool list, quick tools, home page and side panels."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QPushButton, QScrollArea, QSizePolicy, QStackedWidget,
                               QStyle, QStyledItemDelegate, QToolButton, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from . import marks
from .common import ACCENT, ACCENT_DARK, ACCENT_SOFT, APP_NAME, rgb_to_qcolor
from .folio import BookShelf, FileList, HomeCard, LookCard
from .icons import icon

# key, label, icon, icon colour, contents: ("group", text), tool key, or name of an action.
# A category with a single action runs it at once. LOOK is the card for the look of chosen text.
LOOK = "look"
CATEGORIES = [
    ("edit", "PDF 편집", "edit_pdf", "#c2417c", [
        ("group", "내용"), "edit", "text", "image", "link", "a_replace", LOOK,
        ("group", "지우기"), "whiteout", "erase",
        ("group", "메모·서명"), "highlight", "note", "sign", "stamp",
        ("group", "페이지 꾸미기"), "crop", "a_uncrop", "a_watermark", "a_header"]),
    ("export", "PDF 변환", "convert", "#1a8a5a", [
        ("group", "다른 형식으로 저장"), "a_word", "a_hangul", "a_excel", "a_images", "a_text"]),
    ("create", "PDF 만들기", "create", "#c43d3d", [
        ("group", "새로 만들기"), "a_new", "a_from_files", "a_combine"]),
    ("organize", "페이지 정리", "organize", "#5b8c1a", [
        ("group", "선택한 페이지"), "a_rot_l", "a_rot_r", "a_up", "a_down", "a_dup", "a_extract", "a_del_page",
        ("group", "페이지 넣기"), "a_blank", "a_insert_pdf", "a_insert_img", "a_merge",
        ("group", "나누기"), "a_split"]),
    ("comment", "메모 추가", "comments", "#b58100", [
        ("group", "글자에 표시"), "highlight", "underline", "strikeout",
        ("group", "메모와 그리기"), "note", "ink", "rect", "ellipse", "arrow", "stamp",
        ("group", "정리"), "delannot"]),
    ("sign", "작성 및 서명", "sign", "#7a4fd0", [
        ("group", "양식 채우기"), "text", "check", "cross", "dot", "date",
        ("group", "서명"), "sign", "a_new_sign"]),
    ("form", "양식 만들기", "form", "#7a4fd0", [
        ("group", "입력란 그리기"), "field_text", "field_check"]),
    ("combine", "파일 합치기", "combine", "#5b5fd0", ["a_combine"]),
    ("scan", "스캔 글자 인식", "scan", "#1a8a5a", [
        ("group", "그림 속 글자를 찾고 복사할 수 있게"), "a_ocr_page", "a_ocr_all"]),
    ("protect", "PDF 보호", "lock", "#1f6feb", [
        ("group", "암호"), "a_protect", "a_unprotect"]),
    ("redact", "PDF 교정", "redact", "#c43d3d", [
        ("group", "완전히 지우고 검게 칠하기"), "redact", "a_redact_text",
        ("group", "숨은 정보"), "a_sanitize"]),
    ("compress", "PDF 압축", "compress", "#c43d3d", ["a_compress"]),
    ("compare", "파일 비교", "compare", "#c2417c", ["a_compare"]),
    ("stamp", "스탬프", "stamp", "#c2417c", ["stamp"]),
    ("info", "문서 정보", "info", "#4a515c", ["a_info"]),
]


def tool_button(action: QAction, text: bool = True, size: int = 20) -> QToolButton:
    b = QToolButton()
    b.setDefaultAction(action)
    b.setIconSize(QSize(size, size))
    b.setAutoRaise(True)
    if text:
        b.setObjectName("entry")
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return b


def small_button(name: str, tip: str, slot=None, size: int = 20) -> QToolButton:
    b = QToolButton()
    b.setIcon(icon(name))
    b.setIconSize(QSize(size, size))
    b.setToolTip(tip)
    if slot:
        b.clicked.connect(lambda *_: slot())
    return b


def line(vertical: bool = False) -> QFrame:
    f = QFrame()
    f.setObjectName("line")
    f.setFixedWidth(1) if vertical else f.setFixedHeight(1)
    return f


def _scroll(inner: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setObjectName("plain")
    inner.setObjectName("plainIn")
    area.setWidget(inner)
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return area


class Leaves(QGridLayout):
    """Buttons two in a row; one with a long name, or without a neighbour, has the row alone."""

    def __init__(self, half: int):
        super().__init__()
        self.half, self.row, self.waiting = half, 0, None
        self.setSpacing(6)
        for col in (0, 1):
            self.setColumnStretch(col, 1)

    def add(self, b: QToolButton):
        b.setObjectName("leaf")
        b.ensurePolished()
        wide = b.sizeHint().width() > self.half
        if self.waiting and not wide:
            self.removeWidget(self.waiting)
            self.addWidget(self.waiting, self.row - 1, 0)
            self.addWidget(b, self.row - 1, 1)
            self.waiting = None
            return
        self.addWidget(b, self.row, 0, 1, 2)
        self.row, self.waiting = self.row + 1, None if wide else b


class ToolsPanel(QStackedWidget):
    """The left side: every tool by category, and the contents of one category."""
    opened = Signal(str)   # category, "" for the list
    closed = Signal()

    def __init__(self, find_action):
        """``find_action(name)`` gives the QAction of a tool key or action name."""
        super().__init__()
        self.setObjectName("left")
        self.setFixedWidth(286)
        self.find = find_action
        self.look = LookCard()
        self.pages: dict[str, QWidget] = {}
        self.current = ""
        self._runs: dict[str, QAction] = {}
        lay = self._page("모든 도구", back=False)
        for key, label, ico, color, entries in CATEGORIES:
            b = QToolButton()
            b.setObjectName("entry")
            b.setIcon(icon(ico, color))
            b.setIconSize(QSize(22, 22))
            b.setText("  " + label)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            b.clicked.connect(lambda _=False, k=key: self.open(k))
            lay.addWidget(b)
            if len(entries) == 1:
                self._runs[key] = find_action(entries[0])
                self._runs[key].changed.connect(lambda b=b, a=self._runs[key]: b.setEnabled(a.isEnabled()))
        lay.addStretch(1)

    def _page(self, title: str, back: bool) -> QVBoxLayout:
        outer = QWidget()
        v = QVBoxLayout(outer)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(14 if not back else 6, 12, 8, 8)
        if back:
            head.addWidget(small_button("back", "모든 도구로", lambda: self.open("")))
        name = QLabel(title)
        name.setObjectName("title")
        head.addWidget(name, 1)
        head.addWidget(small_button("close", "패널 닫기", self.closed.emit, 16))
        v.addLayout(head)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(10, 0, 10, 12)
        lay.setSpacing(1 if not back else 4)
        v.addWidget(_scroll(inner), 1)
        self.addWidget(outer)
        return lay

    def open(self, key: str):
        if key in self._runs:
            self._runs[key].trigger()
            return
        if key and key not in self.pages:
            _, label, _, _, entries = next(c for c in CATEGORIES if c[0] == key)
            lay = self._page(label, back=True)
            self.pages[key] = self.widget(self.count() - 1)
            leaves = None
            for e in entries:
                if isinstance(e, tuple):
                    g = QLabel(e[1])
                    g.setObjectName("group")
                    g.setWordWrap(True)
                    lay.addWidget(g)
                    leaves = None
                elif e == LOOK:
                    lay.addSpacing(6)
                    lay.addWidget(self.look)
                    leaves = None
                else:
                    if leaves is None:
                        leaves = Leaves((self.width() - 2 * 10 - 14 - 6) // 2)  # beside the scroll bar
                        lay.addLayout(leaves)
                    leaves.add(tool_button(self.find(e), size=18))
            lay.addStretch(1)
        self.current = key
        self.setCurrentWidget(self.pages[key] if key else self.widget(0))
        self.opened.emit(key)


class QuickBar(QFrame):
    """Floating bar with the tools used most, and the colour and size of the chosen one."""

    def __init__(self, parent, actions: list, extras: list[QWidget]):
        super().__init__(parent)
        self.setObjectName("quick")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 6, 4, 6)
        lay.setSpacing(3)
        for a in actions:
            if a is None:
                lay.addWidget(line())
            else:
                lay.addWidget(tool_button(a, text=False, size=22), 0, Qt.AlignmentFlag.AlignHCenter)
        for w in extras:
            lay.addWidget(w, 0, Qt.AlignmentFlag.AlignHCenter)

    def refit(self):
        self.layout().invalidate()
        self.layout().activate()
        self.resize(self.sizeHint())


class ArrangeBar(QFrame):
    """Floating bar of the edit tool for lining up the chosen text boxes and pictures."""

    BASES = (("each", "고른 것끼리"), ("text", "본문에 맞춰"), ("page", "종이에 맞춰"))

    def __init__(self, parent, actions: list):
        super().__init__(parent)
        self.setObjectName("quick")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 4, 6, 4)
        lay.setSpacing(2)
        self.count = QLabel()
        self.count.setObjectName("hint")
        lay.addWidget(self.count)
        self.base = QComboBox()
        self.base.setToolTip("무엇을 기준으로 맞출지")
        for key, label in self.BASES:
            self.base.addItem(label, key)
        self.base.activated.connect(self._chosen)
        self.wanted = 0  # the basis for several; one alone needs the text or the page
        lay.addSpacing(6)
        lay.addWidget(self.base)
        lay.addSpacing(4)
        for a in actions:
            lay.addWidget(line(vertical=True) if a is None else tool_button(a, text=False, size=22))

    def _chosen(self, i: int):
        self.wanted = i

    def show_count(self, n: int):
        self.count.setText(f"{n}개 고름" if n else "Ctrl+클릭하거나 빈 곳에서 끌어 고르면 맞출 수 있어요")
        self.base.setVisible(n > 0)
        self.base.model().item(0).setEnabled(n > 1)
        self.base.setCurrentIndex(self.wanted if n > 1 else self.wanted or 1)
        self.refit()

    def refit(self):
        self.layout().invalidate()
        self.layout().activate()
        self.resize(self.sizeHint())
        area = self.parentWidget()
        self.move(max(64, (area.width() - self.width()) // 2), area.height() - self.height() - 24)


class HomePage(QScrollArea):
    """The library: commands to start with, and the recent files on a shelf."""
    openFile = Signal(str)
    forget = Signal(str)  # one file off the list of recent files
    forgetAll = Signal()

    def __init__(self, open_action: QAction, cards: list[tuple[QAction, str]]):
        super().__init__()
        self.setObjectName("home")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        inner.setObjectName("homeIn")
        self.setWidget(inner)
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(24, 20, 24, 24)
        lay.setSpacing(12)

        top = QFrame()
        top.setObjectName("leafCard")
        h = QHBoxLayout(top)
        h.setContentsMargins(20, 14, 20, 14)
        words = QVBoxLayout()
        words.setSpacing(3)
        t = QLabel(f"{APP_NAME} 서재")
        t.setObjectName("big")
        words.addWidget(t)
        t = QLabel("PDF 파일을 이 창에 끌어다 놓거나, 아래 책장에서 최근 문서를 꺼내세요.")
        t.setObjectName("hint")
        words.addWidget(t)
        h.addLayout(words, 1)
        b = QPushButton("파일 열기")
        b.setObjectName("primary")
        b.setIcon(icon("open", "#ffffff"))
        b.clicked.connect(lambda: open_action.trigger())
        h.addWidget(b)
        lay.addWidget(top)

        row = QHBoxLayout()
        row.setSpacing(12)
        for a, about in cards:
            row.addWidget(HomeCard(a, about), 1)
        lay.addLayout(row)

        case = QFrame()
        case.setObjectName("leafCard")
        v = QVBoxLayout(case)
        v.setContentsMargins(16, 12, 16, 14)
        v.setSpacing(12)
        h = QHBoxLayout()
        t = QLabel("최근 파일")
        t.setObjectName("title")
        h.addWidget(t, 1)
        self.shelf_hint = QLabel("책을 누르면 바로 열립니다 · 두꺼울수록 큰 파일")
        self.shelf_hint.setObjectName("small")
        h.addWidget(self.shelf_hint)
        self.clear_btn = QPushButton("목록 지우기")
        self.clear_btn.setToolTip("최근 파일 목록을 모두 비웁니다. 파일은 그대로 둡니다.")
        self.clear_btn.clicked.connect(self.forgetAll)
        h.addSpacing(8)
        h.addWidget(self.clear_btn)
        v.addLayout(h)
        self.shelf = BookShelf()
        self.shelf.openFile.connect(self.openFile)
        v.addWidget(self.shelf)
        self.recent = FileList()
        self.recent.openFile.connect(self.openFile)
        for part in (self.shelf, self.recent):
            part.forget.connect(self.forget)
        v.addWidget(self.recent)
        lay.addWidget(case)
        lay.addStretch(1)

    def set_recent(self, paths: list[str]):
        books = []
        for p in paths:
            try:
                st = Path(p).stat()
            except OSError:
                continue  # moved or deleted
            books.append((Path(p), st.st_size, datetime.fromtimestamp(st.st_mtime)))
        self.shelf.set_books(books)
        self.recent.set_files(books)
        self.recent.setVisible(bool(books))
        self.shelf_hint.setVisible(bool(books))
        self.clear_btn.setVisible(bool(paths))  # also for files that are gone by now


# ====================================================================== right side
class ThumbDelegate(QStyledItemDelegate):
    """Page picture with its number below, in the side panel and in the page grid."""

    def __init__(self, parent):
        super().__init__(parent)
        self.box = QSize(130, 170)

    def sizeHint(self, _opt, index):
        view = self.parent()
        if view.grid:
            return self.box + QSize(26, 40)
        return QSize(max(150, view.viewport().width() - 6), self._area(index).height() + 38)

    def _area(self, index) -> QSize:
        """Room for the picture; in the column it is as high as the page needs."""
        if self.parent().grid:
            return self.box
        high = self.box.width() * (index.data(Thumbs.SHAPE) or 1.4)
        return QSize(self.box.width(), min(self.box.height(), round(high)))

    def paint(self, p: QPainter, opt, index):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = opt.rect.adjusted(3, 3, -3, -3)
        chosen = bool(opt.state & QStyle.StateFlag.State_Selected)
        if chosen or opt.state & QStyle.StateFlag.State_MouseOver:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(ACCENT_SOFT if chosen else "#e9e1cd"))
            p.drawRoundedRect(r, 8, 8)
        pm: QPixmap | None = index.data(Qt.ItemDataRole.UserRole)
        box = self._area(index)
        area = QRect(r.x() + (r.width() - box.width()) // 2, r.y() + 6, box.width(), box.height())
        if pm and not pm.isNull():
            size = pm.deviceIndependentSize().toSize().scaled(area.size(), Qt.AspectRatioMode.KeepAspectRatio)
        else:
            shape = index.data(Thumbs.SHAPE) or 1.4
            size = QSize(1000, round(1000 * shape)).scaled(area.size(), Qt.AspectRatioMode.KeepAspectRatio)
        at = QRect(area.x() + (area.width() - size.width()) // 2, area.y() + (area.height() - size.height()) // 2,
                   size.width(), size.height())
        p.fillRect(at, QColor("white"))
        if pm and not pm.isNull():
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawPixmap(at, pm)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(ACCENT if chosen else "#d3c9b3"), 2 if chosen else 1))
        p.drawRect(at)
        p.setPen(QColor(ACCENT_DARK if chosen else "#4a515c"))
        f = QFont(opt.font)
        f.setBold(chosen)
        p.setFont(f)
        p.drawText(QRect(r.x(), area.bottom() + 4, r.width(), 22), Qt.AlignmentFlag.AlignCenter, str(index.row() + 1))
        p.restore()


class Thumbs(QListWidget):
    """Pages of the document: a column in the side panel or a grid over the whole window."""
    shown = Signal()
    SHAPE = Qt.ItemDataRole.UserRole + 1  # height / width of the page

    def __init__(self):
        super().__init__()
        self.delegate = ThumbDelegate(self)
        self.setItemDelegate(self.delegate)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setMouseTracking(True)
        self.set_grid(False)

    def showEvent(self, e):
        super().showEvent(e)
        self.shown.emit()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.shown.emit()

    def set_grid(self, on: bool):
        self.grid = on
        self.setObjectName("grid" if on else "")
        self.delegate.box = QSize(170, 220) if on else QSize(140, 200)
        self.setFlow(QListWidget.Flow.LeftToRight)
        self.setWrapping(True)
        self.setSpacing(6 if on else 2)
        self.style().unpolish(self)
        self.style().polish(self)
        self.scheduleDelayedItemsLayout()


class SidePanel(QWidget):
    closed = Signal()

    def __init__(self, title: str, body: QWidget, buttons: list[QToolButton] = ()):
        super().__init__()
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(14, 12, 8, 8)
        t = QLabel(title)
        t.setObjectName("title")
        head.addWidget(t, 1)
        for b in buttons:
            head.addWidget(b)
        head.addWidget(small_button("close", "패널 닫기", self.closed.emit, 16))
        self.lay.addLayout(head)
        self.lay.addWidget(body, 1)


class CommentList(QListWidget):
    """Every comment of the document, page by page."""
    chosen = Signal(object)
    editWanted = Signal(object)
    deleteWanted = Signal(object)

    def __init__(self):
        super().__init__()
        self.setObjectName("recent")
        self.setStyleSheet("QListWidget#recent { border: none; }")
        self.setWordWrap(True)
        self.setIconSize(QSize(20, 20))
        self.itemClicked.connect(lambda it: self._send(it, self.chosen))
        self.itemDoubleClicked.connect(lambda it: self._send(it, self.editWanted))
        delete = QAction(self)
        delete.setShortcut("Delete")
        delete.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        delete.triggered.connect(lambda: self.currentItem() and self._send(self.currentItem(), self.deleteWanted))
        self.addAction(delete)

    @staticmethod
    def _send(it, signal):
        m = it.data(Qt.ItemDataRole.UserRole)
        if m is not None:
            signal.emit(m)

    ICONS = {"Highlight": "highlight", "Underline": "underline", "StrikeOut": "strikeout", "Text": "note",
             "FreeText": "text", "Square": "rect", "Circle": "ellipse", "Line": "arrow", "Ink": "ink",
             "Stamp": "stamp"}

    def fill(self, pdf):
        self.clear()
        for pno in range(pdf.page_count):
            if not marks.has_annots(pdf, pno):
                continue
            for m in marks.marks(pdf, pno):
                text = m.text.strip()
                if not text and m.kind in marks.TEXT_MARKS:
                    page = pdf.page(pno)
                    area = (m.shown * page.derotation_matrix).normalize()
                    text = " ".join(page.get_textbox(area).split())[:80]
                who = f" · {m.author}" if m.author else ""
                it = QListWidgetItem(f"{m.name}{who} · {pno + 1}쪽" + (f"\n{text}" if text else ""))
                color = rgb_to_qcolor(m.color).darker(125).name() if m.color else "#4a515c"
                it.setIcon(icon(self.ICONS.get(m.kind, "comments"), color))
                it.setData(Qt.ItemDataRole.UserRole, m)
                self.addItem(it)
        if not self.count():
            it = QListWidgetItem("메모가 없습니다.\n왼쪽 빠른 도구에서 메모나 형광펜을 골라 넣어 보세요.")
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            self.addItem(it)


class BookmarkTree(QTreeWidget):
    goTo = Signal(int)
    changed = Signal(list)

    def __init__(self):
        super().__init__()
        self.setHeaderHidden(True)
        self.setIndentation(16)
        self.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed)
        self.itemClicked.connect(lambda it, _: self.goTo.emit(it.data(0, Qt.ItemDataRole.UserRole)[2] - 1))
        self.itemChanged.connect(self._renamed)

    def fill(self, toc: list[list]):
        self.blockSignals(True)
        self.clear()
        stack: list[QTreeWidgetItem] = []
        for entry in toc:
            it = QTreeWidgetItem([entry[1].strip() or "(이름 없음)"])
            it.setIcon(0, icon("bookmark"))
            it.setData(0, Qt.ItemDataRole.UserRole, list(entry))
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsEditable)
            del stack[max(0, entry[0] - 1):]
            stack[-1].addChild(it) if stack else self.addTopLevelItem(it)
            stack.append(it)
        self.expandToDepth(0)
        self.blockSignals(False)

    def entries(self, leave_out: QTreeWidgetItem | None = None) -> list[list]:
        out = []

        def walk(it, level):
            if it is not leave_out:
                e = list(it.data(0, Qt.ItemDataRole.UserRole))
                e[0], e[1] = level, it.text(0)
                out.append(e)
                for i in range(it.childCount()):
                    walk(it.child(i), level + 1)
        for i in range(self.topLevelItemCount()):
            walk(self.topLevelItem(i), 1)
        return out

    def _renamed(self, *_):
        self.changed.emit(self.entries())

    def remove_current(self):
        if self.currentItem():
            self.changed.emit(self.entries(self.currentItem()))
