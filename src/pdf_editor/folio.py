"""The bound-book look of the window: green spine, paper folio card, and the shelf of recent files."""

from __future__ import annotations

import math
import random
import zlib
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QColor, QFont, QFontMetrics, QGuiApplication, QIcon, QLinearGradient, QPainter, QPen, QPolygonF,
                           QTextOption)
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMenu, QPushButton, QSizePolicy, QStyle, QStyledItemDelegate, QToolButton,
                               QToolTip, QVBoxLayout, QWidget)

from . import fonts
from .common import ACCENT, ACCENT_DARK, APP_NAME, GOLD, GOLD_PALE, qcolor_to_rgb, rgb_to_qcolor
from .dialogs import ColorButton
from .document import Look
from .icons import icon

KEEP_FONT = "원래 글꼴 그대로"


def paint_brush(p: QPainter, start: QPointF, end: QPointF, width: float, seed: int = 3) -> None:
    """A stroke of gold ink: full where the brush lands, dry and thin where it leaves."""
    rnd, steps = random.Random(seed), 26
    dx, dy = end.x() - start.x(), end.y() - start.y()
    length = math.hypot(dx, dy) or 1
    nx, ny = -dy / length, dx / length
    upper, lower = [], []
    for i in range(steps + 1):
        t = i / steps
        bow = math.sin(t * math.pi) * width * .35
        half = width / 2 * min(1, .35 + t * 7) * (1 - .8 * t ** 2.2)
        x, y = start.x() + dx * t + nx * bow, start.y() + dy * t + ny * bow
        a, b = (half * rnd.uniform(.82, 1.08) for _ in range(2))
        upper.append(QPointF(x + nx * a, y + ny * a))
        lower.append(QPointF(x - nx * b, y - ny * b))
    ink = QLinearGradient(start, end)
    ink.setColorAt(0, QColor("#ffd98a"))
    ink.setColorAt(.6, QColor("#e9b44c"))
    ink.setColorAt(1, QColor(GOLD))
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(ink)
    p.drawPolygon(QPolygonF(upper + lower[::-1]))
    p.restore()


def _scale() -> float:
    """How many dots of the screen a point takes: a picture made for 100% is blurred at 150%."""
    screen = QGuiApplication.primaryScreen()
    return screen.devicePixelRatio() if screen else 1.0


