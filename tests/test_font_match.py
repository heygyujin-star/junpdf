"""Editing existing text must keep the original font, size and colour.

Fixture PDFs are built with PyMuPDF into pytest's tmp_path, saved, and
reopened so that text is extracted from a real saved file.
"""

from __future__ import annotations

import os
import re

import pymupdf
import pytest

from pdf_editor.document import PdfDocument

FONTS = r"C:\Windows\Fonts"

# (id, pdf fontname alias, font file, size, color, original text, new text)
# New texts deliberately use characters NOT present in the original text so the
# subset-font case (2) has to find glyphs outside the embedded subset.
EMBEDDED = [
    ("arial", "ar", "arial.ttf", 11, (0, 0, 0), "Hello Arial text", "Quick zebra jumps 79"),
    ("arial_bold", "arb", "arialbd.ttf", 14, (0, 0, 0), "Bold Arial heading", "Wiz quokka FYV 38"),
    ("times_italic", "tni", "timesi.ttf", 12, (0, 0, 0), "Times italic words", "Quazy jumbo vex 205"),
    ("malgun_bold", "mgb", "malgunbd.ttf", 10.5, (0, 0, 1), "맑은 고딕 굵게 글자", "새로운 문장 편집됨"),
    ("batang", "bt", "batang.ttc", 10.5, (0.2, 0.4, 0.8), "바탕체 색상 글자", "변경된 내용 확인"),
    ("gulim", "gl", "gulim.ttc", 9, (0, 0, 0), "굴림체 작은 글자", "수정한 문서 텍스트"),
]
BASE14 = [
    ("helv", "helv", None, 12, (0, 0, 0), "Helvetica base fourteen", "Edited Helv 123"),
    ("tiro", "tiro", None, 12, (0, 0, 0), "Times base fourteen", "Edited Tiro 456"),
]
Y0, DY, X0 = 80, 40, 72


def origin_of(i: int) -> pymupdf.Point:
    return pymupdf.Point(X0, Y0 + i * DY)


def fontfile(name: str | None) -> str | None:
    return os.path.join(FONTS, name) if name else None


def norm_font(name: str) -> str:
    n = name.lower()
    n = re.sub(r"^[a-z]{6}\+", "", n)          # subset prefix ABCDEF+
    n = re.sub(r"[^a-z0-9]", "", n)
    changed = True
    while changed:
        changed = False
        for suf in ("psmt", "mt", "regular"):
            if n.endswith(suf) and len(n) > len(suf):
                n = n[: -len(suf)]
                changed = True
    # "TimesNewRomanPS-ItalicMT" vs "Times New Roman Italic"
    n = re.sub(r"ps(bold|italic)", r"\1", n)
    return n


def clean(text: str) -> str:
    return text.replace("\xa0", " ").strip()


def build(path, specs, subset=False) -> str:
    d = pymupdf.open()
    page = d.new_page(width=595, height=842)
    for i, (_id, alias, ff, size, color, text, _new) in enumerate(specs):
        kw = {"fontname": alias}
        if ff:
            kw["fontfile"] = fontfile(ff)
        page.insert_text(origin_of(i), text, fontsize=size, color=color, **kw)
    d.save(str(path))
    d.close()
    if subset:
        d = pymupdf.open(str(path))
        d.subset_fonts()
        sub = str(path).replace(".pdf", "_subset.pdf")
        d.save(sub, garbage=3, deflate=True)
        d.close()
        return sub
    return str(path)


def raw_span_at(page: pymupdf.Page, pt: pymupdf.Point) -> dict | None:
    best = None
    for b in page.get_text("rawdict")["blocks"]:
        for line in b.get("lines", []):
            for s in line["spans"]:
                if pymupdf.Rect(s["bbox"]).contains(pt) and s["chars"]:
                    best = s
    return best


def raw_text(span: dict) -> str:
    return "".join(c["c"] for c in span["chars"])


def inside(origin: pymupdf.Point, size: float) -> pymupdf.Point:
    return pymupdf.Point(origin.x + 1.5, origin.y - size * 0.3)


def render(doc: pymupdf.Document, clip=None):
    pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False, clip=clip)
    return pix


def diff_fraction(a: pymupdf.Pixmap, b: pymupdf.Pixmap) -> float:
    assert (a.width, a.height, a.n) == (b.width, b.height, b.n)
    try:
        import numpy as np
    except ImportError:  # pragma: no cover - slow fallback
        sa, sb, n = a.samples, b.samples, a.n
        bad = sum(
            any(abs(sa[i + k] - sb[i + k]) > 40 for k in range(n))
            for i in range(0, len(sa), n)
        )
        return bad / (a.width * a.height)
    xa = np.frombuffer(a.samples, np.uint8).astype(np.int16).reshape(-1, a.n)
    xb = np.frombuffer(b.samples, np.uint8).astype(np.int16).reshape(-1, b.n)
    return float((np.abs(xa - xb) > 40).any(axis=1).mean())


