"""Subset fonts without a Unicode cmap (PDF-XChange, GDI printers, ...)."""

import io
import os

import pymupdf
import pytest
from fontTools import subset
from fontTools.ttLib import TTFont

from pdf_editor import fonts, glyphfont
from pdf_editor.document import PdfDocument

BOLD = r"C:\Windows\Fonts\malgunbd.ttf"
pytestmark = pytest.mark.skipif(not os.path.exists(BOLD), reason="needs Windows fonts")
TEXT = "주소 URL : https://example.com/public/page"


def _nocmap_pdf(path, renamed="Pretendard-Bold", underline=True):
    """PDF whose only font is a renamed bold subset with its cmap stripped."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(40, 80, 560, 120), color=None, fill=(0.95, 0.95, 0.97))
    page.insert_text((50, 100), TEXT, fontname="F9", fontfile=BOLD, fontsize=9.4, color=(0.1, 0.2, 0.6))
    if underline:
        f = pymupdf.Font(fontfile=BOLD)
        a = 50 + f.text_length("주소 URL : ", 9.4)
        page.draw_rect(pymupdf.Rect(a, 101.2, 50 + f.text_length(TEXT, 9.4), 101.7), color=None,
                       fill=(0.1, 0.2, 0.6))
    xref = page.get_fonts()[0][0]
    desc = int(doc.xref_get_key(xref, "DescendantFonts")[1].strip("[]").split()[0])
    fd = int(doc.xref_get_key(desc, "FontDescriptor")[1].split()[0])
    ff = int(doc.xref_get_key(fd, "FontFile2")[1].split()[0])
    tt = TTFont(io.BytesIO(doc.xref_stream(ff)))
    opt = subset.Options(retain_gids=True, notdef_outline=True)
    sub = subset.Subsetter(opt)
    sub.populate(text=TEXT)
    sub.subset(tt)
    for tag in ("cmap", "name", "OS/2", "post", "GSUB", "GPOS"):
        if tag in tt:
            del tt[tag]
    buf = io.BytesIO()
    tt.save(buf)
    doc.update_stream(ff, buf.getvalue())
    for x, key in ((xref, "BaseFont"), (desc, "BaseFont"), (fd, "FontName")):
        doc.xref_set_key(x, key, f"/ABCDEF+{renamed}")
    doc.save(path)
    doc.close()


@pytest.fixture
def pdf(tmp_path):
    path = tmp_path / "nocmap.pdf"
    _nocmap_pdf(path)
    d = PdfDocument()
    d.open(path)
    return d


def _span(d, part):
    return next(s for s in d.spans(0) if part in s.text)


def _diff(a, b):
    return sum(abs(x - y) > 40 for x, y in zip(a.samples, b.samples)) / len(a.samples)


def test_keeps_embedded_glyphs_and_weight(pdf):
    s = _span(pdf, "URL")
    assert "PDF에 들어 있는 글꼴" in pdf.pick_font(0, s).label
    before = pdf.page(0).get_pixmap(dpi=144)
    pdf.replace_span(0, s, s.text)
    assert _diff(before, pdf.page(0).get_pixmap(dpi=144)) < 0.0005
    after = _span(pdf, "URL")
    assert after.flags & 16 and abs(after.size - s.size) < 0.01 and after.color == s.color
    assert all(abs(a["origin"][0] - b["origin"][0]) < 0.05 for a, b in zip(s.chars, after.chars))


def test_only_missing_characters_are_borrowed(pdf, tmp_path):
    s = _span(pdf, "URL")
    note = pdf.replace_span(0, s, s.text.replace("주소", "접속 주소"))
    assert "'접속'만" in note
    pdf.save(tmp_path / "o.pdf")
    d = PdfDocument()
    d.open(tmp_path / "o.pdf")
    again = _span(d, "접속 주소 URL")  # survives saving and can be edited again
    assert again.flags & 16
    assert "대체" not in d.pick_font(0, again).label


@pytest.mark.parametrize("new", ["public/longer/path", "p"])
def test_underline_follows_text(pdf, new):
    s = _span(pdf, "URL")
    pdf.replace_span(0, s, s.text.replace("public", new))
    end = _span(pdf, "URL").bbox.x1
    rects = [d["rect"] for d in pdf.page(0).get_drawings()]
    lines = [r for r in rects if r.height < 1]
    assert len(lines) == 1 and abs(lines[0].x1 - end) < 1
    assert any(r.height > 30 for r in rects)  # the box behind the text is untouched


def test_visible_gap_reads_as_space(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    f = pymupdf.Font(fontfile=BOLD)
    tw.append((50, 100), "회원가입", font=f, fontsize=10)
    tw.append((50 + f.text_length("회원가입", 10) + 2.5, 100), "URL", font=f, fontsize=10)
    tw.write_text(page)
    doc.save(tmp_path / "gap.pdf")
    d = PdfDocument()
    d.open(tmp_path / "gap.pdf")
    assert [s.text for s in d.spans(0)] == ["회원가입 URL"]


def test_sans_font_with_serif_flag_stays_sans():
    assert not fonts.looks_serif("Pretendard-Bold", 4 | 16)
    assert fonts.looks_serif("HCRBatang-Bold")
    assert glyphfont.weight_of("Pretendard-SemiBold", True) == 600


# ---------------------------------------------------------------- garbled names, look-alikes
def test_garbled_korean_names_are_decoded():
    garbled = "HY견명조".encode("cp949").decode("latin-1")
    assert fonts.strip_subset("ABCDEE+" + garbled) == "HY견명조"
    assert fonts.serif_hint(garbled) is True
    assert fonts.normalize("바탕".encode("cp949").decode("latin-1")) == "batang"
    assert fonts.strip_subset("ABCDEF+Arial-BoldMT") == "Arial-BoldMT"


def test_hangul_in_arial_text_keeps_arial(tmp_path):
    doc = pymupdf.open()
    doc.new_page().insert_text((50, 100), "Total amount", fontname="A", fontsize=12,
                               fontfile=r"C:\Windows\Fonts\arial.ttf")
    doc.subset_fonts()
    doc.save(tmp_path / "a.pdf")
    d = PdfDocument()
    d.open(tmp_path / "a.pdf")
    choice = d.pick_font(0, d.spans(0)[0], "Total 금액")
    assert choice.original and "'금액'만" in choice.label


# ---------------------------------------------------------------- simulated bold
@pytest.fixture
def outlined(tmp_path):
    """Line 1 plain, line 2 plain + simulated bold, line 3 bold (as Word writes it)."""
    path = tmp_path / "bold.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 80), "seed", fontname="F9", fontfile=r"C:\Windows\Fonts\times.ttf")
    page.clean_contents()
    xref = page.get_contents()[0]
    doc.xref_set_key(page.xref, "Resources/Font/H", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>")
    doc.update_stream(xref, b"""BT /H 12 Tf 1 0 0 1 50 700 Tm (plain line) Tj ET
