"""Tests for pdf_editor.document.PdfDocument. All files live in pytest tmp_path."""

from __future__ import annotations

import os

import pymupdf
import pytest

from pdf_editor import document as docmod
from pdf_editor.document import PdfDocument

FONT = r"C:\Windows\Fonts\malgun.ttf"
TEXT = "Hello World 안녕하세요"


# ---------------------------------------------------------------- fixtures
@pytest.fixture
def png_path(tmp_path):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
    pix.set_rect(pix.irect, (255, 0, 0))
    p = tmp_path / "img.png"
    pix.save(str(p))
    return str(p)


@pytest.fixture
def sample_pdf(tmp_path, png_path):
    d = pymupdf.open()
    for i in range(3):
        page = d.new_page(width=595, height=842)
        page.insert_text((72, 100), f"{TEXT} P{i + 1}", fontsize=14,
                         fontname="malg", fontfile=FONT)
        page.insert_text((72, 200), f"PAGE{i + 1}", fontsize=14, fontname="helv")
    d[2].insert_image(pymupdf.Rect(300, 300, 400, 350), filename=png_path)
    p = tmp_path / "sample.pdf"
    d.save(str(p))
    d.close()
    return p


@pytest.fixture
def pd(sample_pdf):
    d = PdfDocument()
    d.open(sample_pdf)
    yield d
    d.close()


def page_text(pd, pno):
    return pd.page(pno).get_text()


def page_order(pd):
    out = []
    for i in range(pd.page_count):
        t = page_text(pd, i)
        tag = next((f"PAGE{n}" for n in range(1, 10) if f"PAGE{n}" in t), "?")
        out.append(tag)
    return out


def span_rect(pd, pno, needle):
    hits = pd.page(pno).search_for(needle)
    assert hits, f"{needle!r} not found"
    return hits[0]


# ---------------------------------------------------------------- open/save
def test_open_basic(pd, sample_pdf):
    assert pd.page_count == 3
    assert pd.path == sample_pdf
    assert not pd.modified
    assert "안녕하세요" in page_text(pd, 0)


def test_open_password(tmp_path, sample_pdf):
    src = pymupdf.open(str(sample_pdf))
    enc = tmp_path / "enc.pdf"
    src.save(str(enc), encryption=pymupdf.PDF_ENCRYPT_AES_256,
             user_pw="secret", owner_pw="owner")
    src.close()
    assert PdfDocument.needs_password(enc)
    d = PdfDocument()
    with pytest.raises(PermissionError):
        d.open(enc, "wrong")
    with pytest.raises(PermissionError):
        d.open(enc)
    d.open(enc, "secret")
    assert d.page_count == 3
    assert "PAGE1" in d.page(0).get_text()
    # undo still works on an encrypted source
    d.add_text(0, pymupdf.Point(50, 500), "추가")
    assert d.undo()
    assert "추가" not in d.page(0).get_text()
    d.close()


def test_save_same_path_and_new_path(pd, sample_pdf, tmp_path):
    pd.add_text(0, pymupdf.Point(72, 400), "한글 텍스트 추가")
    assert pd.modified
    pd.save()
    assert not pd.modified
    with pymupdf.open(str(sample_pdf)) as d:
        assert "한글 텍스트 추가" in d[0].get_text()
    new = tmp_path / "out" / "new.pdf"
    new.parent.mkdir()
    pd.add_text(1, pymupdf.Point(72, 400), "두번째")
    ret = pd.save(new)
    assert ret == new and pd.path == new
    with pymupdf.open(str(new)) as d:
        assert d.page_count == 3
        assert "두번째" in d[1].get_text()
    # no temp files left behind
    assert [p.name for p in new.parent.iterdir()] == ["new.pdf"]


def test_save_subsets_font(tmp_path):
    d = PdfDocument()
    d.new_blank()
    d.add_text(0, pymupdf.Point(72, 72), "안녕하세요 반갑습니다")
    out = tmp_path / "k.pdf"
    d.save(out)
    d.close()
    size = os.path.getsize(out)
    with pymupdf.open(str(out)) as r:
        assert "안녕하세요 반갑습니다" in r[0].get_text()
    # malgun.ttf is ~4 MB; subset should be tiny
    assert size < 200_000, f"saved file is {size} bytes"


def test_save_without_path_raises():
    d = PdfDocument()
    d.new_blank()
    with pytest.raises(ValueError):
        d.save()
    d.close()


