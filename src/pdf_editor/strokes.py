"""Simulated bold: text that is filled *and* outlined (``2 Tr`` with a line width).

Word and HWP write bold this way when a font has no bold face. Two things need help:
finding out how thick the outline is, and keeping it when MuPDF rewrites a page for a
redaction (its filter drops line widths that are only used by text).
"""

from __future__ import annotations

import re

import pymupdf

GS_PREFIX = "PdfEdLW"
_TOKEN = re.compile(
    rb"%[^\r\n]*|/[^\s()<>\[\]{}/%]*|<<|>>|<[^>]*>|[\[\]{}]|[^\s()<>\[\]{}/%]+|\(")
_STROKED = re.compile(rb"[1256]\s+Tr\b")


def _tokens(data: bytes):
    """(token, end offset); strings and inline images are skipped as a whole."""
    i, n = 0, len(data)
    while True:
        m = _TOKEN.search(data, i)
        if not m:
            return
        tok, i = m[0], m.end()
        if tok == b"(":
            depth = 1
            while i < n and depth:
                c = data[i]
                if c == 0x5C:
                    i += 1
                elif c == 0x28:
                    depth += 1
                elif c == 0x29:
                    depth -= 1
                i += 1
            tok = b"()"
        elif tok == b"ID":
            e = re.compile(rb"\sEI(?=\s|$)").search(data, i)
            i = e.end() if e else n
            tok = b"EI"
        yield tok, i


def _num(t: bytes) -> float:
    try:
        return float(t)
    except ValueError:
        return 0.0


def page_has_stroked_text(page: pymupdf.Page) -> bool:
    return bool(_STROKED.search(page.read_contents())) or bool(page.get_xobjects())


def outline_ratios(page: pymupdf.Page) -> dict[float, float]:
    """Line width as written -> outline thickness relative to the font size."""
    widths = _saved_widths(page)
    found: dict[float, float] = {}
    stack, args = [], []
    tr, lw, tf, tm = 0, 1.0, 1.0, 1.0
    for tok, _ in _tokens(page.read_contents()):
        if tok[:1] in b"+-.0123456789/" or tok in (b"()", b"[", b"]") or tok[:1] == b"<":
            args.append(tok)
            continue
        if tok == b"q":
            stack.append((tr, lw, tf))
        elif tok == b"Q" and stack:
            tr, lw, tf = stack.pop()
        elif tok == b"BT":
            tm = 1.0
        elif tok == b"Tr" and args:
            tr = int(_num(args[-1]))
        elif tok == b"w" and args:
            lw = _num(args[-1])
        elif tok == b"gs" and args:
            lw = widths.get(args[-1][1:].decode("latin-1"), lw)
        elif tok == b"Tf" and args:
            tf = abs(_num(args[-1])) or 1.0
        elif tok == b"Tm" and len(args) >= 6:
            a, b, c, d = map(_num, args[-6:-2])
            tm = abs(a * d - b * c) ** 0.5 or 1.0
        elif tok in (b"Tj", b"TJ", b"'", b'"') and tr in (1, 2, 5, 6):
            found.setdefault(round(lw, 3), lw / (tf * tm))
        args = []
    return found


def _saved_widths(page: pymupdf.Page) -> dict[str, float]:
    doc, out = page.parent, {}
    kind, val = doc.xref_get_key(page.xref, "Resources/ExtGState")
    if kind == "xref":
        val = doc.xref_object(int(val.split()[0]), compressed=True)
    for name, lw in re.findall(rf"/({GS_PREFIX}\d+)\s*<<\s*/LW\s+([\d.]+)", val or ""):
        out[name] = float(lw)
    return out


def protect_line_widths(page: pymupdf.Page) -> None:
    """Repeat each ``x w`` as a graphics state dictionary, which the filter keeps."""
    data = page.read_contents()
    if not _STROKED.search(data):
        return
    doc = page.parent
    names = {round(w, 5): n for n, w in _saved_widths(page).items()}
    out, last, prev, new = [], 0, b"", {}
    for tok, end in _tokens(data):
        if tok == b"w":
            w = round(_num(prev), 5)
            if w not in names:
                names[w] = new[w] = f"{GS_PREFIX}{len(names)}"
            out += [data[last:end], f" /{names[w]} gs".encode()]
            last = end
        prev = tok
    if not out:
        return
    out.append(data[last:])
    # resources may be inherited or shared: give the page its own entries
    res = doc.xref_get_key(page.xref, "Resources")
    if res[0] == "null":
        page.wrap_contents()
        res = doc.xref_get_key(page.xref, "Resources")
    owner, path = page.xref, "Resources/ExtGState"
    if res[0] == "xref":
        owner, path = int(res[1].split()[0]), "ExtGState"
    ext = doc.xref_get_key(owner, path)
    if ext[0] == "xref":
        owner, path = int(ext[1].split()[0]), ""
    for w, name in new.items():
        doc.xref_set_key(owner, f"{path}/{name}" if path else name, f"<</LW {w:g}>>")
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, b"".join(out))
    page.set_contents(xref)


