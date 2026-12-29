"""Tests for pdf_editor.pagetools. All files live in pytest tmp_path."""

from __future__ import annotations

import datetime

import pymupdf
import pytest

from pdf_editor import pagetools as pt

FONT = r"C:\Windows\Fonts\malgun.ttf"


def make(*texts, rotation=0, crop=None, media=None):
    """One page per text; lines 20 pt apart starting at (72, 100)."""
    d = pymupdf.open()
    for t in texts:
        page = d.new_page()
        for i, line in enumerate(t.split("\n")):
            if line:
                page.insert_text((72, 100 + 20 * i), line, fontsize=12, fontname="malg", fontfile=FONT)
        if media:
            d.xref_set_key(page.xref, "MediaBox", media)
        if crop:
            page.set_cropbox(pymupdf.Rect(crop))
        page.set_rotation(rotation)
    return d


PAGES = [dict(), dict(rotation=90), dict(rotation=180), dict(rotation=270),
         dict(crop=(50, 60, 400, 700)), dict(crop=(50, 60, 400, 700), rotation=90),
         dict(crop=(50, 60, 400, 700), rotation=270), dict(media="[-20 30 575 872]", rotation=90)]
variants = pytest.mark.parametrize("kw", PAGES, ids=lambda k: "-".join(map(str, k.items())) or "plain")


def ink(page, color=None, tol=60):
    """Bounding box (points, as displayed) of non-white pixels, or of those near ``color``."""
    pix = page.get_pixmap(alpha=False)
    xs, ys, s, n = [], [], pix.samples, pix.n
    for y in range(pix.height):
        row = s[y * pix.stride:y * pix.stride + pix.width * n]
        for x in range(pix.width):
            p = row[x * n:x * n + 3]
            hit = (all(abs(p[k] - color[k]) < tol for k in range(3)) if color
                   else min(p) < 200)
            if hit:
                xs.append(x)
                ys.append(y)
    return pymupdf.Rect(min(xs), min(ys), max(xs) + 1, max(ys) + 1) if xs else pymupdf.Rect()


def reopen(d):
    d.subset_fonts()
    return pymupdf.open("pdf", d.tobytes(garbage=3, deflate=True))


def png(path, color=(255, 0, 0), size=(80, 40)):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, *size), False)
    pix.set_rect(pix.irect, color)
    pix.save(str(path))
    return path


# ---------------------------------------------------------------- watermark
@variants
@pytest.mark.parametrize("behind", [False, True])
def test_watermark_centred(kw, behind):
    d = make("", **kw)
    pt.add_watermark(d, "대외비 COPY", size=40, color=(1, 0, 0), opacity=1, angle=0, behind=behind)
    page = reopen(d)[0]
    box, r = ink(page, (255, 0, 0)), page.rect
    assert box.width > box.height * 3  # reads horizontally as displayed
    assert abs((box.x0 + box.x1) / 2 - r.width / 2) < 4
    assert abs((box.y0 + box.y1) / 2 - r.height / 2) < 5
    assert "대외비" in page.get_text()


@variants
def test_watermark_turns_counter_clockwise(kw):
    d = make("", **kw)
    pt.add_watermark(d, "IIIIIIIIIIII", size=30, color=(1, 0, 0), opacity=1, angle=45)
    page = d[0]
    pix = page.get_pixmap(alpha=False)
    mid = page.rect.width / 2, page.rect.height / 2

    def red(dx, dy):
        return any(pix.pixel(int(mid[0] + dx + i), int(mid[1] + dy))[1] < 100 for i in range(-6, 7))
    assert red(25, -25) and red(-25, 25) and not red(25, 25) and not red(-25, -25)


def test_watermark_pages_size_and_errors():
    d = make("a", "b", "c")
    pt.add_watermark(d, "초안", pages=[1])
    assert ["초안" in p.get_text() for p in d] == [False, True, False]
    assert len(d.tobytes(garbage=3, deflate=True)) < 30_000_000
    with pytest.raises(ValueError):
        pt.add_watermark(d, "  ")
    with pytest.raises(ValueError):
        pt.add_watermark(d, "x", pages=[3])