# ---------------------------------------------------------------- text
def test_add_text_korean(pd):
    pd.add_text(0, pymupdf.Point(72, 500), "새로운 글자 ABC", size=16, color=(1, 0, 0))
    assert "새로운 글자 ABC" in page_text(pd, 0)
    hit = span_rect(pd, 0, "새로운")
    assert abs(hit.y0 - 500) < 6  # top-left placement roughly honoured


def test_add_text_blank_is_noop(pd):
    pd.add_text(0, pymupdf.Point(72, 500), "   ")
    assert not pd.can_undo()


def test_span_at_and_replace_span(pd):
    r = span_rect(pd, 0, "PAGE1")
    span = pd.span_at(0, pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2))
    assert span is not None and "PAGE1" in span.text
    assert abs(span.size - 14) < 0.5
    assert pd.span_at(0, pymupdf.Point(5, 5)) is None
    pd.replace_span(0, span, "바뀐글자")
    t = page_text(pd, 0)
    assert "PAGE1" not in t
    assert "바뀐글자" in t
    assert "안녕하세요" in t  # other line untouched


def test_search(pd):
    hits = pd.search("World")
    assert [p for p, _ in hits] == [0, 1, 2]
    assert pd.search("") == []
    assert pd.search("없는말") == []
    assert len(pd.search("안녕하세요")) == 3


def test_replace_all(pd):
    n = pd.replace_all("World", "세계")
    assert n == 3
    for i in range(3):
        t = page_text(pd, i)
        assert "World" not in t
        assert "세계" in t
    assert pd.replace_all("nothing-here", "x") == 0


def test_replace_all_with_empty(pd):
    assert pd.replace_all("PAGE", "") == 3
    assert "PAGE" not in page_text(pd, 0)


# ---------------------------------------------------------------- annotations
@pytest.mark.parametrize("kind,atype", [
    ("highlight", pymupdf.PDF_ANNOT_HIGHLIGHT),
    ("underline", pymupdf.PDF_ANNOT_UNDERLINE),
    ("strikeout", pymupdf.PDF_ANNOT_STRIKE_OUT),
])
def test_add_markup_on_text(pd, kind, atype):
    r = span_rect(pd, 0, "PAGE1")
    pd.add_markup(0, r, kind)
    page = pd.page(0)
    annots = list(page.annots())
    assert len(annots) == 1
    assert annots[0].type[0] == atype


@pytest.mark.parametrize("kind", ["highlight", "underline", "strikeout"])
def test_add_markup_empty_area(pd, kind):
    pd.add_markup(0, pymupdf.Rect(300, 600, 400, 650), kind)
    page = pd.page(0)
    annots = list(page.annots())
    assert len(annots) == 1
    assert annots[0].type[0] == pymupdf.PDF_ANNOT_HIGHLIGHT


def test_shapes(pd):
    pd.add_rect(0, pymupdf.Rect(50, 300, 150, 350), fill=(0, 1, 0))
    pd.add_ellipse(0, pymupdf.Rect(200, 300, 300, 350))
    pd.add_line(0, pymupdf.Point(50, 400), pymupdf.Point(200, 450), arrow=True)
    pd.add_ink(0, [pymupdf.Point(50, 500), pymupdf.Point(80, 520), pymupdf.Point(120, 510)])
    pd.add_ink(0, [pymupdf.Point(50, 500)])  # too short -> ignored
    pd.add_note(0, pymupdf.Point(400, 400), "메모입니다")
    page = pd.page(0)
    annots = list(page.annots())
    types = [a.type[0] for a in annots]
    assert types == [pymupdf.PDF_ANNOT_SQUARE, pymupdf.PDF_ANNOT_CIRCLE,
                     pymupdf.PDF_ANNOT_LINE, pymupdf.PDF_ANNOT_INK, pymupdf.PDF_ANNOT_TEXT]
    line = annots[2]
    assert line.line_ends[1] == pymupdf.PDF_ANNOT_LE_OPEN_ARROW
    assert annots[4].info["content"] == "메모입니다"
    assert annots[0].colors["fill"] == pytest.approx([0, 1, 0])


def test_annot_at_returned_annot_usable(pd):
    """The caller (UI) must be able to read the returned annot's properties."""
    pd.add_rect(0, pymupdf.Rect(50, 300, 150, 350))
    a = pd.annot_at(0, pymupdf.Point(100, 325))
    assert a is not None
    assert a.type[0] == pymupdf.PDF_ANNOT_SQUARE


