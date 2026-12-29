"""Dialog windows."""

from __future__ import annotations

import math
from datetime import date
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QCursor, QFont, QFontMetrics, QIcon, QImage, QPainter, QPainterPath, QPen,
                           QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QColorDialog, QComboBox,
                               QCompleter, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton, QScrollArea,
                               QSlider, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from . import fonts
from .common import AUTO_FONT, IMAGE_FILTER, qcolor_to_rgb
from .document import Look
from .icons import icon


class ColorButton(QToolButton):
    colorChanged = Signal(QColor)

    def __init__(self, color=QColor("black"), parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        self.setToolTip("색 고르기")
        self.clicked.connect(self._pick)
        self._paint()

    def color(self) -> QColor:
        return self._color

    def setColor(self, c: QColor) -> None:
        self._color = QColor(c)
        self._paint()

    def _paint(self):
        pm = QPixmap(22, 22)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("#6b7280"), 1))
        p.setBrush(self._color)
        p.drawRoundedRect(2, 2, 18, 18, 4, 4)
        p.end()
        self.setIcon(QIcon(pm))

    def _pick(self):
        c = QColorDialog.getColor(self._color, self, "색 고르기")
        if c.isValid():
            self.setColor(c)
            self.colorChanged.emit(c)


SIDES = {"left": "왼쪽", "center": "가운데", "right": "오른쪽"}


