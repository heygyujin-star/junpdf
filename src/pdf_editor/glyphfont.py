"""Rebuild usable fonts from the glyphs embedded in a PDF.

Many PDF producers embed subset fonts without a Unicode cmap, so the font cannot
be used to write text as it is. The page itself tells which glyph was drawn for
which character, so a small TrueType font can be rebuilt from those outlines.
Characters the subset does not contain are borrowed from the most similar
installed font, at the same weight and adjusted to the same proportions.
"""

from __future__ import annotations

import hashlib
import io
import re
import threading
import time
from collections import Counter, defaultdict
from copy import copy
from functools import lru_cache, wraps
from pathlib import Path
from statistics import median

import pymupdf

from . import oldfonts

WIN_FONTS = Path(r"C:\Windows\Fonts")
VF_WEIGHTS = (300, 400, 500, 600, 700, 900)
# files of one family from light to bold; "*" = variable weight
SANS_DONORS = ["NotoSansKR-VF.ttf*", "malgun.ttf", "malgunbd.ttf", "H2GTRM.TTF", "H2GTRE.TTF",
               "gulim.ttc", "segoeui.ttf", "segoeuib.ttf", "arial.ttf", "arialbd.ttf"]
SERIF_DONORS = ["NotoSerifKR-VF.ttf*", "batang.ttc", "H2MJSM.TTF", "H2MJRE.TTF",
                "times.ttf", "timesbd.ttf"]
WEIGHTS = [("extralight", 200), ("ultralight", 200), ("thin", 100), ("semibold", 600),
           ("demibold", 600), ("extrabold", 800), ("ultrabold", 800), ("black", 900),
           ("heavy", 900), ("medium", 500), ("light", 300), ("bold", 700)]
MAX_TRACE_PAGES = 60


def weight_of(name: str, bold: bool) -> int:
    n = re.sub(r"[^a-z]", "", name.lower())
    for word, w in WEIGHTS:
        if word in n:
            return w
    return 700 if bold else 400


# ---------------------------------------------------------------- glyph sources
class GlyphSource:
    """Outlines by character, whatever the underlying font format."""

    def __init__(self, glyphset, char_to_glyph: dict[int, str], upem: float, label: str = "",
                 cubic: bool = False, slant: float = 0.0):
        self.glyphset, self.map, self.upem = glyphset, char_to_glyph, upem
        self.label, self.cubic = label, cubic
        self.slant = slant  # oblique fonts may be upright outlines plus a skewed FontMatrix
        self.key = ""  # identifies the font, so comparisons can be remembered
        self._cache: dict[int, tuple] = {}

    def has(self, cp: int) -> bool:
        return cp in self.map

    def get(self, cp: int):
        """(recording, advance, bounds) in 1/em units."""
        if cp not in self._cache:
            from fontTools.pens.boundsPen import BoundsPen
            from fontTools.pens.recordingPen import DecomposingRecordingPen
            from fontTools.pens.transformPen import TransformPen
            glyph = self.glyphset[self.map[cp]]
            rec = DecomposingRecordingPen(self.glyphset)
            glyph.draw(rec)  # CFF widths are only known after drawing
            if self.slant:
                skewed = DecomposingRecordingPen(self.glyphset)
                rec.replay(TransformPen(skewed, (1, 0, self.slant, 1, 0, 0)))
                rec = skewed
            bp = BoundsPen(self.glyphset)
            rec.replay(bp)
            b = tuple(v / self.upem for v in bp.bounds) if bp.bounds else None
            self._cache[cp] = (rec, (glyph.width or 0) / self.upem, b)
        return self._cache[cp]


