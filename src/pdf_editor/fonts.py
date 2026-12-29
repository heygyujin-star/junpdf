"""Find the font a PDF text span was written with, so edited text looks the same.

Order of preference:
1. the font embedded in the PDF, if it is usable (proper Unicode cmap whose
   glyph widths match the original text) and contains every new character;
2. an installed system font with the same name / style;
3. a Korean-capable substitute of similar style (serif or sans, bold).
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from . import glyphfont

FONT_DIRS = [
    Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts",
]
CACHE_FILE = Path.home() / ".pdf-editor" / "fontindex.json"
CACHE_VERSION = 3

# Korean / alternative names seen in PDFs (HWP, MS Office) -> normalized family
ALIASES = {
    "맑은고딕": "malgungothic", "굴림": "gulim", "굴림체": "gulimche", "돋움": "dotum",
    "돋움체": "dotumche", "바탕": "batang", "바탕체": "batangche", "궁서": "gungsuh",
    "궁서체": "gungsuhche", "나눔고딕": "nanumgothic", "나눔명조": "nanummyeongjo",
    "나눔바른고딕": "nanumbarungothic", "함초롬바탕": "hcrbatang", "함초롬돋움": "hcrdotum",
    "helvetica": "arial", "timesroman": "timesnewroman", "times": "timesnewroman",
    "courier": "couriernew",
}
STYLE_WORDS = ["bolditalic", "boldoblique", "semibold", "demibold", "extrabold", "bold",
               "italic", "oblique", "regular", "normal", "medium", "light", "book", "roman",
               "psmt", "mt", "ps", "black", "heavy"]
SERIF_HINTS = ("batang", "myeongjo", "myungjo", "times", "serif", "gungsuh", "명조", "바탕",
               "궁서", "georgia", "garamond", "palatino", "century", "bodoni", "baskerville",
               "caslon", "bookantiqua", "nimbusrom", "명조", "신명", "myungjo", "mincho", "cambria", "minion", "hcrbatang", "tiro", "song", "ming")
SANS_HINTS = ("sans", "pretendard", "arial", "helvet", "segoe", "calibri", "tahoma", "verdana",
              "헤드라인", "그래픽", "gothic", "고딕", "돋움", "굴림", "dotum", "gulim")


def decode_name(name: str) -> str:
    """Korean font names are often stored as raw CP949 bytes and come out garbled
    ('HY°ß¸íÁ¶' is 'HY견명조')."""
    if not name or not any(0x80 <= ord(c) <= 0xFF for c in name) or any(ord(c) > 0xFF for c in name):
        return name or ""
    raw = name.encode("latin-1")
    for enc in ("utf-8", "cp949"):
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        if any("\uac00" <= c <= "\ud7a3" for c in text):
            return text
    return name


def strip_subset(name: str) -> str:
    return decode_name(re.sub(r"^(?:[A-Z]{6}\+)+", "", name or ""))


def normalize(name: str) -> str:
    """'ABCDEF+Arial-BoldMT' -> 'arialboldmt' (Hangul kept)."""
    n = strip_subset(name).lower()
    n = re.sub(r"[^0-9a-z\uac00-\ud7a3]", "", n)
    return ALIASES.get(n, n)


def split_style(name: str) -> tuple[str, bool, bool]:
    """Return (normalized base family, bold, italic) for a PDF font name."""
    n = normalize(name)
    bold = any(w in n for w in ("bold", "black", "heavy"))
    italic = any(w in n for w in ("italic", "oblique"))
    base = n
    changed = True
    while changed:
        changed = False
        for w in STYLE_WORDS:
            if base.endswith(w) and len(base) > len(w) + 1:
                base = base[: -len(w)]
                changed = True
    base = ALIASES.get(base, base)
    return base, bold, italic


# ---------------------------------------------------------------- system index
@dataclass
class FaceEntry:
    path: str
    index: int
    names: list[str]      # normalized full / postscript names
    families: list[str]   # normalized family names (all languages)
    bold: bool
    italic: bool
    family: str = ""      # name shown to the user, Korean if the font has one
    hangul: bool = False


_index: list[FaceEntry] | None = None
_lock = threading.Lock()
_font_cache: dict[tuple[str, int], pymupdf.Font] = {}


def _font_files():
    for d in FONT_DIRS:
        if d.is_dir():
            for p in d.iterdir():
                if p.suffix.lower() in (".ttf", ".ttc", ".otf"):
                    yield p


def _dirs_signature() -> str:
    parts = []
    for d in FONT_DIRS:
        try:
            parts.append(f"{d}:{d.stat().st_mtime_ns}:{len(os.listdir(d))}")
        except OSError:
            parts.append(f"{d}:-")
    return "|".join(parts)


def _read_face(tt, path: Path, index: int) -> FaceEntry | None:
    try:
        names_tbl = tt["name"]
    except Exception:
        return None
    names, families = set(), set()
    shown: dict[bool, str] = {}
    style = ""
    for rec in names_tbl.names:
        if rec.platformID not in (0, 3):
            continue
        try:
            s = rec.toUnicode()
        except Exception:
            continue
        if rec.nameID in (4, 6):
            names.add(normalize(s))
        elif rec.nameID in (1, 16):
            families.add(normalize(s))
            if rec.nameID == 1:
                shown.setdefault(rec.langID == 0x412, s)
        elif rec.nameID in (2, 17) and rec.langID in (0x409, 0):
            style = s.lower()
    bold = "bold" in style or "black" in style or "heavy" in style
    italic = "italic" in style or "oblique" in style
    hangul = False
    try:
        hangul = bool(getattr(tt["OS/2"], "ulCodePageRange1", 0) & (1 << 19 | 1 << 21))
        fs = tt["OS/2"].fsSelection
        bold = bold or bool(fs & 0x20)
        italic = italic or bool(fs & 0x01)
    except Exception:
        pass
    if not names and not families:
        return None
    return FaceEntry(str(path), index, sorted(names), sorted(families), bold, italic,
                     shown.get(True) or shown.get(False) or "", hangul)


def _build_index() -> list[FaceEntry]:
    from fontTools.ttLib import TTCollection, TTFont

    out = []
    for p in _font_files():
        try:
            if p.suffix.lower() == ".ttc":
                coll = TTCollection(str(p), lazy=True)
                faces = list(enumerate(coll.fonts))
            else:
                faces = [(0, TTFont(str(p), lazy=True))]
            for i, tt in faces:
                e = _read_face(tt, p, i)
                if e:
                    out.append(e)
        except Exception:
            continue
    return out


def system_index() -> list[FaceEntry]:
    global _index
    with _lock:
        if _index is not None:
            return _index
        sig = _dirs_signature()
        try:
            data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            if data.get("version") == CACHE_VERSION and data.get("sig") == sig:
                _index = [FaceEntry(**e) for e in data["faces"]]
                return _index
        except Exception:
            pass
        _index = _build_index()
        try:
            CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            CACHE_FILE.write_text(json.dumps({"version": CACHE_VERSION, "sig": sig,
                                              "faces": [e.__dict__ for e in _index]}),
                                  encoding="utf-8")
        except OSError:
            pass
        return _index


def warm_up_in_background() -> None:
    def work():
        system_index()
        glyphfont.warm_up()
    threading.Thread(target=work, daemon=True).start()


def load_face(entry: FaceEntry) -> pymupdf.Font | None:
    key = (entry.path, entry.index)
    if key in _font_cache:
        return _font_cache[key]
    try:
        if entry.index == 0:
            font = pymupdf.Font(fontfile=entry.path)
        else:  # pymupdf can only open face 0 of a collection: extract the face
            from fontTools.ttLib import TTCollection
            buf = io.BytesIO()
            TTCollection(entry.path).fonts[entry.index].save(buf)
            font = pymupdf.Font(fontbuffer=buf.getvalue())
    except Exception:
        return None
    _font_cache[key] = font
    return font


def find_system_face(pdf_font_name: str, bold: bool, italic: bool) -> FaceEntry | None:
    idx = system_index()
    full = normalize(pdf_font_name)
    for e in idx:  # exact full / postscript name
        if full in e.names:
            return e
    base, nb, ni = split_style(pdf_font_name)
    bold, italic = bold or nb, italic or ni

    def best(cands):
        if not cands:
            return None
        return min(cands, key=lambda e: (e.bold != bold) * 2 + (e.italic != italic))

    exact = [e for e in idx if base in e.families]
    if exact:
        return best(exact)
    if len(base) >= 4:
        loose = [e for e in idx if any(f.startswith(base) or base.startswith(f)
                                       for f in e.families if len(f) >= 4)]
        if loose:
            longest = max(max((len(f) for f in e.families if base.startswith(f) or f.startswith(base)),
                              default=0) for e in loose)
            loose = [e for e in loose if any(len(f) == longest for f in e.families)]
            return best(loose)
    return None


def families() -> tuple[list[str], list[str]]:
    """Installed font families to choose from: (with Hangul, others)."""
    ko, other = set(), set()
    for e in system_index():
        if e.family and not e.family.startswith("@"):
            (ko if e.hangul else other).add(e.family)
    return sorted(ko), sorted(other - ko)


def default_family(font_file: str | None) -> str | None:
    """Family name of the font file used for added text."""
    if not font_file:
        return None
    path = os.path.normcase(os.path.abspath(font_file))
    for e in system_index():
        if e.index == 0 and e.family and os.path.normcase(os.path.abspath(e.path)) == path:
            return e.family
    return None


def family_face(family: str, bold: bool, italic: bool) -> FaceEntry | None:
    cands = [e for e in system_index() if e.family == family]
    return min(cands, key=lambda e: ((e.bold != bold) * 2 + (e.italic != italic)), default=None)


def styled_face(pdf_font_name: str, bold: bool, italic: bool) -> FaceEntry | None:
    """Installed face of the same family in exactly this style."""
    base = split_style(pdf_font_name)[0]
    for e in system_index():
        if (base in e.families or base in e.names) and (e.bold, e.italic) == (bold, italic):
            return e
    return None


def substitute_face(pdf_font_name: str, bold: bool, serif: bool) -> FaceEntry | None:
    family = "batang" if serif else "malgungothic"
    idx = system_index()
    cands = [e for e in idx if family in e.families]
    if not cands:
        cands = [e for e in idx if "malgungothic" in e.families or "gulim" in e.families]
    if not cands:
        return None
    return min(cands, key=lambda e: (e.bold != bold, e.italic))


# ---------------------------------------------------------------- embedded font
def use_real_widths(font: pymupdf.Font) -> None:
    """MuPDF writes one width for all characters of a fixed-width font, but in Korean
    ones (GulimChe, DotumChe) Hangul is twice as wide as Latin."""
    if font.is_monospaced:
        pymupdf.mupdf.ll_fz_font_flags(font.this.m_internal).is_mono = 0


def covers(font: pymupdf.Font, text: str) -> bool:
    return all(c.isspace() or font.has_glyph(ord(c)) for c in text)


def embedded_font(doc: pymupdf.Document, page: pymupdf.Page, span_font: str,
                  chars: list, size: float) -> pymupdf.Font | None:
    """Return the embedded font of ``span_font`` if its cmap is trustworthy.

    ``chars`` is the rawdict char list of the span: each glyph's measured
    advance must match the font's own advance for that Unicode character,
    which proves the font maps Unicode to the right glyphs.
    """
    for xref, _ in matching_fonts(page, span_font):
        try:
            _, ext, _, buf = doc.extract_font(xref)
            if not buf or ext in ("n/a", "pfa", "pfb"):
                continue
            font = pymupdf.Font(fontbuffer=buf)
        except Exception:
            continue
        fit = fit_spacing(font, chars, size)
        if fit and fit[2]:
            return font
        # too short to measure, or spaced irregularly
        if covers(font, "".join(c["c"] for c in chars)) and drawn_glyphs_match(font, page, chars):
            return font
    return None


def matching_fonts(page: pymupdf.Page, span_font: str) -> list[tuple[int, str]]:
    """(xref, BaseFont) of the page's fonts called ``span_font``, best match first."""
    target, target_full = split_style(span_font), normalize(span_font)
    exact, loose = [], []
    for f in page.get_fonts(full=True):
        if target_full in (normalize(f[3]), normalize(f[4])):
            exact.append((f[0], f[3]))
        elif split_style(f[3]) == target:
            loose.append((f[0], f[3]))
    return exact + loose