class SpineButton(QToolButton):
    """Icon over a label; the chosen one is marked with brush strokes."""

    def __init__(self, name: str, label: str, tip: str = ""):
        super().__init__()
        self.setText(label)
        self.setAccessibleName(label)
        self.setToolTip(tip or label)
        self.setCheckable(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMinimumHeight(36)
        self.setMaximumHeight(60)
        self.plain, self.gold = icon(name, "#c4dbd3"), icon(name, GOLD_PALE)

        self.by_key = False  # reached with the Tab key: only then the focus is shown

    def sizeHint(self) -> QSize:
        return QSize(72, 60)

    def focusInEvent(self, e):
        self.by_key = e.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
        super().focusInEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r, on = self.rect().adjusted(5, 2, -5, -2), self.isChecked()
        if on or self.underMouse() or self.isDown():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(ACCENT if on else "#125a4d"))
            p.drawRoundedRect(r, 7, 7)
        if self.hasFocus() and self.by_key:
            p.setPen(QPen(QColor(GOLD_PALE), 1, Qt.PenStyle.DotLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, 7, 7)
        labelled = self.height() >= 50  # a low window leaves room for the icons only
        ico = self.gold if on else self.plain
        ico.paint(p, r.center().x() - 11, r.top() + (6 if labelled else (r.height() - 22) // 2), 22, 22)
        if labelled:
            f = QFont(self.font())
            f.setPointSizeF(9)
            f.setBold(on)
            p.setFont(f)
            p.setPen(QColor(GOLD_PALE if on else "#c4dbd3"))
            p.drawText(QRect(0, r.top() + 29, self.width(), 18), Qt.AlignmentFlag.AlignCenter, self.text())
        if on:
            paint_brush(p, QPointF(r.left() + 2, r.top() + 5), QPointF(r.left() + 3, r.bottom() - 5), 4.5, 5)
            if self.height() >= 57:
                paint_brush(p, QPointF(r.left() + 9, r.bottom() - 4), QPointF(r.right() - 3, r.bottom() - 6), 4, 8)


class Spine(QWidget):
    """The left edge of the window: home, groups of tools, and the menu."""
    home = Signal()
    group = Signal(str)
    GROUPS = [("edit", "edit_pdf", "문서 편집"), ("comment", "comments", "메모"), ("sign", "sign", "서명"),
              ("organize", "organize", "페이지"), ("export", "convert", "변환"), ("protect", "lock", "보호"),
              ("", "tools", "모든 도구")]

    def __init__(self, logo: QIcon):
        super().__init__()
        self.setObjectName("spine")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedWidth(78)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 10, 0, 8)
        lay.setSpacing(2)
        pic = QLabel()
        pic.setPixmap(logo.pixmap(QSize(40, 40), _scale()))
        lay.addWidget(pic, 0, Qt.AlignmentFlag.AlignHCenter)
        name = QLabel(APP_NAME)
        name.setObjectName("spineName")
        lay.addWidget(name, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(6)
        self.home_btn = SpineButton("home", "홈", "홈 · 최근 파일")
        self.home_btn.clicked.connect(lambda: self.home.emit())
        lay.addWidget(self.home_btn)
        self.buttons: dict[str, SpineButton] = {}
        for key, ico, label in self.GROUPS:
            b = SpineButton(ico, label, f"{label} (다시 누르면 접힘)")
            b.clicked.connect(lambda _=False, k=key: self.group.emit(k))
            lay.addWidget(b)
            self.buttons[key] = b
        lay.addStretch(1)
        self.menu_btn = SpineButton("menu", "메뉴")
        self.menu_btn.setCheckable(False)
        self.menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        lay.addWidget(self.menu_btn)

    def show_state(self, has_document: bool, group: str | None) -> None:
        """``group``: the group whose folio is open, None when it is folded away."""
        self.home_btn.setChecked(not has_document)
        for key, b in self.buttons.items():
            b.setVisible(has_document)
            b.setChecked(has_document and key == group)


class FoldShadow(QWidget):
    """The shade the folio throws on the desk beside it."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, _):
        shade = QLinearGradient(0, 0, self.width(), 0)
        shade.setColorAt(0, QColor(70, 52, 15, 46))
        shade.setColorAt(1, QColor(70, 52, 15, 0))
        QPainter(self).fillRect(self.rect(), shade)


class LookCard(QFrame):
    """Look of the chosen text; every change is seen on the page at once."""
    applied = Signal(dict)  # all that differs from the look at first, for ``PdfDocument.restyle``
    more = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("lookCard")
        self._filled = False
        self._start: dict = {}
        self._told: dict = {}  # the changes sent last
        self._timer = QTimer(self)  # a number typed digit by digit is one change
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.send)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(6)
        head = QHBoxLayout()
        t = QLabel("고른 글자 모양")
        t.setObjectName("cardTitle")
        head.addWidget(t, 1)
        self.what = QLabel()
        self.what.setObjectName("badge")
        head.addWidget(self.what)
        lay.addLayout(head)
        self.hint = QLabel("글자를 Ctrl+클릭하거나 빈 곳에서 끌어 고르면 여기서 바로 바꿀 수 있어요.")
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        self.body = QWidget()
        lay.addWidget(self.body)
        g = QGridLayout(self.body)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(6)
        g.setColumnStretch(0, 1)
        g.setColumnStretch(1, 1)
        self.family = QComboBox()
        self.family.setMaxVisibleItems(18)
        self.family.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.family.setMinimumContentsLength(8)
        g.addWidget(self.family, 0, 0, 1, 2)
        self.size = self._box(1, 500, " pt", .5, 1, "글자 크기")
        self.stretch = self._box(30, 300, " %", 5, 0, "장평: 글자 폭. 100%가 지금 폭입니다.")
        self.gap = self._box(-20, 50, " pt", .1, 1, "자간: 글자 사이에 더할 간격. 0이 지금 간격입니다.")
        self.bold, self.italic = QToolButton(), QToolButton()
        for b, text in ((self.bold, "굵게"), (self.italic, "기울임")):
            b.setObjectName("chip")
            b.setText("가")
            b.setToolTip(text)
            b.setAccessibleName(text)
            f = b.font()
            f.setBold(b is self.bold)
            f.setItalic(b is self.italic)
            b.setFont(f)
            b.setFixedWidth(32)
            b.setCheckable(True)
            b.toggled.connect(self._touched)
        self.color = ColorButton(QColor("black"))
        self.color.setToolTip("글자 색")
        self.color.colorChanged.connect(self._touched)
        self.family.currentIndexChanged.connect(self._touched)
        row = QHBoxLayout()
        row.setSpacing(5)
        for b in (self.bold, self.italic):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.color)
        g.addWidget(self._named("크기", self.size), 1, 0)
        side = QWidget()
        row.setContentsMargins(0, 0, 0, 0)
        side.setLayout(row)
        g.addWidget(side, 1, 1, Qt.AlignmentFlag.AlignBottom)
        g.addWidget(self._named("장평", self.stretch), 2, 0)
        g.addWidget(self._named("자간", self.gap), 2, 1)
        self.more_btn = QPushButton("자세히…")
        self.more_btn.setToolTip("미리보기, 굵기·기울기·불투명도, 밑줄·취소선")
        self.more_btn.clicked.connect(lambda: self.more.emit())
        self.reset_btn = QPushButton("원래대로")
        self.reset_btn.setToolTip("여기서 바꾼 모양을 모두 되돌립니다")
        self.reset_btn.clicked.connect(self.reset)
        g.addWidget(self.more_btn, 3, 0)
        g.addWidget(self.reset_btn, 3, 1)
        self.show_spans([])

    def _box(self, low, high, suffix, step, decimals, tip) -> QDoubleSpinBox:
        b = QDoubleSpinBox()
        b.setRange(low, high)
        b.setDecimals(decimals)
        b.setSingleStep(step)
        b.setSuffix(suffix)
        b.setToolTip(tip)
        b.setMinimumWidth(60)
        b.valueChanged.connect(self._touched)
        b.editingFinished.connect(self.send)
        return b

    @staticmethod
    def _named(label: str, w: QWidget) -> QWidget:
        out = QWidget()
        v = QVBoxLayout(out)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(1)
        t = QLabel(label)
        t.setObjectName("small")
        v.addWidget(t)
        v.addWidget(w)
        return out

    def show_spans(self, spans: list) -> None:
        """Start from the look of the first of ``spans``."""
        self.hint.setVisible(not spans)
        self.body.setVisible(bool(spans))
        self.what.setVisible(bool(spans))
        self._start, self._told = {}, {}  # nothing counts as changed while the values are put in
        self._timer.stop()
        if not spans:
            return
        if not self._filled:
            self._filled = True
            self.family.addItem(KEEP_FONT)
            for names in fonts.families():
                self.family.insertSeparator(self.family.count())
                self.family.addItems(names)
        s = spans[0]
        self._letters = sum(len(x.text.strip()) for x in spans)
        self.what.setText(f"{self._letters}자")
        self.family.setItemText(0, f"그대로 ({fonts.strip_subset(s.font) or '이름 없음'})")
        self.family.setToolTip(self.family.itemText(0))
        self.family.setCurrentIndex(0)
        self.size.setValue(round(s.size, 1))
        self.stretch.setValue(100)
        self.gap.setValue(0)
        self.bold.setChecked(s.is_bold)
        self.italic.setChecked(s.is_italic)
        self.color.setColor(rgb_to_qcolor(s.color))
        self._start = {"size": self.size.value(), "color": QColor(self.color.color()), "bold": s.is_bold,
                       "italic": s.is_italic}
        self._touched()

    def changes(self) -> dict:
        """Only what was changed, so that a mixed choice keeps the rest as it is."""
        if not self._start:
            return {}
        out = {}
        if self.family.currentIndex() > 0:
            out["family"] = self.family.currentText()
        if abs(self.size.value() - self._start["size"]) >= .05:
            out["size"] = self.size.value()
        if self.color.color() != self._start["color"]:
            out["color"] = qcolor_to_rgb(self.color.color())
        for key, b in (("bold", self.bold), ("italic", self.italic)):
            if b.isChecked() != self._start[key]:
                out[key] = b.isChecked()
        if self.stretch.value() != 100 or abs(self.gap.value()) >= .05:
            out["look"] = Look(stretch=self.stretch.value() / 100, spacing=self.gap.value())
        return out

    def _touched(self, *_):
        now = self.changes()
        self.reset_btn.setEnabled(bool(now))
        if now != self._told:
            self._timer.start(300 if self._letters < 1500 else 900)
        else:
            self._timer.stop()

    def send(self) -> None:
        """Have the changes made now, if there are new ones."""
        self._timer.stop()
        now = self.changes()
        if self._start and now != self._told:
            self._told = now
            self.applied.emit(now)

    def reset(self) -> None:
        self.family.setCurrentIndex(0)
        self.size.setValue(self._start["size"])
        self.color.setColor(self._start["color"])
        self.stretch.setValue(100)
        self.gap.setValue(0)
        self.bold.setChecked(self._start["bold"])
        self.italic.setChecked(self._start["italic"])
        self._touched()
        self.send()


# ====================================================================== home page
class HomeCard(QPushButton):
    """A command of the home page: icon, name and a line about it."""

    def __init__(self, action: QAction, about: str):
        super().__init__()
        self.setObjectName("card")
        self.setAccessibleName(action.text().rstrip("."))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(62)
        self.clicked.connect(lambda: action.trigger())
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 8, 12, 8)
        h.setSpacing(12)
        pic = QLabel()
        pic.setObjectName("cardIcon")
        pic.setFixedSize(38, 38)
        pic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pic.setPixmap(icon(action.property("iconName"), ACCENT).pixmap(QSize(24, 24), _scale()))
        h.addWidget(pic)
        v = QVBoxLayout()
        v.setSpacing(1)
        name, what = QLabel(action.text().rstrip(".")), QLabel(about)
        name.setObjectName("cardName")
        what.setObjectName("small")
        v.addWidget(name)
        v.addWidget(what)
        h.addLayout(v, 1)
        for w in (pic, name, what):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


def file_size(n: int) -> str:
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{max(1, round(n / 1024))} KB"


def file_menu(parent: QWidget, path: str, at) -> None:
    """What can be done with a recent file, at the right button of the mouse."""
    m = QMenu(parent)
    m.addAction("열기", lambda: parent.openFile.emit(path))
    m.addAction("목록에서 지우기", lambda: parent.forget.emit(path))
    m.exec(at)
    m.deleteLater()


class BookShelf(QWidget):
    """Recent files as books: the larger the file, the thicker the book."""
    openFile = Signal(str)
    forget = Signal(str)  # take the file off the list; the file itself stays
    GAP, BOARD = 10, 9

    def __init__(self):
        super().__init__()
        self.books: list[tuple[Path, int, datetime]] = []
        self.at = -1
        self.setMinimumHeight(250)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("최근 파일 책장")

    def set_books(self, books: list[tuple[Path, int, datetime]]) -> None:
        self.books, self.at = books, -1
        self.update()

    def places(self) -> list[QRectF]:
        """Where each book stands, without the lift of the one pointed at."""
        if not self.books:
            return []
        wide = [62 + 13 * min(4.0, max(0.0, math.log10(max(size, 1) / 30000))) for _, size, _ in self.books]
        room = self.width() - 16 - self.GAP * (len(wide) - 1)
        squeeze = min(1.0, room / sum(wide))
        x, floor, out = 8.0, self.height() - self.BOARD, []
        for (path, _, _), w in zip(self.books, wide):
            tall = (floor - 14) * (.76 + .24 * (zlib.crc32(path.name.encode()) % 100) / 100)
            out.append(QRectF(x, floor - tall, w * squeeze, tall))
            x += w * squeeze + self.GAP
        return out

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        floor = self.height() - self.BOARD
        for i, ((path, _, when), r) in enumerate(zip(self.books, self.places())):
            self._paint_book(p, i, path, when, r.translated(0, -8) if i == self.at else r)
        wood = QLinearGradient(0, floor, 0, self.height())
        wood.setColorAt(0, QColor("#ecd3a0"))
        wood.setColorAt(1, QColor("#d3b073"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(wood)
        p.drawRoundedRect(QRectF(0, floor, self.width(), self.BOARD), 2, 2)
        if not self.books:
            p.setPen(QColor("#6b6353"))
            p.drawText(self.rect().adjusted(0, 0, 0, -self.BOARD), Qt.AlignmentFlag.AlignCenter,
                       "아직 꽂힌 문서가 없습니다.\nPDF 파일을 이 창으로 끌어다 놓아도 열립니다.")

    def _paint_book(self, p: QPainter, i: int, path: Path, when: datetime, r: QRectF):
        dark, light = (ACCENT, "#1b7a69") if i % 2 == 0 else (ACCENT_DARK, "#17604f")
        body = QLinearGradient(r.left(), 0, r.right(), 0)  # a rounded back
        body.setColorAt(0, QColor(dark).darker(118))
        body.setColorAt(.22, QColor(light))
        body.setColorAt(.6, QColor(dark))
        body.setColorAt(1, QColor(dark).darker(125))
        p.setPen(QPen(QColor(GOLD_PALE), 1.6) if i == self.at else Qt.PenStyle.NoPen)
        p.setBrush(body)
        p.drawRoundedRect(r, 3, 3)
        p.setPen(QPen(QColor(GOLD), 1.2))
        for y in (r.top() + 10, r.top() + 14, r.bottom() - 32):
            p.drawLine(QPointF(r.left() + 7, y), QPointF(r.right() - 7, y))
        f = QFont(self.font())
        f.setPointSizeF(9.5)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(GOLD_PALE))
        area = QRectF(r.left() + 6, r.top() + 22, r.width() - 12, r.height() - 60)
        how = QTextOption(Qt.AlignmentFlag.AlignCenter)
        how.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        p.drawText(area, self._title(path.stem, QFontMetrics(f), area), how)
        f.setPointSizeF(8.5)
        p.setFont(f)
        p.drawText(QRectF(r.left(), r.bottom() - 28, r.width(), 22), Qt.AlignmentFlag.AlignCenter,
                   when.strftime("%m.%d"))

    @staticmethod
    def _title(name: str, m: QFontMetrics, area: QRectF) -> str:
        """The name, cut to the lines there is room for."""
        name = name.replace("_", " ")
        flags = Qt.AlignmentFlag.AlignCenter.value | Qt.TextFlag.TextWrapAnywhere.value
        room = area.toRect()
        high = min(room.height(), m.lineSpacing() * 6)
        shown = name
        while len(shown) > 2 and m.boundingRect(QRect(0, 0, room.width(), 10000), flags, shown).height() > high:
            shown = shown[:-2].rstrip("… ") + "…"
        return shown

    def _book_at(self, pos) -> int:
        return next((i for i, r in enumerate(self.places()) if r.adjusted(-4, -8, 4, 0).contains(pos)), -1)

    def _point(self, i: int):
        if i != self.at:
            self.at = i
            self.setCursor(Qt.CursorShape.PointingHandCursor if i >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()

    def mouseMoveEvent(self, e):
        self._point(self._book_at(e.position()))
        if self.at >= 0:
            path, size, when = self.books[self.at]
            QToolTip.showText(e.globalPosition().toPoint(),
                              f"{path.name}\n{path.parent}\n{file_size(size)} · {when:%Y-%m-%d %H:%M}", self)

    def leaveEvent(self, _):
        self._point(-1)

    def mouseReleaseEvent(self, e):
        i = self._book_at(e.position())
        if e.button() == Qt.MouseButton.LeftButton and i >= 0:
            self.openFile.emit(str(self.books[i][0]))

    def contextMenuEvent(self, e):
        i = self._book_at(QPointF(e.pos()))
        if i >= 0:
            file_menu(self, str(self.books[i][0]), e.globalPos())

    def keyPressEvent(self, e):
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(e.key())
        if step and self.books:
            self._point(max(0, min(len(self.books) - 1, self.at + step)))
        elif e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) and self.at >= 0:
            self.openFile.emit(str(self.books[self.at][0]))
        elif e.key() == Qt.Key.Key_Delete and self.at >= 0:
            self.forget.emit(str(self.books[self.at][0]))
        else:
            super().keyPressEvent(e)


class FileRow(QStyledItemDelegate):
    """Name and folder of a file, with its date at the right."""

    def sizeHint(self, opt, index) -> QSize:
        return self.parent().gridSize()

    @staticmethod
    def cross(row: QRect) -> QRect:
        """Where the row has its button to take the file off the list."""
        return QRect(row.right() - 36, row.center().y() - 12, 26, 26)

    def paint(self, p: QPainter, opt, index):
        path, when = index.data(Qt.ItemDataRole.UserRole), index.data(Qt.ItemDataRole.UserRole + 1)
        path = Path(path)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(opt.rect).adjusted(4, 3, -4, -3)
        over = bool(opt.state & (QStyle.StateFlag.State_MouseOver | QStyle.StateFlag.State_HasFocus))
        p.setPen(QPen(QColor(ACCENT if over else "#e0d8c5"), 1))
        p.setBrush(QColor("white"))
        p.drawRoundedRect(r, 6, 6)
        icon("pdf", ACCENT).paint(p, int(r.left()) + 10, int(r.center().y()) - 11, 22, 22)
        text = r.adjusted(42, 5, -122, -5)
        half = text.height() / 2
        f = QFont(opt.font)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#1b1f1d"))
        name = QFontMetrics(f).elidedText(path.name, Qt.TextElideMode.ElideMiddle, int(text.width()))
        p.drawText(QRectF(text.left(), text.top(), text.width(), half), Qt.AlignmentFlag.AlignVCenter, name)
        f.setBold(False)
        f.setPointSizeF(9)
        p.setFont(f)
        p.setPen(QColor("#6b6353"))
        folder = QFontMetrics(f).elidedText(str(path.parent), Qt.TextElideMode.ElideMiddle, int(text.width()))
        p.drawText(QRectF(text.left(), text.top() + half, text.width(), half), Qt.AlignmentFlag.AlignVCenter, folder)
        p.drawText(r.adjusted(0, 0, -40, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                   when.strftime("%Y.%m.%d"))
        cross = self.cross(opt.rect)
        hot = self.parent().hot == index.row()
        if hot:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#f6e3df"))
            p.drawRoundedRect(cross, 5, 5)
        icon("close", "#b3372a" if hot else "#8d8574").paint(p, cross.adjusted(5, 5, -5, -5))
        p.restore()


class FileList(QListWidget):
    """The same files with their folders, in two columns where there is room."""
    openFile = Signal(str)
    forget = Signal(str)
    ROW = 54

    def __init__(self):
        super().__init__()
        self.hot = -1  # the row whose cross the mouse is on
        self.itemClicked.connect(lambda it: self.openFile.emit(it.data(Qt.ItemDataRole.UserRole)))
        self.itemActivated.connect(lambda it: self.openFile.emit(it.data(Qt.ItemDataRole.UserRole)))
        self.setObjectName("files")
        self.setItemDelegate(FileRow(self))
        self.setFlow(QListWidget.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMouseTracking(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def set_files(self, books: list[tuple[Path, int, datetime]]) -> None:
        self.clear()
        self.hot = -1
        for path, size, when in books:
            it = QListWidgetItem(path.name)
            it.setData(Qt.ItemDataRole.UserRole, str(path))
            it.setData(Qt.ItemDataRole.UserRole + 1, when)
            it.setToolTip(f"{path}\n{file_size(size)}")
            self.addItem(it)
        self._fit()

    def _cross_at(self, pos) -> int:
        it = self.itemAt(pos)
        return self.row(it) if it and FileRow.cross(self.visualItemRect(it)).contains(pos) else -1

    def _point(self, row: int):
        if row != self.hot:
            self.hot = row
            self.viewport().update()

    def mouseMoveEvent(self, e):
        self._point(self._cross_at(e.position().toPoint()))
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        self._point(-1)
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        if self._cross_at(e.position().toPoint()) < 0:  # the cross must not open the file
            super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e):
        if self._cross_at(e.position().toPoint()) < 0:
            super().mouseDoubleClickEvent(e)

    def mouseReleaseEvent(self, e):
        row = self._cross_at(e.position().toPoint())
        if row < 0:
            super().mouseReleaseEvent(e)
        elif e.button() == Qt.MouseButton.LeftButton:
            self.forget.emit(self.item(row).data(Qt.ItemDataRole.UserRole))

    def viewportEvent(self, e):
        if e.type() == QEvent.Type.ToolTip and self._cross_at(e.pos()) >= 0:
            QToolTip.showText(e.globalPos(), "목록에서 지우기 (파일은 그대로 둡니다)", self)
            return True
        return super().viewportEvent(e)

    def contextMenuEvent(self, e):
        it = self.itemAt(e.pos())
        if it:
            file_menu(self, it.data(Qt.ItemDataRole.UserRole), e.globalPos())

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Delete and self.currentItem():
            self.forget.emit(self.currentItem().data(Qt.ItemDataRole.UserRole))
        else:
            super().keyPressEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def _fit(self):
        columns = 2 if self.width() >= 640 else 1
        self.setGridSize(QSize(max(100, (self.width() - 2) // columns), self.ROW))
        self.setFixedHeight(math.ceil(self.count() / columns) * self.ROW + 2)
