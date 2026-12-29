"""Text recognition of scanned pages with the OCR engine built into Windows.

Everything runs on this PC. The recognised words are added to the page as an
invisible text layer over the picture, so they can be searched and copied.
"""
from __future__ import annotations

import io
import re
import statistics
import threading
from dataclasses import dataclass
from functools import lru_cache

import pymupdf

FONT_NAME = "GlyphLessOCR"
ASCENT, DESCENT = 0.88, 0.12  # of the invisible font, in em
MIN_SIDE = 40                 # smallest picture the engine accepts, in pixels
_HANGUL = re.compile(r"[\uac00-\ud7a3]")


@dataclass
class Word:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def height(self) -> float:
        return self.y1 - self.y0


# -------------------------------------------------------------------- engine
def _in_worker(func, *args):
    """Run ``func`` in a thread of its own (a COM multithreaded apartment): the
    caller may be a GUI thread, where waiting for WinRT calls is not possible."""
    result: list = []
    error: list = []

    def work():
        try:
            from winrt.runtime import ApartmentType, init_apartment, uninit_apartment
            init_apartment(ApartmentType.MULTI_THREADED)
            try:
                result.append(func(*args))
            finally:
                uninit_apartment()
        except BaseException as e:  # handed over to the caller
            error.append(e)

    t = threading.Thread(target=work, name="ocr", daemon=True)
    t.start()
    t.join()
    if error:
        raise error[0]
    return result[0]


def _winrt():
    import winrt.windows.foundation  # noqa: F401  (needed by the modules below)
    import winrt.windows.foundation.collections  # noqa: F401
    import winrt.windows.globalization as globalization
    import winrt.windows.graphics.imaging as imaging
    import winrt.windows.media.ocr as media_ocr
    import winrt.windows.storage.streams as streams
    return media_ocr, imaging, streams, globalization


def _languages() -> list[str]:
    engine = _winrt()[0].OcrEngine
    return [lang.language_tag for lang in engine.available_recognizer_languages]


def languages() -> list[str]:
    """Tags of the languages Windows can recognise here ('ko', 'en-US'), Korean first."""
    try:
        found = _in_worker(_languages)
    except Exception:  # not Windows 10/11, or the engine is missing
        return []
    return sorted(found, key=lambda tag: not tag.lower().startswith("ko"))


def available() -> bool:
    return bool(languages())


def _recognise(samples: bytes, width: int, height: int, lang: str) -> list[list[Word]]:
    media_ocr, imaging, streams, globalization = _winrt()
    engine = media_ocr.OcrEngine.try_create_from_language(globalization.Language(lang))
    if engine is None:
        raise RuntimeError(f"Windows에 '{lang}' 글자 인식 언어가 설치되어 있지 않습니다.")
    writer = streams.DataWriter()
    writer.write_bytes(samples)
    bitmap = imaging.SoftwareBitmap.create_copy_from_buffer(
        writer.detach_buffer(), imaging.BitmapPixelFormat.GRAY8, width, height)
    lines = []
    for line in engine.recognize_async(bitmap).get().lines:
        words = []
        for w in line.words:
            r = w.bounding_rect
            words.append(Word(w.text, r.x, r.y, r.x + r.width, r.y + r.height))
        lines.append(words)
    return lines


def _max_dimension() -> int:
    return int(_winrt()[0].OcrEngine.max_image_dimension)


# ------------------------------------------------------------------- layout
def join_syllables(words: list[Word]) -> list[Word]:
    """Put words together that were cut between syllables, judged by the gaps."""
    words = [w for w in words if w.text.strip()]
    if len(words) < 2:
        return words
    height = statistics.median(w.height for w in words) or 1.0
    gaps = [b.x0 - a.x1 for a, b in zip(words, words[1:])]
    limit = 0.12 * height
    single = sum(len(w.text) == 1 and bool(_HANGUL.match(w.text)) for w in words)
    if len(words) >= 4 and single >= 0.6 * len(words):  # the whole line came in syllables
        limit = max(limit, min(0.45 * height, 1.6 * statistics.median(gaps)))
    out = [Word(**vars(words[0]))]
    for w, gap in zip(words[1:], gaps):
        last = out[-1]
        if gap < limit and (_HANGUL.search(last.text[-1]) or _HANGUL.search(w.text[0])):
            out[-1] = Word(last.text + w.text, last.x0, min(last.y0, w.y0), w.x1, max(last.y1, w.y1))
        else:
            out.append(Word(**vars(w)))
    return out