def nameless_fonts(page: pymupdf.Page) -> dict[str, str]:
    """"Type3 (12 0 R)" -> the name in its description. Browsers cut a font they may not
    embed into many such pieces; the pieces of one font share the name with its tag."""
    doc, out, known = page.parent, {}, {}
    for f in page.get_fonts(full=True):
        if f[2] != "Type3" or f[3]:
            continue
        kind, val = doc.xref_get_key(f[0], "FontDescriptor")
        if kind != "xref":
            continue
        if val not in known:
            m = re.search(r"/FontName\s*/([^\s/<>\[\]()]+)", doc.xref_object(int(val.split()[0]), compressed=True))
            known[val] = re.sub(r"#([0-9A-Fa-f]{2})", lambda h: chr(int(h[1], 16)), m[1]) if m else ""
        if known[val]:
            out[f"Type3 ({f[0]} 0 R)"] = known[val]
    used = {f[3] for f in page.get_fonts(full=True)}
    for name in {n for n in out.values() if n in used and "+" in n}:
        labels = [k for k, n in out.items() if n == name]
        if not _drawn_twice(page, name, labels):  # another look (simulated bold) of a font that is whole
            tag, base = name.split("+", 1)
            other = next(n for c in "ZYXWVUTSRQ" if (n := f"{c}{tag[1:]}+{base}") not in used)
            used.add(other)
            out.update(dict.fromkeys(labels, other))
    return out


