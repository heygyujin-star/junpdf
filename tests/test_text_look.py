"""Editing text of files made in awkward ways, and the finer settings of its look."""

import io
import re

import numpy as np
import pymupdf
import pytest

from pdf_editor import fonts, glyphfont, textmap
from pdf_editor.document import Look, PdfDocument

MALGUN = r"C:\Windows\Fonts\malgun.ttf"
GULIM = r"C:\Windows\Fonts\gulim.ttc"


@pytest.fixture
def pdf():
    d = PdfDocument()
    d.new_blank()
    tw = pymupdf.TextWriter(d.doc[0].rect)
    font = pymupdf.Font(fontfile=MALGUN)
    tw.append((72, 100), "공사 계약 변경 통지", font=font, fontsize=20)
    tw.append((72, 140), "둘째 줄 글자", font=font, fontsize=20)
    tw.write_text(d.doc[0])
    d._undo.clear()
    yield d
    d.close()


def ink(d, clip=None):
    p = d.doc[0].get_pixmap(dpi=144, clip=clip, colorspace=pymupdf.csGRAY)
    return 255 - np.frombuffer(p.samples, np.uint8).reshape(p.height, p.width).astype(int)


def first(d):
    return min(d.spans(0), key=lambda s: (round(s.origin.y), s.origin.x))


@pytest.mark.parametrize("weight,more", [(0.04, True), (-0.02, False)])
def test_weight(pdf, weight, more):
    s, before = first(pdf), ink(pdf).sum()
    pdf.replace_span(0, s, s.text, look=Look(weight=weight))
    assert (ink(pdf).sum() > before * 1.1) if more else (ink(pdf).sum() < before * 0.93)
    assert first(pdf).text == s.text


def test_slant_opacity_stretch_and_gap(pdf):
    s = first(pdf)
    wide = s.bbox.width
    pdf.replace_span(0, s, s.text, look=Look(slant=0.3, opacity=0.5, stretch=1.5))
    t = first(pdf)
    assert t.slant == pytest.approx(0.3, abs=0.02) and t.opacity == pytest.approx(0.5, abs=0.01)
    assert t.bbox.width == pytest.approx(1.5 * wide, rel=0.05)
    pdf.replace_span(0, t, t.text)  # the next edit keeps all of it
    u = first(pdf)
    assert (u.slant, u.opacity) == (pytest.approx(t.slant, abs=0.01), pytest.approx(0.5, abs=0.01))
    assert u.bbox.width == pytest.approx(t.bbox.width, rel=0.02)


def test_letter_gap_and_lines(pdf):
    s = first(pdf)
    pdf.replace_span(0, s, s.text, look=Look(spacing=2, underline=True, strike=True))
    t = first(pdf)
    assert t.chars[-1]["origin"][0] - s.chars[-1]["origin"][0] == pytest.approx(2 * (len(s.text) - 1), abs=0.3)
    ys = sorted(d["rect"].y0 for d in pdf.doc[0].get_drawings())
    assert len(ys) == 2 and ys[0] < 100 < ys[1]


def test_part_of_a_line(pdf):
    page = pdf.doc[0]
    r = page.search_for("계약")[0]
    parts = pdf.spans_in(0, [r])
    assert [p.text for p in parts] == ["계약"]
    pdf.restyle(0, parts, color=(1, 0, 0), bold=True)
    got = {s.text.strip(): s.color for s in pdf.spans(0)}
    assert got["계약"] == (1, 0, 0) and got["공사"] == (0, 0, 0)
    line = sorted((s for s in pdf.spans(0) if abs(s.origin.y - 100) < 1), key=lambda s: s.origin.x)
    assert "".join(s.text for s in line).replace(" ", "") == "공사계약변경통지"
    assert pdf.undo() and not pdf.can_undo()  # one step
    assert first(pdf).text == "공사 계약 변경 통지"


def test_larger_text_pushes_the_rest(pdf):
    parts = pdf.spans_in(0, [r for w in ("공사", "변경") for r in pdf.doc[0].search_for(w)])
    pdf.restyle(0, parts, size=30)
    line = sorted((s for s in pdf.spans(0) if abs(s.origin.y - 100) < 1), key=lambda s: s.origin.x)
    assert "".join(s.text for s in line).replace(" ", "") == "공사계약변경통지"
    assert all(a.bbox.x1 <= b.bbox.x0 + 1 for a, b in zip(line, line[1:]))


def test_a_failing_step_is_taken_back(pdf):
    before = ink(pdf)
    with pytest.raises(ValueError):
        with pdf.one_step():
            pdf.replace_span(0, first(pdf), "바뀐 글자")
            pdf.replace_span(0, first(pdf), "글자", family="없는 글꼴")
    assert (ink(pdf) == before).all() and not pdf.can_undo()


