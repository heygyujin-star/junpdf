"""The print window: printer, pages and look on the left, the sheet as it will be printed on the right."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QImage, QPainter
from PySide6.QtPrintSupport import QPrinterInfo
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSpinBox, QVBoxLayout, QWidget)

from .common import pixmap_to_qimage
from .dialogs import FormDialog
from .pagetools import parse_ranges
from .panels import small_button
from .printing import Printer, place


def printer_names() -> tuple[list[str], str]:
    return QPrinterInfo.availablePrinterNames(), QPrinterInfo.defaultPrinterName()


class _Sheet(QWidget):
    """The paper with the page on it."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(330, 400)
        self.paper = self.img = self.box = None
        self.turned = False

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#e6e8eb"))
        if self.paper is None or self.img is None:
            return
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        w, h = self.paper.width / self.paper.dpi_x, self.paper.height / self.paper.dpi_y
        if self.turned:
            w, h = h, w
        k = min((self.width() - 32) / w, (self.height() - 32) / h)
        p.translate((self.width() - w * k) / 2, (self.height() - h * k) / 2)
        if self.turned:  # shown upright; it lies sideways on the paper
            p.translate(w * k, 0)
            p.rotate(90)
            w, h = h, w
        sheet = QRectF(0, 0, w * k, h * k)
        p.fillRect(sheet, QColor("white"))
        sx, sy = k / self.paper.dpi_x, k / self.paper.dpi_y

        def scaled(r):
            return QRectF(r.x() * sx, r.y() * sy, r.width() * sx, r.height() * sy)
        p.setClipRect(scaled(self.paper.area))
        box = scaled(self.box)
        if self.turned:
            p.translate(box.left(), box.bottom())
            p.rotate(-90)
            box = QRectF(0, 0, box.height(), box.width())
        p.drawImage(box, self.img)