def piece_source(doc: pymupdf.Document, page: pymupdf.Page, span_font: str,
                 text: str, chars: list | None = None) -> glyphfont.GlyphSource | None:
    """All glyphs of a font that is spread over nameless pieces, or None if it is not (or
    ``chars`` are drawn without them)."""
    if "+" not in span_font:
        return None
    pieces = [int(k.split()[1][1:]) for k, name in nameless_fonts(page).items() if name == span_font]
    if not pieces:
        return None
    whole = [f[0] for f in page.get_fonts(full=True) if f[3] == span_font]
    if whole and chars and not any(spot(c) in border_spots(page) for c in chars):
        return None
    found, inner, borders, key = [], [], [], span_font
    for xref in [*pieces, *whole]:
        name = span_font if xref in whole else f"Type3 ({xref} 0 R)"
        try:
            src = glyphfont.embedded_source(doc, page.number, xref, name, text if xref in whole else "")
        except Exception:
            continue
        if src is not None and src.map:
            found.append(src)
            key += f" {xref}"
            (inner if xref in whole else borders).append(src)
    if not found:
        return None
    if inner and _drawn_twice(page, span_font, [f"Type3 ({x} 0 R)" for x in pieces]):
        mixed = glyphfont.StackedSource(glyphfont.MixedSource(inner), glyphfont.MixedSource(borders))
    else:
        mixed = glyphfont.MixedSource(found)
    mixed.key = f"{key} {id(doc)}"
    return mixed