BT /H 12 Tf 1 0 0 1 50 670 Tm (some ) Tj 2 Tr 0.343 w (strong words) Tj 0 Tr ET
q BT /H 12 Tf 1 0 0 1 50 640 Tm 2 Tr 0.343 w (another \\(bold\\) one) Tj ET Q""")
    doc.save(path)
    d = PdfDocument()
    d.open(path)
    return d


def _widths(d):
    return [round(v[0], 3) for v in __import__("pdf_editor.strokes", fromlist=["x"])
            .char_outlines(d.page(0)).values()]


def test_bold_part_is_its_own_span(outlined):
    assert [(s.text.strip(), round(s.outline, 3)) for s in outlined.spans(0)] == [
        ("plain line", 0), ("some", 0), ("strong words", 0.029), ("another (bold) one", 0.029)]


def test_other_bold_text_is_untouched_by_an_edit(outlined):
    clip = pymupdf.Rect(0, 155, 595, 220)  # lines 2 and 3
    before = outlined.page(0).get_pixmap(dpi=144, clip=clip)
    for old, new in (("plain line", "changed line"), ("changed line", "changed twice")):
        outlined.replace_span(0, _span(outlined, old), new)
        assert before.samples == outlined.page(0).get_pixmap(dpi=144, clip=clip).samples


def test_edited_text_stays_bold(outlined, tmp_path):
    outlined.replace_span(0, _span(outlined, "strong"), "stronger words")
    outlined.save(tmp_path / "b.pdf")
    d = PdfDocument()
    d.open(tmp_path / "b.pdf")
    assert abs(_span(d, "stronger").outline - 0.0286) < 0.001
    assert _span(d, "some").outline == 0
    assert set(_widths(d)) == {0.029}


# ---------------------------------------------------------------- Type3 fonts, repeated edits
@pytest.fixture
def type3(tmp_path):
    """'ab' in a font whose glyphs are drawings: a = box, b = triangle."""
    path = tmp_path / "t3.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 80), "x")

    def new(obj, stream=None):
        x = doc.get_new_xref()
        doc.update_object(x, obj)
        if stream:
            doc.update_stream(x, stream)
        return x

    a = new("<<>>", b"600 0 0 0 500 700 d1 50 0 450 700 re f")
    b = new("<<>>", b"700 0 0 0 600 700 d1 50 0 m 600 0 l 300 700 l h f")
    cmap = new("<<>>", b"/CIDInit /ProcSet findresource begin begincmap 1 begincodespacerange <00> <ff> "
                       b"endcodespacerange 2 beginbfchar <01> <0061> <02> <0062> endbfchar endcmap end")
    font = new(f"<</Type/Font/Subtype/Type3/Name/T9/FontBBox[0 0 1000 1000]/FontMatrix[.001 0 0 .001 0 0]"
               f"/FirstChar 1/LastChar 2/Widths[600 700]/Encoding<</Type/Encoding/Differences[1/ga/gb]>>"
               f"/CharProcs<</ga {a} 0 R/gb {b} 0 R>>/ToUnicode {cmap} 0 R/Resources<<>>>>")
    doc.xref_set_key(page.xref, "Resources", f"<</Font<</T {font} 0 R>>>>")
    doc.update_stream(page.get_contents()[0], b"BT /T 20 Tf 50 740 Td <01020201> Tj ET")
    doc.save(path)
    d = PdfDocument()
    d.open(path)
    return d


def test_type3_glyphs_survive_repeated_edits(type3, tmp_path):
    before = type3.page(0).get_pixmap(dpi=144)
    for new in ("ab", "bbaa", "abba"):
        s = type3.spans(0)[0]
        assert "PDF에 들어 있는 글꼴" in type3.replace_span(0, s, new)
    assert _diff(before, type3.page(0).get_pixmap(dpi=144)) < 0.0005
    type3.save(tmp_path / "o.pdf")
    d = PdfDocument()
    d.open(tmp_path / "o.pdf")
    assert "PDF에 들어 있는 글꼴" in d.replace_span(0, d.spans(0)[0], "baab")


# ---------------------------------------------------------------- font picked by hand
def test_manual_font_bold_and_underline(pdf):
    s = _span(pdf, "URL")
    note = pdf.replace_span(0, s, s.text, family="궁서", bold=True)
    assert "궁서" in note
    after = _span(pdf, "URL")
    assert "gungsuh" in fonts.normalize(after.font) and after.outline > 0.02
    assert after.color == s.color and abs(after.size - s.size) < 0.01
    line = [d["rect"] for d in pdf.page(0).get_drawings() if d["rect"].height < 1][0]
    http = next(c for c in after.chars if c["c"] == "h")
    assert abs(line.x1 - after.bbox.x1) < 1 and abs(line.x0 - http["origin"][0]) < 1


def test_manual_font_without_hangul_borrows(pdf):
    s = _span(pdf, "URL")
    assert "주소" in pdf.replace_span(0, s, s.text, family="Arial")
    with pytest.raises(ValueError):
        pdf.replace_span(0, _span(pdf, "URL"), "x", family="없는글꼴")


def test_preview_leaves_document_alone(pdf):
    s = _span(pdf, "URL")
    before = pdf.page(0).get_pixmap().samples
    px, note = pdf.preview_replace(pdf.page_copy(0), s, "다른 글자", s.size, s.color, "굴림", False, False, 2)
    assert px.width > 50 and "굴림" in note
    assert pdf.page(0).get_pixmap().samples == before and not pdf.modified and not pdf.can_undo()


# ---------------------------------------------------------------- following text, moving
@pytest.fixture
def row(tmp_path):
    """'Name:' + 'value' joined, 'far' after a wide gap, a border, then 'cell'."""
    doc = pymupdf.open()
    page = doc.new_page()
    for x, text, f in ((50, "Name:", "hebo"), (85, "value", "helv"), (180, "far", "helv"),
                       (255, "cell", "helv"), (50, None, None)):
        if text:
            page.insert_text((x, 100), text, fontsize=11, fontname=f)
    page.insert_text((50, 130), "below", fontsize=11, fontname="helv")
    page.draw_line((250, 85), (250, 140), width=0.5)
    page.draw_line((85, 102), (112, 102), width=0.6, color=(0, 0, 1))
    doc.save(tmp_path / "row.pdf")
    d = PdfDocument()
    d.open(tmp_path / "row.pdf")
    return d


def _x(d):
    return {s.text.strip(): s.origin.x for s in d.spans(0)}


def _blue(d):
    return next(q["rect"] for q in d.page(0).get_drawings() if q["color"] == (0, 0, 1))


def test_following_text_is_pushed(row):
    old, line = _x(row), _blue(row)
    grow = pymupdf.get_text_length("Name more:", "hebo", 11) - pymupdf.get_text_length("Name:", "hebo", 11)
    row.replace_span(0, _span(row, "Name"), "Name more:")
    new = _x(row)
    assert abs(new["value"] - old["value"] - grow) < 0.1
    assert new["far"] == old["far"] and new["cell"] == old["cell"] and new["below"] == old["below"]
    assert abs(_blue(row).x0 - line.x0 - grow) < 0.1 and abs(_blue(row).width - line.width) < 0.1


def test_far_text_moves_only_when_reached_and_border_stops(row):
    old = _x(row)
    row.replace_span(0, _span(row, "Name"), "Name that is really long:")
    new = _x(row)
    end = next(s.bbox.x1 for s in row.spans(0) if s.text == "value")
    assert new["far"] > old["far"] and 3 < new["far"] - end < 9
    assert new["cell"] == old["cell"]
    row.undo()
    assert _x(row) == old


def test_shorter_text_pulls_the_rest_back(row):
    old = _x(row)
    row.replace_span(0, _span(row, "Name"), "N:")
    assert _x(row)["value"] < old["value"] - 10 and _x(row)["far"] == old["far"]


def test_too_long_line_is_reported(row):
    assert "종이 밖" in row.replace_span(0, _span(row, "below"), "long text " * 20)


def test_move_takes_underline_along(row):
    old, line = _x(row), _blue(row)
    s = _span(row, "value")
    row.move_text(0, [s], 20, 200)
    after = _span(row, "value")
    assert abs(after.origin.x - s.origin.x - 20) < 0.05 and abs(after.origin.y - s.origin.y - 200) < 0.05
    assert (after.size, after.color) == (s.size, s.color)
    assert abs(_blue(row).x0 - line.x0 - 20) < 0.1 and abs(_blue(row).y0 - line.y0 - 200) < 0.1
    assert {k: v for k, v in _x(row).items() if k != "value"} == {k: v for k, v in old.items() if k != "value"}


def test_move_line_on_rotated_page(row):
    row.rotate_page(0, 90)
    line = row.line_of(0, _span(row, "value"))
    assert [s.text.strip() for s in line] == ["Name:", "value"]
    row.move_text(0, line, 0, 60)
    assert abs(_span(row, "Name").origin.y - 160) < 0.1 and abs(_span(row, "value").origin.y - 160) < 0.1


def test_superscript_is_pushed_too(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 100), "word", fontsize=12, fontname="helv")
    x = 50 + pymupdf.get_text_length("word", "helv", 12)
    page.insert_text((x, 94), "*", fontsize=8, fontname="helv")
    page.insert_text((50, 118), "next line", fontsize=12, fontname="helv")
    doc.save(tmp_path / "sup.pdf")
    d = PdfDocument()
    d.open(tmp_path / "sup.pdf")
    d.replace_span(0, _span(d, "word"), "longer word")
    star = _span(d, "*")
    assert abs(star.origin.x - _span(d, "longer").bbox.x1) < 0.2 and abs(star.origin.y - 94) < 0.05
    assert abs(_span(d, "next").origin.x - 50) < 0.01


# ---------------------------------------------------------------- italic
@pytest.fixture
def skewed(tmp_path):
    """Plain and simulated italic (skewed matrix) in one line, as Word writes it."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 80), "x", fontname="helv")
    doc.update_stream(page.get_contents()[0], b"BT /helv 12 Tf 1 0 0 1 50 700 Tm (plain ) Tj "
                      b"1 0 0.3333 1 84 700 Tm (Slanted words) Tj 1 0 0 1 50 660 Tm (other) Tj ET")
    doc.save(tmp_path / "sk.pdf")
    d = PdfDocument()
    d.open(tmp_path / "sk.pdf")
    return d