def test_annot_at_and_delete(pd):
    pd.add_rect(0, pymupdf.Rect(50, 300, 150, 350))
    pd.add_ellipse(0, pymupdf.Rect(300, 300, 400, 350))
    assert pd.annot_at(0, pymupdf.Point(100, 325)) is not None
    assert pd.annot_at(0, pymupdf.Point(250, 700)) is None
    assert pd.delete_annot_at(0, pymupdf.Point(100, 325)) is True
    page0 = pd.page(0)
    types = [a.type[0] for a in page0.annots()]
    assert types == [pymupdf.PDF_ANNOT_CIRCLE]
    assert pd.delete_annot_at(0, pymupdf.Point(250, 700)) is False
    pd.undo()
    page0 = pd.page(0)
    assert len(list(page0.annots())) == 2


# ---------------------------------------------------------------- area edits
def test_erase_area(pd):
    r = span_rect(pd, 2, "PAGE3")
    pd.erase_area(2, r + (-2, -2, 2, 2))
    assert "PAGE3" not in page_text(pd, 2)
    assert "안녕하세요" in page_text(pd, 2)


def test_erase_area_image(pd):
    before = pd.page(2).get_pixmap(clip=pymupdf.Rect(300, 300, 400, 350))
    pd.erase_area(2, pymupdf.Rect(290, 290, 410, 360))
    after = pd.page(2).get_pixmap(clip=pymupdf.Rect(300, 300, 400, 350))
    assert before.samples != after.samples
    assert after.pixel(after.width // 2, after.height // 2) == (255, 255, 255)


def test_whiteout(pd):
    r = span_rect(pd, 0, "PAGE1")
    pd.whiteout(0, r)
    pix = pd.page(0).get_pixmap(clip=r)
    assert set(pix.samples) == {255}
    assert "PAGE1" in page_text(pd, 0)  # content stays underneath


def test_insert_image(pd, png_path):
    n = len(pd.page(0).get_images())
    pd.insert_image(0, pymupdf.Rect(100, 600, 300, 800), png_path)
    assert len(pd.page(0).get_images()) == n + 1
    info = pd.page(0).get_image_info()
    bbox = pymupdf.Rect(info[-1]["bbox"])
    assert bbox.width == pytest.approx(200, abs=1)
    assert bbox.height == pytest.approx(100, abs=1)  # keep_proportion 2:1


# ---------------------------------------------------------------- rotation
def test_rotate_and_coordinate_mapping(pd):
    pd.rotate_page(0, 90)
    page = pd.page(0)
    assert page.rotation == 90
    assert pd.display_size(0) == (842, 595)
    for p in [pymupdf.Point(72, 100), pymupdf.Point(500, 20), pymupdf.Point(0, 0)]:
        disp = p * page.rotation_matrix
        back = pd.display_to_page(0, disp.x, disp.y)
        assert back.x == pytest.approx(p.x, abs=1e-3)
        assert back.y == pytest.approx(p.y, abs=1e-3)
    pr = pymupdf.Rect(72, 100, 200, 150)
    dr = (pr * page.rotation_matrix).normalize()
    back = pd.display_rect_to_page(0, dr)
    assert tuple(back) == pytest.approx(tuple(pr), abs=1e-3)
    pd.rotate_page(0, 270)
    assert pd.page(0).rotation == 0


def test_add_text_on_rotated_page(pd, request):
    pd.rotate_page(0, 90)
    page = pd.page(0)
    # put text where the user clicks at display (100, 100)
    p = pd.display_to_page(0, 100, 100)
    pd.add_text(0, p, "회전된 페이지 글자")
    page = pd.page(0)
    assert "회전된 페이지 글자" in page.get_text()
    dirs = []
    for b in page.get_text("dict")["blocks"]:
        for line in b.get("lines", []):
            if "회전된" in "".join(s["text"] for s in line["spans"]):
                dirs.append(line["dir"])
    # get_text dirs are in unrotated page space. Upright on a 90deg page
    # means direction (1,0) after applying rotation_matrix (sans translation).
    m = page.rotation_matrix
    d = dirs[0]
    disp_dir = (d[0] * m.a + d[1] * m.c, d[0] * m.b + d[1] * m.d)
    bbox = page.search_for("회전된")[0] * page.rotation_matrix
    print(f"\n[rotated add_text] page-space dir={d}, display dir={disp_dir}, "
          f"display bbox={bbox}")
    assert disp_dir[0] == pytest.approx(1, abs=1e-3), "text not upright in display"
    assert abs(bbox.x0 - 100) < 15 and abs(bbox.y0 - 100) < 15, \
        f"text not at clicked display point: {bbox}"


# ---------------------------------------------------------------- pages
def test_delete_pages(pd):
    pd.delete_pages([0, 2, 2])
    assert page_order(pd) == ["PAGE2"]
    with pytest.raises(ValueError):
        pd.delete_pages([0])


def test_delete_all_pages_raises(pd):
    with pytest.raises(ValueError):
        pd.delete_pages([0, 1, 2])
    assert pd.page_count == 3
    assert not pd.can_undo()


def test_insert_blank(pd):
    assert pd.insert_blank(0) == 1
    assert pd.page_count == 4
    assert page_text(pd, 1).strip() == ""
    assert page_order(pd) == ["PAGE1", "?", "PAGE2", "PAGE3"]
    assert pd.insert_blank(-1) == 0
    assert page_order(pd)[0] == "?"


def test_duplicate_page(pd):
    assert pd.duplicate_page(1) == 2
    assert page_order(pd) == ["PAGE1", "PAGE2", "PAGE2", "PAGE3"]


def test_move_page_forward(pd):
    assert pd.move_page(0, 2) == 2
    assert page_order(pd) == ["PAGE2", "PAGE3", "PAGE1"]


def test_move_page_backward(pd):
    assert pd.move_page(2, 0) == 0
    assert page_order(pd) == ["PAGE3", "PAGE1", "PAGE2"]


def test_move_page_middle_and_noop(pd):
    assert pd.move_page(0, 1) == 1
    assert page_order(pd) == ["PAGE2", "PAGE1", "PAGE3"]
    assert pd.move_page(1, 1) == 1
    assert pd.move_page(1, 99) == 2
    assert page_order(pd) == ["PAGE2", "PAGE3", "PAGE1"]


def test_insert_pdf(pd, tmp_path):
    other = pymupdf.open()
    for n in (7, 8):
        other.new_page().insert_text((72, 72), f"PAGE{n}")
    op = tmp_path / "other.pdf"
    other.save(str(op))
    other.close()
    assert pd.insert_pdf(str(op), 1) == 2
    assert page_order(pd) == ["PAGE1", "PAGE7", "PAGE8", "PAGE2", "PAGE3"]


def test_insert_pdf_password(pd, tmp_path):
    other = pymupdf.open()
    other.new_page().insert_text((72, 72), "PAGE9")
    op = tmp_path / "other_enc.pdf"
    other.save(str(op), encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="o")
    other.close()
    with pytest.raises(PermissionError):
        pd.insert_pdf(str(op), 0, "bad")
    assert pd.page_count == 3
    assert pd.insert_pdf(str(op), 3, "pw") == 1
    assert page_order(pd)[-1] == "PAGE9"


def test_insert_image_page(pd, png_path):
    pd.insert_image_page(png_path, 0)
    assert pd.page_count == 4
    assert len(pd.page(0).get_images()) == 1
    assert page_order(pd)[1:] == ["PAGE1", "PAGE2", "PAGE3"]


def test_extract_pages(pd, tmp_path):
    out = tmp_path / "ex.pdf"
    pd.extract_pages([2, 0, 0], str(out))
    with pymupdf.open(str(out)) as d:
        assert d.page_count == 2
        assert "PAGE1" in d[0].get_text()
        assert "PAGE3" in d[1].get_text()
    assert pd.page_count == 3


def test_export_page_image(pd, tmp_path):
    out = tmp_path / "p.png"
    pd.export_page_image(0, str(out), dpi=72)
    pix = pymupdf.Pixmap(str(out))
    assert (pix.width, pix.height) == (595, 842)


# ---------------------------------------------------------------- undo/redo
def test_undo_redo_multiple(pd):
    assert not pd.can_undo() and not pd.can_redo()
    assert pd.undo() is False and pd.redo() is False
    pd.add_text(0, pymupdf.Point(72, 500), "AAA")
    pd.add_text(0, pymupdf.Point(72, 550), "BBB")
    pd.delete_pages([2])
    assert pd.page_count == 2
    assert pd.undo() and pd.page_count == 3
    assert pd.undo()
    assert "BBB" not in page_text(pd, 0) and "AAA" in page_text(pd, 0)
    assert pd.undo()
    assert "AAA" not in page_text(pd, 0)
    assert not pd.can_undo()
    assert pd.redo() and "AAA" in page_text(pd, 0)
    assert pd.redo() and "BBB" in page_text(pd, 0)
    assert pd.can_redo()
    pd.add_text(0, pymupdf.Point(72, 600), "CCC")
    assert not pd.can_redo()
    assert pd.page_count == 3


def test_undo_cap(pd):
    for i in range(docmod.MAX_UNDO + 5):
        pd.rotate_page(0, 90)
    assert len(pd._undo) == docmod.MAX_UNDO
    count = 0
    while pd.undo():
        count += 1
    assert count == docmod.MAX_UNDO
    # 35 rotations, 30 undone -> 5 rotations remain -> 450 % 360 = 90
    assert pd.page(0).rotation == 90


# ---------------------------------------------------------------- cropped and turned pages
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("cropped", [False, True])
def test_picture_and_cover_land_where_drawn(tmp_path, rotation, cropped):
    d = PdfDocument()
    d.new_blank()
    page = d.page(0)
    page.set_mediabox(pymupdf.Rect(10, 15, 610, 860))
    if cropped:
        page.set_cropbox(pymupdf.Rect(40, 50, 500, 700))
    page.set_rotation(rotation)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 40), 0)
    pix.set_rect(pix.irect, (0, 0, 255))
    pix.set_rect(pymupdf.IRect(0, 0, 40, 40), (255, 0, 0))
    pix.save(tmp_path / "p.png")
    d.insert_image(0, d.display_rect_to_page(0, pymupdf.Rect(100, 200, 180, 240)), str(tmp_path / "p.png"))

    def at(x, y):
        return d.page(0).get_pixmap().pixel(x, y)
    assert at(120, 220) == (255, 0, 0) and at(160, 220) == (0, 0, 255)
    assert at(90, 220) == at(190, 220) == at(140, 190) == at(140, 250) == (255, 255, 255)
    d.whiteout(0, d.display_rect_to_page(0, pymupdf.Rect(95, 195, 140, 245)), fill=(0, 1, 0))
    assert at(120, 220) == (0, 255, 0) and at(160, 220) == (0, 0, 255) and at(90, 220) == (255, 255, 255)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_erase_keeps_the_background(rotation):
    d = PdfDocument()
    d.new_blank()
    page = d.page(0)
    page.draw_rect(page.rect, color=None, fill=(1, 0, 0))
    page.set_cropbox(pymupdf.Rect(40, 50, 500, 700))
    page.set_rotation(rotation)
    d.erase_area(0, d.display_rect_to_page(0, pymupdf.Rect(100, 200, 180, 240)))
    pix = d.page(0).get_pixmap()
    assert pix.pixel(140, 220) == (255, 255, 255)
    assert pix.pixel(90, 220) == pix.pixel(190, 220) == pix.pixel(140, 190) == (255, 0, 0)