def spot(c: dict) -> tuple:
    return ord(c["c"]), round(c["origin"][0], 1), round(c["origin"][1], 1)


def border_spots(page: pymupdf.Page) -> set[tuple]:
    """Characters drawn as a glyph and, on the same spot, a border from a nameless piece
    (simulated bold). Other text of the page may use the same font without the border."""
    names = nameless_fonts(page)
    used = {f[3] for f in page.get_fonts(full=True)}
    labels = {k for k, n in names.items() if n in used}
    if not labels:
        return set()
    return {(cp, round(o[0], 1), round(o[1], 1)) for t in page.get_texttrace() if t["font"] in labels
            for cp, _, o, *_ in t["chars"]}


def _drawn_twice(page: pymupdf.Page, name: str, labels: list[str]) -> bool:
    """Whether the pieces are borders around glyphs of the main font (simulated bold)."""
    spots: dict[bool, set] = {True: set(), False: set()}
    pymupdf.TOOLS.set_subset_fontnames(True)
    try:
        for t in page.get_texttrace():
            if t["font"] == name or t["font"] in labels:
                spots[t["font"] == name] |= {(cp, round(o[0], 1), round(o[1], 1)) for cp, _, o, *_ in t["chars"]
                                             if cp > 32}
    finally:
        pymupdf.TOOLS.set_subset_fontnames(False)
    return len(spots[True] & spots[False]) > 0.5 * len(spots[False])