def test_watermark_keeps_inherited_resources():
    d = make("본문 글자")
    page = d[0]
    parent = int(d.xref_get_key(page.xref, "Parent")[1].split()[0])
    res = d.xref_get_key(page.xref, "Resources")
    d.xref_set_key(parent, "Resources", res[1])
    d.xref_set_key(page.xref, "Resources", "null")
    d = pymupdf.open("pdf", d.tobytes())
    before = ink(d[0])
    pt.add_watermark(d, "x", size=5, opacity=.5)
    assert "본문 글자" in d[0].get_text()
    assert abs(ink(d[0]).x0 - before.x0) < 1


@variants
@pytest.mark.parametrize("behind", [False, True])
def test_image_watermark(kw, behind, tmp_path):
    d = make("", "", **kw)
    pt.add_image_watermark(d, png(tmp_path / "logo.png"), scale=.5, opacity=.5, behind=behind)
    for page in reopen(d):
        r, box = page.rect, ink(page, (255, 127, 127))
        assert abs(box.width - r.width / 2) < 3
        assert abs(box.height - r.width / 4) < 3
        assert abs((box.x0 + box.x1) / 2 - r.width / 2) < 2
        assert abs((box.y0 + box.y1) / 2 - r.height / 2) < 2
    assert d[0].get_images()[0][0] == d[1].get_images()[0][0]


# ---------------------------------------------------------------- header, footer
@variants
def test_header_footer_places(kw):
    d = make("", **kw)
    pt.add_header_footer(d, header=("가나다", "", ""), footer=("", "", "끝쪽"), margin=30, size=10)
    page = reopen(d)[0]
    w, h = page.rect.width, page.rect.height
    box = ink(page)
    assert abs(box.x0 - 30) < 3 and abs(box.y0 - 30) < 4
    assert abs(box.x1 - (w - 30)) < 3 and abs(box.y1 - (h - 30)) < 4


def test_header_footer_placeholders():
    d = make("", "", "", "")
    pt.add_header_footer(d, header=("{date}", "", "{bates:6}"), footer=("", "{page} / {total}", ""),
                         start=5, pages=[1, 2, 3])
    texts = [p.get_text() for p in d]
    assert not texts[0].strip()
    assert "5 / 7" in texts[1] and "7 / 7" in texts[3]
    assert "000006" in texts[2]
    assert datetime.date.today().isoformat() in texts[1]


# ---------------------------------------------------------------- crop
@variants
def test_crop_as_displayed(kw):
    d = make("", **kw)
    pt.add_watermark(d, "■", size=60, color=(1, 0, 0), opacity=1, angle=0)
    before = ink(d[0], (255, 0, 0))
    old = d[0].rect
    pt.crop_pages(d, (before.x0 - 10, before.y0 - 20, before.x1 + 30, before.y1 + 40))
    page = reopen(d)[0]
    assert abs(page.rect.width - before.width - 40) < 1
    box = ink(page, (255, 0, 0))
    assert abs(box.x0 - 10) < 2 and abs(box.y0 - 20) < 2
    pt.crop_pages(d, (-100, 5, 9999, 9999))  # clamped
    assert abs(d[0].rect.width - page.rect.width) < 1
    pt.reset_crop(d)
    assert d[0].rect.width >= old.width - .01
    assert abs(d[0].rect.get_area() - abs(d[0].mediabox.get_area())) < 1
    with pytest.raises(ValueError):
        pt.crop_pages(d, (5000, 5000, 6000, 6000))


