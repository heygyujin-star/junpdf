"""The scrolling page view: drawing, mouse tools, text selection and comments."""

from __future__ import annotations

from collections import OrderedDict

import pymupdf
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QGridLayout, QScrollArea, QWidget

from . import arrange, marks, pictures, tables
from .common import (ACCENT, BASE_SCALE, CLICK_TOOLS, DRAG_TOOLS, GOLD, MARK_TOOLS, ZOOM_STEPS, tint,
                     pixmap_to_qimage)
from .document import PdfDocument, SpanInfo


class PageWidget(QWidget):
    def __init__(self, viewer: "Viewer", pno: int):
        super().__init__()
        self.viewer = viewer
        self.pno = pno
        self.setMouseTracking(False)

    def paintEvent(self, _):
        v = self.viewer
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("white"))
        pm = v.pixmap(self.pno)
        if pm is not None:
            p.drawPixmap(0, 0, pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        v.paint_marks(p, self)
        # search hits
        for i, r in v.hits_on_page(self.pno):
            current = i == v.hit_index
            col = QColor(255, 140, 0, 110) if current else QColor(255, 230, 0, 90)
            p.fillRect(r, col)
            if current:
                p.setPen(QPen(QColor(230, 90, 0), 2))
                p.drawRect(r)
        if v.tool == "edit":
            v.paint_images(p, self)
            v.paint_boxes(p, self)
            v.paint_group(p, self)
            v.paint_line(p, self)
        # drag overlay
        d = v.drag
        if d and d["pno"] == self.pno:
            v.paint_overlay(p, d)
        p.end()

    def mousePressEvent(self, e):
        self.viewer.mouse_press(self, e)

    def mouseMoveEvent(self, e):
        self.viewer.mouse_move(self, e)

    def mouseReleaseEvent(self, e):
        self.viewer.mouse_release(self, e)

    def mouseDoubleClickEvent(self, e):
        self.viewer.mouse_double(self, e)

    def contextMenuEvent(self, e):
        self.viewer.context_menu(self, e)

    def leaveEvent(self, _):
        self.viewer.set_hover(None)


class Viewer(QScrollArea):
    toolAction = Signal(str, int, dict)  # tool, page number, data
    pageChanged = Signal(int)
    zoomChanged = Signal(int)
    selectionChanged = Signal()
    itemsChanged = Signal()  # other text boxes or pictures are chosen with the edit tool
    menuWanted = Signal(int, object, object)  # page number, comment under the mouse, place on screen

    def __init__(self, pdf: PdfDocument):
        super().__init__()
        self.setObjectName("viewer")
        self.pdf = pdf
        self.zoom_pct = 100
        self.tool = "select"
        self.columns = 1
        self.tool_color = QColor("red")
        self.tool_size = 2
        self.pages: list[PageWidget] = []
        self.cache: OrderedDict[int, QPixmap] = OrderedDict()
        self.drag = None
        self.pan = None
        self.boxes: dict[int, list[tuple[SpanInfo, QRectF]]] = {}  # editable text, by page
        self.hover: tuple[int, int] | None = None  # page, index of the box under the mouse
        self.grab_box: dict | None = None  # box being pressed or dragged
        self.images: dict[int, list[pictures.Picture]] = {}
        self.picked_image: tuple[int, int] | None = None  # page, number of the chosen picture
        self.grab_image: dict | None = None
        self.grids: dict[int, list[tables.Table]] = {}  # tables, by page
        self.group: list[tuple[str, int]] = []  # ("text" or "image", number) chosen together
        self.group_page = 0
        self.grab_group: dict | None = None
        self.grab_line: dict | None = None  # border of a table being dragged
        self.band: dict | None = None  # box drawn with the mouse around what to choose
        self.texts: dict[int, marks.PageText] = {}
        self.marks: dict[int, list[marks.Mark]] = {}
        self.areas: dict[int, tuple[list, list]] = {}  # links and form fields, by page
        self.sel: tuple[tuple[int, int], tuple[int, int]] | None = None  # (page, character) from - to
        self.selecting = False
        self.picked: tuple[int, int] | None = None  # page, xref of the chosen comment
        self.grab_mark: dict | None = None
        self.press: tuple | None = None
        self.hits: list[tuple[int, pymupdf.Rect]] = []
        self.hit_index = -1
        self._last_page = -1
        self.container = QWidget()
        self.container.setObjectName("pages")
        self.layout_ = QGridLayout(self.container)
        self.layout_.setSpacing(14)
        self.layout_.setContentsMargins(70, 16, 20, 20)  # the quick tools float on the left
        self.layout_.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.setWidget(self.container)
        self.setWidgetResizable(True)
        self.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.verticalScrollBar().valueChanged.connect(self._on_scroll)

    # ---------------------------------------------------------------- layout
    @property
    def scale(self) -> float:
        return self.zoom_pct / 100 * BASE_SCALE

    def rebuild(self, keep_page: int | None = None):
        if keep_page is None:
            keep_page = self.current_page()
        for w in self.pages:
            self.layout_.removeWidget(w)
            w.deleteLater()
        self.pages = []
        self.cache.clear()
        self._forget_boxes()
        for pno in range(self.pdf.page_count):
            w = PageWidget(self, pno)
            self.pages.append(w)
            self._place(w)
        self._resize_pages()
        self._apply_cursor()
        if self.pages:
            QTimer.singleShot(0, lambda: self.go_to_page(min(max(keep_page, 0), len(self.pages) - 1)))

    def _place(self, w: PageWidget):
        side = Qt.AlignmentFlag.AlignHCenter
        if self.columns == 2:
            side = Qt.AlignmentFlag.AlignLeft if w.pno % 2 else Qt.AlignmentFlag.AlignRight
        self.layout_.addWidget(w, w.pno // self.columns, w.pno % self.columns,
                               side | Qt.AlignmentFlag.AlignTop)

    def set_columns(self, n: int):
        """1: one page below the other, 2: two pages side by side."""
        page = self.current_page()
        self.columns = n
        for w in self.pages:
            self.layout_.removeWidget(w)
        for w in self.pages:
            self._place(w)
        QTimer.singleShot(0, lambda: self.go_to_page(page))

    def _resize_pages(self):
        for w in self.pages:
            dw, dh = self.pdf.display_size(w.pno)
            w.setFixedSize(round(dw * self.scale), round(dh * self.scale))

    def refresh_page(self, pno: int):
        self.cache.pop(pno, None)
        self._forget_boxes(pno)
        if 0 <= pno < len(self.pages):
            dw, dh = self.pdf.display_size(pno)
            self.pages[pno].setFixedSize(round(dw * self.scale), round(dh * self.scale))
            self.pages[pno].update()

    def set_zoom(self, pct: int, anchor_page: int | None = None):
        pct = max(10, min(800, int(pct)))
        if pct == self.zoom_pct:
            return
        page = self.current_page() if anchor_page is None else anchor_page
        bar = self.verticalScrollBar()
        rel = 0.0
        if self.pages:
            w = self.pages[page]
            rel = (bar.value() - w.y()) / max(1, w.height())
        self.zoom_pct = pct
        self.cache.clear()
        self._resize_pages()
        self.container.adjustSize()
        if self.pages:
            QTimer.singleShot(0, lambda: bar.setValue(int(self.pages[page].y() + rel * self.pages[page].height())))
        self.zoomChanged.emit(pct)

    def fit_width(self):
        if not self.pages:
            return
        dw, _ = self.pdf.display_size(self.current_page())
        avail = (self.viewport().width() - 92 - 14 * self.columns) / self.columns
        self.set_zoom(int(avail / (dw * BASE_SCALE) * 100))

    def fit_page(self):
        if not self.pages:
            return
        dw, dh = self.pdf.display_size(self.current_page())
        avail_w = (self.viewport().width() - 92 - 14 * self.columns) / self.columns
        avail_h = self.viewport().height() - 40
        self.set_zoom(int(min(avail_w / (dw * BASE_SCALE), avail_h / (dh * BASE_SCALE)) * 100))

    # ---------------------------------------------------------------- render
    def pixmap(self, pno: int) -> QPixmap | None:
        if pno in self.cache:
            self.cache.move_to_end(pno)
            return self.cache[pno]
        if self.pdf.doc is None or pno >= self.pdf.page_count:
            return None
        dpr = self.devicePixelRatioF()
        pix = self.pdf.render(pno, self.scale * dpr)
        pm = QPixmap.fromImage(pixmap_to_qimage(pix))
        pm.setDevicePixelRatio(dpr)
        self.cache[pno] = pm
        while len(self.cache) > 16:
            self.cache.popitem(last=False)
        return pm

    # ---------------------------------------------------------------- navigation
    def current_page(self) -> int:
        if not self.pages:
            return 0
        mid = self.verticalScrollBar().value() + self.viewport().height() / 3
        for w in self.pages:
            if w.y() + w.height() + self.layout_.spacing() > mid:
                return w.pno
        return len(self.pages) - 1

    def go_to_page(self, pno: int):
        if 0 <= pno < len(self.pages):
            self.verticalScrollBar().setValue(self.pages[pno].y() - 10)
            self._on_scroll()

    def _on_scroll(self, *_):
        cur = self.current_page()
        if cur != self._last_page:
            self._last_page = cur
            self.pageChanged.emit(cur)

    def wheelEvent(self, e):
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            step = 1 if e.angleDelta().y() > 0 else -1
            self.set_zoom(next_zoom(self.zoom_pct, step))
            e.accept()
            return
        super().wheelEvent(e)

    # ---------------------------------------------------------------- search
    def set_hits(self, hits, index=0):
        self.hits = hits
        self.hit_index = index if hits else -1
        for w in self.pages:
            w.update()
        if hits:
            self.show_hit(self.hit_index)

    def show_hit(self, index):
        self.hit_index = index
        pno, r = self.hits[index]
        qr = self.page_rect_to_widget(pno, r)
        w = self.pages[pno]
        self.ensureVisible(int(w.x() + qr.center().x()), int(w.y() + qr.center().y()), 50, 150)
        for page in self.pages:
            page.update()

    def hits_on_page(self, pno):
        return [(i, self.page_rect_to_widget(p, r)) for i, (p, r) in enumerate(self.hits) if p == pno]

    def page_rect_to_widget(self, pno: int, r: pymupdf.Rect) -> QRectF:
        page = self.pdf.page(pno)
        dr = (pymupdf.Rect(r) * page.rotation_matrix).normalize()
        s = self.scale
        return QRectF(dr.x0 * s, dr.y0 * s, dr.width * s, dr.height * s)

    # ---------------------------------------------------------------- tools
    def set_tool(self, tool: str, color: QColor | None, size: int | None):
        self.tool = tool
        if color is not None:
            self.tool_color = color
        if size is not None:
            self.tool_size = size
        self.hover = self.grab_box = self.grab_mark = self.press = None
        self.picked_image = self.grab_image = self.grab_group = self.band = self.grab_line = None
        self.group = []
        self.itemsChanged.emit()
        if tool != "select":
            self.pick(None)
            self.clear_selection()
        self._apply_cursor()
        for w in self.pages:
            w.update()

    def _apply_cursor(self):
        if self.tool == "hand":
            cur = Qt.CursorShape.OpenHandCursor
        elif self.tool in ("edit", "select"):
            cur = Qt.CursorShape.ArrowCursor
        elif self.tool == "text" or self.tool in MARK_TOOLS:
            cur = Qt.CursorShape.IBeamCursor
        elif self.tool in ("delannot", "note", "stamp", "sign", "check", "cross", "dot", "date"):
            cur = Qt.CursorShape.PointingHandCursor
        else:
            cur = Qt.CursorShape.CrossCursor
        for w in self.pages:
            w.setCursor(cur)
            w.setMouseTracking(self.tool in ("edit", "select"))

    # ---------------------------------------------------------------- text boxes
    def _forget_boxes(self, pno: int | None = None):
        for known in (self.boxes, self.texts, self.marks, self.areas, self.images, self.grids):
            if pno is None:
                known.clear()
            else:
                known.pop(pno, None)
        self.hover = self.grab_box = self.grab_mark = self.grab_image = self.grab_group = self.band = self.grab_line = None
        self.sel = None
        if pno is None or pno == self.group_page:
            self.group = []
        if pno is None:
            self.picked = self.picked_image = None

    def page_boxes(self, pno: int) -> list[tuple[SpanInfo, QRectF]]:
        """Editable pieces of text with their place on the unzoomed page."""
        if pno not in self.boxes:
            m = self.pdf.page(pno).rotation_matrix
            out = []
            for s in self.pdf.spans(pno):
                r = (pymupdf.Rect(s.bbox) * m).normalize()
                out.append((s, QRectF(r.x0, r.y0, r.width, r.height)))
            self.boxes[pno] = out
        return self.boxes[pno]

    def _zoomed(self, r: QRectF) -> QRectF:
        k = self.scale
        return QRectF(r.x() * k, r.y() * k, r.width() * k, r.height() * k)

    def box_at(self, pno: int, pos: QPointF) -> int | None:
        pt = QPointF(*self._to_display_pt(pos))
        hits = [(r.width() * r.height(), i) for i, (_, r) in enumerate(self.page_boxes(pno))
                if r.contains(pt)]
        return min(hits)[1] if hits else None

    def set_hover(self, hover):
        if hover == self.hover or self.grab_box or self.grab_group or self.band or self.grab_line:
            return
        old, self.hover = self.hover, hover
        for h in (old, hover):
            if h and h[0] < len(self.pages):
                self.pages[h[0]].update()

    def paint_boxes(self, p: QPainter, w: PageWidget):
        boxes = self.page_boxes(w.pno)
        g = self.grab_box if self.grab_box and self.grab_box["pno"] == w.pno else None
        moving = g["members"] if g and g["moving"] else []
        p.setPen(QPen(tint(120), 1, Qt.PenStyle.DashLine))
        p.setBrush(tint(14))
        for i, (_, r) in enumerate(boxes):
            if i not in moving and (w.pno, i) != self.hover:
                p.drawRect(self._zoomed(r))
        if self.hover and self.hover[0] == w.pno and not moving and self.hover[1] < len(boxes):
            p.setPen(QPen(QColor(ACCENT), 1.6))
            p.setBrush(tint(45))
            p.drawRect(self._zoomed(boxes[self.hover[1]][1]))
        if moving:
            shift, pm = g["shift"], self.pixmap(w.pno)
            dpr = self.devicePixelRatioF()
            for i in moving:  # fade the old place, show the text at the new one
                p.fillRect(self._zoomed(boxes[i][1]), QColor(255, 255, 255, 190))
            for i in moving:
                r = self._zoomed(boxes[i][1])
                p.setOpacity(0.85)
                p.drawPixmap(r.translated(shift), pm,
                             QRectF(r.x() * dpr, r.y() * dpr, r.width() * dpr, r.height() * dpr))
                p.setOpacity(1)
                p.setPen(QPen(QColor(ACCENT), 1.6))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(r.translated(shift))
        p.setBrush(Qt.BrushStyle.NoBrush)

    def _drag_box(self, w: PageWidget, e):
        g, pos = self.grab_box, e.position()
        d = pos - g["start"]
        if not g["moving"]:
            if abs(d.x()) < 5 and abs(d.y()) < 5:
                return
            if self.group:
                self.pick_image(None)
            boxes = self.page_boxes(w.pno)
            more = e.modifiers() & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.AltModifier)
            mine = [] if more else [i for i in self.items(w.pno) if i.key == ("text", g["index"])]
            if self.tables_of(w.pno, mine):  # text of a table takes the table along
                self.grab_box, self.hover = None, None
                self.grab_group = {"pno": w.pno, "start": g["start"], "shift": QPointF(), "moving": False,
                                   "key": mine[0].key, "items": mine}
                self._drag_group(w, e)
                return
            g["moving"] = True
            if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                line = self.pdf.line_of(w.pno, boxes[g["index"]][0])
                g["members"] = [i for i, (s, _) in enumerate(boxes)
                                if any(abs(s.origin - q.origin) < 0.1 for q in line)]
            w.setCursor(Qt.CursorShape.SizeAllCursor)
        # nearly straight moves become exactly straight, so lines stay aligned
        x = 0.0 if abs(d.x()) < 6 <= abs(d.y()) else d.x()
        y = 0.0 if abs(d.y()) < 6 <= abs(d.x()) else d.y()
        area = QRectF()
        for i in g["members"]:
            area = area.united(self._zoomed(self.page_boxes(w.pno)[i][1]))
        x = max(-area.left(), min(w.width() - area.right(), x))
        y = max(-area.top(), min(w.height() - area.bottom(), y))
        g["shift"] = QPointF(x, y)
        w.update()

    def _drop_box(self, w: PageWidget, e):
        g, self.grab_box = self.grab_box, None
        spans = [self.page_boxes(g["pno"])[i][0] for i in g["members"]]
        w.setCursor(Qt.CursorShape.PointingHandCursor)
        w.update()
        data = {"span": spans[0], "point": self._to_display_pt(g["start"])}
        if g["toggle"] and not g["moving"]:
            self._toggle(g["pno"], ("text", g["index"]))
            return
        if g["moving"]:
            if g["shift"].isNull():
                return
            data = {"spans": spans, "move": (g["shift"].x() / self.scale, g["shift"].y() / self.scale)}
        self.toolAction.emit("edit", g["pno"], data)

    # ---------------------------------------------------------------- pictures
    def page_images(self, pno: int) -> list[pictures.Picture]:
        if pno not in self.images:
            self.images[pno] = pictures.pictures(self.pdf.doc, pno)
        return self.images[pno]

    def image_at(self, pno: int, pos: QPointF) -> pictures.Picture | None:
        pt = pymupdf.Point(*self._to_display_pt(pos))
        return next((m for m in reversed(self.page_images(pno)) if m.shown.contains(pt)), None)

    def chosen_image(self) -> pictures.Picture | None:
        if not self.picked_image or self.picked_image[0] >= len(self.pages):
            return None
        pno, index = self.picked_image
        return next((m for m in self.page_images(pno) if m.index == index), None)

    def pick_image(self, m: pictures.Picture | None):
        self.picked_image = (m.pno, m.index) if m else None
        self.group = []
        for w in self.pages:
            w.update()
        self.itemsChanged.emit()

    # ---------------------------------------------------------------- several at once
    def items(self, pno: int) -> list[arrange.Item]:
        """All text boxes and pictures of a page."""
        turn, out = self.pdf.page(pno).rotation_matrix, []
        for i, (s, r) in enumerate(self.page_boxes(pno)):
            rect = pymupdf.Rect(r.left(), r.top(), r.right(), r.bottom())
            run = pymupdf.Point(s.dir) * pymupdf.Matrix(turn.a, turn.b, turn.c, turn.d, 0, 0)
            ink = [pymupdf.Rect(c["bbox"]) for c in s.chars if not c["c"].isspace() and not c.get("gap")]
            if ink:  # without the spaces at the ends
                both = ((ink[0] | ink[-1]) * turn).normalize()
                if abs(run.x) > 0.999:
                    rect.x0, rect.x1 = both.x0, both.x1
                elif abs(run.y) > 0.999:
                    rect.y0, rect.y1 = both.y0, both.y1
            base = (s.origin * turn).y if run.x > 0.999 else None
            out.append(arrange.Item("text", i, rect, s.size, base))
        return out + [arrange.Item("image", m.index, pymupdf.Rect(m.shown)) for m in self.page_images(pno)]

    def page_tables(self, pno: int) -> list[tables.Table]:
        if pno not in self.grids:
            self.grids[pno] = tables.tables(self.pdf.page(pno))
        return self.grids[pno]

    def in_table(self, pno: int, t: tables.Table) -> list[arrange.Item]:
        """The text boxes and pictures that move with a table."""
        return [i for i in self.items(pno) if (t.holds if i.kind == "text" else t.holds_picture)(i.rect)]

    def tables_of(self, pno: int, items: list[arrange.Item]) -> list[tables.Table]:
        """Tables with some text of ``items``."""
        return [t for t in self.page_tables(pno) if any(i.kind == "text" and t.holds(i.rect) for i in items)]

    def chosen_items(self) -> tuple[int, list[arrange.Item]]:
        """Page and what is chosen on it with the edit tool."""
        if self.tool != "edit" or self.pdf.doc is None:
            return 0, []
        if self.group and self.group_page < len(self.pages):
            return self.group_page, [i for i in self.items(self.group_page) if i.key in self.group]
        m = self.chosen_image()
        return (m.pno, [arrange.Item("image", m.index, pymupdf.Rect(m.shown))]) if m else (0, [])

    def choose(self, pno: int, keys) -> None:
        """Choose text boxes and pictures of a page together."""
        keys = list(dict.fromkeys(keys))
        if len(keys) == 1 and keys[0][0] == "image":  # alone it can be resized too
            self.pick_image(next((m for m in self.page_images(pno) if m.index == keys[0][1]), None))
            return
        self.picked_image = None
        self.group, self.group_page = keys, pno
        for w in self.pages:
            w.update()
        self.itemsChanged.emit()

    def _line_of_box(self, pno: int, key: tuple[str, int]) -> list[tuple[str, int]]:
        """A picture, or all pieces of the line of text a box is in."""
        if key[0] == "image":
            return [key]
        texts = [i for i in self.items(pno) if i.kind == "text"]
        return next([i.key for i in u] for u in arrange.units(texts) if any(i.key == key for i in u))

    def _item_at(self, pno: int, pos: QPointF) -> tuple[str, int] | None:
        i = self.box_at(pno, pos)
        if i is not None:
            return "text", i
        m = self.image_at(pno, pos)
        return ("image", m.index) if m else None

    def _toggle(self, pno: int, key: tuple[str, int]):
        page, now = self.chosen_items()
        keys = [i.key for i in now] if now and page == pno else []
        line = self._line_of_box(pno, key)
        self.choose(pno, [k for k in keys if k not in line] if key in keys else [*keys, *line])

    def _press_edit(self, w: PageWidget, e):
        pos, more = e.position(), e.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        h, key = self.image_handle_at(w.pno, pos), self._item_at(w.pno, pos)
        line = e.modifiers() == Qt.KeyboardModifier.ShiftModifier and key and key[0] == "text"
        border = None if h else self.border_at(w.pno, pos, e.modifiers())
        if h and not e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._grab_picture(self.chosen_image(), pos, h)
        elif border:
            self.pick_image(None)
            self.set_hover(None)
            self.grab_line = {"pno": w.pno, "border": border, "start": pos, "plan": None, "by": 0.0}
        elif key is None or more and not line:
            had = bool(self.chosen_items()[1])
            if not more:
                self.pick_image(None)
            self.band = {"pno": w.pno, "start": pos, "end": pos, "more": bool(more), "key": key, "had": had}
        elif not more and w.pno == self.group_page and key in self.group:
            self.grab_group = {"pno": w.pno, "start": pos, "shift": QPointF(), "moving": False, "key": key, "items": None}
        elif key[0] == "text":
            if not line:
                self.pick_image(None)
            self.hover = (w.pno, key[1])
            self.grab_box = {"pno": w.pno, "index": key[1], "members": [key[1]], "start": pos,
                             "shift": QPointF(), "moving": False, "toggle": bool(line)}
            w.update()
        else:
            self._grab_picture(self.image_at(w.pno, pos), pos, None)

    def border_at(self, pno: int, pos: QPointF, keys=Qt.KeyboardModifier.NoModifier) -> tuple | None:
        """The border of a table under the mouse: (table, axis, place); axis 0 between columns,
        1 between rows. Ctrl and Alt are for text."""
        if keys & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier):
            return None
        at = self._to_display_pt(pos)
        near = (2.0 if self.box_at(pno, pos) is not None else 3.5) / self.scale
        hits = []
        for n, t in enumerate(self.page_tables(pno)):
            r = t.rect
            if not (r.x0 - near <= at[0] <= r.x1 + near and r.y0 - near <= at[1] <= r.y1 + near):
                continue
            sides = [(r.x0, r.y0, r.y1), (r.x1, r.y0, r.y1)], [(r.y0, r.x0, r.x1), (r.y1, r.x0, r.x1)]
            for axis, lines in enumerate((t.upright, t.level)):
                hits += [(abs(v - at[axis]), n, axis, v) for v, a, b in [*lines, *sides[axis]]
                         if abs(v - at[axis]) <= near and a - near <= at[1 - axis] <= b + near]
        if not hits:
            return None
        _, n, axis, v = min(hits)
        return self.page_tables(pno)[n], axis, v

    def _drag_line(self, w: PageWidget, e):
        g = self.grab_line
        t, axis, v = g["border"]
        d = e.position() - g["start"]
        d = d.y() if axis else d.x()
        if g["plan"] is None:
            if abs(d) < 3:
                return
            # rows push down what follows, columns take from their neighbour; Shift: the other way
            push = bool(axis) != bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            g["plan"] = tables.Resize(t, axis, v, push, [i.rect for i in self.in_table(w.pno, t)],
                                      self.pdf.page(w.pno).rect)
        g["by"] = max(g["plan"].least, min(g["plan"].most, d / self.scale))
        w.setCursor(Qt.CursorShape.SplitVCursor if axis else Qt.CursorShape.SplitHCursor)
        w.update()

    def _drop_line(self, w: PageWidget):
        g, self.grab_line = self.grab_line, None
        w.update()
        if g["plan"]:
            self.toolAction.emit("resize", g["pno"], {"plan": g["plan"], "by": g["by"]})

    def paint_line(self, p: QPainter, w: PageWidget):
        g = self.grab_line
        if not g or g["pno"] != w.pno or g["plan"] is None:
            return
        plan, by = g["plan"], g["by"]
        r, k, axis, size = plan.table.rect, self.scale, plan.axis, self.devicePixelRatioF()
        to = pymupdf.Rect(r)
        to[axis] += plan.edge(r[axis], by)
        to[axis + 2] += plan.edge(r[axis + 2], by)
        if plan.push and plan.at < r[axis + 2] - 1:  # what follows goes along
            rest = pymupdf.Rect(r)
            rest[axis] = plan.at
            old = self._shown(rest)
            new = old.translated(0, by * k) if axis else old.translated(by * k, 0)
            p.fillRect(old.united(new), QColor(255, 255, 255))
            p.drawPixmap(new, self.pixmap(w.pno), QRectF(old.x() * size, old.y() * size,
                                                         old.width() * size, old.height() * size))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(ACCENT), 1, Qt.PenStyle.DashLine))
        p.drawRect(self._shown(to))
        there = (plan.at + by) * k
        ends = [(to[1 - axis]) * k, (to[3 - axis]) * k]
        p.setPen(QPen(QColor(ACCENT), 2))
        p.drawLine(*((QPointF(v, there) if axis else QPointF(there, v)) for v in ends))
        # the size of the cell before the border, or after it if it is the first one
        mouse = self._to_display_pt(g["start"])[1 - axis]
        beside = [c for c in plan.cells if c[1 - axis] - 1 <= mouse <= c[3 - axis] + 1]
        cell = next((c for c in beside if abs(c[axis + 2] - plan.at) <= tables.SAME), None)
        cell = cell or next((c for c in beside if abs(c[axis] - plan.at) <= tables.SAME), None)
        if cell is None:
            return
        long = cell[axis + 2] - cell[axis] + plan.edge(cell[axis + 2], by) - plan.edge(cell[axis], by)
        text = f"{'높이' if axis else '너비'} {long / 72 * 25.4:.1f} mm"
        box = QRectF(p.fontMetrics().boundingRect(text)).adjusted(-7, -4, 7, 4)
        box.moveTopLeft(QPointF(g["start"].x() + 12, there + 8) if axis else QPointF(there + 8, g["start"].y() + 12))
        box.moveRight(min(box.right(), w.width() - 2))
        box.moveBottom(min(box.bottom(), w.height() - 2))
        p.fillRect(box, QColor(ACCENT))
        p.setPen(QColor("white"))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    def _drop_band(self, w: PageWidget):
        g, self.band = self.band, None
        r = QRectF(g["start"], g["end"]).normalized()
        w.update()
        if r.width() < 4 and r.height() < 4:
            if g["more"] and g["key"]:
                self._toggle(g["pno"], g["key"])
            elif not g["more"] and not g["had"]:
                self.toolAction.emit("edit", g["pno"], {"point": self._to_display_pt(g["start"])})
            return
        k = self.scale
        area = pymupdf.Rect(r.left() / k, r.top() / k, r.right() / k, r.bottom() / k)
        page, now = self.chosen_items()
        keys = [i.key for i in now] if g["more"] and page == g["pno"] else []
        self.choose(g["pno"], keys + [i.key for i in self.items(g["pno"]) if i.rect.intersects(area)])

    def _straight(self, w: PageWidget, area: QRectF, d: QPointF) -> QPointF:
        """The way ``area`` is dragged: kept on the page, and exactly straight if nearly so."""
        x = 0.0 if abs(d.x()) < 6 <= abs(d.y()) else d.x()
        y = 0.0 if abs(d.y()) < 6 <= abs(d.x()) else d.y()
        return QPointF(max(min(0.0, -area.left()), min(max(0.0, w.width() - area.right()), x)),
                       max(min(0.0, -area.top()), min(max(0.0, w.height() - area.bottom()), y)))

    def _drag_group(self, w: PageWidget, e):
        g, d = self.grab_group, e.position() - self.grab_group["start"]
        if not g["moving"] and abs(d.x()) < 5 and abs(d.y()) < 5:
            return
        if not g["moving"]:
            g["moving"], items = True, g["items"] or self.chosen_items()[1]
            alone = e.modifiers() & Qt.KeyboardModifier.AltModifier
            g["tables"] = [] if alone else self.tables_of(g["pno"], items)
            along = {i.key for t in g["tables"] for i in self.in_table(g["pno"], t)}
            g["items"] = items
            g["places"] = [t.rect for t in g["tables"]] + [i.rect for i in items if i.key not in along]
        w.setCursor(Qt.CursorShape.SizeAllCursor)
        area = pymupdf.Rect(g["places"][0])
        for r in g["places"]:
            area |= r
        g["shift"] = self._straight(w, self._shown(area), d)
        w.update()

    def _drop_group(self, w: PageWidget):
        g, self.grab_group = self.grab_group, None
        w.update()
        kind, i = g["key"]
        if g["moving"]:
            if not g["shift"].isNull():
                dx, dy = g["shift"].x() / self.scale, g["shift"].y() / self.scale
                self.toolAction.emit("arrange", g["pno"], {
                    "moves": [(i.key, dx, dy) for i in g["items"]], "tables": [(t, dx, dy) for t in g["tables"]],
                    "keep": bool(self.group)})
        elif kind == "text":
            self.pick_image(None)
            self.toolAction.emit("edit", g["pno"], {"span": self.page_boxes(g["pno"])[i][0],
                                                    "point": self._to_display_pt(g["start"])})
        else:
            self.choose(g["pno"], [g["key"]])

    def paint_group(self, p: QPainter, w: PageWidget):
        g = self.grab_group
        moving = g and g["moving"] and g["pno"] == w.pno
        if moving or self.group and self.group_page == w.pno:
            pm, k = self.pixmap(w.pno), self.devicePixelRatioF()
            places = [self._shown(r) for r in (g["places"] if moving else [i.rect for i in self.chosen_items()[1]])]
            if moving:
                for r in places:
                    p.fillRect(r, QColor(255, 255, 255, 190))
            for r in places:
                to = r.translated(g["shift"]) if moving else r
                if moving:
                    p.setOpacity(0.85)
                    p.drawPixmap(to, pm, QRectF(r.x() * k, r.y() * k, r.width() * k, r.height() * k))
                    p.setOpacity(1)
                p.setPen(QPen(QColor(ACCENT), 1.6))
                p.setBrush(tint(0 if moving else 40))
                p.drawRect(to)
        if self.band and self.band["pno"] == w.pno:
            p.setPen(QPen(QColor(ACCENT), 1, Qt.PenStyle.DashLine))
            p.setBrush(tint(25))
            p.drawRect(QRectF(self.band["start"], self.band["end"]).normalized())
        p.setBrush(Qt.BrushStyle.NoBrush)

    @staticmethod
    def _image_handles(r: QRectF) -> dict[tuple[int, int], QPointF]:
        """Corners and middles of the sides: (-1, -1) is the top left one."""
        c = r.center()
        return {(x, y): QPointF(c.x() + x * r.width() / 2, c.y() + y * r.height() / 2)
                for x in (-1, 0, 1) for y in (-1, 0, 1) if x or y}

    def image_handle_at(self, pno: int, pos: QPointF) -> tuple[int, int] | None:
        m = self.chosen_image()
        if not m or m.pno != pno:
            return None
        near = [(abs(h.x() - pos.x()) + abs(h.y() - pos.y()), k)
                for k, h in self._image_handles(self._shown(m.shown)).items()
                if abs(h.x() - pos.x()) <= 7 and abs(h.y() - pos.y()) <= 7]
        return min(near)[1] if near else None

    def paint_images(self, p: QPainter, w: PageWidget):
        g, chosen = self.grab_image, self.chosen_image()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(tint(220, GOLD), 1, Qt.PenStyle.DashLine))
        for m in self.page_images(w.pno):
            if m is not chosen:
                p.drawRect(self._shown(m.shown))
        if not chosen or chosen.pno != w.pno:
            return
        r = old = self._shown(chosen.shown)
        if g and g["moved"]:  # fade the old place, show the picture at the new one
            r = g["rect"]
            pm, k = self.pixmap(w.pno), self.devicePixelRatioF()
            p.fillRect(old, QColor(255, 255, 255, 170))
            p.setOpacity(0.8)
            p.drawPixmap(r, pm, QRectF(old.x() * k, old.y() * k, old.width() * k, old.height() * k))
            p.setOpacity(1)
        p.setPen(QPen(QColor(ACCENT), 1.6))
        p.drawRect(r)
        p.setBrush(QColor("white"))
        for h in self._image_handles(r).values():
            p.drawEllipse(h, 4.5, 4.5)
        p.setBrush(Qt.BrushStyle.NoBrush)

    def _grab_picture(self, m: pictures.Picture, pos: QPointF, handle):
        self.pick_image(m)
        self.grab_image = {"image": m, "start": pos, "moved": False, "handle": handle,
                           "rect": self._shown(m.shown)}

    def _drag_image(self, w: PageWidget, e):
        g = self.grab_image
        d, r = e.position() - g["start"], self._shown(g["image"].shown)
        if not g["moved"] and abs(d.x()) < 4 and abs(d.y()) < 4:
            return
        g["moved"] = True
        if g["handle"] is None:
            # nearly straight moves become exactly straight
            x = 0.0 if abs(d.x()) < 6 <= abs(d.y()) else d.x()
            y = 0.0 if abs(d.y()) < 6 <= abs(d.x()) else d.y()
            # kept on the page, unless the picture reached over the edge before
            x = max(min(0.0, -r.left()), min(max(0.0, w.width() - r.right()), x))
            y = max(min(0.0, -r.top()), min(max(0.0, w.height() - r.bottom()), y))
            g["rect"] = r.translated(x, y)
        else:
            hx, hy = g["handle"]
            kx = max(8 / r.width(), 1 + hx * d.x() / r.width()) if hx else 1.0
            ky = max(8 / r.height(), 1 + hy * d.y() / r.height()) if hy else 1.0
            if hx and hy and not e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                kx = ky = max(kx, ky, key=lambda k: abs(k - 1))  # corners keep the shape
            wide, high = r.width() * kx, r.height() * ky
            g["rect"] = QRectF(r.right() - wide if hx < 0 else r.x(), r.bottom() - high if hy < 0 else r.y(),
                               wide, high)
        w.update()

    def _drop_image(self, w: PageWidget):
        g, self.grab_image = self.grab_image, None
        w.update()
        r, k, old = g["rect"], self.scale, g["image"].shown
        if g["moved"] and r != self._shown(old):
            self.toolAction.emit("picture_move", w.pno, {
                "index": g["image"].index, "old": tuple(old),
                "shown": (r.left() / k, r.top() / k, r.right() / k, r.bottom() / k)})

    # ---------------------------------------------------------------- text selection
    def page_text(self, pno: int) -> marks.PageText:
        if pno not in self.texts:
            self.texts[pno] = marks.PageText(self.pdf.page(pno))
        return self.texts[pno]

    def _selected(self) -> list[tuple[int, int, int]]:
        """(page, first, end) of the selected characters."""
        if not self.sel or self.sel[0] == self.sel[1]:
            return []
        (pa, a), (pb, b) = sorted(self.sel)
        out = []
        for pno in range(pa, pb + 1):
            i = a if pno == pa else 0
            j = b if pno == pb else len(self.page_text(pno).chars)
            if i < j:
                out.append((pno, i, j))
        return out

    def selected_text(self) -> str:
        return "\n".join(self.page_text(p).text(i, j) for p, i, j in self._selected())

    def selected_rects(self) -> dict[int, list[pymupdf.Rect]]:
        """Selected text as display rectangles by page."""
        return {p: self.page_text(p).rects(i, j) for p, i, j in self._selected()}

    def clear_selection(self):
        if self.sel:
            self.sel = None
            self._selection_changed()

    def select_all(self):
        if self.pages:
            last = len(self.pages) - 1
            self.sel = ((0, 0), (last, len(self.page_text(last).chars)))
            self._selection_changed()

    def _selection_changed(self):
        for w in self.pages:
            w.update()
        self.selectionChanged.emit()

    def _caret_at(self, w: PageWidget, pos: QPointF) -> tuple[int, int]:
        """Page and character for a mouse place, which may be over another page."""
        inside = pos.toPoint()
        if not w.rect().contains(inside):
            there = w.mapTo(self.container, inside)
            for other in self.pages:
                if other.geometry().contains(there):
                    w, pos = other, QPointF(other.mapFrom(self.container, there))
                    break
        return w.pno, self.page_text(w.pno).caret(*self._to_display_pt(pos))

    # ---------------------------------------------------------------- comments, links, fields
    def page_marks(self, pno: int) -> list[marks.Mark]:
        if pno not in self.marks:
            self.marks[pno] = marks.marks(self.pdf, pno)
        return self.marks[pno]

    def page_areas(self, pno: int) -> tuple[list, list]:
        if pno not in self.areas:
            self.areas[pno] = (marks.links(self.pdf, pno), marks.fields(self.pdf, pno))
        return self.areas[pno]

    def mark_at(self, pno: int, pos: QPointF, solid: bool = False) -> marks.Mark | None:
        """Topmost comment under the mouse; ``solid`` leaves out marks on text."""
        pt = pymupdf.Point(*self._to_display_pt(pos))
        near = 3 / self.scale
        for m in reversed(self.page_marks(pno)):
            if (m.shown + (-near, -near, near, near)).contains(pt) and not (solid and m.kind in marks.TEXT_MARKS):
                return m
        return None

    def link_at(self, pno: int, pos: QPointF):
        pt = pymupdf.Point(*self._to_display_pt(pos))
        return next((t for r, t in self.page_areas(pno)[0] if r.contains(pt)), None)

    def field_at(self, pno: int, pos: QPointF) -> marks.Field | None:
        pt = pymupdf.Point(*self._to_display_pt(pos))
        return next((f for f in self.page_areas(pno)[1] if f.shown.contains(pt)), None)

    def pick(self, picked: tuple[int, int] | None):
        if picked != self.picked:
            self.picked = picked
            for w in self.pages:
                w.update()

    def picked_mark(self) -> marks.Mark | None:
        if not self.picked or self.picked[0] >= len(self.pages):
            return None
        return next((m for m in self.page_marks(self.picked[0]) if m.xref == self.picked[1]), None)

    def show_mark(self, m: marks.Mark):
        r, w = self._shown(m.shown), self.pages[m.pno]
        self.ensureVisible(int(w.x() + r.center().x()), int(w.y() + r.center().y()), 50, 150)
        self.pick((m.pno, m.xref))

    def _shown(self, r: pymupdf.Rect) -> QRectF:
        k = self.scale
        return QRectF(r.x0 * k, r.y0 * k, r.width * k, r.height * k)

    def _handle(self, m: marks.Mark) -> QRectF:
        c = self._shown(m.shown).bottomRight()
        return QRectF(c.x() - 5, c.y() - 5, 10, 10)

    def paint_marks(self, p: QPainter, w: PageWidget):
        for pno, i, j in self._selected():
            if pno == w.pno:
                for r in self.page_text(pno).rects(i, j):
                    p.fillRect(self._shown(r), tint(80))
        m = self.picked_mark()
        if not m or m.pno != w.pno:
            return
        r = self._shown(m.shown)
        g = self.grab_mark
        if g and g["moved"]:
            r = g["rect"]
            pm, k = self.pixmap(w.pno), self.devicePixelRatioF()
            old = self._shown(m.shown)
            p.setOpacity(0.6)
            p.drawPixmap(r, pm, QRectF(old.x() * k, old.y() * k, old.width() * k, old.height() * k))
            p.setOpacity(1)
        p.setPen(QPen(QColor(ACCENT), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(r)
        if m.kind in marks.RESIZABLE:
            p.setBrush(QColor("white"))
            p.drawEllipse(r.bottomRight(), 4.5, 4.5)
            p.setBrush(Qt.BrushStyle.NoBrush)

    def _press_select(self, w: PageWidget, e):
        pos = e.position()
        chosen = self.picked_mark()
        if chosen and chosen.pno == w.pno and chosen.kind in marks.RESIZABLE and self._handle(chosen).contains(pos):
            self.grab_mark = {"mark": chosen, "start": pos, "moved": False, "size": True,
                              "rect": self._shown(chosen.shown)}
            return
        m = self.mark_at(w.pno, pos, solid=True)
        if m:
            self.clear_selection()
            self.pick((m.pno, m.xref))
            self.grab_mark = {"mark": m, "start": pos, "moved": False, "size": False,
                              "rect": self._shown(m.shown)}
            return
        self.pick(None)
        self.press = (w.pno, pos)
        caret = self._caret_at(w, pos)
        if e.modifiers() & Qt.KeyboardModifier.ShiftModifier and self.sel:
            self.sel = (self.sel[0], caret)
        else:
            self.sel = (caret, caret)
        self.selecting = True
        self._selection_changed()

    def _drag_mark(self, w: PageWidget, e):
        g = self.grab_mark
        m, d = g["mark"], e.position() - g["start"]
        if not g["moved"] and abs(d.x()) < 4 and abs(d.y()) < 4 or m.kind not in marks.MOVABLE:
            return
        g["moved"] = True
        r = self._shown(m.shown)
        if g["size"]:
            wide = max(12.0, min(r.width() + d.x(), w.width() - r.x()))
            high = max(12.0, min(r.height() + d.y(), w.height() - r.y()))
            if m.kind == "Stamp":  # pictures keep their shape
                k = min(max(wide / r.width(), high / r.height()),
                        (w.width() - r.x()) / r.width(), (w.height() - r.y()) / r.height())
                wide, high = r.width() * k, r.height() * k
            g["rect"] = QRectF(r.x(), r.y(), wide, high)
        else:
            x = max(0.0, min(w.width() - r.width(), r.x() + d.x()))
            y = max(0.0, min(w.height() - r.height(), r.y() + d.y()))
            g["rect"] = QRectF(x, y, r.width(), r.height())
        w.update()

    def _release_select(self, w: PageWidget, e):
        if self.grab_mark:
            g, self.grab_mark = self.grab_mark, None
            w.update()
            if g["moved"]:
                r, k = g["rect"], self.scale
                self.toolAction.emit("annot_move", w.pno, {
                    "xref": g["mark"].xref, "shown": (r.x() / k, r.y() / k, r.right() / k, r.bottom() / k)})
            return
        self.selecting = False
        start, self.press = self.press, None
        d = e.position() - start[1] if start else QPointF(9, 9)
        if start and abs(d.x()) < 4 and abs(d.y()) < 4 and not e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.clear_selection()
            field = self.field_at(w.pno, e.position())
            target = self.link_at(w.pno, e.position())
            if field:
                self.toolAction.emit("form", w.pno, {"field": field})
            elif target is not None:
                self.toolAction.emit("follow", w.pno, {"target": target})
            elif m := self.mark_at(w.pno, e.position()):
                self.pick((m.pno, m.xref))
        else:
            self.selectionChanged.emit()

    def mouse_double(self, w: PageWidget, e):
        if self.tool == "edit" and self.chosen_image() and self.chosen_image() is self.image_at(w.pno, e.position()):
            self.grab_image = None
            self.toolAction.emit("picture_edit", w.pno, {})
            return
        if self.tool != "select":
            self.mouse_press(w, e)
            return
        m = self.mark_at(w.pno, e.position(), solid=True)
        if m:
            self.grab_mark = None
            self.toolAction.emit("annot_edit", w.pno, {"xref": m.xref})
            return
        text = self.page_text(w.pno)
        i = text.at(*self._to_display_pt(e.position()))
        if i is not None:
            a, b = text.word(i)
            self.sel = ((w.pno, a), (w.pno, b))
            self.selecting = False
            self._selection_changed()

    def context_menu(self, w: PageWidget, e):
        m = self.mark_at(w.pno, QPointF(e.pos())) if self.tool in ("select", "hand") else None
        if m and not self._selected():
            self.pick((m.pno, m.xref))
        if self.tool == "edit":
            key = self._item_at(w.pno, QPointF(e.pos()))
            if key is None:
                self.pick_image(None)
            elif w.pno != self.group_page or key not in self.group:
                self.choose(w.pno, self._line_of_box(w.pno, key))
        self.menuWanted.emit(w.pno, m, e.globalPos())

    def _to_display_pt(self, pos: QPointF) -> tuple[float, float]:
        return pos.x() / self.scale, pos.y() / self.scale

    def mouse_press(self, w: PageWidget, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        self.setFocus()
        pos = e.position()
        if self.tool == "select":
            self._press_select(w, e)
        elif self.tool in MARK_TOOLS and self.page_text(w.pno).at(*self._to_display_pt(pos)) is not None:
            caret = self._caret_at(w, pos)
            self.sel, self.selecting = (caret, caret), True
        elif self.tool == "hand":
            self.pan = (e.globalPosition().toPoint(), self.horizontalScrollBar().value(),
                        self.verticalScrollBar().value())
            w.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self.tool in DRAG_TOOLS:
            self.drag = {"pno": w.pno, "start": pos, "end": pos, "points": [pos]}
        elif self.tool == "edit":
            self._press_edit(w, e)
        elif self.tool in CLICK_TOOLS:
            x, y = self._to_display_pt(pos)
            self.toolAction.emit(self.tool, w.pno, {"point": (x, y)})

    def mouse_move(self, w: PageWidget, e):
        if self.pan:
            start, hx, vy = self.pan
            delta = e.globalPosition().toPoint() - start
            self.horizontalScrollBar().setValue(hx - delta.x())
            self.verticalScrollBar().setValue(vy - delta.y())
        elif self.grab_mark:
            self._drag_mark(w, e)
        elif self.selecting:
            self.sel = (self.sel[0], self._caret_at(w, e.position()))
            for page in self.pages:
                page.update()
        elif self.tool == "select":
            pos = e.position()
            if self.mark_at(w.pno, pos, solid=True):
                w.setCursor(Qt.CursorShape.SizeAllCursor)
            elif self.field_at(w.pno, pos) or self.link_at(w.pno, pos) is not None:
                w.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                over = self.page_text(w.pno).at(*self._to_display_pt(pos)) is not None
                w.setCursor(Qt.CursorShape.IBeamCursor if over else Qt.CursorShape.ArrowCursor)
        elif self.band:
            pos = e.position()
            self.band["end"] = QPointF(min(max(pos.x(), 0), w.width()), min(max(pos.y(), 0), w.height()))
            w.update()
        elif self.grab_line:
            self._drag_line(w, e)
        elif self.grab_group:
            self._drag_group(w, e)
        elif self.grab_box:
            self._drag_box(w, e)
        elif self.grab_image:
            self._drag_image(w, e)
        elif self.tool == "edit":
            h = self.image_handle_at(w.pno, e.position())
            border = None if h else self.border_at(w.pno, e.position(), e.modifiers())
            i = None if h or border else self.box_at(w.pno, e.position())
            self.set_hover(None if i is None else (w.pno, i))
            cur = Qt.CursorShape.ArrowCursor
            if h:
                cur = {0: Qt.CursorShape.SizeVerCursor if h[1] else Qt.CursorShape.SizeHorCursor,
                       1: Qt.CursorShape.SizeFDiagCursor, -1: Qt.CursorShape.SizeBDiagCursor}[h[0] * h[1]]
            elif border:
                cur = Qt.CursorShape.SplitVCursor if border[1] else Qt.CursorShape.SplitHCursor
            elif i is not None:
                cur = Qt.CursorShape.PointingHandCursor
            elif self.image_at(w.pno, e.position()):
                cur = Qt.CursorShape.SizeAllCursor
            w.setCursor(cur)
        elif self.drag:
            pos = e.position()
            pos = QPointF(min(max(pos.x(), 0), w.width()), min(max(pos.y(), 0), w.height()))
            self.drag["end"] = pos
            if self.tool == "ink":
                self.drag["points"].append(pos)
            w.update()

    def mouse_release(self, w: PageWidget, e):
        if self.pan:
            self.pan = None
            w.setCursor(Qt.CursorShape.OpenHandCursor)
            return
        if self.band:
            self._drop_band(w)
            return
        if self.grab_line:
            self._drop_line(w)
            return
        if self.grab_group:
            self._drop_group(w)
            return
        if self.grab_box:
            self._drop_box(w, e)
            return
        if self.grab_image:
            self._drop_image(w)
            return
        if self.tool == "select":
            if self.grab_mark or self.selecting:
                self._release_select(w, e)
            return
        if self.selecting:  # marking text
            self.selecting = False
            rects = self.selected_rects()
            self.clear_selection()
            if rects:
                self.toolAction.emit(self.tool, w.pno, {"texts": rects})
            return
        d = self.drag
        if not d:
            return
        self.drag = None
        w.update()
        s, en = d["start"], d["end"]
        tiny = abs(en.x() - s.x()) < 4 and abs(en.y() - s.y()) < 4
        if tiny and self.tool not in ("image",):
            return
        sc = self.scale
        rect = (min(s.x(), en.x()) / sc, min(s.y(), en.y()) / sc,
                max(s.x(), en.x()) / sc, max(s.y(), en.y()) / sc)
        data = {"rect": rect, "tiny": tiny,
                "start": (s.x() / sc, s.y() / sc), "end": (en.x() / sc, en.y() / sc),
                "points": [(p.x() / sc, p.y() / sc) for p in d["points"]]}
        self.toolAction.emit(self.tool, d["pno"], data)

    def paint_overlay(self, p: QPainter, d):
        s, en = d["start"], d["end"]
        rect = QRectF(s, en).normalized()
        col = QColor(self.tool_color)
        pen = QPen(col, max(1.0, self.tool_size * self.scale))
        if self.tool in ("highlight", "underline", "strikeout"):
            fill = QColor(col)
            fill.setAlpha(80)
            p.fillRect(rect, fill)
        elif self.tool == "rect":
            p.setPen(pen)
            p.drawRect(rect)
        elif self.tool == "ellipse":
            p.setPen(pen)
            p.drawEllipse(rect)
        elif self.tool == "arrow":
            p.setPen(pen)
            p.drawLine(s, en)
        elif self.tool == "ink":
            p.setPen(QPen(col, max(1.0, self.tool_size * self.scale), Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            path = QPainterPath(d["points"][0])
            for pt in d["points"][1:]:
                path.lineTo(pt)
            p.drawPath(path)
        elif self.tool == "whiteout":
            p.fillRect(rect, QColor(255, 255, 255, 220))
            p.setPen(QPen(QColor("#6b7280"), 1, Qt.PenStyle.DashLine))
            p.drawRect(rect)
        elif self.tool == "erase":
            p.fillRect(rect, QColor(239, 68, 68, 60))
            p.setPen(QPen(QColor("#dc2626"), 1, Qt.PenStyle.DashLine))
            p.drawRect(rect)
        elif self.tool == "redact":
            p.fillRect(rect, QColor(0, 0, 0, 170))
        elif self.tool == "crop":
            page = QPainterPath()
            page.addRect(QRectF(self.pages[d["pno"]].rect()))
            keep = QPainterPath()
            keep.addRect(rect)
            p.fillPath(page.subtracted(keep), QColor(0, 0, 0, 110))
            p.setPen(QPen(QColor(ACCENT), 1.5))
            p.drawRect(rect)
        elif self.tool in ("image", "link", "field_text", "field_check"):
            p.setPen(QPen(QColor(ACCENT), 1, Qt.PenStyle.DashLine))
            p.drawRect(rect)


def next_zoom(current: int, step: int) -> int:
    if step > 0:
        return next((z for z in ZOOM_STEPS if z > current), ZOOM_STEPS[-1])
    return next((z for z in reversed(ZOOM_STEPS) if z < current), ZOOM_STEPS[0])
