"""Printing through Windows itself (GDI), so that the settings of the printer driver can be kept."""

from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
from dataclasses import dataclass

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QTransform

from .common import pixmap_to_qimage

MAX_DPI = 300
ORIENTATION, PAPER, COPIES, COLOR, DUPLEX, COLLATE = 0x1, 0x2, 0x100, 0x800, 0x1000, 0x8000
CANCELLED = 1223  # ERROR_CANCELLED: the "save as" window of a PDF printer was closed


class DevMode(ctypes.Structure):
    _fields_ = [("name", wt.WCHAR * 32), ("spec", wt.WORD), ("driver", wt.WORD), ("size", wt.WORD),
                ("extra", wt.WORD), ("fields", wt.DWORD), ("orientation", ctypes.c_short),
                ("paper", ctypes.c_short), ("length", ctypes.c_short), ("width", ctypes.c_short),
                ("scale", ctypes.c_short), ("copies", ctypes.c_short), ("source", ctypes.c_short),
                ("quality", ctypes.c_short), ("color", ctypes.c_short), ("duplex", ctypes.c_short),
                ("y_resolution", ctypes.c_short), ("tt", ctypes.c_short), ("collate", ctypes.c_short)]


class _DocInfo(ctypes.Structure):
    _fields_ = [("size", ctypes.c_int), ("name", wt.LPCWSTR), ("output", wt.LPCWSTR),
                ("datatype", wt.LPCWSTR), ("type", wt.DWORD)]


class _BitmapHeader(ctypes.Structure):
    _fields_ = [("size", wt.DWORD), ("width", wt.LONG), ("height", wt.LONG), ("planes", wt.WORD),
                ("bits", wt.WORD), ("compression", wt.DWORD), ("image_size", wt.DWORD), ("x", wt.LONG),
                ("y", wt.LONG), ("used", wt.DWORD), ("important", wt.DWORD)]


_gdi = ctypes.WinDLL("gdi32", use_last_error=True)
_spool = ctypes.WinDLL("winspool.drv", use_last_error=True)


def _declare(lib, name, result, *args):
    f = getattr(lib, name)
    f.restype, f.argtypes = result, args
    return f


_int, _ptr = ctypes.c_int, ctypes.c_void_p
_open = _declare(_spool, "OpenPrinterW", wt.BOOL, wt.LPCWSTR, ctypes.POINTER(wt.HANDLE), _ptr)
_close = _declare(_spool, "ClosePrinter", wt.BOOL, wt.HANDLE)
_properties = _declare(_spool, "DocumentPropertiesW", wt.LONG, wt.HWND, wt.HANDLE, wt.LPCWSTR, _ptr, _ptr, wt.DWORD)
_able = _declare(_spool, "DeviceCapabilitiesW", _int, wt.LPCWSTR, wt.LPCWSTR, wt.WORD, _ptr, _ptr)
_create_dc = _declare(_gdi, "CreateDCW", wt.HDC, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, _ptr)
_create_ic = _declare(_gdi, "CreateICW", wt.HDC, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, _ptr)
_delete_dc = _declare(_gdi, "DeleteDC", wt.BOOL, wt.HDC)
_caps = _declare(_gdi, "GetDeviceCaps", _int, wt.HDC, _int)
_start_doc = _declare(_gdi, "StartDocW", _int, wt.HDC, ctypes.POINTER(_DocInfo))
_end_doc = _declare(_gdi, "EndDoc", _int, wt.HDC)
_abort_doc = _declare(_gdi, "AbortDoc", _int, wt.HDC)
_start_page = _declare(_gdi, "StartPage", _int, wt.HDC)
_end_page = _declare(_gdi, "EndPage", _int, wt.HDC)
_stretch_mode = _declare(_gdi, "SetStretchBltMode", _int, wt.HDC, _int)
_stretch = _declare(_gdi, "StretchDIBits", _int, wt.HDC, *[_int] * 8, _ptr, _ptr, wt.UINT, wt.DWORD)