# ---------------------------------------------------------------- compress
def test_compress():
    d = make("글자")
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 1600, 1200), False)
    noise = bytes((x * 7 + (x // 4800) * 13 + (x * x) % 31) % 256 for x in range(1600 * 1200 * 3))
    pix = pymupdf.Pixmap(pymupdf.csRGB, 1600, 1200, noise, False)
    d[0].insert_image(pymupdf.Rect(100, 200, 400, 425), pixmap=pix)
    raw = d.tobytes()
    sizes = [pt.saved_size(d)]
    for level in ("low", "medium", "high"):
        c = pymupdf.open("pdf", raw)
        assert pt.compress(c, level) is None
        sizes.append(pt.saved_size(c))
        assert "글자" in c[0].get_text() and len(c[0].get_images()) == 1
    assert sizes == sorted(sizes, reverse=True) and sizes[3] < sizes[0] / 4
    with pytest.raises(ValueError):
        pt.compress(d, "x")


# ---------------------------------------------------------------- combine
def test_combine(tmp_path):
    a = make("A1", "A2")
    a.set_toc([[1, "머리", 1], [2, "안쪽", 2]])
    a[0].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(0, 0, 50, 50), "page": 1})
    a.save(tmp_path / "가.pdf")
    b = make("B1")
    b.save(tmp_path / "b.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="own")
    img = png(tmp_path / "그림.png")
    out = pt.combine([img, tmp_path / "가.pdf", tmp_path / "b.pdf"], {tmp_path / "b.pdf": "pw"})
    assert out.page_count == 4
    assert out.get_toc() == [[1, "그림", 1], [1, "가", 2], [2, "머리", 2], [3, "안쪽", 3], [1, "b", 4]]
    assert out[1].get_links()[0]["page"] == 2
    assert "B1" in out[3].get_text() and out[0].get_images()
    assert pt.combine([tmp_path / "b.pdf"], ["pw"]).page_count == 1


def test_combine_errors(tmp_path):
    make("B").save(tmp_path / "locked.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="p")
    (tmp_path / "broken.pdf").write_bytes(b"nonsense")
    (tmp_path / "broken.png").write_bytes(b"nonsense")
    (tmp_path / "x.txt").write_text("x")
    for name in ("locked.pdf", "broken.pdf", "broken.png", "x.txt", "missing.pdf"):
        with pytest.raises(ValueError, match=name):
            pt.combine([tmp_path / name])
    with pytest.raises(ValueError, match="틀렸습니다"):
        pt.combine([tmp_path / "locked.pdf"], ["no"])
    with pytest.raises(ValueError):
        pt.combine([])


# ---------------------------------------------------------------- split
def test_parse_ranges():
    assert pt.parse_ranges("1-3, 5, 7-", 8) == [[0, 1, 2], [4], [6, 7]]
    assert pt.parse_ranges("-2，4~5,", 5) == [[0, 1], [3, 4]]
    for bad in ("", "a", "0", "3-1", "9", "1-9", "-", "1--2", "1 2"):
        with pytest.raises(ValueError):
            pt.parse_ranges(bad, 8)


def test_split(tmp_path):
    d = make(*[f"P{i}" for i in range(1, 6)])
    d.set_toc([[1, "one", 1], [2, "four", 4]])
    files = pt.split_every(d, 2, tmp_path / "new", "문서")
    assert [f.name for f in files] == ["문서_1-2.pdf", "문서_3-4.pdf", "문서_5.pdf"]
    assert [pymupdf.open(f).page_count for f in files] == [2, 2, 1]
    assert pymupdf.open(files[1]).get_toc() == [[1, "four", 2]]
    old = files[2].read_bytes()
    again = pt.split_ranges(d, "5, 1-2", tmp_path / "new", "문서")
    assert [f.name for f in again] == ["문서_5 (2).pdf", "문서_1-2 (2).pdf"]
    assert files[2].read_bytes() == old
    assert "P5" in pymupdf.open(again[0])[0].get_text()
    assert d.page_count == 5
    with pytest.raises(ValueError):
        pt.split_every(d, 0, tmp_path, "x")


# ---------------------------------------------------------------- redact
def test_redact_rect(tmp_path):
    d = make("secret 비밀\nkeep 보존")
    page = d[0]
    page.insert_image(pymupdf.Rect(300, 50, 400, 100), filename=str(png(tmp_path / "i.png")))
    page.draw_rect(pymupdf.Rect(20, 20, 500, 800), color=(0, 0, 1))
    page.draw_circle((90, 95), 3, color=(0, 1, 0))
    page.add_freetext_annot(pymupdf.Rect(75, 85, 120, 104), "secret")
    pt.redact_rect(d, 0, (60, 82, 350, 105))
    d = reopen(d)
    page = d[0]
    assert page.get_text().split() == ["keep", "보존"]
    assert not list(page.annots())
    assert [len(x["items"]) for x in page.get_drawings() if x["type"] == "s"] == [1]
    pix = page.get_pixmap()
    assert pix.pixel(100, 95) == (0, 0, 0) and pix.pixel(320, 95) == (0, 0, 0)
    img = pymupdf.Pixmap(d, page.get_images()[0][0])
    assert img.pixel(10, 35)[:3] != (255, 0, 0) and img.pixel(70, 5)[:3] == (255, 0, 0)


@variants
def test_redact_text_only_matches(kw):
    d = pymupdf.open()
    page = d.new_page()
    for i, line in enumerate(["gypq 위쪽 줄 gypq", "앞홍길동뒤 Hong 홍길동", "ABCD 아래 ÅÂ줄"]):
        page.insert_text((72, 300 + 9 * i), line, fontsize=12, fontname="malg", fontfile=FONT)
    if "media" in kw:
        d.xref_set_key(page.xref, "MediaBox", kw["media"])
    if "crop" in kw:
        page.set_cropbox(pymupdf.Rect(kw["crop"]))
    page.set_rotation(kw.get("rotation", 0))
    want = "".join(page.get_text().split()).replace("홍길동", "").replace("Hong", "")
    assert pt.redact_text(d, "홍길동", fill=(1, 0, 0)) == 2
    assert pt.redact_text(d, "hong", fill=(1, 0, 0)) == 1
    page = reopen(d)[0]
    assert sorted("".join(page.get_text().split())) == sorted(want)
    box = ink(page, (255, 0, 0)) * page.derotation_matrix
    origin = page.cropbox_position
    if "media" not in kw:
        assert abs(box.normalize().y1 + origin.y - 312) < 5
    assert pt.redact_text(d, "없음") == 0


def test_redact_text_across_lines_rotated_text_and_notes():
    d = make("이름은 홍길\n동 입니다")
    d[0].add_text_annot((300, 300), "홍길동 전화")
    d[0].add_text_annot((300, 400), "남길 것")
    pt.add_watermark(d, "홍길동 대외비", opacity=.5)
    assert pt.redact_text(d, "홍길동") == 3
    text = "".join(d[0].get_text().split())
    assert "홍" not in text and "동" not in text and "대외비" in text and "입니다" in text
    assert [a.info["content"] for a in d[0].annots()] == ["남길 것"]


@pytest.mark.parametrize("how", ["inline", "properties", "structure"])
def test_redact_forgets_replacement_text(how):
    code = "홍길동".encode("utf-16-be").hex().upper()
    d = make("ABC")
    page = d[0]
    xref = page.get_contents()[-1]
    stream = d.xref_stream(xref)
    if how == "inline":
        d.update_stream(xref, f"/Span <</ActualText <FEFF{code}>>> BDC\n".encode() + stream + b"\nEMC\n")
    elif how == "properties":
        d.update_stream(xref, b"/Span /P0 BDC\n" + stream + b"\nEMC\n")
        owner = int(d.xref_get_key(page.xref, "Resources")[1].split()[0])
        d.xref_set_key(owner, "Properties", f"<</P0<</ActualText <FEFF{code}>>>>>")
    else:
        root, elem = d.get_new_xref(), d.get_new_xref()
        d.update_object(elem, f"<</S/Span/P {root} 0 R/Pg {page.xref} 0 R/K 0/ActualText <FEFF{code}>>>")
        d.update_object(root, f"<</Type/StructTreeRoot/K {elem} 0 R>>")
        d.xref_set_key(d.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    d = pymupdf.open("pdf", d.tobytes())
    pt.redact_rect(d, 0, (60, 80, 200, 110))
    assert code.encode() not in d.tobytes(garbage=3, expand=255).upper()


def test_redact_keeps_foreign_marks():
    d = make("one\ntwo")
    d[0].add_redact_annot(d[0].search_for("two")[0])
    pt.redact_text(d, "one")
    assert d[0].get_text().split() == ["two"]
    assert [a.type[1] for a in d[0].annots()] == ["Redact"]


# ---------------------------------------------------------------- sanitize
def test_sanitize():
    d = make("보이는 글\n둘째 줄", "p2")
    page = d[0]
    page.insert_text((72, 100), "hidden words", render_mode=3)
    page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(0, 0, 50, 50), "uri": "https://a.kr"})
    page.insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(60, 0, 90, 50), "page": 1})
    page.add_highlight_annot(page.search_for("둘째")[0])
    page.add_file_annot((200, 200), b"data", "a.txt")
    d.embfile_add("x", b"payload")
    d.set_metadata({"title": "제목", "author": "나"})
    d.set_xml_metadata("<x:xmpmeta>me</x:xmpmeta>")
    d.set_toc([[1, "책갈피", 2]])
    js = d.get_new_xref()
    d.update_object(js, "<</S/JavaScript/JS(app.alert\\(1\\))>>")
    d.xref_set_key(d.pdf_catalog(), "OpenAction", f"{js} 0 R")
    d.xref_set_key(page.xref, "AA", "<</O<</S/JavaScript/JS(app.alert\\(2\\))>>>>")
    before = page.get_pixmap(annots=False).samples
    pt.sanitize(d)
    raw = d.tobytes(garbage=3, expand=255)
    d = pymupdf.open("pdf", raw)
    assert b"app.alert" not in raw and b"JavaScript" not in raw and b"payload" not in raw
    assert b"xmpmeta" not in raw
    assert not d.metadata["title"] and not d.metadata["author"] and not d.embfile_names()
    page = d[0]
    assert "hidden" not in page.get_text() and "보이는 글" in page.get_text()
    after = page.get_pixmap(annots=False).samples
    assert max(abs(x - y) for x, y in zip(after, before)) < 16
    assert len(page.get_links()) == 2
    assert [a.type[1] for a in page.annots()] == ["Highlight"]
    assert d.get_toc() == [[1, "책갈피", 2]]


