"""Text corrected or added where it stands: an input field over the page, a small bar beside it, and the
look of the letters in a window of its own."""

from __future__ import annotations

import pymupdf
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (QFont, QFontMetricsF, QGuiApplication, QPixmap, QTextBlockFormat, QTextCharFormat,
                           QTextCursor, QTextFormat, QTextOption)
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QPushButton,
                               QScrollBar, QTextEdit, QWidget)

from . import fonts
from .common import ACCENT, rgb_to_qcolor
from .dialogs import TextDialog
from .document import Look, SpanInfo

SPAN = QTextFormat.Property.UserProperty.value + 1  # which piece of the page a letter looks like
EDGE, MARGIN = 1, 4  # frame of the field and room around its text, in pixels
KEPT_KEYS = {Qt.Key.Key_A, Qt.Key.Key_C, Qt.Key.Key_V, Qt.Key.Key_X, Qt.Key.Key_Y, Qt.Key.Key_Z, Qt.Key.Key_Up,
             Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Home, Qt.Key.Key_End,
             Qt.Key.Key_Backspace, Qt.Key.Key_Delete, Qt.Key.Key_Return, Qt.Key.Key_Enter}


class Field(QTextEdit):
    """Takes plain text only, and the keys that are commands of the window elsewhere."""
    done = Signal()
    dropped = Signal()
    lookWanted = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("pageText")
        self.setAccessibleName("본문 글자 고치기")
        self.setAcceptDrops(False)
        self.setTabChangesFocus(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(MARGIN)

    @staticmethod
    def _wants_look(e) -> bool:
        return e.key() == Qt.Key.Key_D and e.modifiers() == (Qt.KeyboardModifier.ControlModifier
                                                             | Qt.KeyboardModifier.ShiftModifier)

    def event(self, e):
        if e.type() == QEvent.Type.ShortcutOverride:
            ctrl = e.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
            mine = (e.key() in KEPT_KEYS or self._wants_look(e)) if ctrl else not (
                Qt.Key.Key_F1 <= e.key() <= Qt.Key.Key_F35)
            if mine:
                e.accept()
                return True
        return super().event(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.dropped.emit()
        elif e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.done.emit()
        elif self._wants_look(e):
            self.lookWanted.emit()
        else:
            super().keyPressEvent(e)

    def insertFromMimeData(self, source):
        if source.hasText():
            self.insertPlainText(source.text())

    def wheelEvent(self, e):
        e.ignore()  # the page scrolls

    def text(self) -> str:
        """As typed; ``toPlainText`` would change hard spaces."""
        return self.document().toRawText().replace("\u2029", "\n").replace("\u2028", "\n")


class LookWindow(TextDialog):
    """The look of the text being corrected; stays open beside the page while typing goes on."""
    reset = Signal()

    def __init__(self, parent, text, size, color, **how):
        super().__init__(parent, "글자 모양", text, size, color, **how)
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.WindowTitleHint | Qt.WindowType.WindowCloseButtonHint)
        self.edit.hide()
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).hide()
        b = self.buttons.addButton("원래 모양으로", QDialogButtonBox.ButtonRole.ResetRole)
        b.clicked.connect(self.reset)
        self.resize(430, 540)

    def is_changed(self) -> bool:
        return (any(v is not None for v in (*self.changed().values(), *self.font_choice()))
                or self.look() != Look())


