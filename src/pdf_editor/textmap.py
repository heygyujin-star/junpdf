"""Give fonts that do not say which characters their glyphs are a ToUnicode table.

Some programs write text as bare glyph numbers. It looks right, but copying, searching
and editing give garbage. If the same font is installed, the characters are found by
comparing the outlines of the glyphs."""

from __future__ import annotations

import io
import re

import pymupdf

from . import fonts

MAX_PAGES = 500


def _value(doc: pymupdf.Document, xref: int, key: str) -> str:
    kind, val = doc.xref_get_key(xref, key)
    if kind == "null":
        return ""
    return doc.xref_object(int(val.split()[0]), compressed=True) if kind == "xref" else val


def _characters(tt) -> dict[str, int]:
    """Glyph name -> character; the plainest one if a glyph stands for several."""
    cmap = tt.getBestCmap() if "cmap" in tt else None
    if not cmap and "cmap" in tt:  # symbol fonts
        cmap = next((t.cmap for t in tt["cmap"].tables if (t.platformID, t.platEncID) == (3, 0)), None)
    out: dict[str, int] = {}
    for cp in sorted(cmap or (), reverse=True):
        out[cmap[cp]] = cp
    return out


def _shape(tt, name: str):
    """Something equal for equal glyphs; None for blank ones."""
    g = tt["glyf"][name]
    if g.isComposite():
        g.recalcBounds(tt["glyf"])
        points, ends, _ = g.getCoordinates(tt["glyf"])
    elif g.numberOfContours <= 0:
        return None
    else:
        points, ends = g.coordinates, g.endPtsOfContours
    return tuple(ends), tuple(points)


def _by_outline(sub, full, chars: dict[str, int]) -> dict[int, int]:
    """Glyph number in ``sub`` -> character, from the glyphs of the complete font."""
    order, names = sub.getGlyphOrder(), full.getGlyphOrder()
    table = sub["glyf"]
    used = [i for i, n in enumerate(order) if table[n].numberOfContours]
    if not used or sub["head"].unitsPerEm != full["head"].unitsPerEm:
        return {}
    sample = used[:: max(1, len(used) // 16)][:16]
    same = sum(i < len(names) and _shape(sub, order[i]) == _shape(full, names[i]) for i in sample)
    if same >= 0.8 * len(sample):  # the numbers of the full font were kept
        return {i: chars[names[i]] for i in range(min(len(order), len(names)))
                if names[i] in chars and (order[i] in sub["hmtx"].metrics)
                and (table[order[i]].numberOfContours or chars[names[i]] in (0x20, 0xA0, 0x3000))}
    # numbered anew: look the outlines up by their boxes first
    def box(tt, n):
        g = tt["glyf"][n]
        return g.numberOfContours, g.xMin, g.yMin, g.xMax, g.yMax

    wanted: dict[tuple, list[int]] = {}
    for i in used:
        wanted.setdefault(box(sub, order[i]), []).append(i)
    out: dict[int, int] = {}
    for n in names:
        if n not in chars or not full["glyf"][n].numberOfContours:
            continue
        for i in wanted.get(box(full, n), ()):
            if i not in out and _shape(sub, order[i]) == _shape(full, n):
                out[i] = chars[n]
    return out if len(out) >= 0.6 * len(used) else {}


def _table(pairs: dict[int, int]) -> bytes:
    rows = [f"<{c:04X}> <{chr(u).encode('utf-16-be').hex().upper()}>" for c, u in sorted(pairs.items())]
    parts = [f"{len(rows[i:i + 100])} beginbfchar\n" + "\n".join(rows[i:i + 100]) + "\nendbfchar\n"
             for i in range(0, len(rows), 100)]
    return ("/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
            "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
            "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n" + "".join(parts)
            + "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend").encode()


def _find(doc: pymupdf.Document, xref: int, basefont: str) -> dict[int, int]:
    from fontTools.ttLib import TTFont
    buf = doc.extract_font(xref)[3]
    if not buf or buf[:4] not in (b"\0\1\0\0", b"true"):
        return {}
    sub = TTFont(io.BytesIO(buf), lazy=True)
    if "glyf" not in sub:
        return {}
    # the table in the font may only be a stub (Latin letters for a Korean font), so the
    # installed font is believed first
    glyphs: dict[int, int] = {}
    _, bold, italic = fonts.split_style(basefont)
    face = fonts.find_system_face(basefont, bold, italic)
    if face is not None:
        full = TTFont(face.path, fontNumber=face.index, lazy=True)
        if "glyf" in full:
            glyphs = _by_outline(sub, full, _characters(full))
    if not glyphs:
        chars = _characters(sub)
        glyphs = {i: chars[n] for i, n in enumerate(sub.getGlyphOrder()) if n in chars}
    # the text holds CIDs, which may be numbered apart from the glyphs
    m = re.search(r"(\d+) 0 R", _value(doc, xref, "DescendantFonts"))
    kind, val = doc.xref_get_key(int(m[1]), "CIDToGIDMap") if m else ("null", "")
    if kind == "xref":
        table = doc.xref_stream(int(val.split()[0])) or b""
        return {c: glyphs[g] for c in range(len(table) // 2)
                if (g := table[2 * c] << 8 | table[2 * c + 1]) in glyphs}
    return glyphs


def repair(doc: pymupdf.Document) -> int:
    """Add the missing tables. Has to run before the pages are used. Returns their number."""
    done, seen = 0, set()
    for pno in range(min(doc.page_count, MAX_PAGES)):
        for xref, _, kind, basefont, _, encoding, *_ in doc.get_page_fonts(pno, full=True):
            if xref in seen:
                continue
            seen.add(xref)
            if (kind != "Type0" or not encoding.startswith("Identity")
                    or doc.xref_get_key(xref, "ToUnicode")[0] != "null"):
                continue
            try:
                pairs = _find(doc, xref, basefont)
                if pairs:
                    new = doc.get_new_xref()
                    doc.update_object(new, "<<>>")
                    doc.update_stream(new, _table(pairs))
                    doc.xref_set_key(xref, "ToUnicode", f"{new} 0 R")
                    done += 1
            except Exception:  # noqa: BLE001 - a broken font: the text stays as it was
                continue
    return done
