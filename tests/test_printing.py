"""Printing. Only ever goes to a file through "Microsoft Print to PDF", never to paper."""

import os
import subprocess

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest
from PySide6.QtCore import QRectF, QSettings
from PySide6.QtPrintSupport import QPrinterInfo
from PySide6.QtWidgets import QApplication

from pdf_editor import app as appmod
from pdf_editor import print_dialog, printing
from pdf_editor.document import PdfDocument
from pdf_editor.printing import Paper, place

PDF_PRINTER = "Microsoft Print to PDF"
A4 = Paper(2100, 2970, QRectF(50, 50, 2000, 2870), 254, 254)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module", autouse=True)
def default_printer(qapp):
    """Windows may make the printer used last the default one: put the user's back."""
    before = QPrinterInfo.defaultPrinterName()
    yield
    if before and before != PDF_PRINTER:
        name = before.replace("\\", "\\\\").replace("'", "\\'").replace('"', '`"')
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        f'Get-CimInstance Win32_Printer -Filter "Name=\'{name}\'" | '
                        "Invoke-CimMethod -MethodName SetDefaultPrinter"], check=True, capture_output=True)


@pytest.fixture
def pdf(tmp_path):
    d = pymupdf.open()
    for i, (w, h) in enumerate(((595, 842), (842, 595), (595, 842))):
        p = d.new_page(width=w, height=h)
        p.draw_rect((60 + 40 * i, 60, 160 + 40 * i, 110), fill=(1, 0, 0), color=None)  # near the top left
    d.save(tmp_path / "in.pdf")
    doc = PdfDocument()
    doc.open(str(tmp_path / "in.pdf"))
    return doc


@pytest.fixture
def printer(qapp):
    if PDF_PRINTER not in QPrinterInfo.availablePrinterNames():
        pytest.skip("no printer that writes files")
    p = printing.Printer(PDF_PRINTER)
    p.set(paper=9, orientation=1)
    return p


def red(page):
    """Place of the red box in points."""
    pix = page.get_pixmap(alpha=False)
    at = [(x, y) for y in range(0, pix.height, 2) for x in range(0, pix.width, 2)
          if pix.pixel(x, y)[0] > 200 and pix.pixel(x, y)[1] < 90]
    assert at
    return min(x for x, _ in at), min(y for _, y in at), max(x for x, _ in at), max(y for _, y in at)


def near(a, b, by=6):
    assert all(abs(x - y) <= by for x, y in zip(a, b)), (a, b)


def test_place():
    turned, box = place(595.3, 841.9, A4, "real", True)
    assert not turned and abs(box.width() - 2100) < 2 and abs(box.left()) < 2
    turned, box = place(841.9, 595.3, A4, "fit", True)
    assert turned and box.height() > box.width() and A4.area.adjusted(-1, -1, 1, 1).contains(box)
    turned, box = place(841.9, 595.3, A4, "fit", False)
    assert not turned and abs(box.width() - 2000) < 1
    assert abs(place(200, 200, A4, "shrink", True)[1].width() - 200 / 72 * 254) < 1  # stays small
    assert abs(place(200, 200, A4, "fit", True)[1].width() - 2000) < 1
    assert place(1191, 1684, A4, "shrink", True)[1].width() <= 2000  # A3 gets smaller


def test_real_job(pdf, printer, tmp_path):
    out = tmp_path / "out.pdf"
    seen = []
    assert printing.print_pages(pdf, [0, 1, 2], printer, "시험", fit="real", output=str(out),
                                progress=lambda i, n: seen.append((i, n)))
    assert seen == [(0, 3), (1, 3), (2, 3)]
    made = pymupdf.open(out)
    assert len(made) == 3
    near(made[0].rect, (0, 0, 595, 842))
    near(red(made[0]), (60, 60, 160, 110))
    near(red(made[2]), (140, 60, 240, 110))
    # the wide page lies on its side: its left edge is at the bottom of the sheet
    near(red(made[1]), (60, 842 - 200, 110, 842 - 100))