class MixedSource(GlyphSource):
    """Several sources taken as one font; the first one that has a character counts."""

    def __init__(self, sources: list[GlyphSource]):
        super().__init__(None, {cp: src for src in reversed(sources) for cp in src.map}, 1000, cubic=True)

    def get(self, cp: int):
        if cp not in self._cache:
            from fontTools.pens.recordingPen import RecordingPen
            from fontTools.pens.transformPen import TransformPen
            src = self.map[cp]
            rec, adv, box = src.get(cp)
            out, k = RecordingPen(), self.upem / src.upem
            rec.replay(TransformPen(out, (k, 0, 0, k, 0, 0)))
            self._cache[cp] = (out, adv, box)
        return self._cache[cp]


class StackedSource(GlyphSource):
    """Characters drawn twice on the spot: the glyph, and its border as another font."""

    def __init__(self, inner: GlyphSource, border: GlyphSource):
        super().__init__(None, {cp: "" for cp in inner.map if border.has(cp)}, 1000, cubic=True)
        self.parts = MixedSource([inner]), MixedSource([border])

    def get(self, cp: int):
        if cp not in self._cache:
            from fontTools.pens.areaPen import AreaPen
            from fontTools.pens.recordingPen import RecordingPen
            from fontTools.pens.reverseContourPen import ReverseContourPen
            out, width, boxes = RecordingPen(), 0.0, []
            for part in self.parts:
                rec, adv, box = part.get(cp)
                area = AreaPen()
                rec.replay(area)  # both the same way round, or they would cancel out
                rec.replay(ReverseContourPen(out) if area.value < 0 else out)
                width = width or adv
                boxes += [box] if box else []
            whole = tuple(f(b[i] for b in boxes) for i, f in enumerate((min, min, max, max))) if boxes else None
            self._cache[cp] = (out, width, whole)
        return self._cache[cp]


class BoldSource(GlyphSource):
    """``src`` with every stroke ``extra`` em thicker (thinner if negative)."""

    def __init__(self, src: GlyphSource, extra: float):
        super().__init__(None, src.map, src.upem, src.label, src.cubic)
        self.src, self.extra = src, extra

    def get(self, cp: int):
        if cp not in self._cache:
            rec, adv, box = self.src.get(cp)
            if box:
                rec = thicken(rec, self.extra * self.upem / 2)
                h = self.extra / 2
                box = (box[0] - h, box[1] - h, box[2] + h, box[3] + h)
            self._cache[cp] = (rec, adv, box)
        return self._cache[cp]


def reweighted(font: pymupdf.Font, text: str, extra: float) -> pymupdf.Font | None:
    """``font`` with strokes ``extra`` em thicker or thinner, for the characters of ``text``."""
    from fontTools.ttLib import TTFont
    try:
        tt = TTFont(io.BytesIO(font.buffer), fontNumber=0, lazy=True)
        cmap = tt.getBestCmap() or {}
        src = GlyphSource(tt.getGlyphSet(), {ord(c): cmap[ord(c)] for c in text if ord(c) in cmap},
                          tt["head"].unitsPerEm, cubic="CFF " in tt)
        built = build_font(BoldSource(src, extra), text, f"{font.name} {extra:.3f}", 400, None) if src.map else None
    except Exception:
        return None
    return built[0] if built and not built[1] else None