def test_close_neighbours_stay():
    d = PdfDocument()
    d.new_blank()
    font = pymupdf.Font(fontfile=MALGUN)
    for x, text, color in ((72, "확인", (0, 0, 0)), (110, "(누적)", (1, 0, 0))):  # overlapping boxes
        tw = pymupdf.TextWriter(d.doc[0].rect)
        tw.append((x, 100), text, font=font, fontsize=20)
        tw.write_text(d.doc[0], color=color)
    s = next(s for s in d.spans(0) if "누적" in s.text)
    d.replace_span(0, s, "(합계)")
    assert "확인" in d.doc[0].get_text() and "누적" not in d.doc[0].get_text()
    d.close()


def test_single_wide_gap_keeps_the_font(tmp_path):
    d = pymupdf.open()
    tw = pymupdf.TextWriter(d.new_page().rect)
    font = pymupdf.Font(fontfile=MALGUN)
    x = 72
    for c in "성명: 홍길동 귀하":
        tw.append((x, 100), c, font=font, fontsize=12)
        x += font.text_length(c, fontsize=12) + (6 if c == "성" else 0)
    tw.write_text(d[0])
    d.save(tmp_path / "a.pdf")
    p = PdfDocument()
    p.open(tmp_path / "a.pdf")
    s = first(p)
    assert p.pick_font(0, s).original
    p.replace_span(0, s, s.text.replace("홍길동", "김철수"))
    assert first(p).chars[1]["origin"][0] == pytest.approx(s.chars[1]["origin"][0], abs=0.1)
    p.close()


def test_fixed_width_korean_font_is_not_squeezed(pdf):
    if not fonts.family_face("굴림체", False, False):
        pytest.skip("no GulimChe")
    pdf.replace_span(0, first(pdf), "가나다 ABC", family="굴림체")
    c = next(s for s in pdf.spans(0) if "가나다" in s.text).chars
    assert c[1]["origin"][0] - c[0]["origin"][0] == pytest.approx(20, abs=0.1)
    assert c[5]["origin"][0] - c[4]["origin"][0] == pytest.approx(10, abs=0.1)


def test_missing_character_table_is_restored(tmp_path):
    d = pymupdf.open()
    tw = pymupdf.TextWriter(d.new_page().rect)
    tw.append((72, 100), "현장설명서 입찰절차", font=pymupdf.Font(fontfile=MALGUN), fontsize=14)
    tw.write_text(d[0])
    d.subset_fonts()
    d = pymupdf.open(stream=d.tobytes(garbage=3), filetype="pdf")
    x = d[0].get_fonts()[0][0]
    d.xref_set_key(x, "ToUnicode", "null")
    from fontTools.ttLib import TTFont
    ref = next(int(d.xref_get_key(i, "FontFile2")[1].split()[0]) for i in range(1, d.xref_length())
               if d.xref_get_key(i, "FontFile2")[0] == "xref")
    tt = TTFont(io.BytesIO(d.xref_stream(ref)))
    if "cmap" in tt:
        del tt["cmap"]
    out = io.BytesIO()
    tt.save(out)
    d.update_stream(ref, out.getvalue())
    d.save(tmp_path / "a.pdf")
    with pymupdf.open(tmp_path / "a.pdf") as plain:
        assert "현장설명서" not in plain[0].get_text()
        assert textmap.repair(plain) == 1
    p = PdfDocument()
    p.open(tmp_path / "a.pdf")
    assert "현장설명서 입찰절차" in p.doc[0].get_text() and not p.modified
    assert p.pick_font(0, first(p), "현장설명서 뷁").original
    p.close()


