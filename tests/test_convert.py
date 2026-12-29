import threading
from io import BytesIO
from pathlib import Path

import docx
import openpyxl
import pymupdf
import pytest
from docx.oxml.ns import qn

from pdf_editor import convert, ocr

FONT = Path(r"C:\Windows\Fonts\malgun.ttf")
BOLD = Path(r"C:\Windows\Fonts\malgunbd.ttf")
needs_font = pytest.mark.skipif(not FONT.exists(), reason="Malgun Gothic is not installed")
needs_ocr = pytest.mark.skipif("ko" not in [t.lower().split("-")[0] for t in ocr.languages()],
                               reason="no Korean OCR in this Windows")


def write(page, x, y, text, size=11, bold=False, color=(0, 0, 0)):
    page.insert_text((x, y), text, fontsize=size, fontname="mb" if bold else "mg",
                     fontfile=str(BOLD if bold else FONT), color=color)


def table(page, x, y, widths, rows, height=24):
    for r, row in enumerate(rows):
        cx = x
        for w, text in zip(widths, row):
            page.draw_rect(pymupdf.Rect(cx, y + r * height, cx + w, y + (r + 1) * height), width=0.7)
            write(page, cx + 5, y + r * height + 16, text, 10)
            cx += w


ROWS = [["품명", "코드", "금액"], ["배관", "00123", "1,234,500"], ["밸브", "010-1234-5678", "-12.50"],
        ["=1+1", "20261222", "74%"]]


@pytest.fixture
def doc():
    d = pymupdf.open()
    p = d.new_page(width=595, height=842)
    write(p, 232, 80, "공사 내역 안내", 20, bold=True, color=(1, 0, 0))
    write(p, 60, 130, "첫째 줄은 오른쪽 끝까지 이어지는 긴 문장이라서 다음 줄로 넘어가게 되어 있습니다")
    write(p, 60, 148, "그래서 두 줄이 한 문단입니다.")
    table(p, 60, 200, [120, 150, 150], ROWS)
    write(p, 60, 340, "표 아래 글")
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 100), False)
    pix.set_rect(pix.irect, (0, 90, 200))
    p.insert_image(pymupdf.Rect(60, 400, 260, 500), pixmap=pix)
    p2 = d.new_page(width=842, height=595)
    write(p2, 60, 80, "둘째 쪽")
    yield d
    d.close()


# --------------------------------------------------------------------- text
@needs_font
def test_text(doc, tmp_path):
    out = tmp_path / "a.txt"
    convert.to_text(doc, out)
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")
    text = out.read_text(encoding="utf-8-sig")
    assert "배관\t00123\t1,234,500" in text
    order = [text.index(t) for t in ("공사 내역", "첫째 줄", "그래서", "품명", "표 아래", "둘째 쪽")]
    assert order == sorted(order)


@needs_font
def test_text_reads_columns_one_after_the_other(tmp_path):
    d = pymupdf.open()
    p = d.new_page()
    write(p, 60, 60, "두 단을 가로지르는 아주 긴 제목이 문서의 맨 위에 한 줄로 놓여 있습니다", 13)
    for i in range(8):
        write(p, 60, 100 + i * 18, f"왼쪽 단의 {i}번째 줄입니다 계속됩니다")
        write(p, 320, 100 + i * 18, f"오른쪽 단의 {i}번째 줄입니다 계속됨")
    convert.to_text(d, tmp_path / "c.txt")
    text = (tmp_path / "c.txt").read_text(encoding="utf-8-sig")
    assert text.index("왼쪽 단의 7") < text.index("오른쪽 단의 0")


@needs_font
def test_pages_are_checked(doc, tmp_path):
    with pytest.raises(ValueError):
        convert.to_text(doc, tmp_path / "a.txt", pages=[5])
    convert.to_text(doc, tmp_path / "a.txt", pages=[1])
    assert "품명" not in (tmp_path / "a.txt").read_text(encoding="utf-8-sig")


# ------------------------------------------------------------------- images
@needs_font
def test_images_never_overwrite(doc, tmp_path):
    first = convert.to_images(doc, tmp_path, "문서", dpi=72)
    second = convert.to_images(doc, tmp_path, "문서", dpi=72, pages=[0])
    assert [p.name for p in first] == ["문서_001.png", "문서_002.png"]
    assert second[0] not in first and second[0].exists()
    jpg = convert.to_images(doc, tmp_path, "문서", fmt="jpg", dpi=72, pages=[1])[0]
    assert (pymupdf.Pixmap(str(jpg)).width, jpg.suffix) == (842, ".jpg")
    with pytest.raises(ValueError):
        convert.to_images(doc, tmp_path, "x", fmt="bmp")