def thicken(rec, by: float):
    """The outline moved ``by`` units outwards: every point goes along the bisector of
    its corner (control points too, which keeps the curves smooth)."""
    from fontTools.pens.recordingPen import RecordingPen
    shapes: list[tuple[list, list]] = []  # (commands with point counts, points)
    for name, pts in rec.value:
        if name == "moveTo":
            shapes.append(([], []))
        if shapes and name not in ("closePath", "endPath"):
            shapes[-1][0].append((name, len(pts)))
            shapes[-1][1].extend(pts)
        elif name == "qCurveTo" and not shapes:
            return rec
    if any(p is None for _, pts in shapes for p in pts):  # contour without on-curve points
        return rec
    area = sum(a[0] * b[1] - b[0] * a[1] for _, pts in shapes for a, b in zip(pts, pts[1:] + pts[:1]))
    side = 1 if area > 0 else -1  # the outside is on the right when drawn counterclockwise
    out = RecordingPen()
    for commands, pts in shapes:
        n, moved = len(pts), []
        for i, (x, y) in enumerate(pts):
            back = next((pts[(i - k) % n] for k in range(1, n) if pts[(i - k) % n] != (x, y)), None)
            ahead = next((pts[(i + k) % n] for k in range(1, n) if pts[(i + k) % n] != (x, y)), None)
            if back is None or ahead is None:
                moved.append((x, y))
                continue
            ax, ay, bx, by_ = x - back[0], y - back[1], ahead[0] - x, ahead[1] - y
            la, lb = (ax * ax + ay * ay) ** 0.5, (bx * bx + by_ * by_) ** 0.5
            ax, ay, bx, by_ = ax / la, ay / la, bx / lb, by_ / lb
            d = 1 + ax * bx + ay * by_
            if d < 0.12:  # a hairpin: do not grow a spike
                moved.append((x, y))
                continue
            k = min(1.0, min(la, lb) / abs(by)) if by < 0 else 1.0
            moved.append((x + side * by * k * (ay + by_) / d, y - side * by * k * (ax + bx) / d))
        at = 0
        for name, count in commands:
            getattr(out, name)(*moved[at:at + count])
            at += count
        out.closePath()
    return out


def as_kin(base: GlyphSource, full: GlyphSource) -> tuple[GlyphSource, float, float] | None:
    """(source, advance change, difference) if ``full`` is the complete font that ``base``
    was cut from, its strokes thickened as those of ``base`` were (simulated bold)."""
    wide, high, side, adv = [], [], [], []
    for cp in [cp for cp in base.map if full.has(cp)][:60]:
        try:
            (_, a, p), (_, b, q) = base.get(cp), full.get(cp)
        except Exception:
            continue
        if not p or not q:
            continue
        wide.append((p[2] - p[0]) - (q[2] - q[0]))
        high.append((p[3] - p[1]) - (q[3] - q[1]))
        side.append((p[0] + p[2] - q[0] - q[2]) / 2)
        adv.append(a - b)
    if not wide:
        return None
    extra, shift, more = median(wide), median(side), median(adv)

    def close(values, mid, room=0.015):
        return sum(abs(v - mid) < room for v in values) >= 0.75 * len(values)

    if (not -0.004 < extra < 0.09 or not close(wide, extra) or not close(high, extra)
            or not close(side, shift) or abs(shift) > 0.05):
        return None
    if extra < 0.004:
        return full, more, abs(extra)
    bold = BoldSource(full, extra)
    bold.label = full.label
    return bold, more, abs(extra)


class _CFFGlyphs(dict):
    """Minimal glyph set over a bare CFF font (no sfnt wrapper)."""

    def __init__(self, top):
        super().__init__()
        self.cs = top.CharStrings

    def __missing__(self, name):
        return self.cs[name]

    def __contains__(self, name):
        return name in self.cs


def widths_agree(src: GlyphSource, chars: list, size: float) -> bool:
    """Check the glyphs against the widths drawn on the page (horizontal text only)."""
    ratios = []
    for c in chars:
        x0, _, x1, _ = c["bbox"]
        if c["c"].isspace() or not src.has(ord(c["c"])) or not -0.01 <= c["origin"][0] - x0 < 0.05 * size:
            continue
        adv = src.get(ord(c["c"]))[1]
        if adv > 0.1:
            ratios.append((x1 - x0) / (adv * size))
    if len(ratios) < 2:
        return True
    mid = median(ratios)
    return sum(abs(q - mid) < 0.05 for q in ratios) >= 0.8 * len(ratios)