class PageText(QObject):
    """One correction, from the click on the text to ``apply`` or ``close``."""
    finishWanted = Signal()
    dropWanted = Signal()
    adding = False
    told = "글자를 고쳤습니다"

    def __init__(self, win, viewer, pno: int, span, point: pymupdf.Point | None = None):
        super().__init__(win)
        self.win, self.viewer, self.pdf, self.pno, self.span = win, viewer, viewer.pdf, pno, span
        self.para, self.side = (None, "left") if self.adding else (
            self.pdf.paragraph_at(pno, span), self.pdf.alignment(pno, span))
        self.whole = self.para is not None
        self.friends: tuple = ()  # parts of the window that may be used while typing goes on
        self.page_pdf: bytes | None = None
        self.look: LookWindow | None = None
        self.spans: list = []
        self.kept: dict[bool, tuple[str, str]] = {}  # typed so far and original, for the paragraph and the line
        self.scale = 0.0
        self.placing = False
        page = self.pdf.page(pno)
        self.turned = page.rotation_matrix
        a = pymupdf.Point(0, 0) * self.turned
        b = pymupdf.Point(span.dir) * self.turned
        self.level = abs(b.y - a.y) < 0.01 and b.x > a.x  # else it is written level beside its place
        paper = "transparent"  # new text is written over what is there
        if not self.adding:
            paper = rgb_to_qcolor(self.pdf._colours_at(page, self.para.bbox if self.para else span.bbox)[0]).name()
        self.page = viewer.pages[pno]

        self.field = Field(viewer.container)
        self.field.setStyleSheet(f"QTextEdit#pageText {{ background: {paper}; padding: 0;"
                                 f" color: {rgb_to_qcolor(span.color).name()};"
                                 f" border: {EDGE}px solid {ACCENT}; selection-background-color: {ACCENT}; }}")
        self.bar = self._make_bar()
        self._load(point)
        self.field.done.connect(self.finishWanted)
        self.field.dropped.connect(self.dropWanted)
        self.field.lookWanted.connect(self.show_look)
        self.field.textChanged.connect(self._typed)
        self.field.cursorPositionChanged.connect(self._follow)
        self.page.installEventFilter(self)
        QApplication.instance().installEventFilter(self)
        self.field.show()
        self.bar.show()
        self.place()
        self.field.setFocus()

    # ---------------------------------------------------------------- parts
    def _make_bar(self) -> QFrame:
        bar = QFrame(self.viewer.container)
        bar.setObjectName("textBar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(6, 5, 6, 5)
        h.setSpacing(5)
        self.scope = None
        if self.para:
            self.scope = QComboBox()
            self.scope.addItems([f"문단 전체 ({len(self.para.lines)}줄)", "이 줄만"])
            self.scope.setToolTip("고칠 범위. 문단 전체는 줄바꿈을 자동으로 다시 합니다.")
            self.scope.currentIndexChanged.connect(lambda i: self._set_scope(i == 0))
            h.addWidget(self.scope)
        self.buttons = {}
        for key, text, tip, slot in (
                ("look", "글자 모양…", "글꼴·크기·색 등을 따로 뜨는 창에서 바꿉니다 (Ctrl+Shift+D)", self.show_look),
                ("drop", "취소", "고친 것을 버립니다 (Esc)", self.dropWanted.emit),
                ("done", "완료", "고친 것을 넣습니다 (Ctrl+Enter 또는 다른 곳 클릭)", self.finishWanted.emit)):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # typing goes on
            b.clicked.connect(lambda _=False, s=slot: s())
            if key == "done":
                b.setObjectName("primary")
            h.addWidget(b)
            self.buttons[key] = b
        return bar

    def _load(self, point: pymupdf.Point | None = None) -> None:
        """Put the text of the paragraph or the line into the field."""
        field, doc = self.field, self.field.document()
        p = self.para
        if self.whole:
            original, owners, last = p.text, [], self.span
            for spot in p.at:
                last = p.lines[spot[0]].chars[spot[1]][1] if spot else last
                owners.append(last)
        else:
            original, owners = self.span.text, [self.span] * len(self.span.text)
        self.spans = list({id(s): s for s in owners}.values()) or [self.span]
        number = {id(s): i for i, s in enumerate(self.spans)}
        field.blockSignals(True)
        field.clear()
        at = QTextCursor(doc)
        start = 0
        for i in range(1, len(owners) + 1):
            if i == len(owners) or owners[i] is not owners[start]:
                f = QTextCharFormat()
                f.setProperty(SPAN, number[id(owners[start])])
                at.insertText(original[start:i], f)
                start = i
        typed = self.kept.get(self.whole)
        if typed and typed[0] != typed[1]:
            at.select(QTextCursor.SelectionType.Document)
            f = QTextCharFormat()
            f.setProperty(SPAN, number.get(id(self.span), 0))
            at.insertText(typed[0], f)
        self.kept[self.whole] = (field.text(), original)
        wrap = QTextOption.WrapMode
        field.setWordWrapMode(wrap.NoWrap if not self.whole else wrap.WrapAnywhere if p.by_letter
                              else wrap.WrapAtWordBoundaryOrAnywhere)
        self.scale = 0.0  # draw anew
        self._dress()
        doc.clearUndoRedoStacks()
        at.setPosition(min(self._letter_at(point), len(field.text())))
        field.setTextCursor(at)
        field.blockSignals(False)

    def _letter_at(self, point: pymupdf.Point | None) -> int:
        """The place in the text that was clicked."""
        if point is None:
            return self.para.start_of(self.span) if self.whole else 0
        if not self.whole:
            s = self.span
            for i, c in enumerate(s.chars):
                b = pymupdf.Rect(c["bbox"])
                mid = pymupdf.Point((b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2)
                if (point - mid) * pymupdf.Point(s.dir) < 0:
                    return i
            return len(s.text)
        p, q = self.para, point * self.para.turn
        k = min(range(len(p.lines)), key=lambda i: abs(p.lines[i].y - 0.3 * p.lines[i].size - q.y))
        spots = [(i, p.lines[k].chars[n]) for i, spot in enumerate(p.at) if spot and spot[0] == k for n in (spot[1],)]
        return next((i for i, c in spots if q.x < (c[2] + c[3]) / 2), spots[-1][0] + 1 if spots else 0)

    # ---------------------------------------------------------------- look on the screen
    def _format(self, i: int) -> QTextCharFormat:
        """How a letter of piece ``i`` is shown: as near to the page as the installed fonts allow."""
        s, w = self.spans[i], self.look
        family, bold, italic = w.font_choice() if w else (None, None, None)
        change = w.changed() if w else {"size": None, "color": None}
        fine = w.look() if w else Look()
        size = s.size
        if change["size"]:
            base = self.span.size
            size = change["size"] * (s.size / base if s.size < 0.8 * base else 1)  # superscripts stay small
        name = fonts.strip_subset(s.font)
        was = fonts.find_system_face(name, s.is_bold, s.is_italic) or fonts.substitute_face(
            name, s.is_bold, fonts.looks_serif(name, s.flags))
        own = was.family if was and was.family else "Malgun Gothic"
        points = self.scale * 72 / self.field.logicalDpiY()

        def font(family, size, bold, italic):
            f = QFont(family)
            f.setPointSizeF(max(1.0, size * points))
            f.setBold(bold)
            f.setItalic(italic)
            return f
        f = font(own, s.size, s.is_bold, s.is_italic)
        first, last = s.chars[0], s.chars[-1]
        ends = [pymupdf.Point(first["origin"]), *(pymupdf.Point(x, y) for b in (pymupdf.Rect(last["bbox"]),)
                                                   for x, y in ((b.x0, b.y0), (b.x1, b.y1)))]
        along = [q * pymupdf.Point(s.dir) for q in ends]
        wide = (max(along[1:]) - along[0]) * self.scale
        gap = (wide - QFontMetricsF(f).horizontalAdvance(s.text)) / max(1, len(s.text))
        gap = max(-0.3 * s.size * self.scale, min(0.5 * s.size * self.scale, gap))
        f = font(family or own, size, s.is_bold if bold is None else bold, s.is_italic if italic is None else italic)
        gap = gap * size / s.size + fine.spacing * self.scale
        out = QTextCharFormat()
        out.setFont(f)
        out.setFontLetterSpacingType(QFont.SpacingType.AbsoluteSpacing)
        out.setFontLetterSpacing(gap)
        if fine.stretch != 1:
            out.setFontStretch(round(100 * fine.stretch))
        ink = rgb_to_qcolor(change["color"] or s.color)
        seen = fine.opacity if fine.opacity is not None else 1.0 if s.is_hidden else s.opacity
        ink.setAlphaF(max(0.05, min(1.0, seen)))
        out.setForeground(ink)
        out.setFontUnderline(fine.underline)
        out.setFontStrikeOut(fine.strike)
        out.setProperty(SPAN, i)
        return out

    def _dress(self) -> None:
        """Give every letter its look, at the size the page is shown in."""
        self.scale = k = self.viewer.scale
        doc = self.field.document()
        shown = [self._format(i) for i in range(len(self.spans))]
        parts, block = [], doc.begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                f = it.fragment()
                parts.append((f.position(), f.length(), f.charFormat().intProperty(SPAN)))
                it += 1
            block = block.next()
        quiet = self.field.blockSignals(True)
        at = QTextCursor(doc)
        at.joinPreviousEditBlock()  # one step back undoes the typing, not this
        for start, long, i in parts:
            at.setPosition(start)
            at.setPosition(start + long, QTextCursor.MoveMode.KeepAnchor)
            at.setCharFormat(shown[i])
        at.select(QTextCursor.SelectionType.Document)
        b = QTextBlockFormat()
        if self.whole:
            p, w = self.para, self.look
            size = w.changed()["size"] if w else None
            b.setLineHeight(p.leading * k * (size / self.span.size if size else 1),
                            QTextBlockFormat.LineHeightTypes.FixedHeight.value)
            edge = min(p.first, p.left)
            b.setLeftMargin((p.left - edge) * k)
            b.setTextIndent((p.first - p.left) * k)
        else:
            side = self.side if self.adding or not self.look or self.look.align() == "auto" else self.look.align()
            if self.adding:
                b.setLineHeight(self.leading() * k, QTextBlockFormat.LineHeightTypes.FixedHeight.value)
            b.setAlignment({"center": Qt.AlignmentFlag.AlignHCenter, "right": Qt.AlignmentFlag.AlignRight}.get(
                side, Qt.AlignmentFlag.AlignLeft))
        at.setBlockFormat(b)
        at.setBlockCharFormat(shown[0])  # for an empty line
        at.endEditBlock()
        if not self.field.text():
            self.field.setCurrentCharFormat(shown[0])
        self.field.blockSignals(quiet)

    def _shown(self, r: pymupdf.Rect) -> QRectF:
        r = (pymupdf.Rect(r) * self.turned).normalize()
        k = self.scale
        return QRectF(r.x0 * k, r.y0 * k, r.width * k, r.height * k)

    def place(self) -> None:
        """Lay the field over the text it stands for, and the bar near it."""
        if self.placing:
            return
        self.placing = True
        try:
            if self.scale != self.viewer.scale:
                self._dress()
            field, doc, k, room = self.field, self.field.document(), self.scale, EDGE + MARGIN
            old = self._shown(self.para.bbox if self.whole else self.span.bbox)
            page = self.page.geometry()
            if self.whole:
                p = self.para
                wide = (p.right - min(p.first, p.left)) * k + 2 * room + 3
            else:
                wide = doc.idealWidth() + 2 * EDGE + 3
            wide = max(wide, old.width() + 2 * room)
            x = old.x() - room
            side = "left" if self.whole or not self.level else self.side
            if side == "center":
                x = old.center().x() - wide / 2
            elif side == "right":
                x = old.right() + room - wide
            x = max(0.0, x)
            wide = max(40.0, min(wide, page.width() - x))
            field.resize(round(wide), field.height())
            high = max(doc.size().height() + 2 * EDGE, old.height() + 2 * EDGE)
            y = old.y() - room
            if self.level:  # the letters stand on the line they stood on
                first = doc.begin()
                line = first.layout().lineAt(0)
                if line.isValid():
                    base = (self.para.lines[0].spans[0] if self.whole else self.span).origin * self.turned
                    y = base.y * k - EDGE - doc.documentLayout().blockBoundingRect(first).y() - line.y() - line.ascent()
                    high = max(high, old.bottom() - y + EDGE)
            field.setGeometry(QRect(page.x() + round(x), page.y() + round(y), round(wide), round(high)))
            self.bar.adjustSize()
            g, b = field.geometry(), self.bar.size()
            top = g.bottom() + 6
            if top + b.height() > self.viewer.container.height():
                top = max(0, g.top() - b.height() - 6)
            self.bar.move(max(0, min(g.left(), self.viewer.container.width() - b.width())), top)
            field.raise_()
            self.bar.raise_()
        finally:
            self.placing = False

    # ---------------------------------------------------------------- typing
    def _typed(self) -> None:
        self.kept[self.whole] = (self.field.text(), self.kept[self.whole][1])
        self.place()
        if self.look:
            self.look.edit.setPlainText(self.field.text())

    def _follow(self) -> None:
        r = self.field.cursorRect()
        spot = self.field.mapTo(self.viewer.container, self.field.viewport().mapTo(self.field, r.center()))
        self.viewer.ensureVisible(spot.x(), spot.y(), 30, 60)

    def _set_scope(self, whole: bool) -> None:
        if whole == self.whole:
            return
        self.whole = whole
        self._load()
        self.place()
        if self.look:
            self.look.side.setEnabled(not whole)
            self.look.edit.setPlainText(self.field.text())
        self.field.setFocus()

    def eventFilter(self, obj, e):
        kind = e.type()
        if obj is self.page and kind in (QEvent.Type.Move, QEvent.Type.Resize):
            self.place()
        elif kind == QEvent.Type.MouseButtonPress and isinstance(obj, QWidget) and obj.window() is self.win \
                and not isinstance(obj, QScrollBar) \
                and not any(obj is w or w.isAncestorOf(obj) for w in (self.field, self.bar, *self.friends)):
            only = self.adding and obj is self.page and e.button() == Qt.MouseButton.LeftButton and self.field.text().strip()
            return not self.win.finish_text() or bool(only)  # a click elsewhere puts the text in first
        return False

    # ---------------------------------------------------------------- the look, in its own window
    def _sized(self, w: TextDialog) -> tuple:
        """Size and colour to write with: exactly those of the page where they were left alone."""
        change = w.changed()
        return change["size"] or self.span.size, change["color"] or self.span.color

    def _preview(self, text, _size, _color, family, bold, italic, look, align="auto"):
        w, dpr = self.look, self.win.devicePixelRatioF()
        if w is None:  # still being built
            return QPixmap(), ""
        self.page_pdf = self.page_pdf or self.pdf.page_copy(self.pno)
        zoom = max(1.5, min(4.0, 26 / self.span.size)) * dpr
        if self.whole:
            fits = max(1.2, min(zoom, 390 * dpr / (self.para.bbox.width + 2 * self.span.size)))
            return self.win._to_pixmap(*self.pdf.preview_paragraph(
                self.page_pdf, self.para, text, fits, **w.changed(), family=family, bold=bold, italic=italic, look=look))
        return self.win._to_pixmap(*self.pdf.preview_replace(
            self.page_pdf, self.span, text, *self._sized(w), family, bold, italic, zoom, look, align))

    def _make_look(self) -> LookWindow:
        s = self.span
        w = LookWindow(self.win, self.field.text(), s.size, rgb_to_qcolor(s.color), bold=s.is_bold,
                       italic=s.is_italic, preview=self._preview, slant=s.slant,
                       opacity=1.0 if s.is_hidden else s.opacity, side=self.side)
        w.side.setEnabled(not self.whole)
        return w

    def show_look(self) -> None:
        if self.look is None:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                w = self._make_look()
            finally:
                QApplication.restoreOverrideCursor()
            w.touched.connect(self._look_changed)
            w.reset.connect(self._reset_look)
            self.look = w
            w._show_preview()
        if not self.look.isVisible():
            self._put_beside(self.look)
        self.look.show()
        self.look.raise_()
        self.look.activateWindow()

    def _put_beside(self, w: QDialog) -> None:
        """Next to the text, not over it."""
        f, size = self.field, w.geometry().size()
        at = QRect(f.mapToGlobal(QPoint(0, 0)), f.size())
        area = (f.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        x, y = at.right() + 24, at.top()
        if x + size.width() > area.right():
            x = at.left() - size.width() - 24
        if x < area.left():  # no room at either side
            x = area.right() - size.width()
            y = at.bottom() + self.bar.height() + 24
        w.move(x, max(area.top(), min(y, area.bottom() - size.height() - 40)))

    def _look_changed(self) -> None:
        self._dress()
        self.place()

    def _reset_look(self) -> None:
        old, self.look = self.look, None
        place = old.pos()
        old.hide()
        old.deleteLater()
        self.show_look()
        self.look.move(place)
        self._look_changed()

    # ---------------------------------------------------------------- end
    def apply(self) -> str | None:
        """Write the text into the page: a note about the font, None if nothing was changed."""
        QGuiApplication.inputMethod().commit()  # a syllable still being typed
        w, text = self.look, self.field.text()
        if w:
            w._fix_family()
        if text == self.kept[self.whole][1] and not (w and w.is_changed()):
            return None
        family, bold, italic = w.font_choice() if w else (None, None, None)
        look = w.look() if w else None
        if self.whole:
            change = w.changed() if w else {}
            return self.pdf.replace_paragraph(self.pno, self.para, text, **change, family=family, bold=bold,
                                              italic=italic, look=look)
        size, color = self._sized(w) if w else (self.span.size, self.span.color)
        return self.pdf.replace_span(self.pno, self.span, text, size, color, family, bold, italic, look,
                                     w.align() if w else "auto")

    def close(self) -> None:
        QApplication.instance().removeEventFilter(self)
        self.page.removeEventFilter(self)
        for w in (self.field, self.bar, self.look):
            if w is not None:
                w.hide()
                w.deleteLater()
        self.look = None
        self.deleteLater()


class NewText(PageText):
    """Text added at ``point``, which is its top left corner."""
    adding = True
    told = "글자를 넣었습니다"

    def __init__(self, win, viewer, pno: int, point: pymupdf.Point, size: float, color, font: tuple):
        self.point, self.style = point, (size, color, *font)  # size, colour, family, bold, italic
        self.leadings: dict[tuple, float] = {}
        page = viewer.pdf.page(pno)
        self.turn_back = page.derotation_matrix
        across = pymupdf.Point(1, 0) * self.turn_back - pymupdf.Point(0, 0) * self.turn_back
        self.corner = point * page.rotation_matrix
        super().__init__(win, viewer, pno, SpanInfo("", pymupdf.Rect(), point, size, color, dir=(across.x, across.y)))
        self.friends = (win.color_btn, win.size_spin)

    def now(self) -> tuple:
        """Size, colour, family (None: the usual one), bold, italic."""
        w = self.look
        if w is None:
            return self.style
        _, size, color = w.values()
        return size, color, w.font_choice()[0], w.bold.isChecked(), w.italic.isChecked()

    def set_style(self, size: float | None = None, color=None) -> None:
        """From the tool bar."""
        w, old = self.look, self.style
        self.style = (size or old[0], color or old[1], *old[2:])
        if w is not None:
            quiet = w.blockSignals(True)
            if size:
                w.size.setValue(size)
            if color:
                w.color.setColor(rgb_to_qcolor(color))
            w.blockSignals(quiet)
            w._timer.start()
        self._look_changed()

    def leading(self) -> float:
        """Line distance in points."""
        size, _, *font = self.now()
        if tuple(font) not in self.leadings:
            choice = self.pdf.new_text_font("가", *font)
            self.leadings[tuple(font)] = self.pdf._leading(choice.font) if choice else 1.2
        return size * self.leadings[tuple(font)]

    def _dress(self) -> None:
        size, x, y = self.now()[0], self.corner.x, self.corner.y
        self.span.bbox = (pymupdf.Rect(x, y, x + 5 * size, y + 1.1 * size) * self.turn_back).normalize()
        self.span.origin = pymupdf.Point(x, y + 0.88 * size) * self.turn_back  # as ``add_text`` does
        super()._dress()

    def _format(self, i: int) -> QTextCharFormat:
        size, color, family, bold, italic = self.now()
        f = QFont(family or fonts.default_family(self.pdf.font_file) or "Malgun Gothic")
        f.setPointSizeF(max(1.0, size * self.scale * 72 / self.field.logicalDpiY()))
        f.setBold(bold)
        f.setItalic(italic)
        out = QTextCharFormat()
        out.setFont(f)
        out.setForeground(rgb_to_qcolor(color))
        out.setProperty(SPAN, i)
        return out

    def _make_look(self) -> LookWindow:
        size, color, family, bold, italic = self.style
        usual = fonts.default_family(self.pdf.font_file)
        w = LookWindow(self.win, self.field.text(), size, rgb_to_qcolor(color), bold=bold, italic=italic,
                       preview=self._preview, family=family, auto_font=f"기본 ({usual})" if usual else "기본 글꼴")
        w.resize(430, 380)
        return w

    def _preview(self, text, size, color, family, bold, italic):
        if self.look is None:  # still being built
            return QPixmap(), ""
        self.page_pdf = self.page_pdf or self.pdf.page_copy(self.pno)
        zoom = max(1.5, min(4.0, 26 / size)) * self.win.devicePixelRatioF()
        return self.win._to_pixmap(*self.pdf.preview_add(self.page_pdf, self.point, text, size, color, family,
                                                         bool(bold), bool(italic), zoom))

    def apply(self) -> str | None:
        QGuiApplication.inputMethod().commit()
        if self.look:
            self.look._fix_family()
        text, (size, color, family, bold, italic) = self.field.text(), self.now()
        if not text.strip():
            return None
        note = self.pdf.add_text(self.pno, self.point, text, size, color, family, bold, italic)
        self.win.keep_text_style(size, color, (family, bold, italic))
        return note