def browser_page(bold):
    """A font in nameless pieces of one glyph each, as browsers write it."""
    from fontTools.pens.basePen import BasePen
    d = pymupdf.open()
    page = d.new_page()
    face = fonts.find_system_face("Gulim", False, False)
    src = fonts.face_source(face, "정보보호서약")
    if bold:
        src = glyphfont.BoldSource(src, 0.02)

    class Pen(BasePen):
        def __init__(self):
            super().__init__(None)
            self.out = []

        def _moveTo(self, p): self.out.append(f"{p[0]} {p[1]} m")
        def _lineTo(self, p): self.out.append(f"{p[0]} {p[1]} l")
        def _curveToOne(self, a, b, c): self.out.append(" ".join(f"{v:.3f}" for p in (a, b, c) for v in p) + " c")
        def _closePath(self): self.out.append("h")

    def add(text, data=None):
        x = d.get_new_xref()
        d.update_object(x, text)
        if data is not None:
            d.update_stream(x, data)
        return x

    desc = add("<</Type/FontDescriptor/FontName/AAAAAA+Gulim/FontWeight 700/Flags 4/ItalicAngle 0>>")
    res, code, x = [], [], 72
    k = 1000 / src.upem
    for i, c in enumerate("정보보호서약"):
        rec, adv, _ = src.get(ord(c))
        pen = Pen()
        rec.replay(pen)
        w = round(adv * src.upem)
        proc = add("<<>>", (f"{w} 0 0 -300 {w} 1000 d1\n" + "\n".join(pen.out) + "\nf").encode())
        cmap = add("<<>>", ("/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapType 2 def "
                            "1 begincodespacerange <00> <FF> endcodespacerange 1 beginbfchar "
                            f"<41> <{ord(c):04X}> endbfchar endcmap end end").encode())
        f = add(f"<</Type/Font/Subtype/Type3/FontMatrix[{1 / src.upem} 0 0 {1 / src.upem} 0 0]/FirstChar 65/LastChar 65"
                f"/FontBBox[0 -300 {w} 1000]/Widths[{w}]/Encoding<</Differences[65/g]>>/CharProcs<</g {proc} 0 R>>"
                f"/ToUnicode {cmap} 0 R/FontDescriptor {desc} 0 R/Resources<<>>>>")
        res.append(f"/T{i} {f} 0 R")
        code.append(f"BT /T{i} 20 Tf 1 0 0 1 {x} 700 Tm (A) Tj ET")
        x += w * k * 20 / 1000
    d.xref_set_key(page.xref, "Resources", f"<</Font<<{''.join(res)}>>>>")
    page.set_contents(add("<<>>", "\n".join(code).encode()))
    return d.tobytes()


@pytest.mark.parametrize("bold", [False, True])
def test_font_in_nameless_pieces(tmp_path, bold):
    (tmp_path / "a.pdf").write_bytes(browser_page(bold))
    p = PdfDocument()
    p.open(tmp_path / "a.pdf")
    s, before = first(p), ink(p)
    assert s.text == "정보보호서약" and "Gulim" in s.font  # one piece to edit
    note = p.replace_span(0, s, s.text)
    assert "PDF에 들어 있는 글꼴" in note
    assert np.abs(ink(p) - before).sum() < 0.12 * before.sum()
    p.undo()
    p.replace_span(0, first(p), "정보보호확인")  # new letters are as bold as the old ones
    after = ink(p)
    plain = PdfDocument()
    plain.new_blank()
    tw = pymupdf.TextWriter(plain.doc[0].rect)
    tw.append((72, 142), "정보보호확인", font=fonts.load_face(fonts.find_system_face("Gulim", False, False)), fontsize=20)
    tw.write_text(plain.doc[0])
    ratio = after.sum() / ink(plain).sum()
    assert ratio > 1.15 if bold else 0.9 < ratio < 1.1
    p.close()
    plain.close()


@pytest.mark.parametrize("how", ["mode", "opacity"])
def test_text_in_a_picture_is_covered(how):
    """Scans with recognised text, and Excel: the letters seen are a picture."""
    pic = pymupdf.open()
    q = pic.new_page(width=300, height=60)
    q.draw_rect(q.rect, color=None, fill=(1, 1, 0.8))
    font = pymupdf.Font(fontfile=MALGUN)
    tw = pymupdf.TextWriter(q.rect)
    tw.append((10, 40), "합계 금액", font=font, fontsize=24)
    tw.write_text(q, color=(0, 0, 0.8))
    d = PdfDocument()
    d.new_blank()
    page = d.doc[0]
    page.insert_image(pymupdf.Rect(72, 100, 372, 160), pixmap=q.get_pixmap(dpi=200))
    tw = pymupdf.TextWriter(page.rect)
    tw.append((82, 140), "합계 금액", font=font, fontsize=24)
    tw.write_text(page, **({"render_mode": 3} if how == "mode" else {"opacity": 0}))
    s = first(d)
    assert s.is_hidden
    with pytest.raises(ValueError):
        d.move_text(0, [s], 10, 10)
    d.replace_span(0, s, "계")
    t = first(d)
    assert t.text == "계" and not t.is_hidden and t.color[2] > 0.7 and t.color[0] < 0.1
    after = d.doc[0].get_pixmap(clip=pymupdf.Rect(130, 110, 220, 155))
    assert max(after.samples[2::3]) - min(after.samples[2::3]) < 12  # nothing left of the old letters
    assert after.pixel(5, 5) == (255, 255, 204)