def weight_in_description(page: pymupdf.Page, span_font: str) -> int | None:
    doc = page.parent
    for k, name in nameless_fonts(page).items():
        if name == span_font:
            d = doc.xref_get_key(int(k.split()[1][1:]), "FontDescriptor")[1]
            m = re.search(r"/FontWeight\s+(\d+)", doc.xref_object(int(d.split()[0]), compressed=True))
            return int(m[1]) if m else None
    return None


def kin_of(src: glyphfont.GlyphSource, span_font: str, bold: bool, italic: bool, text: str,
           weight: int):
    """The installed complete font that ``src`` is a part of, for the characters it lacks."""
    face = find_system_face(span_font, bold, italic)
    if face is None:
        return None
    sample = "".join(chr(cp) for cp in list(src.map)[:60])
    for w in dict.fromkeys((weight, 400, 700, 500, 300, 100, 900)):
        full, variable = _face_glyphs(face, sample + text, w)
        kin = full and glyphfont.as_kin(src, full)
        if kin and (kin[2] < 0.004 or not variable):
            return kin
        if not variable:
            return None
    return None


def _face_glyphs(entry: FaceEntry, text: str, weight: int) -> tuple[glyphfont.GlyphSource | None, bool]:
    """(glyphs of an installed font for ``text``, whether its weight can be varied)"""
    from fontTools.ttLib import TTFont
    try:
        tt = TTFont(entry.path, fontNumber=entry.index, lazy=True)
        axes = {a.axisTag: a for a in tt["fvar"].axes} if "fvar" in tt else {}
        place = {"wght": weight} if "wght" in axes else None
        wanted = {ord(c) for c in text}
        cmap = {cp: g for cp, g in (tt.getBestCmap() or {}).items() if cp in wanted}
        if not cmap:
            return None, bool(place)
        gs = tt.getGlyphSet(location=place) if place else tt.getGlyphSet()
        return glyphfont.GlyphSource(gs, cmap, tt["head"].unitsPerEm, entry.family,
                                     cubic="CFF " in tt or "CFF2" in tt), bool(place)
    except Exception:
        return None, False


def drawn_glyphs_match(font: pymupdf.Font, page: pymupdf.Page, chars: list) -> bool:
    """Whether the page draws ``chars`` with just the glyphs the font has for them."""
    wanted = {(round(c["origin"][0], 1), round(c["origin"][1], 1), ord(c["c"])) for c in chars
              if not c["c"].isspace()}
    found = {(round(o[0], 1), round(o[1], 1), cp): gid for t in page.get_texttrace()
             for cp, gid, o, *_ in t["chars"]}
    return bool(wanted) and all(k in found and font.has_glyph(k[2]) == found[k] for k in wanted)


def rebuilt_source(doc: pymupdf.Document, page: pymupdf.Page, span_font: str, chars: list, size: float,
                   text: str) -> glyphfont.GlyphSource | None:
    """Glyphs of the embedded font, located by how the page draws them."""
    own = {ord(c["c"]) for c in chars if not c["c"].isspace()}
    for xref, basefont in matching_fonts(page, span_font):
        try:
            src = glyphfont.embedded_source(doc, page.number, xref, basefont, text)
        except Exception:
            continue
        if src is not None and own <= set(src.map) and glyphfont.widths_agree(src, chars, size):
            src.key = basefont + hashlib.md5(doc.extract_font(xref)[3] or b"").hexdigest()
            return src
    return None


