"""The text of a page in the order it is read, whatever order it was written in.

An edit writes its text at the end of the page. MuPDF gives text in the order it was
written, so a word changed in the middle of a line comes last, and what runs across it is
neither found nor copied. Here such pieces go back to where they stand on the page."""

from __future__ import annotations

import re
import unicodedata
from itertools import accumulate

import pymupdf

LIMIT = 1000  # lines of a page up to which misplaced lines are looked for
_PLAIN = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2010": "-", "\u2011": "-",
                        "\u2013": "-", "\u2014": "-", "\u2212": "-", "\u00ad": "-"})


class _Piece:
    """Characters that stand together. Places are measured along and across the writing."""

    __slots__ = ("line", "part", "items", "start", "end", "base", "size", "dir")

    def __init__(self, line: int, part: int, items: list, direction):
        self.line, self.part, self.items, self.dir = line, part, items, direction
        self.start, self.base = _place(items[0][1], direction)
        self.end = max(_place(ch, direction)[0] + _width(ch, direction) for _, ch in items)
        self.size = max(s["size"] for s, _ in items)

    def open_end(self) -> bool:
        return self.items[-1][1]["c"].isspace()

    def open_start(self) -> bool:
        return self.items[0][1]["c"].isspace()


def _place(ch: dict, d) -> tuple[float, float]:
    x, y = ch["origin"]
    return x * d[0] + y * d[1], y * d[0] - x * d[1]


def _width(ch: dict, d) -> float:
    x0, y0, x1, y1 = ch["bbox"]
    return x1 - x0 if abs(d[0]) > abs(d[1]) else y1 - y0


def _same_dir(a, b) -> bool:
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) < 0.02


def _level(a, b) -> bool:
    """On one line of writing?"""
    return _same_dir(a.dir, b.dir) and abs(a.base - b.base) < 0.2 * min(a.size, b.size)


def _joins(a: _Piece, b: _Piece) -> bool:
    """Does ``b`` go on where ``a`` ends? With a space between them it may stand farther off,
    as in justified text."""
    size, gap = max(a.size, b.size), b.start - a.end
    return -0.25 * size < gap < (1.0 if a.open_end() or b.open_start() else 0.5) * size


def _pieces(n: int, line: dict) -> list[_Piece]:
    """The line, cut where the writing has a gap."""
    d, out, now, end = line["dir"], [], [], None
    for span in line["spans"]:
        for ch in span["chars"]:
            if ch.get("synthetic"):  # a space MuPDF made up for a gap
                continue
            at = _place(ch, d)[0]
            if now and at - end > 0.1 * span["size"]:
                out.append(now)
                now = []
            now.append((span, ch))
            end = at + _width(ch, d)
    if now:
        out.append(now)
    return [_Piece(n, k, items, d) for k, items in enumerate(out)]


def _blank(a: _Piece, b: _Piece) -> tuple[dict, dict]:
    """A space for the gap between two pieces."""
    span, last = a.items[-1]
    dx, dy = a.dir
    x0, y0, x1, y1 = last["bbox"]
    gap = max(0.0, b.start - a.end)
    if abs(dx) > abs(dy):
        left, right = sorted((x1 if dx > 0 else x0, (x1 if dx > 0 else x0) + gap * dx))
        box, origin = (left, y0, right, y1), (x1 if dx > 0 else x0, last["origin"][1])
    else:
        top, bottom = sorted((y1 if dy > 0 else y0, (y1 if dy > 0 else y0) + gap * dy))
        box, origin = (x0, top, x1, bottom), (last["origin"][0], y1 if dy > 0 else y0)
    return span, {"c": " ", "origin": origin, "bbox": box, "synthetic": True}


def _line_of(pieces: list[_Piece]) -> dict:
    spans: list[dict] = []
    box = pymupdf.Rect()

    def put(span, ch):
        if spans and spans[-1]["of"] is span:
            spans[-1]["chars"].append(ch)
        else:
            spans.append({**span, "chars": [ch], "of": span})
    for k, p in enumerate(pieces):
        if k and p.start - pieces[k - 1].end > 0.15 * p.size and not (pieces[k - 1].open_end() or p.open_start()):
            put(*_blank(pieces[k - 1], p))
        for span, ch in p.items:
            put(span, ch)
            box |= pymupdf.Rect(ch["bbox"])
    return {"dir": pieces[0].dir, "spans": spans, "bbox": tuple(box)}