def test_pages_copies_and_gray(pdf, printer, tmp_path):
    out = tmp_path / "out.pdf"
    assert printing.print_pages(pdf, [2, 0], printer, "시험", copies=2, gray=True, output=str(out))
    made = pymupdf.open(out)
    assert len(made) in (2, 4)  # the driver may keep the copies to itself
    pix = made[0].get_pixmap()
    assert all(max(pix.pixel(x, y)) - min(pix.pixel(x, y)) < 8 for y in range(0, pix.height, 9)
               for x in range(0, pix.width, 9))


def test_copies_made_here(pdf, printer, tmp_path, monkeypatch):
    monkeypatch.setattr(printing.Printer, "max_copies", 1)
    for collate, xs in ((True, (60, 140, 60, 140)), (False, (60, 60, 140, 140))):
        out = tmp_path / f"{collate}.pdf"
        assert printing.print_pages(pdf, [0, 2], printer, "시험", fit="real", copies=2, collate=collate,
                                    output=str(out))
        made = pymupdf.open(out)
        assert len(made) == 4
        for page, x in zip(made, xs):
            assert abs(red(page)[0] - x) <= 6


def test_stop(pdf, printer, tmp_path):
    assert not printing.print_pages(pdf, [0, 1], printer, "시험", output=str(tmp_path / "o.pdf"),
                                    progress=lambda i, n: i < 1)


def test_unknown_printer(qapp):
    with pytest.raises(RuntimeError, match="열지 못했습니다"):
        printing.Printer("없는 프린터")


def test_settings_stay_in_the_job(printer):
    printer.set(orientation=2, paper=8)
    assert printer.mode.orientation == 2 and printer.mode.paper == 8
    p = printer.paper()
    assert p.width > p.height and abs(p.width / p.dpi_x * 25.4 - 420) < 3
    assert printing.Printer(PDF_PRINTER).mode.orientation == 1


@pytest.fixture
def dialog(pdf, printer, monkeypatch, qapp):
    monkeypatch.setattr(print_dialog, "printer_names", lambda: ([PDF_PRINTER], PDF_PRINTER))
    d = print_dialog.PrintDialog(None, pdf, 1, [0, 2])
    d.show()
    qapp.processEvents()
    assert d.printer
    return d


def test_dialog(dialog):
    d = dialog
    assert d.windowTitle() == "인쇄" and d.pages() == [0, 1, 2]
    d.paper_size.setCurrentIndex(d.paper_size.findData(9))
    d._go(1)
    assert d.sheet.turned and d.where.text() == "2 / 3"
    d.sheet.grab()
    d.way.setCurrentIndex(d.way.findData(2))
    assert d.printer.mode.orientation == 2 and not d.sheet.turned
    d.which.setCurrentIndex(d.which.findData("current"))
    assert d.pages() == [1]
    d.which.setCurrentIndex(d.which.findData("selected"))
    assert d.pages() == [0, 2]
    d.which.setCurrentIndex(d.which.findData("custom"))
    assert d.ranges.isVisible() and d._problem()
    d.ranges.setText("9")
    assert d._problem()
    d.ranges.setText("3, 1-2")
    assert d.pages() == [2, 0, 1] and d._problem() is None


def test_from_the_window(qapp, pdf, printer, tmp_path, monkeypatch):
    monkeypatch.setattr(appmod, "QSettings", lambda *a: QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(print_dialog, "printer_names", lambda: ([PDF_PRINTER], PDF_PRINTER))
    out, real = tmp_path / "out.pdf", printing.print_pages
    monkeypatch.setattr(printing, "print_pages", lambda *a, **k: real(*a, **k, output=str(out)))

    def press(self):
        qapp.processEvents()
        self.accept()
        return self.result()
    monkeypatch.setattr(print_dialog.PrintDialog, "exec", press)
    win = appmod.MainWindow()

    def fail(ex):
        raise ex
    win.error = fail
    win.show()
    win.open_file(str(tmp_path / "in.pdf"))
    qapp.processEvents()
    win.print_doc()
    assert len(pymupdf.open(out)) == 3 and "3쪽" in win.statusBar().currentMessage()
    assert win.settings.value("printer") == PDF_PRINTER and not win.pdf.modified
    win.close()