class PrintDialog(FormDialog):
    def __init__(self, parent, pdf, current: int = 0, selected=(), last_printer: str = ""):
        super().__init__(parent, "인쇄", ok="인쇄", width=800)
        self.pdf, self.current, self.selected = pdf, current, list(selected)
        self.printer: Printer | None = None
        self.shown = 0
        self._filling = False
        self.lay.removeItem(self.form)
        row = QHBoxLayout()
        row.setSpacing(20)
        self.lay.addLayout(row)
        left = QVBoxLayout()
        left.addLayout(self.form)
        left.addStretch(1)
        row.addLayout(left)

        self.names = QComboBox()
        self.names.setMaximumWidth(270)
        names, default = printer_names()
        self.names.addItems(names)
        self.names.setCurrentText(last_printer if last_printer in names else default)
        self.more = QPushButton("프린터 속성...")
        self.more.setAutoDefault(False)
        self.more.setToolTip("스테이플, 용지함, 부서 ID처럼 프린터마다 다른 설정")
        self.add("프린터", self.names)
        self.add("", self.more)

        self.copies = QSpinBox()
        self.copies.setRange(1, 999)
        self.collate = QCheckBox("한 부씩 인쇄")
        self.collate.setChecked(True)
        both = QHBoxLayout()
        both.addWidget(self.copies)
        both.addWidget(self.collate)
        both.addStretch(1)
        self.form.addRow("부수", both)

        self.which = QComboBox()
        self.which.addItem(f"모두 ({pdf.page_count}쪽)", "all")
        self.which.addItem(f"현재 쪽 ({current + 1}쪽)", "current")
        if len(self.selected) > 1:
            self.which.addItem(f"고른 쪽 ({len(self.selected)}쪽)", "selected")
        self.which.addItem("직접 입력", "custom")
        self.ranges = QLineEdit()
        self.ranges.setPlaceholderText("예: 1-3, 5")
        self.add("인쇄할 쪽", self.which)
        self.add("", self.ranges)

        def combo(label, *items):
            c = QComboBox()
            for text, value in items:
                c.addItem(text, value)
            return self.add(label, c)
        self.color = combo("색", ("컬러", 2), ("흑백", 1))
        self.duplex = combo("양면", ("단면", 1), ("양면 (긴 쪽으로 넘김)", 2), ("양면 (짧은 쪽으로 넘김)", 3))
        self.paper_size = combo("용지")
        self.paper_size.setMaximumWidth(270)
        self.way = combo("방향", ("자동 (쪽에 맞춤)", 0), ("세로", 1), ("가로", 2))
        self.fit = combo("크기", ("용지에 맞추기", "fit"), ("큰 쪽만 줄이기", "shrink"), ("실제 크기 (100%)", "real"))

        right = QVBoxLayout()
        self.sheet = _Sheet()
        right.addWidget(self.sheet, 1)
        nav = QHBoxLayout()
        self.back = small_button("up", "이전 쪽", lambda: self._go(-1))
        self.next = small_button("down", "다음 쪽", lambda: self._go(1))
        self.where = QLabel()
        nav.addStretch(1)
        for x in (self.back, self.where, self.next):
            nav.addWidget(x)
        nav.addStretch(1)
        right.addLayout(nav)
        row.addLayout(right, 1)

        self.names.currentTextChanged.connect(self._pick_printer)
        self.more.clicked.connect(self._ask_driver)
        self.which.currentIndexChanged.connect(self._pages_changed)
        self.ranges.textChanged.connect(self._pages_changed)
        for c in (self.color, self.duplex, self.paper_size, self.way):
            c.currentIndexChanged.connect(self._settings_changed)
        self.fit.currentIndexChanged.connect(self._show)
        self.check = self._problem
        self._pages_changed()
        QTimer.singleShot(0, self._pick_printer)  # a printer in the network may take a moment

    # -------------------------------------------------------------- choices
    def pages(self) -> list[int]:
        kind = self.which.currentData()
        if kind == "all":
            return list(range(self.pdf.page_count))
        if kind == "current":
            return [self.current]
        if kind == "selected":
            return self.selected
        return [p for part in parse_ranges(self.ranges.text(), self.pdf.page_count) for p in part]

    def options(self) -> dict:
        return {"fit": self.fit.currentData(), "turn": self.way.currentData() == 0,
                "gray": self.color.currentData() == 1, "copies": self.copies.value(),
                "collate": self.collate.isChecked()}

    def _problem(self):
        if self.printer is None:
            return "쓸 수 있는 프린터를 골라 주세요."
        try:
            self.pages()
        except ValueError as ex:
            return str(ex)
        self._apply()
        return None

    # -------------------------------------------------------------- printer
    def _pick_printer(self, *_):
        self.printer = None
        name = self.names.currentText()
        if name:
            QApplication.setOverrideCursor(QCursor(Qt.CursorShape.WaitCursor))
            try:
                self.printer = Printer(name)
                self._fill(True)
            except Exception:
                self.printer = None
            finally:
                QApplication.restoreOverrideCursor()
        for x in (self.more, self.color, self.duplex, self.paper_size, self.way):
            x.setEnabled(self.printer is not None)
        if self.printer:
            self.color.setEnabled(self.printer.can_color)
            self.duplex.setEnabled(self.printer.can_duplex)
        self._show()

    def _fill(self, new_printer: bool):
        """Show the settings of the printer."""
        self._filling = True
        try:
            m = self.printer.mode
            if new_printer:
                self.paper_size.clear()
                for key, name in self.printer.papers():
                    self.paper_size.addItem(name, key)
            self.paper_size.setCurrentIndex(self.paper_size.findData(m.paper))
            self.color.setCurrentIndex(1 if m.color == 1 or not self.printer.can_color else 0)
            self.duplex.setCurrentIndex(max(self.duplex.findData(m.duplex), 0))
        finally:
            self._filling = False

    def _ask_driver(self):
        self._apply()
        self.printer.set(copies=min(self.copies.value(), self.printer.max_copies),
                         collate=int(self.collate.isChecked()))
        before = self.printer.mode.orientation
        if self.printer.ask_properties(int(self.winId())):
            m = self.printer.mode
            self._fill(False)
            if m.orientation != before:  # chosen in the window of the driver
                self.way.setCurrentIndex(self.way.findData(m.orientation))
            self.copies.setValue(max(m.copies, 1))
            self.collate.setChecked(bool(m.collate))
            self._show()

    def _settings_changed(self, *_):
        if not self._filling:
            self._show()

    def _apply(self):
        """Put the choices into the settings of the job; only what differs, the driver knows the rest."""
        want = {"orientation": self.way.currentData()}
        if not want["orientation"]:
            try:
                w, h = self.pdf.display_size(self.pages()[0])
            except ValueError:
                w, h = 0, 1
            want["orientation"] = 2 if w > h + 1 else 1
        if self.paper_size.currentData() is not None:
            want["paper"] = self.paper_size.currentData()
        if self.printer.can_color:
            want["color"] = self.color.currentData()
        if self.printer.can_duplex:
            want["duplex"] = self.duplex.currentData()
        m = self.printer.mode
        change = {k: v for k, v in want.items() if getattr(m, k) != v}
        if change:
            self.printer.set(**change)

    # -------------------------------------------------------------- preview
    def _pages_changed(self, *_):
        self.form.setRowVisible(self.ranges, self.which.currentData() == "custom")
        self.shown = 0
        self._show()

    def _go(self, step):
        self.shown += step
        self._show()

    def _show(self, *_):
        try:
            pages = self.pages()
        except ValueError:
            pages = []
        self.shown = max(0, min(self.shown, len(pages) - 1))
        self.back.setEnabled(self.shown > 0)
        self.next.setEnabled(self.shown < len(pages) - 1)
        self.where.setText(f"{self.shown + 1} / {len(pages)}" if pages else "쪽을 입력해 주세요")
        s = self.sheet
        s.img = None
        if pages and self.printer:
            try:
                self._apply()
                s.paper = self.printer.paper()
                pno = pages[self.shown]
                w, h = self.pdf.display_size(pno)
                s.turned, s.box = place(w, h, s.paper, self.fit.currentData(), self.way.currentData() == 0)
                s.img = pixmap_to_qimage(self.pdf.render(pno, 900 / max(w, h)))
                if self.color.currentData() == 1:
                    s.img = s.img.convertToFormat(QImage.Format.Format_Grayscale8)
            except RuntimeError:
                self.where.setText("이 프린터는 지금 쓸 수 없습니다")
        elif pages:
            self.where.setText("프린터를 여는 중입니다" if self.names.count() else "설치된 프린터가 없습니다")
        s.update()