def _put_together(lines: list[dict]) -> list[dict]:
    """The lines, with pieces of one line that were written apart as one again."""
    cut = [_pieces(n, line) for n, line in enumerate(lines)]
    every = sorted((p for ps in cut for p in ps if abs(p.dir[0]) > 0.99 or abs(p.dir[1]) > 0.99),
                   key=lambda p: (round(p.dir[0]), round(p.dir[1]), p.base))
    group: dict[int, set[int]] = {}  # lines that belong together
    chains: dict[int, list[_Piece]] = {}
    i = 0
    while i < len(every):
        j = i + 1
        while j < len(every) and _level(every[j - 1], every[j]):
            j += 1
        row = sorted(every[i:j], key=lambda p: p.start)
        i = j
        if len({p.line for p in row}) < 2:
            continue
        for a, b in zip(row, row[1:]):
            if a.line != b.line and _level(a, b) and _joins(a, b):
                both = group.get(a.line, {a.line}) | group.get(b.line, {b.line})
                for n in both:
                    group[n] = both
        for n in {min(group[p.line]) for p in row if p.line in group}:
            mine = [p for p in row if p.line in group[n]]
            # the same words drawn twice for a bold look are left as they are
            if (sum(len(cut[k]) for k in group[n]) == len(mine)
                    and all(b.start - a.end > -0.25 * max(a.size, b.size) for a, b in zip(mine, mine[1:]))):
                chains[n] = mine
    if not chains:
        return lines
    gone = {n for first in chains for n in group[first]}
    return [_line_of(chains[n]) if n in chains else line for n, line in enumerate(lines)
            if n in chains or n not in gone]


class _Spot:
    """Where a line stands."""

    __slots__ = ("line", "start", "end", "base", "size", "dir")

    def __init__(self, line: dict):
        self.line, self.dir = line, line["dir"]
        chars = [ch for s in line["spans"] for ch in s["chars"]]
        self.start, self.base = _place(chars[0], self.dir)
        self.end = _place(chars[-1], self.dir)[0] + _width(chars[-1], self.dir)
        self.size = max(s["size"] for s in line["spans"])

    def under(self, other: _Spot) -> bool:
        return _same_dir(self.dir, other.dir) and self.base - other.base > 0.5 * min(self.size, other.size)

    def beside(self, other: _Spot) -> bool:
        return min(self.end, other.end) - max(self.start, other.start) > 0


def _in_order(lines: list[dict]) -> list[dict]:
    """Lines that were written later than what stands below them go back up, if there is one
    place where they fit between two lines that follow each other."""
    if len(lines) > LIMIT:
        return lines
    out: list[_Spot] = []
    for s in map(_Spot, lines):
        if not out or not out[-1].under(s):  # goes on downwards, as it should
            out.append(s)
            continue
        for k, below in enumerate(out):
            if below.under(s) and below.beside(s) and (k == 0 or s.under(out[k - 1])):
                out.insert(k, s)
                break
        else:
            out.append(s)
    return [s.line for s in out]


def lines(page: pymupdf.Page, flags: int = pymupdf.TEXT_PRESERVE_WHITESPACE) -> list[dict]:
    """The lines of the page as in "rawdict", in reading order."""
    found = [line for block in page.get_text("rawdict", flags=flags)["blocks"] for line in block.get("lines", ())
             if any(s["chars"] for s in line["spans"])]
    found = [{**line, "spans": [s for s in line["spans"] if s["chars"]]} for line in found]
    return _in_order(_put_together(found)) if _out_of_order(page) else found


# ---------------------------------------------------------------------- finding
def needle_pattern(needle: str) -> tuple[re.Pattern, set[int]]:
    """The pattern, and after how many letters the needle has a space."""
    words = plain(needle).split()
    if not words:
        raise ValueError("찾을 글자를 입력하세요.")
    # Korean text breaks lines within words, so a line break may be anywhere
    pattern = re.compile(r"\s+".join(r"(?:-?\n)?".join(map(re.escape, w)) for w in words), re.IGNORECASE)
    return pattern, set(accumulate(map(len, words)))


def plain(text: str) -> str:
    return unicodedata.normalize("NFC", text).translate(_PLAIN)