class TextDialog(QDialog):
    def __init__(self, parent, title, text="", size=12.0, color=QColor("black"),
                 bold=False, italic=False, preview=None, auto_font=AUTO_FONT, family=None,
                 slant=None, opacity=1.0, fixed_text=False, whole=None, side=None):
        """``preview(text, size, color, family, bold, italic)`` -> (QPixmap, note) also turns on
        the choice of font. ``auto_font`` names the automatic choice, ``family`` is the
        font to start with. ``slant`` (not None) and ``opacity`` add the finer settings,
        which ``preview`` then gets as a last argument. ``fixed_text``: only the look is
        to be changed. ``whole``: (text, lines, where to start typing) of the paragraph
        ``text`` is a line of, to choose between the two; ``side``: how the line is aligned
        ("left", "center", "right"), to choose another side."""
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(440, 280)
        lay = QVBoxLayout(self)
        self.edit = QPlainTextEdit(text)
        self.whole = self.side = None
        if whole is not None:
            self._add_scope(lay, text, whole)
        self.edit.setPlaceholderText("여기에 글자를 입력하세요 (줄바꿈 가능)")
        lay.addWidget(self.edit)
        form = QFormLayout()
        self.size = QDoubleSpinBox()
        self.size.setRange(1, 500)
        self.size.setDecimals(1)
        self.size.setSingleStep(0.5)
        self.size.setSuffix(" pt")
        self.size.setValue(round(size, 1))
        self.color = ColorButton(color)
        self.family = None
        if preview is not None:
            self._add_font_choice(form, bold, italic, auto_font, family)
        form.addRow("크기", self.size)
        form.addRow("색", self.color)
        if side is not None:
            self.side = QComboBox()
            self.side.setToolTip("글자 수가 달라질 때 제자리에 둘 쪽. 자동은 원본의 맞춤을 따릅니다.")
            for name, value in ((f"자동 ({SIDES[side]})", "auto"), *((v, k) for k, v in SIDES.items())):
                self.side.addItem(name, value)
            form.addRow("맞춤", self.side)
            self._scope_changed()
        self.finer = None
        if slant is not None:
            self._add_finer(form, slant, opacity)
        self._start = (self.size.value(), QColor(color))
        if fixed_text:
            self.edit.setReadOnly(True)
            self.edit.setMaximumHeight(64)
            self.edit.setStyleSheet("color:#6b7280;background:#f3f4f6;")
        lay.addLayout(form)
        if preview is not None:
            self._add_preview(lay, preview)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("확인")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.edit.setFocus()
        if whole is None:
            self.edit.selectAll()

    def _add_scope(self, lay, line, whole):
        text, count, start = whole
        self._texts = {True: text, False: line}  # each keeps what was typed into it
        self.whole = QRadioButton(f"문단 전체 ({count}줄, 줄바꿈 자동)")
        only = QRadioButton("이 줄만")
        self.whole.setChecked(True)
        row = QHBoxLayout()
        row.setSpacing(18)
        row.addWidget(self.whole)
        row.addWidget(only)
        row.addStretch(1)
        lay.addLayout(row)
        self.edit.setPlainText(text)
        at = self.edit.textCursor()
        at.setPosition(min(start, len(text)))
        self.edit.setTextCursor(at)

        def switch(on):
            self._texts[not on] = self.edit.toPlainText()
            self.edit.setPlainText(self._texts[on])
            self._scope_changed()
        self.whole.toggled.connect(switch)

    def _scope_changed(self):
        if self.side is not None:  # a paragraph keeps its own way
            self.side.setEnabled(not self.is_whole())

    def is_whole(self) -> bool:
        """Whether the text is that of the whole paragraph."""
        return self.whole is not None and self.whole.isChecked()

    def align(self) -> str:
        return "auto" if self.side is None else self.side.currentData()

    def _add_font_choice(self, form, bold, italic, auto_font, family):
        self.family = QComboBox()
        self.family.setEditable(True)
        self.family.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.family.setMaxVisibleItems(18)
        self.family.addItem(auto_font)
        korean, others = fonts.families()
        for group in (korean, others):
            self.family.insertSeparator(self.family.count())
            self.family.addItems(group)
        if family:
            self.family.setCurrentIndex(max(0, self.family.findText(family)))
        find = self.family.completer()
        find.setFilterMode(Qt.MatchFlag.MatchContains)
        find.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.family.lineEdit().editingFinished.connect(self._fix_family)
        form.addRow("글꼴", self.family)
        self._style = (bold, italic)  # as it is in the document
        self.bold, self.italic = QCheckBox("굵게"), QCheckBox("기울임")
        self.bold.setChecked(bold)
        self.italic.setChecked(italic)
        row = QHBoxLayout()
        row.setSpacing(18)
        row.addWidget(self.bold)
        row.addWidget(self.italic)
        row.addStretch(1)
        form.addRow("글꼴 스타일", row)

    def _add_finer(self, form, slant, opacity):
        def box(low, high, value, suffix, step=1.0, decimals=0, tip=""):
            b = QDoubleSpinBox()
            b.setRange(low, high)
            b.setDecimals(decimals)
            b.setSingleStep(step)
            b.setSuffix(suffix)
            b.setValue(value)
            b.setToolTip(tip)
            return b

        self.weight = QSlider(Qt.Orientation.Horizontal)
        self.weight.setRange(-10, 20)
        self.weight.setTickInterval(5)
        self.weight.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.weight.setToolTip("가운데 표시(0)가 지금 굵기입니다. 왼쪽은 가늘게, 오른쪽은 굵게.")
        shown = QLabel("0")
        shown.setMinimumWidth(28)
        self.weight.valueChanged.connect(lambda v: shown.setText(f"{v:+d}" if v else "0"))
        row = QHBoxLayout()
        row.addWidget(self.weight, 1)
        row.addWidget(shown)
        form.addRow("굵기 조절", row)
        self._angle = round(math.degrees(math.atan(slant)), 1)
        self.angle = box(-45, 45, self._angle, "°", 1, 1, "오른쪽으로 기울이면 +, 왼쪽은 −. 보통 기울임은 12°입니다.")
        self.stretch = box(30, 300, 100, " %", 5, 0, "글자 폭. 100%가 지금 폭입니다.")
        self.gap = box(-20, 50, 0, " pt", 0.1, 1, "글자 사이에 더할 간격. 0이 지금 간격입니다.")
        self._opacity = round(100 * opacity)
        self.opacity = box(5, 100, self._opacity, " %", 5, 0, "100%면 완전히 불투명합니다.")
        self.underline, self.strike = QCheckBox("밑줄 넣기"), QCheckBox("취소선 넣기")
        for label, a, second, b in (("기울기", self.angle, "불투명도", self.opacity),
                                    ("장평", self.stretch, "자간", self.gap)):
            row = QHBoxLayout()
            row.addWidget(a, 1)
            row.addWidget(QLabel(second))
            row.addWidget(b, 1)
            form.addRow(label, row)
        row = QHBoxLayout()
        row.setSpacing(18)
        row.addWidget(self.underline)
        row.addWidget(self.strike)
        row.addStretch(1)
        form.addRow("줄", row)
        self.finer = (self.weight.valueChanged, self.angle.valueChanged, self.stretch.valueChanged,
                      self.gap.valueChanged, self.opacity.valueChanged, self.underline.toggled,
                      self.strike.toggled)

    def look(self) -> Look | None:
        if self.finer is None:
            return None
        angle, seen = self.angle.value(), self.opacity.value()
        return Look(self.weight.value() * 0.004,
                    math.tan(math.radians(angle)) if abs(angle - self._angle) > 0.04 else None,
                    self.stretch.value() / 100, self.gap.value(),
                    seen / 100 if abs(seen - self._opacity) > 0.5 else None,
                    self.underline.isChecked(), self.strike.isChecked())

    def changed(self) -> dict:
        """Size and colour for ``restyle``: None where they were left alone."""
        size, color = self.size.value(), self.color.color()
        return {"size": None if abs(size - self._start[0]) < 0.05 else size,
                "color": None if color == self._start[1] else qcolor_to_rgb(color)}

    def _add_preview(self, lay, preview):
        self._preview = preview
        self.resize(560, 500 if self.finer is None else 660)
        if self.whole is not None:
            self.resize(740, 760)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color:#4b5563;")
        self.view = QLabel()
        self.view.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        area = QScrollArea()
        area.setWidget(self.view)
        area.setWidgetResizable(True)
        area.setMinimumHeight(110 if self.whole is None else 190)
        lay.addWidget(QLabel("미리보기"))
        lay.addWidget(area)
        lay.addWidget(self.note)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(350)
        self._timer.timeout.connect(self._show_preview)
        if self.side is not None:
            self.side.currentIndexChanged.connect(lambda *_: self._timer.start())
        for changed in (self.edit.textChanged, self.size.valueChanged, self.color.colorChanged,
                        self.family.currentIndexChanged, self.bold.toggled, self.italic.toggled,
                        *(self.finer or ())):
            changed.connect(lambda *_: self._timer.start())
        self._show_preview()

    def _fix_family(self):
        """Typed text that is no font name goes back to the last valid choice."""
        i = self.family.findText(self.family.currentText(), Qt.MatchFlag.MatchFixedString)
        if i >= 0:
            self.family.setCurrentIndex(i)
        else:
            self.family.setEditText(self.family.itemText(self.family.currentIndex()))

    def font_choice(self):
        """(family or None for automatic, bold, italic); None = as in the document"""
        if self.family is None:
            return None, None, None
        i = self.family.currentIndex()
        style = (self.bold.isChecked(), self.italic.isChecked())
        if i <= 0:
            return (None, *(style if style != self._style else (None, None)))
        return (self.family.itemText(i), *style)

    def _show_preview(self):
        text, size, color = self.values()
        QApplication.setOverrideCursor(QCursor(Qt.CursorShape.WaitCursor))
        try:
            pixmap, note = self._preview(text, size, color, *self.font_choice(),
                                         *(() if self.finer is None else (self.look(),)),
                                         **({} if self.side is None else
                                            {"whole": self.is_whole(), "align": self.align()}))
            self.view.setPixmap(pixmap)
            self.note.setText(note)
        except Exception as e:  # noqa: BLE001 - shown to the user, the edit itself is not done
            self.view.clear()
            self.note.setText(str(e))
        finally:
            QApplication.restoreOverrideCursor()

    def accept(self):
        if self.family is not None:
            self._fix_family()
        super().accept()

    def values(self):
        return self.edit.toPlainText(), self.size.value(), qcolor_to_rgb(self.color.color())