def char_outlines(page: pymupdf.Page) -> dict[tuple, tuple[float, bool]]:
    """(x, y, char) of outlined characters -> (thickness / font size, outline only)."""
    if not page_has_stroked_text(page):
        return {}
    filled, stroked = set(), {}
    ratios = None
    for t in page.get_texttrace():
        if t["type"] not in (0, 1):
            continue
        for cp, _gid, origin, *_ in t["chars"]:
            key = (round(origin[0], 1), round(origin[1], 1), cp)
            if t["type"] == 0:
                filled.add(key)
            else:
                if ratios is None:
                    ratios = outline_ratios(page)
                lw = t["linewidth"] or 0.0
                ratio = ratios.get(round(lw, 3), lw / (t["size"] or 1))
                stroked[key] = ratio if 0 < ratio < 0.15 else 0.0286
    return {k: (v, k not in filled) for k, v in stroked.items()}


def char_slants(page: pymupdf.Page) -> dict[tuple, tuple[float, float]]:
    """(x, y) of characters drawn with a skewed matrix (simulated italic)
    -> (slant, real width of the glyph without the skew)."""
    out = {}
    text = page.get_textpage()  # has to live as long as its blocks are used
    for block in text.this:
        if block.m_internal.type != pymupdf.mupdf.FZ_STEXT_BLOCK_TEXT:
            continue
        for line in block:
            for ch in line:
                c = ch.m_internal
                ul, ll, lr = c.quad.ul, c.quad.ll, c.quad.lr
                ax, ay = lr.x - ll.x, lr.y - ll.y        # along the baseline
                ux, uy = ul.x - ll.x, ul.y - ll.y        # up the glyph
                width = (ax * ax + ay * ay) ** 0.5
                height = abs(ax * uy - ay * ux) / width if width else 0
                if not height:
                    continue
                slant = (ax * ux + ay * uy) / width / height
                if 0.05 < abs(slant) < 1:
                    out[(round(c.origin.x, 2), round(c.origin.y, 2))] = (slant, width)
    return out


def char_widths(page: pymupdf.Page) -> dict[tuple, float]:
    """(x, y, char) -> font size along the line. It differs from the height of the letters
    where they are condensed or widened."""
    return {(round(o[0], 1), round(o[1], 1), cp): t["size"]
            for t in page.get_texttrace() for cp, _gid, o, *_ in t["chars"]}


def char_opacity(page: pymupdf.Page) -> dict[tuple, float]:
    """(x, y, char) of see-through characters -> opacity; 0 for text that is not drawn, as
    over the picture of a scanned page."""
    if not _has_opacity(page):
        return {}
    out = {}
    for t in page.get_texttrace():
        seen = 0.0 if t["type"] == 3 else t["opacity"]
        for cp, _gid, origin, *_ in t["chars"]:
            key = (round(origin[0], 1), round(origin[1], 1), cp)
            out[key] = max(seen, out.get(key, 0.0))
    return {k: v for k, v in out.items() if v < 0.995}


def printed_inks(page: pymupdf.Page) -> dict[tuple[int, int, int], tuple]:
    """Colours set as CMYK or gray in the page: how they look (RGB, 0 to 255) -> what was
    written, so that text can be written again with the same ink."""
    codes = [page.read_contents() or b""]
    codes += [page.parent.xref_stream(x[0]) or b"" for x in page.get_xobjects()]
    num = rb"([\d.]+)\s+"
    out: dict[tuple[int, int, int], tuple] = {(0, 0, 0): (0.0,)}  # what a page starts with
    for code in codes:
        for found, space in ((re.findall(rb"(?<![\d.])" + num * 4 + rb"k\b", code), pymupdf.csCMYK),
                             (re.findall(rb"(?<![\d.])" + num + rb"g\b", code), pymupdf.csGRAY)):
            for ink in dict.fromkeys(found):
                try:
                    values = tuple(min(1.0, float(v)) for v in (ink if isinstance(ink, tuple) else (ink,)))
                except ValueError:
                    continue
                dot = pymupdf.Pixmap(space, pymupdf.IRect(0, 0, 1, 1), False)
                dot.set_pixel(0, 0, tuple(round(255 * v) for v in values))
                seen = tuple(pymupdf.Pixmap(pymupdf.csRGB, dot).samples[:3])
                if len(values) == 4 or seen not in out:
                    out[seen] = values
    return out


def _has_opacity(page: pymupdf.Page) -> bool:
    if page.get_xobjects() or re.search(rb"\b3\s+Tr\b", page.read_contents() or b""):
        return True
    doc = page.parent
    kind, val = doc.xref_get_key(page.xref, "Resources/ExtGState")
    if kind == "null":  # inherited from the page tree, or none
        return doc.xref_get_key(page.xref, "Resources")[0] == "null"
    if kind == "xref":
        val = doc.xref_object(int(val.split()[0]), compressed=True)
    states = [val, *(doc.xref_object(int(x), compressed=True) for x in re.findall(r"(\d+) 0 R", val))]
    return any(float(v) < 0.995 for s in states for v in re.findall(r"/ca\s+([\d.]+)", s))