@needs_font
def test_cancel_leaves_nothing(doc, tmp_path):
    def cancel(done, total):
        return done < 1

    for run in (lambda: convert.to_images(doc, tmp_path, "a", dpi=50, progress=cancel),
                lambda: convert.to_xlsx(doc, tmp_path / "a.xlsx", progress=cancel),
                lambda: convert.to_docx(doc, tmp_path / "a.docx", progress=cancel)):
        with pytest.raises(InterruptedError):
            run()
    assert list(tmp_path.iterdir()) == []


# --------------------------------------------------------------------- Word
@needs_font
def test_docx(doc, tmp_path):
    out, calls = tmp_path / "a.docx", []
    convert.to_docx(doc, out, progress=lambda *a: calls.append(a))
    assert calls[-1] == (2, 2) and [c[0] for c in calls] == sorted(c[0] for c in calls)
    d = docx.Document(str(out))
    title = next(p for p in d.paragraphs if "공사 내역" in p.text)
    run = title.runs[0]
    assert run.font.bold and run.font.size.pt == 20 and str(run.font.color.rgb) == "FF0000"
    assert title.alignment == 1  # centred
    assert run._r.rPr.find(qn("w:rFonts")).get(qn("w:eastAsia")) == "맑은 고딕"
    assert any(p.text.endswith("있습니다 그래서 두 줄이 한 문단입니다.") for p in d.paragraphs)
    assert [[c.text for c in r.cells] for r in d.tables[0].rows] == ROWS
    assert len(d.inline_shapes) == 1
    assert [(round(s.page_width.pt), round(s.page_height.pt)) for s in d.sections] == [(595, 842), (842, 595)]


@needs_font
def test_docx_merged_cells_and_rotated_page(tmp_path):
    d = pymupdf.open()
    p = d.new_page()
    for r in ((60, 100, 360, 130), (60, 130, 210, 160), (210, 130, 360, 160)):
        p.draw_rect(pymupdf.Rect(r), width=0.7)
    write(p, 180, 120, "제목 칸")
    write(p, 70, 150, "왼쪽")
    write(p, 220, 150, "오른쪽")
    convert.to_docx(d, tmp_path / "m.docx")
    t = docx.Document(str(tmp_path / "m.docx")).tables[0]
    assert t.cell(0, 0)._tc is t.cell(0, 1)._tc
    assert (t.cell(0, 0).text, t.cell(1, 0).text, t.cell(1, 1).text) == ("제목 칸", "왼쪽", "오른쪽")

    p.set_rotation(90)
    convert.to_docx(d, tmp_path / "r.docx")
    s = docx.Document(str(tmp_path / "r.docx")).sections[0]
    assert s.page_width > s.page_height


@needs_font
def test_docx_slide_keeps_the_look(tmp_path):
    d = pymupdf.open()
    p = d.new_page(width=842, height=595)
    p.draw_rect(p.rect, color=None, fill=(0.1, 0.2, 0.5))
    write(p, 100, 100, "슬라이드 제목", 24, color=(1, 1, 1))
    convert.to_docx(d, tmp_path / "s.docx")
    out = docx.Document(str(tmp_path / "s.docx"))
    boxes = list(out.element.body.iter(qn("w:txbxContent")))
    assert ["".join(t.text for t in b.iter(qn("w:t"))) for b in boxes] == ["슬라이드 제목"]
    picture = next(r.target_part.blob for r in out.part.rels.values() if "image" in r.reltype)
    pix = pymupdf.Pixmap(BytesIO(picture))
    zoom = pix.width / 842
    around = {pix.pixel(int(x * zoom), int(y * zoom)) for x in range(90, 300, 2) for y in range(75, 110, 2)}
    assert len(around) == 1  # the text is not in the picture as well


# -------------------------------------------------------------------- Excel
@needs_font
def test_xlsx(doc, tmp_path):
    out = tmp_path / "a.xlsx"
    convert.to_xlsx(doc, out)
    book = openpyxl.load_workbook(out)
    assert len(book.sheetnames) == 2
    cells = {c.value: c for row in book.worksheets[0].iter_rows() for c in row if c.value is not None}
    assert cells[1234500].number_format == "#,##0"
    assert -12.5 in cells and 0.74 in cells
    for text in ("00123", "010-1234-5678", "20261222"):
        assert text in cells
    assert cells["=1+1"].data_type == "s"
    assert any("둘째 쪽" == c.value for row in book.worksheets[1].iter_rows() for c in row)