def fit_spacing(font: pymupdf.Font, chars: list, size: float):
    """Fit measured glyph advances as ``scale * font_advance + char_spacing``.

    Returns (scale, char_spacing, trustworthy) or None if it cannot be measured.
    ``trustworthy`` means every glyph exists and the fit is tight, i.e. the font
    really is the one the text was drawn with (or metric-identical to it).
    """
    pairs = []
    for a, b in zip(chars, chars[1:]):
        c = a["c"]
        if not font.has_glyph(ord(c)) and not c.isspace():
            return 1.0, 0.0, False
        ax, ay = a["origin"]
        bx, by = b["origin"]
        measured = ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5
        expected = font.text_length(c, fontsize=size)
        if c.isspace():
            continue  # word spacing (Tw) distorts spaces
        pairs.append((expected, measured))
    if len(pairs) < 2:
        return None
    n = len(pairs)
    mx = sum(p[0] for p in pairs) / n
    my = sum(p[1] for p in pairs) / n
    var = sum((p[0] - mx) ** 2 for p in pairs)
    drawn = drawn_scale(font, chars, size)
    if drawn is not None:  # exact, and independent of character spacing
        scale = drawn
        tc = sorted(m - scale * e for e, m in pairs)[n // 2]
    elif var < 1e-6:  # all glyphs same width (monospace / one repeated char)
        scale, tc = (my / mx if mx else 1.0), 0.0
    else:
        scale = sum((p[0] - mx) * (p[1] - my) for p in pairs) / var
        tc = my - scale * mx
    near = sum(abs(scale * e + tc - m) < 0.06 * size for e, m in pairs)
    # the widths of the glyphs agree: single wide gaps ("성  명") prove nothing
    ok = (0.4 < scale < 2.5 and abs(tc) < 0.5 * size
          and (near == n or drawn is not None and near >= max(2, 0.6 * n)))
    if not ok:
        return 1.0, 0.0, False
    return scale, tc, True


def drawn_scale(font: pymupdf.Font, chars: list, size: float) -> float | None:
    """Horizontal scale from the drawn glyph widths; None if they disagree."""
    ratios = []
    for c in chars:
        if c["c"].isspace() or not font.has_glyph(ord(c["c"])):
            continue
        x0, y0, x1, y1 = c["bbox"]
        (ox, oy), expected = c["origin"], font.text_length(c["c"], fontsize=size)
        if expected > 0.1 * size and x0 - 0.01 <= ox <= x0 + 0.05 * size:  # left-to-right text
            ratios.append((x1 - x0) / expected)
    if not ratios:
        return None
    ratios.sort()
    mid = ratios[len(ratios) // 2]
    close = sum(abs(q - mid) < 0.02 for q in ratios)
    return mid if close >= 0.8 * len(ratios) else None


BASE14 = {
    "helvetica": "helv", "helveticabold": "hebo", "helveticaoblique": "heit",
    "helveticaboldoblique": "hebi", "arial": "helv", "arialmt": "helv",
    "timesroman": "tiro", "timesbold": "tibo", "timesitalic": "tiit", "timesbolditalic": "tibi",
    "courier": "cour", "courierbold": "cobo", "courieroblique": "coit",
    "courierboldoblique": "cobi", "symbol": "symb", "zapfdingbats": "zadb",
}


def base14_font(span_font: str) -> pymupdf.Font | None:
    """The built-in PDF standard font for names like 'Helvetica-Bold'."""
    n = re.sub(r"[^a-z]", "", strip_subset(span_font).lower())
    code = BASE14.get(n)
    if code is None or n.startswith("arial"):
        return None
    try:
        return pymupdf.Font(code)
    except Exception:
        return None


def serif_hint(name: str) -> bool | None:
    """Judged by name only (the serif flag in PDFs is set on most sans fonts too);
    None if the name does not tell."""
    n = normalize(name)
    if any(h in n for h in SANS_HINTS):
        return False
    return True if any(h in n for h in SERIF_HINTS) else None


def looks_serif(name: str, flags: int = 0) -> bool:
    return bool(serif_hint(name))


def face_source(entry: FaceEntry, text: str) -> glyphfont.GlyphSource | None:
    """Glyphs of an installed font, limited to ``text`` and some reference letters."""
    from fontTools.ttLib import TTFont
    try:
        tt = TTFont(entry.path, fontNumber=entry.index, lazy=True)
        wanted = {ord(c) for c in text + "가나다라마바사한글문서ABCDEHMRSabcdeghnorst0123456789"}
        cmap = {cp: g for cp, g in (tt.getBestCmap() or {}).items() if cp in wanted}
        return glyphfont.GlyphSource(tt.getGlyphSet(), cmap, tt["head"].unitsPerEm,
                                     cubic="CFF " in tt) if cmap else None
    except Exception:
        return None