class ReplaceDialog(QDialog):
    def __init__(self, parent, initial=""):
        super().__init__(parent)
        self.setWindowTitle("찾아 바꾸기")
        form = QFormLayout(self)
        self.find = QLineEdit(initial)
        self.repl = QLineEdit()
        form.addRow("찾을 글자", self.find)
        form.addRow("바꿀 글자", self.repl)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("모두 바꾸기")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)


# ====================================================================== page view


# ====================================================================== forms for the tools
class FormDialog(QDialog):
    """A titled form; add rows, then ``run()``."""

    def __init__(self, parent, title: str, intro: str = "", ok: str = "확인", width: int = 430):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(width)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(20, 18, 20, 16)
        self.lay.setSpacing(12)
        if intro:
            t = QLabel(intro)
            t.setWordWrap(True)
            t.setObjectName("hint")
            self.lay.addWidget(t)
        self.form = QFormLayout()
        self.form.setSpacing(10)
        self.lay.addLayout(self.form)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(ok)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.check = None  # called on OK; gives a message when something is wrong

    def add(self, label: str, widget):
        self.form.addRow(label, widget)
        return widget

    def accept(self):
        problem = self.check() if self.check else None
        if problem:
            QMessageBox.warning(self, self.windowTitle(), problem)
            return
        super().accept()

    def run(self) -> bool:
        self.lay.addWidget(self.buttons)
        return bool(self.exec())