@dataclass
class Paper:
    """A sheet in dots of the printer; ``area`` is the part that can be printed on."""
    width: float
    height: float
    area: QRectF
    dpi_x: float
    dpi_y: float


class Printer:
    """A printer with its settings for one job. The settings saved in Windows are never changed."""

    def __init__(self, name: str):
        self.name = name
        size = self._ask(None, None, None, 0)
        if size <= 0:
            raise RuntimeError(f"프린터를 열지 못했습니다: {name}")
        self.data = ctypes.create_string_buffer(size)
        if self._ask(None, self.data, None, 2) != 1:
            raise RuntimeError(f"프린터 설정을 읽지 못했습니다: {name}")

    @property
    def mode(self) -> DevMode:
        return DevMode.from_buffer(self.data)

    def _ask(self, window, out, given, flags) -> int:
        handle = wt.HANDLE()
        if not _open(self.name, ctypes.byref(handle), None):
            raise RuntimeError(f"프린터를 열지 못했습니다: {self.name}")
        try:
            return _properties(window, handle, self.name, out, given, flags)
        finally:
            _close(handle)

    def _take(self, window, flags) -> bool:
        new = ctypes.create_string_buffer(len(self.data))
        if self._ask(window, new, self.data, flags) != 1:
            return False
        self.data = new
        return True

    def ask_properties(self, window: int) -> bool:
        """The window of the driver: staples, trays, department id, ... False if cancelled."""
        return self._take(window, 2 | 4 | 8)

    def set(self, **values) -> None:
        bits = {"orientation": ORIENTATION, "paper": PAPER, "copies": COPIES, "color": COLOR,
                "duplex": DUPLEX, "collate": COLLATE}
        m = self.mode
        for key, value in values.items():
            setattr(m, key, value)
            m.fields |= bits[key]
        if "paper" in values:
            m.fields &= ~(0x4 | 0x8 | 0x10000)  # own length, width and form name would win
        self._take(None, 2 | 8)

    def _capability(self, what: int, out=None) -> int:
        return _able(self.name, None, what, out, None)

    @property
    def can_color(self) -> bool:
        return self._capability(32) == 1

    @property
    def can_duplex(self) -> bool:
        return self._capability(7) == 1

    @property
    def max_copies(self) -> int:
        return max(self._capability(18), 1)

    def papers(self) -> list[tuple[int, str]]:
        n = self._capability(2)
        if n <= 0:
            return []
        ids, names = (wt.WORD * n)(), ctypes.create_unicode_buffer(64 * n)
        self._capability(2, ids)
        self._capability(16, names)
        return [(ids[i], names[i * 64:(i + 1) * 64].split("\0")[0]) for i in range(n)]

    def paper(self) -> Paper:
        dc = _create_ic("WINSPOOL", self.name, None, self.data)
        if not dc:
            raise RuntimeError(f"프린터를 시작하지 못했습니다: {self.name}")
        try:
            return _paper(dc)
        finally:
            _delete_dc(dc)


def _paper(dc) -> Paper:
    w, h, dx, dy, pw, ph, ox, oy = (_caps(dc, i) for i in (8, 10, 88, 90, 110, 111, 112, 113))
    return Paper(pw or w, ph or h, QRectF(ox, oy, w, h), dx, dy)