def test_underline_is_redrawn_on_a_cropped_page():
    d = PdfDocument()
    d.new_blank()
    page = d.page(0)
    page.insert_text((100, 200), "underlined words", fontsize=20)
    x1 = 100 + pymupdf.get_text_length("underlined words", fontsize=20)
    page.draw_line((100, 204), (x1, 204), color=(0, 0, 1), width=1)
    page.set_cropbox(pymupdf.Rect(40, 50, 500, 700))
    d.replace_span(0, d.spans(0)[0], "underlined")
    page = d.page(0)
    lines = [g["rect"] for g in page.get_drawings() if g.get("color") == (0, 0, 1)]
    word = d.spans(0)[0].bbox
    assert len(lines) == 1
    assert abs(lines[0].x0 - word.x0) < 2 and abs(lines[0].x1 - word.x1) < 3
    assert word.y0 < lines[0].y0 < word.y1 + 2


def test_erase_leaves_comments_alone():
    d = PdfDocument()
    d.new_blank()
    d.add_rect(0, pymupdf.Rect(100, 100, 200, 200))
    d.page(0).insert_text((110, 150), "gone")
    d.erase_area(0, pymupdf.Rect(90, 90, 210, 210))
    assert len(list(d.page(0).annots())) == 1 and not d.page(0).get_text().strip()