def spin(value, low, high, suffix="", decimals=0, step=1.0):
    s = QDoubleSpinBox()
    s.setDecimals(decimals)
    s.setRange(low, high)
    s.setSingleStep(step)
    s.setSuffix(suffix)
    s.setValue(value)
    return s


def page_choice() -> QLineEdit:
    e = QLineEdit()
    e.setPlaceholderText("비우면 전체  (예: 1-3, 5)")
    return e


class FileListDialog(FormDialog):
    """Files to be joined, in order."""

    def __init__(self, parent, title, intro, ok, choose, files=()):
        """``choose()`` asks for more files."""
        super().__init__(parent, title, intro, ok, 560)
        self.list = QListWidget()
        self.list.setObjectName("recent")
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setMinimumHeight(230)
        self.lay.insertWidget(1, self.list)
        row = QHBoxLayout()
        for text, slot in (("파일 추가", lambda: self.put(choose())), ("위로", lambda: self.shift(-1)),
                           ("아래로", lambda: self.shift(1)), ("빼기", self.take)):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, s=slot: s())
            row.addWidget(b)
        row.addStretch(1)
        self.lay.insertLayout(2, row)
        self.put(files)

    def put(self, files):
        for f in files:
            it = QListWidgetItem(icon("pdf", "#c43d3d"), Path(f).name)
            it.setData(Qt.ItemDataRole.UserRole, str(f))
            it.setToolTip(str(f))
            self.list.addItem(it)

    def shift(self, step):
        i = self.list.currentRow()
        if 0 <= i < self.list.count() and 0 <= i + step < self.list.count():
            self.list.insertItem(i + step, self.list.takeItem(i))
            self.list.setCurrentRow(i + step)

    def take(self):
        for it in self.list.selectedItems():
            self.list.takeItem(self.list.row(it))

    def files(self) -> list[str]:
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]


# ====================================================================== stamps and signatures
def to_png(img: QImage) -> bytes:
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(data)


def trimmed(img: QImage) -> QImage:
    """Without the empty border."""
    img = img.convertToFormat(QImage.Format.Format_ARGB32)
    alpha = _alpha_rows(img)
    rows, cols = [any(r) for r in alpha], [any(c) for c in zip(*alpha)]
    if not any(rows):
        return QImage()
    y0, y1 = rows.index(True), len(rows) - rows[::-1].index(True)
    x0, x1 = cols.index(True), len(cols) - cols[::-1].index(True)
    return img.copy(x0, y0, x1 - x0, y1 - y0)


def _alpha_rows(img: QImage) -> list[bytes]:
    raw, stride = bytes(img.constBits()), img.bytesPerLine()
    return [raw[y * stride + 3:y * stride + img.width() * 4:4] for y in range(img.height())]