# ---------------------------------------------------------------- compare
def body(n):
    return "\n".join(f"{n}장 {i}번째 문장은 내용{n * 31 + i} 입니다" for i in range(20))


def test_compare_same():
    d = make(body(1), body(2))
    out, changes = pt.compare(d, d)
    assert changes == [] and out.page_count == 2
    assert "이전" in out[0].get_text() and "새 파일" in out[0].get_text()


def test_compare_words_and_inserted_page():
    a = make(body(1), body(2), body(3))
    b = make(body(1).replace(" 5번째", " 다섯째"), body(9), body(2) + "\n추가된 줄", body(3).replace("내용100", ""))
    out, changes = pt.compare(a, b)
    assert out.page_count == 4
    assert (0, "변경", "5번째 → 다섯째") in changes
    assert [c[:2] for c in changes if c[0] == 1] == [(1, "추가")]
    assert (2, "추가", "추가된 줄") in changes
    assert (3, "삭제", "내용100") in changes
    assert "해당 쪽 없음" in out[1].get_text()
    assert len(changes) == 4
    w = a[0].rect.width
    assert ink(out[2], (177, 226, 190), 12).x0 > w      # green only on the right
    assert ink(out[3], (247, 182, 182), 12).x1 < w      # red only on the left


def test_compare_rotated_cropped_and_scans(tmp_path):
    a = make("하나 둘 셋", rotation=90, crop=(50, 60, 400, 700))
    b = make("하나 넷 셋", rotation=90, crop=(50, 60, 400, 700))
    for d, c in ((a, (255, 0, 0)), (b, (0, 0, 255))):
        d.new_page().insert_image(pymupdf.Rect(0, 0, 200, 200), filename=str(png(tmp_path / "s.png", c)))
    out, changes = pt.compare(a, b)
    assert [c[:2] for c in changes] == [(0, "변경"), (1, "변경")]
    assert out[0].rect.height > 350 and "하나" in out[0].get_text()
    mark = ink(out[0], (247, 182, 182), 12)
    word = a[0].search_for("둘")[0] * a[0].rotation_matrix
    assert abs(mark.x0 - word.normalize().x0) < 3 and abs(mark.y0 - word.y0 - 26) < 3


# ---------------------------------------------------------------- properties
def test_document_info():
    d = make("x")
    pt.set_document_info(d, title="제목", author="한빛")
    pt.set_document_info(d, subject="주제", author="")
    info = pt.document_info(reopen(d))
    assert (info["title"], info["author"], info["subject"]) == ("제목", "", "주제")
    assert info["pages"] == 1 and info["page_size"] == (209.9, 297.0)
    assert info["modified"].startswith(str(datetime.date.today().year))