def trace_glyphs(doc: pymupdf.Document, pages, basefont: str) -> dict[int, int]:
    """Unicode -> glyph id as actually drawn with ``basefont`` on ``pages``."""
    def plain(name):  # "X Regular" in the file is reported as "X" when drawn
        return re.sub(r"[ ,-]?Regular$", "", name).replace(" ", "")

    votes: dict[int, Counter] = defaultdict(Counter)
    pymupdf.TOOLS.set_subset_fontnames(True)  # tell subsets of one font apart
    try:
        for pno in pages:
            for t in doc[pno].get_texttrace():
                if plain(t["font"]) != plain(basefont):
                    continue
                chars = t["chars"]
                for i, (cp, gid, *_rest) in enumerate(chars):
                    ligature = i + 1 < len(chars) and chars[i + 1][1] < 0
                    if gid > 0 and cp not in (0, 0xFFFD) and cp >= 32 and not ligature:
                        votes[cp][gid] += 1
    finally:
        pymupdf.TOOLS.set_subset_fontnames(False)
    return {cp: c.most_common(1)[0][0] for cp, c in votes.items()}


def embedded_source(doc: pymupdf.Document, pno: int, xref: int, basefont: str,
                    text: str) -> GlyphSource | None:
    """Glyphs of the embedded font ``xref``; other pages are only searched when
    page ``pno`` does not show every character of ``text``."""
    from fontTools.agl import UV2AGL
    from fontTools.cffLib import CFFFontSet
    from fontTools.ttLib import TTFont

    type3 = doc.xref_get_key(xref, "Subtype")[1] == "/Type3"
    _, ext, _, buf = doc.extract_font(xref)
    if not type3 and (not buf or ext not in ("ttf", "otf", "cff", "cid", "pfa", "pfb")):
        return None
    gids = trace_glyphs(doc, [pno], basefont)
    if any(ord(c) not in gids for c in text if not c.isspace()):
        others = [p for p in range(doc.page_count)
                  if p != pno and any(f[0] == xref for f in doc.get_page_fonts(p))]
        for cp, gid in trace_glyphs(doc, others[:MAX_TRACE_PAGES], basefont).items():
            gids.setdefault(cp, gid)
    if not gids:
        return None

    if type3:  # glyph ids are character codes
        shapes = oldfonts.type3_glyphs(doc, xref)
        return GlyphSource(shapes, {cp: g for cp, g in gids.items() if g in shapes}, 1000, cubic=True)

    if buf[:2] in (b"%!", b"\x80\x01"):
        gs, order, upem, slant = oldfonts.type1_glyphs(buf)
        names = {cp: order[g] for cp, g in gids.items() if g < len(order)}
        for cp in names:  # the standard glyph name, if present, is certain
            std = UV2AGL.get(cp)
            if std in order:
                names[cp] = std
        return GlyphSource(gs, names, upem, cubic=True, slant=slant)

    if buf[:4] in (b"\0\1\0\0", b"OTTO", b"true"):
        tt = TTFont(io.BytesIO(buf))
        order, gs = tt.getGlyphOrder(), tt.getGlyphSet()
        names = {cp: order[g] for cp, g in gids.items() if g < len(order)}
        return GlyphSource(gs, names, tt["head"].unitsPerEm, cubic="CFF " in tt)

    cff = CFFFontSet()
    cff.decompile(io.BytesIO(buf), None)
    top = cff[0]
    gs = _CFFGlyphs(top)
    if hasattr(top, "ROS"):  # bare CID-keyed CFF: glyph ids are CIDs
        names = {cp: f"cid{g:05d}" for cp, g in gids.items()}
    else:
        order = top.charset
        names = {cp: order[g] for cp, g in gids.items() if g < len(order)}
    names = {cp: n for cp, n in names.items() if n in gs}
    matrix = top.rawDict.get("FontMatrix") or [1, 0, 0, 1, 0, 0]
    return GlyphSource(gs, names, _cff_upem(top), cubic=True, slant=matrix[2] / (matrix[0] or 1))