def test_simulated_italic_is_kept(skewed, tmp_path):
    s = _span(skewed, "Slanted")
    assert s.is_italic and abs(s.slant - 0.3333) < 0.001 and not _span(skewed, "plain").is_italic
    before = skewed.page(0).get_pixmap(dpi=144)
    skewed.replace_span(0, s, s.text)
    assert _diff(before, skewed.page(0).get_pixmap(dpi=144)) < 0.0005
    skewed.replace_span(0, _span(skewed, "Slanted"), "Slanted text")
    skewed.save(tmp_path / "o.pdf")
    d = PdfDocument()
    d.open(tmp_path / "o.pdf")
    after = _span(d, "Slanted text")
    assert abs(after.slant - 0.3333) < 0.001 and abs(after.size - s.size) < 0.01


def test_style_can_be_switched_on_and_off(pdf):
    s = _span(pdf, "URL")  # a bold font that has no italic
    pdf.replace_span(0, s, s.text, italic=True)
    on = _span(pdf, "URL")
    assert on.is_italic and on.is_bold and abs(on.origin - s.origin) < 0.05
    pdf.replace_span(0, on, on.text, italic=False)
    off = _span(pdf, "URL")
    assert not off.is_italic and off.is_bold
    assert "그대로" in pdf.replace_span(0, off, off.text, bold=False)  # no lighter face to use