def test_saving_does_not_blow_up_a_tagged_file(tmp_path):
    src = pymupdf.open()
    src.new_page().insert_text((72, 72), "x")
    for i in range(3000):  # many small objects, as in a structure tree
        x = src.get_new_xref()
        src.update_object(x, f"<</Type/StructElem/S/Span/K[{i}]>>")
        if i:
            src.xref_set_key(x, "P", f"{x - 1} 0 R")
    src.xref_set_key(src.pdf_catalog(), "PieceInfo", f"{x} 0 R")
    src.save(tmp_path / "a.pdf", garbage=3, deflate=True, use_objstms=1)
    before = (tmp_path / "a.pdf").stat().st_size
    d = PdfDocument()
    d.open(tmp_path / "a.pdf")
    d.protect("pw", "")
    d.save(tmp_path / "b.pdf")
    assert (tmp_path / "b.pdf").stat().st_size < before * 1.2
    e = PdfDocument()
    e.open(tmp_path / "b.pdf", "pw")
    assert "x" in e.page(0).get_text()


# ---------------------------------------------------------------- lines under turned text
def _turned_line(turn: int, rotation: int, cropped: bool, filled: bool = False):
    """A page with text running in direction ``turn``, an underline below "underlined",
    a word behind it and a table border further on. Built upright, then turned."""
    d = PdfDocument()
    d.new_blank()
    page = d.page(0)
    page.set_mediabox(pymupdf.Rect(0, 0, 600, 600))
    m = pymupdf.Matrix(1, 1) if not turn else pymupdf.Matrix(turn)
    c = pymupdf.Point(300, 300)

    def at(x, y):
        return (pymupdf.Point(x, y) - c) * m + c
    page.insert_text(at(100, 200), "underlined", fontsize=20, rotate=-turn % 360)
    end = 100 + pymupdf.get_text_length("underlined", fontsize=20)
    page.insert_text(at(end + 8, 200), "next", fontsize=20, rotate=-turn % 360, color=(1, 0, 0))
    a, b = at(100, 203), at(end, 204)
    if filled:
        page.draw_rect(pymupdf.Rect(a, b).normalize(), color=None, fill=(0, 0, 1))
    else:
        page.draw_line(at(100, 204), at(end, 204), color=(0, 0, 1), width=1)
    page.draw_line(at(400, 150), at(400, 250), color=(0, 1, 0), width=1)
    if cropped:
        page.set_cropbox(pymupdf.Rect(20, 30, 590, 580))
    page.set_rotation(rotation)
    return d