def _cff_upem(top) -> float:
    """Units per em; CID-keyed fonts may define it per sub-font instead of on top."""
    scale = top.rawDict["FontMatrix"][0] if "FontMatrix" in top.rawDict else None
    if hasattr(top, "ROS") and len(top.FDArray):
        sub = top.FDArray[0].rawDict.get("FontMatrix")
        if sub:
            scale = sub[0] * (scale if scale is not None else 1.0)
    return 1 / scale if scale and 1e-5 < scale < 0.1 else 1000


@lru_cache(maxsize=64)
def _donor(filename: str, weight: int) -> GlyphSource | None:
    from fontTools.ttLib import TTFont
    path = WIN_FONTS / filename
    if not path.exists():
        return None
    try:
        tt = TTFont(str(path), lazy=True, fontNumber=0)
        loc = None
        if "fvar" in tt:
            ax = next((a for a in tt["fvar"].axes if a.axisTag == "wght"), None)
            if ax:
                loc = {"wght": max(ax.minValue, min(ax.maxValue, weight))}
        gs = tt.getGlyphSet(location=loc)
        label = tt["name"].getBestFamilyName() or filename
        return GlyphSource(gs, tt.getBestCmap(), tt["head"].unitsPerEm, label, "CFF " in tt)
    except Exception:
        return None


# look-alike fonts read from their files on demand; only one thread may do so at a time
_files = threading.RLock()


def warm_up() -> None:
    """Load the look-alike fonts ahead of time, so the first edit does not wait."""
    for f in SANS_DONORS + SERIF_DONORS:
        for w in (VF_WEIGHTS if f.endswith("*") else (400,)):
            with _files:
                d = _donor(f.rstrip("*"), w)
                for c in "가A1" if d else "":
                    if d.has(ord(c)):
                        d.get(ord(c))
            time.sleep(0.02)  # let the window respond in between


def donors(serif: bool | None) -> list[GlyphSource]:
    files = {True: SERIF_DONORS, False: SANS_DONORS, None: SANS_DONORS + SERIF_DONORS}[serif]
    out = []
    for f in files:
        for w in (VF_WEIGHTS if f.endswith("*") else (400,)):
            out.append(_donor(f.rstrip("*"), w))
    return [d for d in out if d]


# ---------------------------------------------------------------- borrowing
def _kind(cp: int) -> str:
    if 0xAC00 <= cp <= 0xD7A3:
        return "hangul"
    c = chr(cp)
    if c.isdigit():
        return "digit"
    if c.isalpha():
        return "upper" if c.isupper() else "lower"
    return "other"


def _shared(base: GlyphSource, donor: GlyphSource, kinds) -> list[int]:
    out = []
    for cp in sorted(base.map):
        if _kind(cp) in kinds and donor.has(cp) and base.get(cp)[2] and donor.get(cp)[2]:
            out.append(cp)
            if len(out) == 24:  # plenty to compare by
                break
    return out


def _references(base: GlyphSource, donor: GlyphSource, kind: str) -> list[int]:
    """Characters to judge similarity by: the same kind if possible."""
    for kinds in ((kind,), ("digit", "upper", "lower"), ("hangul",), ("other",)):
        if kind == "hangul" and kinds == ("digit", "upper", "lower"):
            continue
        cps = _shared(base, donor, kinds)
        if len(cps) >= 2:
            return cps[:24]
    return _shared(base, donor, ("hangul", "digit", "upper", "lower", "other"))[:24]


def _fit(base: GlyphSource, donor: GlyphSource, kind: str, cps: list[int]):
    """(scale, advance change) that gives ``donor`` the proportions of ``base``."""
    def height(src, cp):
        b = src.get(cp)[2]
        return b[3] - b[1]
    ratios = [height(base, cp) / height(donor, cp) for cp in cps
              if height(donor, cp) > 0.2 and height(base, cp) > 0.2]
    scale = max(0.8, min(1.25, median(ratios))) if ratios else 1.0
    same = [cp for cp in cps if _kind(cp) == kind]
    shift = median(base.get(cp)[1] - donor.get(cp)[1] * scale for cp in same) if same else 0.0
    return scale, shift


