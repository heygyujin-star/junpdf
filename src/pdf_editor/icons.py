"""Line icons drawn for this program (24 x 24, SVG)."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QIconEngine, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

PAGE = '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/>'
SHAPES = {
    "ai": '<path d="M10 4l1.7 4.3L16 10l-4.3 1.700L10 16l-1.700-4.300L4 10l4.300-1.700z"/>'
          '<path d="M17.5 14l.9 2.100 2.100.9-2.100.9-.9 2.100-.9-2.100-2.100-.9 2.100-.9z"/>',
    "menu": '<path d="M4 7h16M4 12h16M4 17h16"/>',
    "home": '<path d="M4 11l8-7 8 7"/><path d="M6 10v10h12V10"/><path d="M10 20v-6h4v6"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "minus": '<path d="M5 12h14"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "back": '<path d="M14 6l-6 6 6 6"/>',
    "up": '<path d="M6 15l6-6 6 6"/>',
    "down": '<path d="M6 9l6 6 6-6"/>',
    "open": '<path d="M3 19V5h6l2 3h9v3"/><path d="M3 19l3-8h16l-3 8z"/>',
    "save": '<path d="M4 4h13l3 3v13H4z"/><path d="M8 4v5h7V4"/><path d="M8 20v-6h8v6"/>',
    "print": '<path d="M7 9V3h10v6"/><path d="M7 17H4V9h16v8h-3"/><path d="M7 14h10v7H7z"/>',
    "undo": '<path d="M8 5L4 9l4 4"/><path d="M4 9h10a5 5 0 0 1 0 10H9"/>',
    "redo": '<path d="M16 5l4 4-4 4"/><path d="M20 9H10a5 5 0 0 0 0 10h5"/>',
    "search": '<circle cx="11" cy="11" r="6"/><path d="M15.5 15.5L21 21"/>',
    "select": '<path d="M6 3l12 10-6 .8L15.5 20l-2.7 1.3L10 15l-4 4z"/>',
    "hand": '<path d="M8 12.500V6.600a1.300 1.300 0 0 1 2.600 0V11M10.600 11V5.100a1.300 1.300 0 0 1 2.600 0V11'
            'M13.200 11V6.100a1.300 1.300 0 0 1 2.600 0v5.400M15.800 11.500V8.600a1.300 1.300 0 0 1 2.600 0V15'
            'c0 3.600-2.600 6-6.200 6-2.600 0-4.200-1-5.600-3.200l-2.300-3.600c-.9-1.500 1-2.900 2.200-1.600L8 14.300v-1.800"/>',
    "text": '<path d="M5 7V5h14v2"/><path d="M12 5v14M9 19h6"/>',
    "edit": '<path d="M4 20l1-5L16 4l4 4L9 19z"/><path d="M13.5 6.5l4 4"/>',
    "edit_pdf": PAGE + '<path d="M9 16l5-5 2 2-5 5H9z"/>',
    "highlight": '<path d="M9 14l7-10 4 3-7 10z"/><path d="M9 14l-2 4 1.5 1 4.5-2"/><path d="M4 21h16"/>',
    "underline": '<path d="M7 4v7a5 5 0 0 0 10 0V4"/><path d="M5 20h14"/>',
    "strikeout": '<path d="M17 7c-1-2-3-3-5-3-3 0-5 1.5-5 4 0 5 10 3 10 8 0 2.5-2 4-5 4-2.5 0-4.5-1-5.5-3"/><path d="M4 12h16"/>',
    "rect": '<rect x="4" y="6" width="16" height="12"/>',
    "ellipse": '<ellipse cx="12" cy="12" rx="8.5" ry="6.5"/>',
    "arrow": '<path d="M5 19L19 5"/><path d="M11 5h8v8"/>',
    "ink": '<path d="M3 17c3-8 6-11 8-10s-3 9-1 10 4-6 6-6-1 5 1 5 2-1 4-2"/>',
    "note": '<path d="M4 5h16v11h-9l-4 4v-4H4z"/><path d="M8 9h8M8 12h5"/>',
    "image": '<rect x="4" y="5" width="16" height="14"/><circle cx="9" cy="10" r="1.5"/><path d="M4 17l5-4 4 3 3-3 4 4"/>',
    "whiteout": '<path d="M9 20L3.5 14.5 13 5l7 7-8 8z"/><path d="M8 10l7 7M9 20h11"/>',
    "erase": '<path d="M5 7h14M10 7V4h4v3"/><path d="M7 7l1 13h8l1-13"/>',
    "delannot": '<path d="M4 5h16v11h-9l-4 4v-4H4z"/><path d="M9.5 8l5 5M14.5 8l-5 5"/>',
    "stamp": '<path d="M9 13c1-2 0-3 0-5a3 3 0 0 1 6 0c0 2-1 3 0 5h4v4H5v-4z"/><path d="M5 20h14"/>',
    "sign": '<path d="M4 15c3-6 5-9 6.5-8S8 15 10 15s2-4 3.5-4 0 4 2 4 2-1 4-2"/><path d="M4 20h16"/>',
    "check": '<path d="M5 13l5 5L20 6"/>',
    "cross": '<path d="M6 6l12 12M18 6L6 18"/>',
    "dot": '<circle cx="12" cy="12" r="4" fill="COLOR"/>',
    "date": '<rect x="4" y="6" width="16" height="14"/><path d="M4 10h16M8 3v5M16 3v5"/>',
    "form": '<rect x="4" y="4" width="16" height="6"/><path d="M7 7h4"/><rect x="4" y="14" width="6" height="6"/><path d="M5.5 17l1.5 1.5 2.5-3M13 17h7"/>',
    "field_text": '<rect x="3" y="7" width="18" height="10"/><path d="M7 10v4M6 10h2M6 14h2"/>',
    "field_check": '<rect x="5" y="5" width="14" height="14"/><path d="M8 12l3 3 5-6"/>',
    "link": '<path d="M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1"/><path d="M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1"/>',
    "crop": '<path d="M7 3v14h14"/><path d="M3 7h14v14"/>',
    "watermark": PAGE + '<path d="M9 18l6-6M9 14l3-3" />',
    "header": PAGE + '<path d="M9 9.5h4M9 18h6"/>',
    "convert": '<path d="M5 9V4h9l3 3v2"/><path d="M4 15h14"/><path d="M15 11l4 4-4 4"/>',
    "word": PAGE + '<path d="M8.5 11l1.5 6 2-5 2 5 1.5-6"/>',
    "excel": PAGE + '<path d="M9 11l6 7M15 11l-6 7"/>',
    "textfile": PAGE + '<path d="M9 11h6M9 14h6M9 17h4"/>',
    "create": PAGE + '<path d="M12 11v6M9 14h6"/>',
    "combine": '<path d="M4 4h8v10H4z"/><path d="M12 10h8v10h-8v-6"/>',
    "split": '<path d="M4 5h6v14H4zM14 5h6v14h-6z"/><path d="M12 3v18" stroke-dasharray="2 2"/>',
    "organize": '<rect x="4" y="4" width="6" height="7"/><rect x="14" y="4" width="6" height="7"/><rect x="4" y="14" width="6" height="7"/><rect x="14" y="14" width="6" height="7"/>',
    "rotate_r": '<path d="M19 12a7 7 0 1 1-2-5"/><path d="M18 3v5h-5"/>',
    "rotate_l": '<path d="M5 12a7 7 0 1 0 2-5"/><path d="M6 3v5h5"/>',
    "extract": PAGE + '<path d="M9 14h9M15 11l3 3-3 3"/>',
    "insert": PAGE + '<path d="M3 14h9M9 11l3 3-3 3"/>',
    "copy": '<rect x="8" y="8" width="11" height="12"/><path d="M5 16V4h10"/>',
    "scan": '<path d="M4 8V4h4M16 4h4v4M20 16v4h-4M8 20H4v-4"/><path d="M8 9h8M8 12h8M8 15h5"/>',
    "lock": '<rect x="5" y="11" width="14" height="9"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    "unlock": '<rect x="5" y="11" width="14" height="9"/><path d="M8 11V8a4 4 0 0 1 7.5-2"/>',
    "redact": '<path d="M4 6h16M4 18h10"/><rect x="4" y="10" width="13" height="4" fill="COLOR"/>',
    "clean": '<path d="M12 3l7 3v6c0 4-3 7-7 9-4-2-7-5-7-9V6z"/><path d="M9 12l2 2 4-5"/>',
    "compress": '<path d="M12 3v6M9 6l3 3 3-3"/><path d="M12 21v-6M9 18l3-3 3 3"/><path d="M4 12h16"/>',
    "compare": '<rect x="3" y="5" width="8" height="14"/><rect x="13" y="5" width="8" height="14"/><path d="M5.5 9h3M5.5 12h3M15.5 9h3M15.5 15h3"/>',
    "info": '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5M12 8v.2"/>',
    "comments": '<path d="M4 5h16v11h-9l-4 4v-4H4z"/>',
    "bookmark": '<path d="M7 4h10v16l-5-4-5 4z"/>',
    "pages": '<path d="M8 4h11v13H8z"/><path d="M5 7v13h11"/>',
    "fit": '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>',
    "width": '<path d="M4 5v14M20 5v14"/><path d="M7 12h10M9 9.5L6.5 12 9 14.5M15 9.5l2.5 2.5-2.5 2.5"/>',
    "two": '<rect x="3" y="5" width="8" height="14"/><rect x="13" y="5" width="8" height="14"/>',
    "full": '<path d="M14 4h6v6M20 4l-7 7M10 20H4v-6M4 20l7-7"/>',
    "tools": '<circle cx="7" cy="7" r="2.5"/><circle cx="17" cy="7" r="2.5"/><circle cx="7" cy="17" r="2.5"/><circle cx="17" cy="17" r="2.5"/>',
    "pdf": PAGE + '<path d="M9 13h6M9 16h6"/>',
    "al_left": '<path d="M4 3v18"/><rect x="7" y="6" width="12" height="4"/><rect x="7" y="14" width="7" height="4"/>',
    "al_center": '<path d="M12 3v3M12 10v4M12 18v3"/><rect x="5" y="6" width="14" height="4"/><rect x="8" y="14" width="8" height="4"/>',
    "al_right": '<path d="M20 3v18"/><rect x="5" y="6" width="12" height="4"/><rect x="10" y="14" width="7" height="4"/>',
    "al_top": '<path d="M3 4h18"/><rect x="6" y="7" width="4" height="12"/><rect x="14" y="7" width="4" height="7"/>',
    "al_middle": '<path d="M3 12h3M10 12h4M18 12h3"/><rect x="6" y="5" width="4" height="14"/><rect x="14" y="8" width="4" height="8"/>',
    "al_bottom": '<path d="M3 20h18"/><rect x="6" y="5" width="4" height="12"/><rect x="14" y="10" width="4" height="7"/>',
    "gap_h": '<path d="M3 4v16M21 4v16"/><rect x="6.5" y="7" width="3.5" height="10"/><rect x="14" y="7" width="3.5" height="10"/>',
    "gap_v": '<path d="M4 3h16M4 21h16"/><rect x="7" y="6.5" width="10" height="3.5"/><rect x="7" y="14" width="10" height="3.5"/>',
    "gap_set": '<rect x="3" y="6" width="5" height="12"/><rect x="16" y="6" width="5" height="12"/><path d="M10 12h4M11 10.5L9.7 12l1.3 1.5M13 10.5l1.3 1.5-1.3 1.5"/>',
}


def _svg(name: str, color: str) -> QByteArray:
    return QByteArray(('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="COLOR" '
                       'stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">'
                       + SHAPES[name] + "</svg>").replace("COLOR", color).encode())


class _Engine(QIconEngine):
    """Draws the lines anew at whatever size is asked, so they stay sharp on every scale of the screen.

    A fixed set of pictures is stretched by Windows when the screen is set to 125% or 150%."""

    def __init__(self, name: str, color: str, checked: str | None):
        super().__init__()
        self.given = (name, color, checked)

    def _color(self, mode, state) -> str:
        name, color, checked = self.given
        if mode == QIcon.Mode.Disabled:
            return "#b4bac3"
        return checked if checked and state == QIcon.State.On else color

    def paint(self, painter, rect, mode, state):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        QSvgRenderer(_svg(self.given[0], self._color(mode, state))).render(painter, QRectF(rect))

    def pixmap(self, size, mode, state):
        pm = QPixmap(size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        self.paint(p, QRect(0, 0, size.width(), size.height()), mode, state)
        p.end()
        return pm

    def scaledPixmap(self, size, mode, state, scale):
        pm = self.pixmap(QSize(round(size.width() * scale), round(size.height() * scale)), mode, state)
        pm.setDevicePixelRatio(scale)
        return pm

    def clone(self):
        return _Engine(*self.given)


@lru_cache(maxsize=None)
def icon(name: str, color: str = "#2f353d", checked: str | None = None) -> QIcon:
    return QIcon(_Engine(name, color, checked))