def _seen(d: PdfDocument, turn: int, rotation: int):
    """The page with its text upright again."""
    page = d.page(0)
    page.set_rotation(0)
    crop = page.cropbox
    page.set_cropbox(page.mediabox)
    page.set_rotation(-turn % 360)
    pix = page.get_pixmap(dpi=144, clip=pymupdf.Rect(80, 140, 480, 280))
    page.set_rotation(0)
    page.set_cropbox(crop)
    page.set_rotation(rotation)
    return pix


@pytest.mark.parametrize("filled", [False, True])
@pytest.mark.parametrize("cropped", [False, True])
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("turn", [0, 90, 180, 270])
def test_lines_follow_turned_text(turn, rotation, cropped, filled):
    plain = _turned_line(0, 0, False, filled)
    turned = _turned_line(turn, rotation, cropped, filled)

    def differs():
        a, b = _seen(plain, 0, 0), _seen(turned, turn, rotation)
        assert (a.width, a.height) == (b.width, b.height)
        # edges are smoothed differently: count strong differences only
        return sum(abs(x - y) > 200 for x, y in zip(a.samples, b.samples))
    noise = differs()
    assert noise < 400

    def both(work):
        for d in (plain, turned):
            work(d, next(s for s in d.spans(0) if s.text.strip().startswith("under")))
        assert differs() <= noise + 40
    both(lambda d, s: d.replace_span(0, s, "underlined and longer"))
    lines = [g["rect"] for g in turned.page(0).get_drawings() if (0, 0, 1) in (g.get("color"), g.get("fill"))]
    assert len(lines) == 1 and max(lines[0].width, lines[0].height) > 150
    both(lambda d, s: d.replace_span(0, s, "under"))
    if turn == 0:
        both(lambda d, s: d.move_text(0, [s], 30, 40))
    else:
        dx, dy = {90: (-40, 30), 180: (-30, -40), 270: (40, -30)}[turn]
        t = next(s for s in turned.spans(0) if s.text.startswith("under"))
        p = next(s for s in plain.spans(0) if s.text.startswith("under"))
        turned.move_text(0, [t], dx, dy)
        plain.move_text(0, [p], 30, 40)
        assert differs() <= noise + 40
    both(lambda d, s: d.replace_span(0, s, ""))
    assert not [g for g in turned.page(0).get_drawings() if (0, 0, 1) in (g.get("color"), g.get("fill"))]