def _picture(src: GlyphSource, cps, scale: float = 1.0) -> bytes:
    """The characters rendered side by side, each aligned at its own left edge."""
    px = 40
    part = copy(src)
    part.map = {cp: src.map[cp] for cp in cps}
    font = build_font(part, "", "x", 400, False)[0]
    doc = pymupdf.open()
    page = doc.new_page(width=len(cps) * px * 1.5, height=px * 1.5)
    tw = pymupdf.TextWriter(page.rect)
    for i, cp in enumerate(cps):
        left = src.get(cp)[2][0] * scale * px
        tw.append((i * px * 1.5 + 4 - left, px * 1.15), chr(cp), font=font, fontsize=px * scale)
    tw.write_text(page)
    data = page.get_pixmap(colorspace=pymupdf.csGRAY).samples
    doc.close()
    return data


def rank_donors(base: GlyphSource, kind: str, serif: bool | None):
    """Donor fonts as (difference, scale, advance change, font), most similar first.
    Glyph pictures are compared, so stroke weight and serifs both count."""
    key = (base.key, frozenset(base.map), kind, serif)
    if base.key and key in _ranks:
        return _ranks[key]
    ranked, pictures = [], {}
    for d in donors(serif):
        cps = _references(base, d, kind)
        if not cps:
            ranked.append((9.0, 1.0, 0.0, d))
            continue
        scale, shift = _fit(base, d, kind, cps)
        sample = tuple(cps[:: max(1, len(cps) // 8)][:8])
        if sample not in pictures:
            pictures[sample] = _picture(base, sample)
        a, b = pictures[sample], _picture(d, sample, scale)
        ink = sum(255 - v for v in a) or 1
        err = sum(abs(x - y) for x, y in zip(a, b)) / ink
        # total ink = stroke weight, which the eye notices first
        err += abs(sum(255 - v for v in b) / ink - 1)
        ranked.append((err, scale, shift, d))
    ranked.sort(key=lambda t: t[0])
    if base.key:
        _ranks[key] = ranked
    return ranked


_ranks: dict[tuple, list] = {}


def _ascii_name(name: str) -> str:
    """Font names must survive as ASCII in a PDF: romanize the common Korean parts."""
    for ko, en in (("명조", "Myeongjo"), ("고딕", "Gothic"), ("바탕", "Batang"), ("돋움", "Dotum"),
                   ("굴림", "Gulim"), ("궁서", "Gungsuh"), ("맑은", "Malgun"), ("나눔", "Nanum"),
                   ("함초롬", "HCR"), ("휴먼", "Human"), ("견", "Gyeon"), ("중", "Jung"), ("신", "Sin"),
                   ("체", "Che")):
        name = name.replace(ko, en)
    return re.sub(r"[^!-~ ]", lambda m: f"{ord(m[0]):X}", name)


def _one_at_a_time(fn):
    @wraps(fn)
    def locked(*args, **kwargs):
        with _files:
            return fn(*args, **kwargs)
    return locked


@_one_at_a_time
def build_font(base: GlyphSource | None, text: str, name: str, weight: int, serif: bool | None,
               italic: bool = False, kin: tuple[GlyphSource, float, float] | None = None) -> tuple[pymupdf.Font, str, list[str]] | None:
    """Font with every character of ``base`` plus those of ``text``.

    Returns (font, borrowed characters, names of the fonts they came from), or
    None if some character is in no font at all. ``kin`` (see ``as_kin``) is asked first.
    """
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.cu2quPen import Cu2QuPen
    from fontTools.pens.transformPen import TransformPen
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    # PDFs store widths in 1/1000 em: with widths on that grid long lines do not drift
    upem, grid = 4000, 4
    glyphs, metrics, cmap, order = {}, {}, {}, [".notdef"]

    def add(cp, src, scale=1.0, shift=0.0, slant=0.0):
        rec, adv, _ = src.get(cp)
        k = scale * upem / src.upem
        tt = TTGlyphPen(None)
        pen = Cu2QuPen(tt, max_err=upem / 2000, reverse_direction=True) if src.cubic else tt
        rec.replay(TransformPen(pen, (k, 0, slant * k, k, shift / 2 * upem, 0)))
        gname = f"u{cp:05X}"
        order.append(gname)
        glyphs[gname] = tt.glyph()
        metrics[gname] = max(0, round((adv * scale + shift) * upem / grid) * grid)
        cmap[cp] = gname

    for cp in sorted(base.map) if base else ():
        add(cp, base)
    missing = [cp for cp in dict.fromkeys(ord(c) for c in text if not c.isspace()) if cp not in cmap]
    used: list[str] = []
    alien = []  # what even the complete font does not have
    if missing:
        ranked: dict[str, list] = {}
        for cp in missing:
            if kin is not None and kin[0].has(cp):
                add(cp, kin[0], 1.0, kin[1])
                continue
            alien.append(cp)
            kind = _kind(cp)
            if kind not in ranked:
                if base is not None:
                    ranked[kind] = rank_donors(base, kind, serif)
                else:  # nothing to compare with: go by the weight in the name
                    first = _donor("NotoSerifKR-VF.ttf" if serif else "NotoSansKR-VF.ttf", weight)
                    ranked[kind] = [(0.0, 1.0, 0.0, d) for d in [first, *donors(serif)] if d]
            hit = next((t for t in ranked[kind] if t[3].has(cp)), None)
            if hit is None:  # symbols that no font of this style has
                hit = next(((0.0, 1.0, 0.0, d) for d in donors(None) if d.has(cp)), None)
            if hit is None:
                return None
            _, scale, shift, d = hit
            add(cp, d, scale, shift, 0.2 if italic else 0.0)
            if d.label not in used:
                used.append(d.label)
    glyphs[".notdef"] = TTGlyphPen(None).glyph()
    metrics[".notdef"] = upem // 2
    for cp in (0x20, 0xA0):
        if cp not in cmap:
            order.append(f"u{cp:05X}")
            glyphs[order[-1]] = TTGlyphPen(None).glyph()
            metrics[order[-1]] = metrics.get("u00020", upem // 4)
            cmap[cp] = order[-1]

    fb = FontBuilder(upem, isTTF=True)
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap(cmap)
    fb.setupGlyf(glyphs)
    glyf = fb.font["glyf"]
    fb.setupHorizontalMetrics({g: (metrics[g], getattr(glyf[g], "xMin", 0) or 0) for g in order})
    fb.setupHorizontalHeader(ascent=round(0.95 * upem), descent=-round(0.25 * upem))
    # a tag of its own keeps it apart from the original font of the same name in the PDF
    tag = hashlib.md5(repr((name, order, sorted(metrics.items()))).encode()).digest()
    name = "".join(chr(65 + b % 26) for b in tag[:6]) + "+" + _ascii_name(name)
    family, _, style = name.partition("-")
    bold = weight >= 600
    fb.setupNameTable({"familyName": family, "styleName": style or "Regular",
                       "fullName": name, "psName": re.sub(r"[^!-~]", "", name) or "Font"})
    fb.setupOS2(sTypoAscender=round(0.95 * upem), sTypoDescender=-round(0.25 * upem),
                usWeightClass=weight, fsSelection=(0x20 if bold else 0) | (0x01 if italic else 0) or 0x40)
    fb.setupPost()
    fb.font["head"].macStyle = (1 if bold else 0) | (2 if italic else 0)
    out = io.BytesIO()
    fb.save(out)
    return pymupdf.Font(fontbuffer=out.getvalue()), "".join(map(chr, alien)), used