def test_bold_added_and_removed(skewed):
    skewed.replace_span(0, _span(skewed, "other"), "other", bold=True)
    s = _span(skewed, "other")
    assert s.is_bold and not s.is_italic
    skewed.replace_span(0, s, "other", bold=False)
    assert not _span(skewed, "other").is_bold


def test_manual_font_italic(pdf):
    s = _span(pdf, "URL")
    pdf.replace_span(0, s, s.text, family="바탕", bold=False, italic=True)  # simulated
    a = _span(pdf, "URL")
    assert a.slant > 0.15 and not a.is_bold
    pdf.replace_span(0, a, "Real italic", family="Arial", bold=True, italic=True)  # real face
    b = _span(pdf, "Real")
    assert b.slant == 0 and b.is_italic and b.is_bold


# ---------------------------------------------------------------- added text
@pytest.mark.parametrize("family,bold,italic", [
    (None, False, False), (None, True, True), ("바탕", True, True), ("Arial", True, True)])
def test_add_text_with_font_and_style(pdf, family, bold, italic):
    text = "New text" if family == "Arial" else "새 글자"
    pdf.add_text(0, pymupdf.Point(60, 300), text + "\n" + text, 14, (1, 0, 0), family, bold, italic)
    got = [s for s in pdf.spans(0) if s.text.replace("\xa0", " ").strip() == text]
    assert len(got) == 2 and abs(got[0].origin.x - 60) < 0.05 and abs(got[0].size - 14) < 0.01
    for s in got:
        assert (s.is_bold, s.is_italic) == (bold, italic) and s.color == (1, 0, 0)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_add_preview_matches_the_result(pdf, rotation):
    page = pdf.page(0)
    page.set_cropbox(pymupdf.Rect(20, 30, 500, 700))
    page.set_rotation(rotation)
    pt = pdf.display_to_page(0, 100, 200)
    args = (pt, "미리 보기", 20, (0, 0, 0), None, True, True)
    px, note = pdf.preview_add(pdf.page_copy(0), *args, 2)
    assert "기본 글꼴" in note and "종이 밖" not in note
    undo = len(pdf._undo)
    pdf.add_text(0, *args)
    assert len(pdf._undo) == undo + 1
    page = pdf.page(0)
    pad = 16
    clip = pymupdf.Rect(100 - pad, 200 - pad, 100 - pad + px.width / 2, 200 - pad + px.height / 2)
    real = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=clip, alpha=False)
    assert _diff(px, real) < 0.001
    assert min(px.samples) < 60  # something is drawn