def place(width: float, height: float, paper: Paper, fit: str, turn: bool) -> tuple[bool, QRectF]:
    """Where a page of the given size (points) goes: (turned by 90°?, place on the sheet).

    fit: "fit" = fill the printable part, "shrink" = only pages that are too large get smaller, "real" = 100%."""
    turned = turn and abs(width - height) > 1 and (width > height) != (paper.width > paper.height)
    if turned:
        width, height = height, width
    w, h = width / 72 * paper.dpi_x, height / 72 * paper.dpi_y
    whole = QRectF(0, 0, paper.width, paper.height)
    # a dot of rounding is not "too large"
    if fit == "real" or fit == "shrink" and w <= whole.width() * 1.005 and h <= whole.height() * 1.005:
        area, k = whole, 1.0
    else:
        area, k = paper.area, min(paper.area.width() / w, paper.area.height() / h)
    w, h = w * k, h * k
    return turned, QRectF(area.center().x() - w / 2, area.center().y() - h / 2, w, h)


def turn_image(img: QImage) -> QImage:
    return img.transformed(QTransform().rotate(-90))


def _draw(dc, img: QImage, box: QRectF) -> None:
    img = img.convertToFormat(QImage.Format.Format_BGR888).flipped(Qt.Orientation.Vertical)  # rows from the bottom
    head = _BitmapHeader(ctypes.sizeof(_BitmapHeader), img.width(), img.height(), 1, 24, 0, img.sizeInBytes())
    x, y = round(box.left()), round(box.top())
    data = bytes(img.constBits())
    done = _stretch(dc, x, y, round(box.right()) - x, round(box.bottom()) - y, 0, 0, img.width(), img.height(),
                    data, ctypes.byref(head), 0, 0x00CC0020)
    if done in (0, -1):
        raise RuntimeError("쪽을 프린터로 보내지 못했습니다.")


def print_pages(pdf, pages: list[int], printer: Printer, title: str, *, fit="fit", turn=True, gray=False,
                copies=1, collate=True, output: str | None = None, progress=None) -> bool:
    """Print the pages. progress(done, total) returns False to stop. False if the job was cancelled."""
    if copies <= printer.max_copies:
        printer.set(copies=copies, collate=int(collate))
        order = list(pages)
    else:  # the driver makes one copy only
        printer.set(copies=1)
        order = list(pages) * copies if collate else [p for p in pages for _ in range(copies)]
        if collate and printer.mode.duplex > 1 and len(pages) % 2:  # each copy starts on a new sheet
            order = (list(pages) + [None]) * copies
            order.pop()
    dc = _create_dc("WINSPOOL", printer.name, None, printer.data)
    if not dc:
        raise RuntimeError(f"프린터를 시작하지 못했습니다: {printer.name}")
    started = False
    try:
        info = _DocInfo(ctypes.sizeof(_DocInfo), title, output, None, 0)
        if _start_doc(dc, ctypes.byref(info)) <= 0:
            if ctypes.get_last_error() == CANCELLED:
                return False
            raise RuntimeError("인쇄를 시작하지 못했습니다. 프린터가 켜져 있고 연결됐는지 확인해 주세요.")
        started = True
        paper = _paper(dc)
        _stretch_mode(dc, 4)
        for i, pno in enumerate(order):
            if progress and progress(i, len(order)) is False:
                return False
            if _start_page(dc) <= 0:
                raise RuntimeError("프린터가 쪽을 받지 않았습니다.")
            if pno is not None:
                width, height = pdf.display_size(pno)
                turned, box = place(width, height, paper, fit, turn)
                inches = max(box.width() / paper.dpi_x, box.height() / paper.dpi_y)
                dpi = min(MAX_DPI, paper.dpi_x)
                img = pixmap_to_qimage(pdf.render(pno, inches * dpi / max(width, height)))
                if gray:
                    img = img.convertToFormat(QImage.Format.Format_Grayscale8)
                _draw(dc, turn_image(img) if turned else img, box.translated(-paper.area.left(), -paper.area.top()))
            if _end_page(dc) <= 0:
                raise RuntimeError("프린터가 쪽을 받지 않았습니다.")
        if _end_doc(dc) <= 0:
            raise RuntimeError("인쇄를 끝내지 못했습니다.")
        started = False
        return True
    finally:
        if started:
            _abort_doc(dc)
        _delete_dc(dc)