@pytest.mark.parametrize("turn", [0, 90])
@pytest.mark.parametrize("scale", [0.7, 1.4])
@pytest.mark.parametrize("bold", [False, True])
def test_condensed_text_keeps_its_height(scale, bold, turn):
    d = PdfDocument()
    d.new_blank()
    page = d.doc[0]
    tw = pymupdf.TextWriter(page.rect)
    tw.append((72, 300), "15. 약사법 의료", font=pymupdf.Font(fontfile=MALGUN), fontsize=20)
    at = pymupdf.Point(72, 300)
    tw.write_text(page, morph=(at, pymupdf.Matrix(scale, 1) * pymupdf.Matrix(turn)),
                  **({"render_mode": 2} if bold else {}))
    s, before = first(d), ink(d)
    assert s.size == pytest.approx(20, abs=0.1)
    d.replace_span(0, s, s.text)
    assert np.abs(ink(d) - before).sum() < 0.06 * before.sum()
    assert first(d).size == pytest.approx(20, abs=0.1)
    d.close()


def test_bold_pieces_named_like_a_whole_font(tmp_path):
    """Browsers give simulated bold the name (with its tag) of the regular font."""
    d = pymupdf.open(stream=browser_page(True), filetype="pdf")
    tw = pymupdf.TextWriter(d[0].rect)
    tw.append((72, 300), "정보보호", font=fonts.load_face(fonts.find_system_face("Gulim", False, False)), fontsize=20)
    tw.write_text(d[0])
    d = pymupdf.open(stream=d.tobytes(), filetype="pdf")
    whole = next(f for f in d[0].get_fonts(full=True) if f[2] == "Type0")
    desc = int(d.xref_get_key(whole[0], "DescendantFonts")[1].strip("[] ").split()[0])
    for x in (whole[0], desc):
        d.xref_set_key(x, "BaseFont", "/AAAAAA+Gulim")
    d.save(tmp_path / "a.pdf")
    p = PdfDocument()
    p.open(tmp_path / "a.pdf")
    for i, text in enumerate(("정보보호서약", "정보보호")):
        before = ink(p)
        s = next(s for s in p.spans(0) if s.text == text)
        p.replace_span(0, s, s.text)
        assert np.abs(ink(p) - before).sum() < 0.05 * before.sum(), text
    p.close()


def test_border_around_some_letters_only(tmp_path):
    """Simulated bold as a glyph plus a border, next to plain text in the same font."""
    d = pymupdf.open(stream=browser_page(True), filetype="pdf")
    font = fonts.load_face(fonts.find_system_face("Gulim", False, False))
    x = 72
    for text in ("정보보호서약", " 정보보호서약"):
        tw = pymupdf.TextWriter(d[0].rect)
        tw.append((x, 142), text, font=font, fontsize=20)
        tw.write_text(d[0])
        x += font.text_length(text, fontsize=20)
    # each letter first, then its border, as browsers do
    pieces, first_word, second = [d.xref_stream(x) for x in d[0].get_contents()][-3:]
    borders = pieces.strip().split(b"\n")
    shown = re.search(rb"<([0-9a-f]+)>\s*\]?\s*TJ", first_word)
    glyphs = [shown[1][i:i + 4] for i in range(0, len(shown[1]), 4)]
    label = re.search(rb"/(\w+) 20 Tf", first_word)[1]
    code = []
    for g, b in zip(glyphs, borders):
        at = re.search(rb"1 0 0 1 (\S+) 700 Tm", b)[1]
        code += [b"BT /" + label + b" 20 Tf 1 0 0 1 " + at + b" 700 Tm <" + g + b"> Tj ET", b]
    contents = d[0].get_contents()[-3:]
    d.update_stream(contents[0], b"\n".join(code))
    d.update_stream(contents[1], b" ")
    d = pymupdf.open(stream=d.tobytes(), filetype="pdf")
    whole = next(f for f in d[0].get_fonts(full=True) if f[2] == "Type0")
    desc = int(d.xref_get_key(whole[0], "DescendantFonts")[1].strip("[] ").split()[0])
    for x in (whole[0], desc):
        d.xref_set_key(x, "BaseFont", "/AAAAAA+Gulim")
    d.save(tmp_path / "a.pdf")
    p = PdfDocument()
    p.open(tmp_path / "a.pdf")
    spans = sorted(p.spans(0), key=lambda s: s.origin.x)
    assert [s.text.strip() for s in spans] == ["정보보호서약"] * 2
    for i in (1, 0):
        before = ink(p)
        s = sorted(p.spans(0), key=lambda s: s.origin.x)[i]
        p.replace_span(0, s, s.text)
        assert np.abs(ink(p) - before).sum() < 0.05 * before.sum(), i
    p.close()