def test_add_preview_of_nothing_and_off_page(pdf):
    page_pdf = pdf.page_copy(0)
    _, note = pdf.preview_add(page_pdf, pymupdf.Point(60, 300), "", 12, (0, 0, 0), None, False, False, 2)
    assert "입력" in note
    _, note = pdf.preview_add(page_pdf, pymupdf.Point(60, 300), "가" * 90, 12, (0, 0, 0), None, False, False, 2)
    assert "종이 밖" in note


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("turned", [0, 90, 180, 270])
def test_edit_stays_in_place_on_cropped_and_rotated_pages(rotation, turned):
    d = PdfDocument()
    d.doc = pymupdf.open()
    page = d.doc.new_page()
    page.set_mediabox(pymupdf.Rect(10, 15, 610, 860))
    page.set_cropbox(pymupdf.Rect(40, 50, 500, 700))
    page.set_rotation(rotation)
    page.insert_text((200, 300), "hello", fontsize=20, rotate=turned)
    before = page.get_pixmap(dpi=144)
    s = d.spans(0)[0]
    d.replace_span(0, s, "hello")
    after = d.spans(0)[0]
    assert abs(after.origin - s.origin) < 0.05 and after.dir == pytest.approx(s.dir, abs=0.01)
    assert _diff(before, d.page(0).get_pixmap(dpi=144)) < 0.0005