def reopen(pdf: PdfDocument) -> pymupdf.Document:
    return pymupdf.open("pdf", pdf.doc.tobytes())


def edit(path: str, i: int, size: float, new_text: str):
    pdf = PdfDocument()
    pdf.open(path)
    span = pdf.span_at(0, inside(origin_of(i), size))
    assert span is not None, "span_at found nothing at the original text"
    note = pdf.replace_span(0, span, new_text)
    return pdf, span, note


def check_edit(path, i, spec, expect_font=True, expect_note=True, reference_ff=None):
    _id, _alias, _ff, size, color, text, new_text = spec
    pdf, span, note = edit(path, i, size, new_text)
    assert isinstance(note, str), f"replace_span returned {note!r}"
    assert clean(span.text) == clean(text)
    orig_font = span.font
    after = reopen(pdf)
    s = raw_span_at(after[0], inside(origin_of(i), size))
    info = (f"[{_id}] font before={orig_font!r} after={s and s['font']!r} "
            f"size {span.size}->{s and s['size']} note={note!r}")
    print(info)
    assert s is not None, info
    assert clean(raw_text(s)) == clean(new_text), info
    assert abs(s["size"] - span.size) < 0.1, info
    got = ((s["color"] >> 16 & 255) / 255, (s["color"] >> 8 & 255) / 255, (s["color"] & 255) / 255)
    assert all(abs(a - b) <= 0.02 for a, b in zip(got, color)), f"{info} color={got}"
    if expect_font:
        assert norm_font(s["font"]) == norm_font(orig_font), info
    if expect_note:
        assert "원래 글꼴" in note, info
    if reference_ff:
        # The new glyphs must actually render like the real font would draw them
        # (catches subset fonts missing the new characters).
        ref = pymupdf.open()
        rp = ref.new_page(width=595, height=842)
        rp.insert_text(origin_of(i), new_text, fontsize=size, color=color,
                       fontname="ref", fontfile=fontfile(reference_ff))
        r = rp.get_text("dict")["blocks"][0]["lines"][0]["spans"][0]["bbox"]
        clip = pymupdf.Rect(r) + (-2, -2, 2, 2)
        ref_pix = ref[0].get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False, clip=clip)
        frac = diff_fraction(render(after, clip), ref_pix)
        print(f"[{_id}] glyph render diff vs reference font: {frac:.2%}")
        # 10%: catches missing glyphs (.notdef boxes / blanks); sub-point drift stays well below
        assert frac < 0.10, f"{info} glyph render diff {frac:.2%}"
    return after, note


def check_identity(path, i, spec):
    _id, _alias, _ff, size, *_ = spec
    before = pymupdf.open(path)
    pix0 = render(before)
    pdf = PdfDocument()
    pdf.open(path)
    span = pdf.span_at(0, inside(origin_of(i), size))
    note = pdf.replace_span(0, span, span.text)
    pix1 = render(reopen(pdf))
    frac = diff_fraction(pix0, pix1)
    print(f"[{_id}] identical-text pixel diff {frac:.3%} note={note!r}")
    assert frac < 0.005, f"[{_id}] pixel diff {frac:.3%} font={span.font!r} note={note!r}"


# ---------------------------------------------------------------- fixtures
@pytest.fixture
def embedded_pdf(tmp_path):
    return build(tmp_path / "embedded.pdf", EMBEDDED)


@pytest.fixture
def subset_pdf(tmp_path):
    return build(tmp_path / "embedded.pdf", EMBEDDED, subset=True)


@pytest.fixture
def base14_pdf(tmp_path):
    return build(tmp_path / "base14.pdf", BASE14)


TZ_TEXT = "Scaled Arial text sample"


@pytest.fixture
def tz_pdf(tmp_path):
    """Arial 12pt line drawn with 80% horizontal scaling (Tz 80)."""
    d = pymupdf.open()
    p = d.new_page(width=595, height=842)
    p.insert_text(origin_of(0), TZ_TEXT, fontsize=12, fontname="ar",
                  fontfile=fontfile("arial.ttf"))
    xref = p.get_contents()[0]
    stream = d.xref_stream(xref)
    assert b"BT\n" in stream
    d.update_stream(xref, stream.replace(b"BT\n", b"BT\n80 Tz\n", 1))
    path = tmp_path / "tz.pdf"
    d.save(str(path))
    d.close()
    return str(path)


NEIGHBOURS = ("Upper line alpha words", "Lower line beta words")


@pytest.fixture
def neighbour_pdf(tmp_path):
    """Two 11pt Arial lines only 10pt apart: their bboxes overlap."""
    d = pymupdf.open()
    p = d.new_page(width=595, height=842)
    for k, t in enumerate(NEIGHBOURS):
        p.insert_text((X0, 100 + 10 * k), t, fontsize=11, fontname="ar",
                      fontfile=fontfile("arial.ttf"))
    path = tmp_path / "neighbours.pdf"
    d.save(str(path))
    d.close()
    return str(path)


