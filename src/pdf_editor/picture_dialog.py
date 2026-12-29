"""The window "그림 수정": everything about how a picture of the page looks, with a preview."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pymupdf
from PySide6.QtCore import QBuffer, QByteArray, QPointF, QRectF, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QImageIOHandler, QImageReader, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QPushButton, QScrollArea, QSizePolicy, QSlider, QToolButton, QVBoxLayout,
                               QWidget)

from .common import ACCENT, ACCENT_SOFT, pixmap_to_qimage
from .icons import icon
from .pictures import Look, apply_look, read_look

MM = 72 / 25.4
PREVIEW_PIXELS = 1100  # longest side of a picture whose colors are tried

SLIDER = f"""
QSlider::groove:horizontal {{ height: 4px; border-radius: 2px; background: #d3d7dd; }}
QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -6px 0; border-radius: 8px; background: #ffffff;
    border: 1.5px solid {ACCENT}; }}
QSlider::handle:horizontal:hover {{ background: {ACCENT_SOFT}; }}
"""


def read_picture_file(path: str) -> bytes:
    """An image file as bytes a PDF can hold, upright (phones store photos turned)."""
    data = Path(path).read_bytes()
    buf = QBuffer()
    buf.setData(QByteArray(data))
    buf.open(QBuffer.OpenModeFlag.ReadOnly)
    reader = QImageReader(buf)
    kind = bytes(reader.format()).decode()
    upright = reader.transformation() == QImageIOHandler.Transformation.TransformationNone
    if upright and (kind in ("jpeg", "jpg", "png") or not kind):
        return data
    reader.setAutoTransform(True)
    img = reader.read()
    if img.isNull():
        return data  # MuPDF may know it
    out = QByteArray()
    to = QBuffer(out)
    to.open(QBuffer.OpenModeFlag.WriteOnly)
    if kind in ("jpeg", "jpg"):
        img.save(to, "JPEG", 95)
    else:
        img.save(to, "PNG")
    return bytes(out)


class _Preview(QWidget):
    """The page around the picture. A part to keep can be marked with the mouse."""
    picked = Signal(list)  # corners on the page

    def __init__(self):
        super().__init__()
        self.setMinimumSize(420, 400)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.image, self.area, self.outline = QImage(), pymupdf.Rect(0, 0, 1, 1), []
        self.picking, self.start, self.end = False, None, None

    def place(self) -> tuple[float, float, float]:
        """(scale, left, top) of the shown area."""
        k = min((self.width() - 16) / self.area.width, (self.height() - 16) / self.area.height)
        return k, (self.width() - self.area.width * k) / 2, (self.height() - self.area.height * k) / 2

    def set_picking(self, on: bool):
        self.picking, self.start = on, None
        self.setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.ArrowCursor)
        self.update()

    def to_page(self, p: QPointF) -> tuple[float, float]:
        k, x, y = self.place()
        return (p.x() - x) / k + self.area.x0, (p.y() - y) / k + self.area.y0

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        frame = QPainterPath()
        frame.addRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 10, 10)
        p.fillPath(frame, QColor("#e6e8eb"))
        if self.image.isNull():
            return
        k, x, y = self.place()
        p.drawImage(QRectF(x, y, self.area.width * k, self.area.height * k), self.image)
        shape = QPolygonF([QPointF((q[0] - self.area.x0) * k + x, (q[1] - self.area.y0) * k + y)
                           for q in self.outline])
        p.setPen(QPen(QColor(ACCENT), 1.4, Qt.PenStyle.DashLine))
        p.drawPolygon(shape)
        if self.picking and self.start:
            r = QRectF(self.start, self.end).normalized()
            dark = QPainterPath()
            dark.addPolygon(shape)
            dark.closeSubpath()
            hole = QPainterPath()
            hole.addRect(r)
            p.fillPath(dark - hole, QColor(20, 24, 32, 120))
            p.setPen(QPen(QColor(ACCENT), 1.8))
            p.drawRect(r)

    def mousePressEvent(self, e):
        if self.picking and e.button() == Qt.MouseButton.LeftButton:
            self.start = self.end = e.position()

    def mouseMoveEvent(self, e):
        if self.start:
            self.end = e.position()
            self.update()

    def mouseReleaseEvent(self, e):
        if self.start:
            r = QRectF(self.start, e.position()).normalized()
            self.start = None
            self.update()
            if r.width() > 4 and r.height() > 4:
                self.picked.emit([self.to_page(q) for q in (r.topLeft(), r.topRight(), r.bottomRight(),
                                                            r.bottomLeft())])


class _Slider(QWidget):
    """A slider with a field for the exact number."""
    changed = Signal(float)

    def __init__(self, low, high, suffix="", decimals=0, step=1.0):
        super().__init__()
        self._k = 10 ** decimals
        self.bar = QSlider(Qt.Orientation.Horizontal)
        self.bar.setRange(round(low * self._k), round(high * self._k))
        self.bar.setStyleSheet(SLIDER)
        self.bar.setPageStep(round(10 * self._k))
        self.box = _number(low, high, suffix, decimals, step)
        self.box.setFixedWidth(88)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.bar, 1)
        row.addWidget(self.box)
        self.bar.valueChanged.connect(lambda v: self.box.setValue(v / self._k))
        self.box.valueChanged.connect(self._typed)

    def _typed(self, v):
        with QSignalBlocker(self.bar):
            self.bar.setValue(round(v * self._k))
        self.changed.emit(v)

    def show_value(self, v):
        with QSignalBlocker(self.box), QSignalBlocker(self.bar):
            self.box.setValue(v)
            self.bar.setValue(round(v * self._k))

    def value(self):
        return self.box.value()


def _number(low, high, suffix="", decimals=0, step=1.0) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setDecimals(decimals)
    s.setRange(low, high)
    s.setSingleStep(step)
    s.setSuffix(suffix)
    s.setKeyboardTracking(False)
    s.setMinimumWidth(84)
    s.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return s


class PictureDialog(QDialog):
    """``look`` is what the fields say. Nothing is changed in the document itself."""

    def __init__(self, parent, page_pdf: bytes, index: int):
        super().__init__(parent)
        self.setWindowTitle("그림 수정")
        self._pdf, self._index = page_pdf, index
        with pymupdf.open(stream=page_pdf, filetype="pdf") as d:
            self.first = self.look = read_look(d, 0, index)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(180)
        self._timer.timeout.connect(self.show_preview)

        self.view = _Preview()
        self.view.picked.connect(self._keep_area)
        self.note = QLabel()
        self.note.setObjectName("hint")
        self.note.setWordWrap(True)
        left = QVBoxLayout()
        left.setSpacing(8)
        left.addWidget(self.view, 1)
        left.addWidget(self.note)

        panel = QWidget()
        panel.setObjectName("plainIn")
        self.side = QVBoxLayout(panel)
        self.side.setContentsMargins(4, 0, 10, 0)
        self.side.setSpacing(7)
        self._build_turn()
        self._build_crop()
        self._build_colors()
        self._build_place()
        self.side.addStretch(1)
        scroll = QScrollArea()
        scroll.setObjectName("plain")
        scroll.setWidget(panel)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFixedWidth(392)

        columns = QHBoxLayout()
        columns.setSpacing(18)
        columns.addLayout(left, 1)
        columns.addWidget(scroll)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("적용")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        self.reset_button = QPushButton("처음대로")
        self.reset_button.setAutoDefault(False)
        self.reset_button.setToolTip("이 창에서 바꾼 것을 모두 되돌립니다")
        self.reset_button.clicked.connect(self.reset)
        bottom = QHBoxLayout()
        bottom.addWidget(self.reset_button)
        bottom.addStretch(1)
        bottom.addWidget(bb)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(14)
        lay.addLayout(columns, 1)
        lay.addLayout(bottom)
        room = self.screen().availableGeometry() if self.screen() else None
        self.resize(min(940, room.width() - 40) if room else 940, min(730, room.height() - 60) if room else 730)
        self._fill()
        self.show_preview()

    # ---------------------------------------------------------------- the fields
    def _group(self, title: str) -> None:
        if self.side.count():
            line = QFrame()
            line.setObjectName("line")
            line.setFixedHeight(1)
            self.side.addWidget(line)
        t = QLabel(title)
        t.setStyleSheet("font-weight:600; color:#1b1f26;")
        self.side.addWidget(t)

    def _row(self, label: str, widget: QWidget) -> None:
        row = QHBoxLayout()
        t = QLabel(label)
        t.setFixedWidth(62)
        row.addWidget(t)
        row.addWidget(widget, 1)
        self.side.addLayout(row)

    def _build_turn(self):
        self._group("회전 · 뒤집기")
        row = QHBoxLayout()
        row.setSpacing(6)
        for name, text, tip, change in (
                ("rotate_l", "왼쪽 90°", "왼쪽으로 90° 돌리기", lambda v: v.turned(-90)),
                ("rotate_r", "오른쪽 90°", "오른쪽으로 90° 돌리기", lambda v: v.turned(90)),
                ("width", "좌우", "좌우 뒤집기", lambda v: v.mirrored()),
                ("compress", "상하", "상하 뒤집기", lambda v: v.mirrored(vertical=True))):
            b = QToolButton()
            b.setIcon(icon(name))
            b.setIconSize(QSize(20, 20))
            b.setText(text)
            b.setToolTip(tip)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            b.clicked.connect(lambda _=False, c=change: self.set_look(c(self.look)))
            row.addWidget(b)
        self.side.addLayout(row)
        self.angle = _Slider(-180, 180, "°", 1)
        self.angle.changed.connect(lambda v: self.set_look(self.look.turned(v - self.look.angle)))
        self._row("각도", self.angle)

    def _build_crop(self):
        self._group("자르기")
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        self.crop = []
        for i, name in enumerate(("왼쪽", "위", "오른쪽", "아래")):
            s = _number(0, 95, " %", 1)
            s.valueChanged.connect(self._crop_typed)
            self.crop.append(s)
            grid.addWidget(QLabel(name), i // 2, i % 2 * 2)
            grid.addWidget(s, i // 2, i % 2 * 2 + 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        self.side.addLayout(grid)
        self.pick = QPushButton("마우스로 남길 부분 고르기")
        self.pick.setIcon(icon("crop"))
        self.pick.setCheckable(True)
        self.pick.setAutoDefault(False)
        self.pick.toggled.connect(self._pick_toggled)
        self.side.addWidget(self.pick)

    def _build_colors(self):
        self._group("색 · 투명도")
        self.opacity = _Slider(0, 100, " %")
        self.opacity.changed.connect(lambda v: self.set_look(replace(self.look, opacity=v / 100)))
        self._row("불투명도", self.opacity)
        self.tones = {}
        for key, name in (("brightness", "밝기"), ("contrast", "대비"), ("saturation", "채도")):
            s = self.tones[key] = _Slider(-100, 100)
            s.changed.connect(lambda v, k=key: self.set_look(replace(self.look, **{k: int(v)})))
            self._row(name, s)
        self.grey = QCheckBox("흑백으로")
        self.grey.toggled.connect(lambda on: self.set_look(replace(self.look, saturation=-100 if on else 0)))
        self._row("", self.grey)

    def _build_place(self):
        self._group("위치 · 크기")
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        self.x, self.y = _number(-2000, 9999, " mm", 1), _number(-2000, 9999, " mm", 1)
        self.w, self.h = _number(.5, 9999, " mm", 1), _number(.5, 9999, " mm", 1)
        for i, (name, s) in enumerate((("왼쪽에서", self.x), ("위에서", self.y), ("너비", self.w), ("높이", self.h))):
            grid.addWidget(QLabel(name), i // 2, i % 2 * 2)
            grid.addWidget(s, i // 2, i % 2 * 2 + 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        self.side.addLayout(grid)
        self.lock = QCheckBox("가로세로 비율 유지")
        self.lock.setChecked(True)
        self.side.addWidget(self.lock)
        self.x.valueChanged.connect(lambda v: self.set_look(self.look.moved_to(v * MM, self.look.shown.y0)))
        self.y.valueChanged.connect(lambda v: self.set_look(self.look.moved_to(self.look.shown.x0, v * MM)))
        self.w.valueChanged.connect(lambda v: self._sized(0, v * MM))
        self.h.valueChanged.connect(lambda v: self._sized(1, v * MM))

    # ---------------------------------------------------------------- changes
    def set_look(self, look: Look) -> None:
        self.look = look
        self._fill()
        self._timer.start()

    def _sized(self, which: int, value: float):
        size = list(self.look.size)
        k = value / size[which]
        size[which] = value
        if self.lock.isChecked():
            size[1 - which] *= k
        self.set_look(self.look.resized(*size))

    def _crop_typed(self, _=None):
        v = [s.value() / 100 for s in self.crop]
        for a, b in ((0, 2), (1, 3)):  # something has to be left; the other side gives way
            if v[a] + v[b] > .95:
                other = b if self.sender() is self.crop[a] else a
                v[other] = max(0.0, .95 - v[a + b - other])
        self.set_look(self.look.cropped(*v))

    def _pick_toggled(self, on: bool):
        self.view.set_picking(on)
        self._tell("미리보기에서 남길 부분을 끌어서 고르세요." if on else "")

    def _keep_area(self, corners: list):
        try:
            look = self.look.cropped_to(corners)
        except ValueError as ex:
            self._tell(str(ex))
            return
        self.pick.setChecked(False)
        self.set_look(look)

    def reset(self):
        self.pick.setChecked(False)
        self.set_look(self.first)

    def _fill(self):
        """Show the look in the fields."""
        v, r = self.look, self.look.shown
        pairs = [(s, c * 100) for s, c in zip(self.crop, v.seen_crop)]
        pairs += zip((self.x, self.y, self.w, self.h), (n / MM for n in (r.x0, r.y0, *v.size)))
        for s, n in pairs:
            with QSignalBlocker(s):
                s.setValue(n)
        self.angle.show_value(v.angle)
        self.opacity.show_value(v.opacity * 100)
        for key, s in self.tones.items():
            s.show_value(getattr(v, key))
        with QSignalBlocker(self.grey):
            self.grey.setChecked(v.saturation == -100)
        self.reset_button.setEnabled(v != self.first)

    # ---------------------------------------------------------------- preview
    def _tell(self, text: str, bad: bool = False):
        self.note.setStyleSheet("color:#c43d3d;" if bad else "")
        self.note.setText(text)

    def show_preview(self):
        r = self.look.shown | self.first.shown
        pad = max(20.0, .2 * max(r.width, r.height))
        problem = ""
        with pymupdf.open(stream=self._pdf, filetype="pdf") as d:
            try:
                apply_look(d, 0, self._index, self.look, PREVIEW_PIXELS)
            except Exception as ex:  # noqa: BLE001 - shown to the user, nothing is changed
                problem = str(ex)
            page = d[0]
            area = (r + (-pad, -pad, pad, pad)) & page.rect
            if area.is_empty:
                area = page.rect
            k = min(self.view.width() / area.width, self.view.height() / area.height) * self.devicePixelRatioF()
            pix = page.get_pixmap(matrix=pymupdf.Matrix(k, k), clip=area, alpha=False)
            self.view.image, self.view.area = pixmap_to_qimage(pix), area
        self.view.outline = [tuple(p) for p in self.look.outline()]
        self.view.update()
        self.problem = problem
        if problem:
            self._tell(problem, bad=True)
        elif not self.pick.isChecked():
            self._tell("")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._timer.start()

    def accept(self):
        if self._timer.isActive():
            self._timer.stop()
            self.show_preview()
        if not self.problem:  # it is shown under the preview
            super().accept()