@pytest.mark.parametrize("text, value", [
    ("0", 0), ("1,000", 1000), ("-3.10", -3.1), ("2026", 2026), ("012", None), ("1,00", None),
    ("010-1234-5678", None), ("12345678", None), ("2026.12.22", None), ("3명", None), ("", None), ("-", None)])
def test_only_amounts_become_numbers(text, value):
    found = convert._number(text)
    assert (found[0] if found else None) == value


# ----------------------------------------------------------------- pictures
def test_from_images(tmp_path):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 3000, 2000), False)
    pix.clear_with(200)
    pix.set_dpi(72, 72)
    pix.save(tmp_path / "a.png")
    pix.save(tmp_path / "b.jpg")
    with convert.from_images([tmp_path / "a.png", tmp_path / "b.jpg"]) as d:
        assert len(d) == 2
        assert round(d[0].rect.width) == 842 and round(d[0].rect.height) == 561
    (tmp_path / "bad.png").write_text("no picture")
    with pytest.raises(ValueError, match="bad.png"):
        convert.from_images([tmp_path / "bad.png"])
    with pytest.raises(ValueError):
        convert.from_images([])


def test_from_images_turns_photos_upright(tmp_path):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 200), False)
    pix.set_rect(pix.irect, (255, 255, 255))
    pix.set_rect(pymupdf.IRect(0, 0, 60, 60), (255, 0, 0))  # top left of the stored picture
    jpg = pix.tobytes("jpeg")
    exif = b"Exif\0\0MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01\0\x06\0\0\0\0\0\0"  # turn 90 clockwise
    (tmp_path / "p.jpg").write_bytes(jpg[:2] + b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif + jpg[2:])
    with convert.from_images([tmp_path / "p.jpg"]) as d:
        shown = d[0].get_pixmap()
        assert shown.height > shown.width
        r, g, b = shown.pixel(shown.width - 10, 10)  # now top right
        assert r > 200 and g < 80


def test_office_files_that_cannot_be_converted(tmp_path):
    (tmp_path / "a.hwp").write_bytes(b"x")
    with pytest.raises(RuntimeError, match="한글"):
        convert.from_office(tmp_path / "a.hwp")
    with pytest.raises(ValueError):
        convert.from_office(tmp_path / "a.xyz")
    with pytest.raises(ValueError):
        convert.from_office(tmp_path / "missing.docx")


# ---------------------------------------------------------------------- OCR
def test_syllables_are_joined_by_gap():
    def line(*parts):
        return [ocr.Word(t, x0, 0, x1, 20) for t, x0, x1 in parts]

    split = line(("도", 0, 18), ("급", 21, 39), ("계", 42, 60), ("약", 63, 81), ("변", 95, 113), ("경", 116, 134))
    assert [w.text for w in ocr.join_syllables(split)] == ["도급계약", "변경"]
    normal = line(("귀사와", 0, 60), ("하도급", 64, 120), ("PJT", 130, 160))
    assert [w.text for w in ocr.join_syllables(normal)] == ["귀사와", "하도급", "PJT"]


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("crop", [False, True])
def test_text_layer_lies_on_the_words(rotation, crop):
    d = pymupdf.open()
    p = d.new_page(width=600, height=800)
    if crop:
        p.set_cropbox(pymupdf.Rect(50, 80, 500, 700))
    p.set_rotation(rotation)
    before = p.get_pixmap().samples
    words = [ocr.Word("한글", 100, 200, 160, 224), ocr.Word("words", 170, 200, 260, 224)]
    assert ocr.add_text_layer(d, 0, [words]) == 2
    d.subset_fonts()
    d = pymupdf.open(stream=d.tobytes(garbage=3, deflate=True))
    p = d[0]
    assert p.get_pixmap().samples == before
    assert p.get_text().strip() == "한글 words"
    for w in words:
        hit = (p.search_for(w.text)[0] * p.rotation_matrix).normalize()
        assert max(abs(a - b) for a, b in zip(hit, (w.x0, w.y0, w.x1, w.y1))) < 2


@pytest.fixture
def scan():
    src = pymupdf.open()
    p = src.new_page()
    write(p, 80, 150, "도급계약 변경 통지", 20)
    write(p, 80, 200, "하도급계약 관련 자료를 요청합니다", 14)
    d = pymupdf.open()
    d.new_page().insert_image(p.rect, pixmap=p.get_pixmap(dpi=200))
    return d