def _continues(above: tuple, below: tuple, at_space: bool) -> bool:
    """Can text run on from one line into the other? Not into the next table cell."""
    (_, d, span, ch), (_, d2, _, ch2) = above, below
    if abs(d[0] - d2[0]) + abs(d[1] - d2[1]) > .02:
        return False
    x, y = ch2["origin"][0] - ch["origin"][0], ch2["origin"][1] - ch["origin"][1]
    down = y * d[0] - x * d[1]
    size = span["size"]
    return (at_space and abs(down) < size * .5) or size * .5 <= down < size * 2.6


def find(page: pymupdf.Page, pattern: re.Pattern, breaks: set[int]) -> list[list[list[tuple]]]:
    """Every hit as its parts, one for each line, of (line number, direction, span, character)."""
    text, letters = [], []
    for no, line in enumerate(lines(page)):
        for span in line["spans"]:
            for ch in span["chars"]:
                c = plain(ch["c"])
                text.append(c)
                letters += [(no, line["dir"], span, ch)] * len(c)
        text.append("\n")
        letters.append(None)
    whole = "".join(text)
    hits, pos = [], 0
    while m := pattern.search(whole, pos):
        parts: list[list[tuple]] = []
        last, n, fits = None, 0, True
        for at in range(m.start(), m.end()):
            entry = letters[at]
            if entry is None or entry[3]["c"].isspace():
                continue
            if last and last[0] != entry[0]:
                if not _continues(last, entry, n in breaks):
                    fits = False
                    break
                parts.append([])
            elif not last:
                parts.append([])
            parts[-1].append(entry)
            last = entry
            n += not (whole[at] == "-" and at + 1 < m.end() and letters[at + 1] is None)
        if not fits:
            pos = m.start() + 1
            continue
        pos = m.end()
        hits.append(parts)
    return hits


def _out_of_order(page: pymupdf.Page) -> bool:
    """Whether the text may have to be put in order. Quick, as most pages are fine."""
    rows, last = [], None
    for block in page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)["blocks"]:
        for line in block.get("lines", ()):
            if not line["spans"]:
                continue
            d, size = line["dir"], max(s["size"] for s in line["spans"])
            x, y = line["spans"][0]["origin"]
            x0, y0, x1, y1 = line["bbox"]
            wide = x1 - x0 if abs(d[0]) > abs(d[1]) else y1 - y0
            start, base = x * d[0] + y * d[1], y * d[0] - x * d[1]
            if last and _same_dir(last[0], d) and last[1] - base > 0.5 * size:
                return True
            last = (d, base)
            rows.append((round(d[0], 1), round(d[1], 1), base, start, start + wide, size))
    rows.sort()
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            if b[:2] != a[:2] or b[2] - a[2] > 0.2 * a[5]:
                break
            if min(a[4], b[4]) - max(a[3], b[3]) > -max(a[5], b[5]):
                return True
    return False


def _letters(text: str) -> str:
    return "".join(plain(text).replace("-", "").split()).casefold()


def search(page: pymupdf.Page, needle: str) -> list[pymupdf.Rect]:
    """The places of ``needle``, any case; one for each line it runs over.

    (MuPDF's own search points to wrong places on some pages of Hancom and Word files.)"""
    if not needle.strip():
        return []
    # most pages can be left out without looking at every character
    want, have = _letters(needle), _letters(page.get_text("text", flags=pymupdf.TEXT_PRESERVE_WHITESPACE))
    if not set(want) <= set(have) or want not in have and not _out_of_order(page):
        return []
    out = []
    for parts in find(page, *needle_pattern(needle)):
        for part in parts:
            r = pymupdf.Rect(part[0][3]["bbox"])
            for entry in part[1:]:
                r |= pymupdf.Rect(entry[3]["bbox"])
            out.append(r)
    return out


def words(page: pymupdf.Page) -> list[tuple[pymupdf.Rect, str]]:
    """The words of the page with their places."""
    if not _out_of_order(page):
        return [(pymupdf.Rect(w[:4]), w[4]) for w in page.get_text("words")]
    out = []
    for line in lines(page, pymupdf.TEXTFLAGS_WORDS):
        box, text = None, ""
        for ch in [c for s in line["spans"] for c in s["chars"]] + [None]:
            if ch is None or ch["c"].isspace():
                if text:
                    out.append((box, text))
                box, text = None, ""
            else:
                r = pymupdf.Rect(ch["bbox"])
                box, text = r if box is None else box | r, text + ch["c"]
    return out