# ---------------------------------------------------------------- case 1
@pytest.mark.parametrize("i", range(len(EMBEDDED)), ids=[s[0] for s in EMBEDDED])
def test_case1_embedded_font_kept(embedded_pdf, i):
    check_edit(embedded_pdf, i, EMBEDDED[i], reference_ff=EMBEDDED[i][2])


# ---------------------------------------------------------------- case 2
@pytest.mark.parametrize("i", range(len(EMBEDDED)), ids=[s[0] for s in EMBEDDED])
def test_case2_subset_font_new_chars(subset_pdf, i):
    check_edit(subset_pdf, i, EMBEDDED[i], reference_ff=EMBEDDED[i][2])


# ---------------------------------------------------------------- case 3
@pytest.mark.parametrize("i", range(len(BASE14)), ids=[s[0] for s in BASE14])
def test_case3_base14(base14_pdf, i):
    after, note = check_edit(base14_pdf, i, BASE14[i], expect_font=False, expect_note=False)


# ---------------------------------------------------------------- case 4
def test_case4_horizontal_scaling(tz_pdf):
    src = pymupdf.open(tz_pdf)
    orig = raw_span_at(src[0], inside(origin_of(0), 12))
    assert clean(raw_text(orig)) == TZ_TEXT
    o_x = [c["origin"][0] for c in orig["chars"]]
    # sanity: fixture really is condensed (80% of normal advance)
    normal = pymupdf.Font(fontfile=fontfile("arial.ttf")).text_length(TZ_TEXT, 12)
    assert (orig["bbox"][2] - orig["bbox"][0]) < normal * 0.9

    pdf = PdfDocument()
    pdf.open(tz_pdf)
    span = pdf.span_at(0, inside(origin_of(0), 12))
    note = pdf.replace_span(0, span, span.text)
    after = reopen(pdf)
    new = raw_span_at(after[0], inside(origin_of(0), 12))
    assert new is not None
    n_x = [c["origin"][0] for c in new["chars"]]
    worst = max(abs(a - b) for a, b in zip(o_x, n_x)) if len(o_x) == len(n_x) else None
    print(f"[tz] font {orig['font']!r}->{new['font']!r} chars {len(o_x)}->{len(n_x)} "
          f"max origin drift={worst} width {orig['bbox'][2]-orig['bbox'][0]:.1f}->"
          f"{new['bbox'][2]-new['bbox'][0]:.1f} note={note!r}")
    assert clean(raw_text(new)) == TZ_TEXT
    assert worst is not None and worst <= 1.0, f"origin drift {worst}"
    assert norm_font(new["font"]) == norm_font(orig["font"])
    assert "원래 글꼴" in note

    # and a changed text keeps the condensed look (narrower than unscaled)
    pdf2 = PdfDocument()
    pdf2.open(tz_pdf)
    span2 = pdf2.span_at(0, inside(origin_of(0), 12))
    pdf2.replace_span(0, span2, "Another scaled line")
    new2 = raw_span_at(reopen(pdf2)[0], inside(origin_of(0), 12))
    w = new2["bbox"][2] - new2["bbox"][0]
    normal2 = pymupdf.Font(fontfile=fontfile("arial.ttf")).text_length("Another scaled line", 12)
    print(f"[tz] changed text width {w:.1f} vs unscaled {normal2:.1f}")
    assert w < normal2 * 0.9


def test_case4_identity_render(tz_pdf):
    check_identity(tz_pdf, 0, ("tz", None, None, 12, None, TZ_TEXT, TZ_TEXT))


# ---------------------------------------------------------------- case 5
@pytest.mark.parametrize("which", [0, 1], ids=["edit_upper", "edit_lower"])
def test_case5_neighbour_line_survives(neighbour_pdf, which):
    pdf = PdfDocument()
    pdf.open(neighbour_pdf)
    o = pymupdf.Point(X0, 100 + 10 * which)
    span = pdf.span_at(0, inside(o, 11))
    assert span is not None and clean(span.text) == NEIGHBOURS[which]
    pdf.replace_span(0, span, "Changed")
    page = reopen(pdf)[0]
    lines = [clean(t) for t in page.get_text().splitlines() if t.strip()]
    other = NEIGHBOURS[1 - which]
    print(f"[neighbours edit {which}] page text after: {lines}")
    assert other in lines, f"neighbour line damaged: {lines}"
    assert "Changed" in lines


# ---------------------------------------------------------------- fidelity
@pytest.mark.parametrize("i", range(len(EMBEDDED)), ids=[s[0] for s in EMBEDDED])
def test_identity_render_embedded(embedded_pdf, i):
    check_identity(embedded_pdf, i, EMBEDDED[i])


@pytest.mark.parametrize("i", range(len(EMBEDDED)), ids=[s[0] for s in EMBEDDED])
def test_identity_render_subset(subset_pdf, i):
    check_identity(subset_pdf, i, EMBEDDED[i])


@pytest.mark.parametrize("i", range(len(BASE14)), ids=[s[0] for s in BASE14])
def test_identity_render_base14(base14_pdf, i):
    check_identity(base14_pdf, i, BASE14[i])