@needs_font
@needs_ocr
def test_ocr_page(scan, tmp_path):
    assert ocr.needs_ocr(scan, 0)
    n = ocr.ocr_page(scan, 0)
    assert n >= 5
    assert not ocr.needs_ocr(scan, 0)
    hit = scan[0].search_for("도급계약")[0]
    assert abs(hit.x0 - 80) < 6 and hit.y0 < 145 < hit.y1
    assert ocr.ocr_page(scan, 0) == 0  # nothing twice
    convert.to_docx(scan, tmp_path / "o.docx")
    assert "도급계약" in "".join(p.text for p in docx.Document(str(tmp_path / "o.docx")).paragraphs)


@needs_font
@needs_ocr
def test_ocr_from_a_gui_thread(scan):
    import ctypes
    result = []

    def gui():
        ctypes.windll.ole32.CoInitializeEx(None, 2)  # single threaded apartment
        try:
            result.append(ocr.ocr_page(scan, 0, "ko", 200))
        finally:
            ctypes.windll.ole32.CoUninitialize()

    t = threading.Thread(target=gui)
    t.start()
    t.join(60)
    assert result and result[0] > 0


@needs_font
@needs_ocr
def test_ocr_unknown_language(scan):
    with pytest.raises(RuntimeError, match="언어"):
        ocr.ocr_page(scan, 0, "xx")


def _has_excel() -> bool:
    try:
        import winreg
        winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "Excel.Application").Close()
        return True
    except (ImportError, OSError):
        return False


@pytest.mark.skipif(not _has_excel(), reason="needs Excel")
def test_excel_file_with_formatting_far_below_the_content(tmp_path):
    import openpyxl
    from openpyxl.chart import BarChart, Reference
    from openpyxl.styles import Border, Side
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"], sheet["C5"] = "first", "last"
    line = Border(bottom=Side(style="thin"))
    chart = BarChart()  # below the last text
    chart.title = "chart title"
    chart.add_data(Reference(sheet, min_col=1, min_row=1, max_row=3))
    sheet.add_chart(chart, "B70")
    for r in range(1, 20000):
        sheet.cell(r, 1).border = line
    form = book.create_sheet("form")  # a few empty lines at the end belong to a form
    form["A1"] = "form"
    for r in range(1, 101):
        form.cell(r, 1).border = line
    book.save(tmp_path / "a.xlsx")
    with convert.from_office(tmp_path / "a.xlsx") as d:
        assert "first" in d[0].get_text() and "last" in d[0].get_text()
        assert any("chart title" in p.get_text() for p in d)  # wider than the cells in use
        assert any("form" in p.get_text() for p in d) and 4 <= len(d) <= 8
    openpyxl.Workbook().save(tmp_path / "empty.xlsx")
    with pytest.raises(RuntimeError, match="인쇄할 내용"):
        convert.from_office(tmp_path / "empty.xlsx")


@pytest.mark.skipif(not _has_excel(), reason="needs Excel")
def test_cancelled_office_conversion_leaves_nothing_running(tmp_path, monkeypatch):
    import time

    import openpyxl
    book = openpyxl.Workbook()
    for r in range(1, 60000):
        book.active.cell(r, 1, r)
    book.save(tmp_path / "long.xlsx")
    ours, stop = [], convert._stop_hidden
    monkeypatch.setattr(convert, "_stop_hidden", lambda pid: (ours.append(pid), stop(pid)))
    before = convert._running("Excel")
    start = time.monotonic()
    with pytest.raises(InterruptedError):
        convert.from_office(tmp_path / "long.xlsx", lambda: time.monotonic() - start < 2.5)
    time.sleep(1)
    # other Excel windows may come and go meanwhile: look at the one started here
    assert len(ours) == 1 and ours[0] and ours[0] not in before
    assert ours[0] not in convert._running("Excel")


def test_office_file_without_pages_is_an_error(tmp_path, monkeypatch):
    # what Excel at times writes for an empty workbook
    empty = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
             b"2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF")
    monkeypatch.setattr(convert, "_export_office", lambda program, source, target, state: open(target, "wb").write(empty))
    (tmp_path / "a.xlsx").write_bytes(b"x")
    with pytest.raises(RuntimeError, match="인쇄할 내용"):
        convert.from_office(tmp_path / "a.xlsx")
