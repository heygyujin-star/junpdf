"""Glyph outlines of Type3 fonts (glyphs are little PDF drawings) and Type1 fonts."""

from __future__ import annotations

import os
import re
import tempfile

import pymupdf

from .strokes import _num, _tokens


class _Drawing:
    """A recorded outline that behaves like a fontTools glyph."""

    def __init__(self, ops, width):
        self.ops, self.width = ops, width

    def draw(self, pen):
        for name, pts in self.ops:
            getattr(pen, name)(*pts)


def _mul(m, n):
    """m applied first, then n."""
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D,
            e * A + f * C + E, e * B + f * D + F)


def _outline(stream: bytes, matrix) -> _Drawing | None:
    """Filled paths of a Type3 glyph procedure; None if it draws in any other way
    (strokes, bitmaps, nested text), because then the outline would be wrong."""
    ctm, stack, args = matrix, [], []
    done, path = [], []
    width, cur, is_open = None, (0.0, 0.0), False

    def pt(x, y):
        a, b, c, d, e, f = ctm
        return (a * x + c * y + e, b * x + d * y + f)

    def close():
        nonlocal is_open
        if is_open:
            path.append(("closePath", ()))
        is_open = False

    for tok, _ in _tokens(stream):
        if re.fullmatch(rb"[-+]?[\d.]+(?:[eE][-+]?\d+)?", tok):
            args.append(_num(tok))
            continue
        if tok in (b"d0", b"d1") and len(args) >= 2:
            width = args[0] * matrix[0]
        elif tok == b"q":
            stack.append(ctm)
        elif tok == b"Q" and stack:
            ctm = stack.pop()
        elif tok == b"cm" and len(args) >= 6:
            ctm = _mul(args[-6:], ctm)
        elif tok == b"m" and len(args) >= 2:
            close()
            cur = tuple(args[-2:])
            path.append(("moveTo", (pt(*cur),)))
            is_open = True
        elif tok == b"l" and len(args) >= 2 and is_open:
            cur = tuple(args[-2:])
            path.append(("lineTo", (pt(*cur),)))
        elif tok in (b"c", b"v", b"y") and is_open:
            p = [tuple(args[i:i + 2]) for i in range(0, len(args) - 1, 2)]
            p = {b"c": p, b"v": [cur, *p], b"y": [*p, p[-1]]}[tok] if p else p
            if len(p) != 3:
                return None
            cur = p[-1]
            path.append(("curveTo", tuple(pt(*q) for q in p)))
        elif tok == b"re" and len(args) >= 4:
            close()
            x, y, w, h = args[-4:]
            corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
            path.append(("moveTo", (pt(*corners[0]),)))
            path += [("lineTo", (pt(*q),)) for q in corners[1:]]
            path.append(("closePath", ()))
        elif tok == b"h":
            close()
        elif tok in (b"f", b"F", b"f*"):
            close()
            done += path
            path = []
        elif tok in (b"n",):
            path, is_open = [], False
        elif tok in (b"S", b"s", b"B", b"B*", b"b", b"b*", b"Do", b"EI", b"Tj", b"TJ", b"sh"):
            return None
        args = []
    return _Drawing(done, width) if width is not None else None


def type3_glyphs(doc: pymupdf.Document, xref: int) -> dict[int, _Drawing]:
    """Character code -> outline, in units of 1/1000 em."""
    def value(key):
        kind, val = doc.xref_get_key(xref, key)
        return doc.xref_object(int(val.split()[0]), compressed=True) if kind == "xref" else val

    nums = [float(v) for v in re.findall(r"-?[\d.]+", value("FontMatrix"))]
    if len(nums) != 6 or not nums[0]:
        return {}
    matrix = tuple(v * 1000 for v in nums)
    procs = {n: int(x) for n, x in re.findall(r"/([^\s/<>\[\]()]+)\s+(\d+) 0 R", value("CharProcs"))}
    encoding = value("Encoding")
    diffs = re.search(r"/Differences\s*\[(.*?)\]", encoding, re.S)
    out, code = {}, 0
    for tok in re.findall(r"/[^\s/<>\[\]()]+|\d+", diffs[1] if diffs else ""):
        if tok[0] != "/":
            code = int(tok)
            continue
        if tok[1:] in procs:
            glyph = _outline(doc.xref_stream(procs[tok[1:]]) or b"", matrix)
            if glyph is not None:
                out[code] = glyph
        code += 1
    return out


def type1_glyphs(buf: bytes) -> tuple[dict, list[str], float, float]:
    """(glyph set, names in glyph id order, units per em, slant) of a Type1 font program."""
    from fontTools.t1Lib import T1Font
    fd, path = tempfile.mkstemp(suffix=".pfb" if buf[:1] == b"\x80" else ".pfa")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(buf)
        font = T1Font(path)
        font.parse()
    finally:
        os.remove(path)
    order = list(font["CharStrings"])
    if ".notdef" in order:  # FreeType moves .notdef to glyph 0 by swapping
        i = order.index(".notdef")
        order[0], order[i] = order[i], order[0]
    matrix = font.font.get("FontMatrix") or [0.001, 0, 0, 0.001, 0, 0]
    return font.getGlyphSet(), order, 1 / matrix[0], matrix[2] / matrix[0]