def text_picture(text: str, color: QColor, *, frame=False, small="", family="Malgun Gothic",
                 italic=False, px=96) -> QImage:
    """Text as a picture on a transparent ground; ``frame`` makes it a stamp."""
    f = QFont(family)
    f.setPixelSize(px)
    f.setBold(frame)
    f.setItalic(italic)
    g = QFont("Malgun Gothic")
    g.setPixelSize(px // 3)
    fm, gm = QFontMetrics(f), QFontMetrics(g)
    pad = px // 3 if frame else px // 6
    wide = max(fm.horizontalAdvance(text) + (px // 4 if italic else 0), gm.horizontalAdvance(small) if small else 0)
    high = fm.height() + (gm.height() if small else 0)
    img = QImage(wide + 2 * pad, high + 2 * pad // (1 if frame else 2), QImage.Format.Format_ARGB32)
    img.fill(0)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(color, px // 14))
    if frame:
        m = px // 14
        p.drawRoundedRect(img.rect().adjusted(m, m, -m, -m), px // 6, px // 6)
    p.setFont(f)
    top = pad if frame else pad // 2
    p.drawText(QRect(0, top, img.width(), fm.height()), Qt.AlignmentFlag.AlignCenter, text)
    if small:
        p.setFont(g)
        p.drawText(QRect(0, top + fm.height(), img.width(), gm.height()), Qt.AlignmentFlag.AlignCenter, small)
    p.end()
    return img


def mark_picture(kind: str, color: QColor) -> QImage:
    """The small check, cross and dot for filling in forms."""
    img = QImage(96, 96, QImage.Format.Format_ARGB32)
    img.fill(0)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(color, 11, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    if kind == "check":
        p.drawPolyline([QPoint(14, 52), QPoint(38, 76), QPoint(82, 20)])
    elif kind == "cross":
        p.drawLine(18, 18, 78, 78)
        p.drawLine(78, 18, 18, 78)
    else:
        p.setBrush(color)
        p.drawEllipse(QPoint(48, 48), 22, 22)
    p.end()
    return img


class StampDialog(FormDialog):
    PRESETS = [("승인", "#c62828"), ("검토 완료", "#1565c0"), ("확인", "#c62828"), ("접수", "#1565c0"),
               ("반려", "#c62828"), ("초안", "#616161"), ("대외비", "#c62828"), ("사본", "#1565c0"),
               ("원본대조필", "#c62828"), ("완료", "#2e7d32")]

    def __init__(self, parent, last: dict | None = None):
        super().__init__(parent, "스탬프", "찍을 스탬프를 고르거나 문구를 직접 쓰세요.", "찍기", 460)
        last = last or {}
        grid = QGridLayout()
        for i, (text, color) in enumerate(self.PRESETS):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.setStyleSheet(f"color: {color}; font-weight: 700;")
            b.clicked.connect(lambda _=False, t=text, c=color: self._preset(t, c))
            grid.addWidget(b, i // 5, i % 5)
        self.lay.insertLayout(1, grid)
        self.text = self.add("문구", QLineEdit(last.get("text", "승인")))
        self.color = self.add("색", ColorButton(QColor(last.get("color", "#c62828"))))
        self.date = self.add("", QCheckBox("오늘 날짜 함께 넣기"))
        self.date.setChecked(last.get("date", True))
        self.view = QLabel()
        self.view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.view.setMinimumHeight(110)
        self.lay.addWidget(self.view)
        self.text.textChanged.connect(self._show)
        self.color.colorChanged.connect(self._show)
        self.date.toggled.connect(self._show)
        self.check = lambda: None if self.text.text().strip() else "문구를 쓰세요."
        self._show()

    def _preset(self, text, color):
        self.color.setColor(QColor(color))
        self.text.setText(text)
        self._show()

    def picture(self) -> QImage:
        day = date.today().strftime("%Y.%m.%d") if self.date.isChecked() else ""
        return text_picture(self.text.text().strip() or " ", self.color.color(), frame=True, small=day)

    def _show(self, *_):
        self.view.setPixmap(QPixmap.fromImage(self.picture()).scaled(
            QSize(300, 100), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def choice(self) -> dict:
        return {"text": self.text.text().strip(), "color": self.color.color().name(), "date": self.date.isChecked()}


class _Pad(QWidget):
    """Draw a signature with the mouse or a pen."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(440, 170)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.strokes: list[list] = []

    def mousePressEvent(self, e):
        self.strokes.append([e.position()])

    def mouseMoveEvent(self, e):
        if self.strokes:
            self.strokes[-1].append(e.position())
            self.update()

    def draw(self, p: QPainter):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("#10131a"), 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        for s in self.strokes:
            path = QPainterPath(s[0])
            for a, b in zip(s, s[1:]):  # through the middles: smooth
                path.quadTo(a, (a + b) / 2)
            path.lineTo(s[-1])
            p.drawPath(path)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#fbfcfd"))
        p.setPen(QPen(QColor("#c9ced6"), 1))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.drawLine(24, self.height() - 40, self.width() - 24, self.height() - 40)
        self.draw(p)
        p.end()

    def picture(self) -> QImage:
        img = QImage(self.size() * 3, QImage.Format.Format_ARGB32)
        img.fill(0)
        p = QPainter(img)
        p.scale(3, 3)
        self.draw(p)
        p.end()
        return trimmed(img)


class SignatureDialog(FormDialog):
    FONTS = ["Segoe Script", "Ink Free", "궁서", "맑은 고딕"]

    def __init__(self, parent):
        super().__init__(parent, "서명 만들기", "한 번 만들면 다음부터 클릭만으로 넣을 수 있습니다. "
                         "서명은 이 컴퓨터에만 저장됩니다.", "저장", 500)
        self.tabs = QTabWidget()
        self.lay.insertWidget(1, self.tabs)
        draw = QWidget()
        v = QVBoxLayout(draw)
        self.pad = _Pad()
        v.addWidget(self.pad)
        again = QPushButton("지우고 다시")
        again.setAutoDefault(False)
        again.clicked.connect(lambda: (self.pad.strokes.clear(), self.pad.update()))
        v.addWidget(again, 0, Qt.AlignmentFlag.AlignRight)
        self.tabs.addTab(draw, "그리기")
        typed = QWidget()
        f = QFormLayout(typed)
        self.name = QLineEdit()
        self.face = QComboBox()
        self.face.addItems(self.FONTS)
        self.view = QLabel()
        self.view.setMinimumHeight(90)
        f.addRow("이름", self.name)
        f.addRow("글씨체", self.face)
        f.addRow(self.view)
        self.name.textChanged.connect(self._show)
        self.face.currentTextChanged.connect(self._show)
        self.tabs.addTab(typed, "입력")
        pic = QWidget()
        v = QVBoxLayout(pic)
        b = QPushButton("서명·도장 그림 고르기")
        b.setAutoDefault(False)
        b.clicked.connect(self._pick)
        v.addWidget(b)
        self.clear_white = QCheckBox("흰 바탕을 투명하게")
        self.clear_white.setChecked(True)
        self.clear_white.toggled.connect(self._show_pic)
        v.addWidget(self.clear_white)
        self.pic = QLabel()
        self.pic.setMinimumHeight(100)
        v.addWidget(self.pic, 1)
        self.image = QImage()
        self.tabs.addTab(pic, "그림")
        self.check = lambda: "서명을 그리거나, 이름을 쓰거나, 그림을 고르세요." if self.picture().isNull() else None

    def _show(self, *_):
        img = self.picture() if self.name.text().strip() else QImage()
        self._fit(self.view, img)

    @staticmethod
    def _fit(label, img):
        label.setPixmap(QPixmap() if img.isNull() else QPixmap.fromImage(img).scaled(
            QSize(420, 90), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def _pick(self):
        path, _ = QFileDialog.getOpenFileName(self, "서명·도장 그림", "", IMAGE_FILTER)
        if path:
            self.image = QImage(path)
            if self.image.isNull():
                QMessageBox.warning(self, "그림", "그림을 읽을 수 없습니다.")
            self._show_pic()

    def _show_pic(self, *_):
        self._fit(self.pic, self._picked())

    def _picked(self) -> QImage:
        if self.image.isNull():
            return QImage()
        img = self.image
        if max(img.width(), img.height()) > 900:
            img = img.scaled(900, 900, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        img = img.convertToFormat(QImage.Format.Format_ARGB32)
        if self.clear_white.isChecked() and not self.image.hasAlphaChannel():
            for y in range(img.height()):
                for x in range(img.width()):
                    c = img.pixelColor(x, y)
                    light = min(c.red(), c.green(), c.blue())
                    c.setAlpha(max(0, min(255, (245 - light) * 4)))
                    img.setPixelColor(x, y, c)
        return trimmed(img)

    def picture(self) -> QImage:
        i = self.tabs.currentIndex()
        if i == 0:
            return self.pad.picture()
        if i == 1:
            name = self.name.text().strip()
            return trimmed(text_picture(name, QColor("#10131a"), family=self.face.currentText(), px=140)) if name else QImage()
        return self._picked()