def _level(words: list[Word]) -> None:
    """Give the words of a straight line the same height, for an even selection."""
    top, bottom = min(w.y0 for w in words), max(w.y1 for w in words)
    if bottom - top <= 1.7 * statistics.median(w.height for w in words):
        for w in words:
            w.y0, w.y1 = top, bottom


# --------------------------------------------------------------- text layer
@lru_cache(maxsize=1)
def _font_file() -> bytes:
    """A TrueType font with one empty glyph."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.ttLib.tables._g_l_y_f import Glyph

    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder([".notdef", "blank"])
    fb.setupCharacterMap({0x20: "blank"})
    fb.setupGlyf({".notdef": Glyph(), "blank": Glyph()})
    fb.setupHorizontalMetrics({".notdef": (1000, 0), "blank": (1000, 0)})
    fb.setupHorizontalHeader(ascent=int(ASCENT * 1000), descent=-int(DESCENT * 1000))
    fb.setupNameTable({"familyName": FONT_NAME, "styleName": "Regular", "psName": FONT_NAME})
    fb.setupOS2(sTypoAscender=int(ASCENT * 1000), sTypoDescender=-int(DESCENT * 1000))
    fb.setupPost()
    out = io.BytesIO()
    fb.save(out)
    return out.getvalue()


_TO_UNICODE = b"""/CIDInit /ProcSet findresource begin
12 dict begin
begincmap
/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def
/CMapName /Adobe-Identity-UCS def
/CMapType 2 def
1 begincodespacerange
<0000> <FFFF>
endcodespacerange
1 beginbfrange
<0000> <FFFF> <0000>
endbfrange
endcmap
CMapName currentdict /CMap defineresource pop
end
end
"""


def _new_object(doc: pymupdf.Document, source: str, stream: bytes | None = None) -> int:
    xref = doc.get_new_xref()
    doc.update_object(xref, source)
    if stream is not None:
        doc.update_stream(xref, stream, new=True)
    return xref


def _add_font(doc: pymupdf.Document) -> int:
    """An invisible font whose character codes are UTF-16 values: no glyphs of a
    real font have to be stored for the text layer."""
    data = _font_file()
    file = _new_object(doc, f"<</Length1 {len(data)}>>", data)
    gids = _new_object(doc, "<<>>", b"\x00\x01" * 65536)
    unicode_map = _new_object(doc, "<<>>", _TO_UNICODE)
    descriptor = _new_object(doc, (
        f"<</Type/FontDescriptor/FontName/{FONT_NAME}/Flags 4/ItalicAngle 0/StemV 80"
        f"/FontBBox[0 {-int(DESCENT * 1000)} 1000 {int(ASCENT * 1000)}]/CapHeight {int(ASCENT * 1000)}"
        f"/Ascent {int(ASCENT * 1000)}/Descent {-int(DESCENT * 1000)}/FontFile2 {file} 0 R>>"))
    cid = _new_object(doc, (
        f"<</Type/Font/Subtype/CIDFontType2/BaseFont/{FONT_NAME}/DW 1000/CIDToGIDMap {gids} 0 R"
        f"/CIDSystemInfo<</Registry(Adobe)/Ordering(Identity)/Supplement 0>>"
        f"/FontDescriptor {descriptor} 0 R>>"))
    return _new_object(doc, (
        f"<</Type/Font/Subtype/Type0/BaseFont/{FONT_NAME}/Encoding/Identity-H"
        f"/DescendantFonts[{cid} 0 R]/ToUnicode {unicode_map} 0 R>>"))


def _register_font(doc: pymupdf.Document, page: pymupdf.Page, xref: int) -> str:
    """Make the font usable on the page; returns its resource name."""
    m = pymupdf.mupdf
    pdf = pymupdf._as_pdf_document(doc)
    obj = page._pdf_page().obj()
    res = m.pdf_dict_get_inheritable(obj, m.pdf_new_name("Resources"))
    if not m.pdf_is_dict(res):
        res = m.pdf_dict_put_dict(obj, m.pdf_new_name("Resources"), 2)
    fonts = m.pdf_dict_get(res, m.pdf_new_name("Font"))
    if not m.pdf_is_dict(fonts):
        fonts = m.pdf_dict_put_dict(res, m.pdf_new_name("Font"), 2)
    n = 0
    while m.pdf_dict_gets(fonts, f"OcrF{n}").m_internal:
        n += 1
    m.pdf_dict_puts(fonts, f"OcrF{n}", m.pdf_new_indirect(pdf, xref, 0))
    return f"OcrF{n}"


def _display_to_pdf(page: pymupdf.Page) -> pymupdf.Matrix:
    """From the page as shown (cropped and rotated) to its PDF coordinates."""
    ctm = pymupdf.mupdf.FzMatrix()
    pymupdf.mupdf.pdf_page_transform(page._pdf_page(), pymupdf.mupdf.FzRect(), ctm)
    return ~pymupdf.Matrix(ctm.a, ctm.b, ctm.c, ctm.d, ctm.e, ctm.f)


def add_text_layer(doc: pymupdf.Document, pno: int, lines: list[list[Word]]) -> int:
    """Write words (coordinates of the page as shown) as invisible text."""
    page = doc[pno]
    to_pdf = _display_to_pdf(page)
    ops: list[str] = []
    count = 0

    def show(text: str, x0: float, x1: float, baseline: float, size: float):
        units = len(text.encode("utf-16-be")) // 2
        mat = pymupdf.Matrix((x1 - x0) / units, 0, 0, -size, x0, baseline) * to_pdf
        ops.append(" ".join(f"{v:.4f}" for v in mat) + f" Tm <{text.encode('utf-16-be').hex()}> Tj")

    for words in lines:
        # characters outside the 16-bit range cannot be coded in this font
        words = [w for w in words if w.x1 > w.x0 and w.y1 > w.y0]
        for i, w in enumerate(words):
            text = "".join(c if ord(c) < 0x10000 else "\ufffd" for c in w.text)
            size = w.height / (ASCENT + DESCENT)
            baseline = w.y1 - DESCENT * size
            show(text, w.x0, w.x1, baseline, size)
            count += 1
            if i + 1 < len(words):  # a real space, so that copied text has it too
                show(" ", w.x1, max(words[i + 1].x0, w.x1 + 0.1), baseline, size)
    if not ops:
        return 0
    name = _register_font(doc, page, _add_font(doc))
    if not page.is_wrapped:
        page.wrap_contents()
    stream = f"\nq BT 3 Tr /{name} 1 Tf 100 Tz 0 Tc 0 Tw 0 Ts\n" + "\n".join(ops) + "\nET Q\n"
    pymupdf.TOOLS._insert_contents(page, stream.encode("ascii"), 1)
    return count


# --------------------------------------------------------------------- pages
def ocr_page(doc: pymupdf.Document, pno: int, lang: str | None = None, dpi: int = 300) -> int:
    """Recognise the text of a page and lay it invisibly over the picture.

    Words where the page already has text are left out. Returns the number of
    words added.
    """
    known = languages()
    if not known:
        raise RuntimeError("Windows 글자 인식(OCR)을 쓸 수 없습니다. "
                           "Windows 설정 > 시간 및 언어 > 언어에서 한국어를 추가해 주세요.")
    if lang is None:
        lang = known[0]
    elif not any(k.lower().split("-")[0] == lang.lower().split("-")[0] for k in known):
        raise RuntimeError(f"Windows에 '{lang}' 글자 인식 언어가 설치되어 있지 않습니다.")
    page = doc[pno]
    longest, shortest = max(page.rect[2:]), min(page.rect[2:])
    if shortest <= 0:
        return 0
    zoom = min(dpi / 72, (_in_worker(_max_dimension) - 1) / longest)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY, alpha=False)
    if min(pix.width, pix.height) < MIN_SIDE:
        return 0
    found = _in_worker(_recognise, bytes(pix.samples), pix.width, pix.height, lang)

    existing = [pymupdf.Rect(w[:4]) * page.rotation_matrix for w in page.get_text("words")]
    lines = []
    for words in found:
        words = join_syllables(words)
        if not words:
            continue
        _level(words)
        for w in words:
            w.x0, w.y0, w.x1, w.y1 = (v / zoom for v in (w.x0, w.y0, w.x1, w.y1))
        kept = []
        for w in words:
            r = pymupdf.Rect(w.x0, w.y0, w.x1, w.y1)
            covered = sum(abs(r & e) for e in existing if r.intersects(e))
            if covered < 0.3 * abs(r):
                kept.append(w)
        if kept:
            lines.append(kept)
    return add_text_layer(doc, pno, lines)


def needs_ocr(doc: pymupdf.Document, pno: int) -> bool:
    """True if the page shows a picture (or text drawn as shapes) but has no text."""
    page = doc[pno]
    if len("".join(page.get_text().split())) >= 10:
        return False
    area = abs(page.rect) or 1.0
    bounds = page.rect * page.derotation_matrix
    covered = sum(abs(pymupdf.Rect(i["bbox"]) & bounds) for i in page.get_image_info())
    if covered > 0.25 * area:
        return True
    curves = 0
    for d in page.get_drawings():
        curves += sum(item[0] == "c" for item in d["items"])
        if curves > 300:
            return True
    return False
