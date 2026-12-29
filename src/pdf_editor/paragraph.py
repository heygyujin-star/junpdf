"""Text as it was set: which side a line is aligned to, and paragraphs of several lines.

A PDF only knows letters at places. To change a text as the program that made it would have,
the lines that belong together, their edges, line spacing and way of breaking are read from
the places. Everything is measured in the coordinates of ``PdfDocument._level``, in which the
text runs to the right.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from statistics import median

import pymupdf

MARKER = re.compile(r"\s*(제\s*\d+\s*[조장절항관]|\d{1,3}[.)](?!\d)|\(\d{1,3}\)|[①-⑳㉠-㉻]|[가-하][.)]\s"
                    r"|[-–•·▪■□○●◦※*▶►☐☑✓]\s|[ivxIVX]{1,4}[.)]\s|[A-Za-z][.)]\s|[^\s.,:][^.,:]{0,14}:\s)")  # "1.", "-", "계약 금액: "
NOT_FIRST = set(".,)]}」』】〉》!?:;%…、。’”")  # never start a line
NOT_LAST = set("([{「『【〈《‘“")


@dataclass
class Row:
    """Pieces of text side by side without a wide gap."""
    spans: list                       # as on the page
    chars: list                       # (character, span, start, end), from left to right
    y: float
    size: float

    @property
    def text(self) -> str:
        return "".join(c[0] for c in self.chars)

    @property
    def seen(self) -> list:
        """The characters without the spaces at the ends."""
        a, b = 0, len(self.chars)
        while a < b and self.chars[a][0].isspace():
            a += 1
        while b > a and self.chars[b - 1][0].isspace():
            b -= 1
        return self.chars[a:b]

    @property
    def x0(self) -> float:
        return self.seen[0][2]

    @property
    def x1(self) -> float:
        return self.seen[-1][3]

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def box(self) -> pymupdf.Rect:
        return pymupdf.Rect(self.x0, self.y - 0.85 * self.size, self.x1, self.y + 0.2 * self.size)


@dataclass
class Paragraph:
    lines: list[Row]
    text: str
    at: list[tuple[int, int] | None]  # for each character of ``text``: (line, number in it), None for a joint
    left: float
    first: float                      # where the first line starts
    right: float                      # where lines have to end
    leading: float
    justified: bool
    by_letter: bool                   # lines break within words
    turn: pymupdf.Matrix
    cell: pymupdf.Rect | None = None
    now: pymupdf.Rect | None = None   # on the page, after ``rewrite``

    @property
    def bbox(self) -> pymupdf.Rect:
        """On the page."""
        out = pymupdf.Rect(self.lines[0].spans[0].bbox)
        for row in self.lines:
            for s in row.spans:
                out |= s.bbox
        return out


    def start_of(self, span) -> int:
        """Where in ``text`` the text of ``span`` starts."""
        for i, spot in enumerate(self.at):
            if spot and self.lines[spot[0]].chars[spot[1]][1].origin == span.origin:
                return i
        return 0


def rows(pdf, spans: list, ref) -> list[Row]:
    """The lines of the text running in the direction of ``ref``, from the top."""
    turn = pdf._level(ref)
    if turn is None:
        return []
    parts = []
    for s in spans:
        if s.is_hidden or abs(s.dir[0] - ref.dir[0]) > 0.001 or abs(s.dir[1] - ref.dir[1]) > 0.001:
            continue
        chars = []
        for c in s.chars:
            x = (pymupdf.Point(c["origin"]) * turn).x
            box = (pymupdf.Rect(c["bbox"]) * turn).normalize()
            chars.append((c["c"], s, x, max(x, box.x1)))
        if chars and s.text.strip():
            parts.append(((s.origin * turn).y, chars, s))
    # large text first: superscripts join the line they stand at
    lines: list[list] = []
    for y, chars, s in sorted(parts, key=lambda p: -p[2].size):
        for line in lines:
            big = line[1]
            if abs(y - line[0]) < (0.6 if s.size < 0.8 * big else 0.25) * big and any(
                    chars[0][2] < p[-1][3] + 1.5 * big and chars[-1][3] > p[0][2] - 1.5 * big for p in line[2]):
                line[2].append(chars)
                break
        else:
            lines.append([y, s.size, [chars]])
    out = []
    for y, size, pieces in lines:
        pieces.sort(key=lambda p: p[0][2])
        run: list = []
        for p in [*pieces, None]:
            if p is not None and (not run or p[0][2] - run[-1][3] < 1.0 * size):
                run += p
                continue
            if any(not c[0].isspace() for c in run):
                out.append(Row(list({id(c[1]): c[1] for c in run}.values()), run, y,
                               max(c[1].size for c in run)))
            run = list(p or [])
    return sorted(out, key=lambda r: (r.y, r.x0))


def _cell_finder(page: pymupdf.Page, turn: pymupdf.Matrix):
    """Function from a box to the cell of a table it is in, or None."""
    from . import tables  # imports the module this one belongs to

    back = ~page.rotation_matrix * turn
    cells = [(c * back).normalize() for t in tables.tables(page) for c in tables.cells(t)]

    def find(box):
        mid = (box.tl + box.br) / 2
        held = [c for c in cells if c.contains(mid)]
        return min(held, key=lambda c: c.width * c.height, default=None)
    return find


def _row_of(all_rows: list[Row], span) -> Row | None:
    """The line ``span`` (or the text it is a part of) stands in."""
    at = pymupdf.Point(span.chars[0]["origin"]) if span.chars else span.origin
    for r in all_rows:
        for s in r.spans:
            if s.font == span.font and any(abs(pymupdf.Point(c["origin"]) - at) < 0.1 for c in s.chars):
                return r
    return None


def alignment(pdf, pno: int, span, there: list | None = None) -> str:
    """"left", "center" or "right": the side at which the line of ``span`` is held, judged by
    the cell it is in and by the lines above and below."""
    from . import tables

    all_rows = rows(pdf, pdf.spans(pno) if there is None else there, span)
    me = _row_of(all_rows, span)
    if me is None:
        return "left"
    page = pdf.doc[pno]
    cell_of = _cell_finder(page, pdf._level(span))
    cell = cell_of(me.box)
    near, size = Counter(), me.size

    def compare(r):
        if abs(r.width - me.width) > 1:  # of the same width: agrees with everything
            near["left"] += abs(r.x0 - me.x0) < 0.6
            near["right"] += abs(r.x1 - me.x1) < 0.6
            near["center"] += abs(r.x0 + r.x1 - me.x0 - me.x1) < 1.2

    if cell is not None and cell.width < 0.98 * page.rect.width:
        for r in all_rows:
            if r is not me:
                c = cell_of(r.box)
                if c is not None and abs(c.x0 - cell.x0) < 1 and abs(c.x1 - cell.x1) < 1:
                    compare(r)
        a, b = me.x0 - cell.x0, cell.x1 - me.x1
        if near["left"] > max(near["right"], near["center"]) and a < 1.5 * size:
            return "left"
        if abs(a - b) <= max(1.0, 0.12 * size):
            return "center"
        if b < a and b < size and (a > 1.5 * size or near["right"]):
            return "right"
        return "left"

    others = [r for r in all_rows if r is not me and cell_of(r.box) is None]
    for r in others:
        if abs(r.y - me.y) < 8 * 2 * size and r.x0 < me.x1 and r.x1 > me.x0:
            compare(r)
    if near["left"]:
        return "left"
    starts = Counter(round(r.x0) for r in others)
    left = min((x for x, n in starts.items() if n > 1), default=min(starts, default=me.x0))
    right = max((r.x1 for r in others), default=me.x1)
    area = (page.rect * ~page.rotation_matrix * pdf._level(span)).normalize()
    middle = (me.x0 + me.x1) / 2
    for t in tables.tables(page):  # a heading over a table
        r = (t.rect * ~page.rotation_matrix * pdf._level(span)).normalize()
        if r.width > me.width + 2 * size and abs(middle - (r.x0 + r.x1) / 2) < 1.5 and near["left"] < 2:
            return "center"
    if me.x0 > left + 1.5 * size or not others:
        if (abs(middle - (area.x0 + area.x1) / 2) < 1.5 and me.x0 - area.x0 > 3 * size
                or others and abs(middle - (left + right) / 2) < 1.5 or near["center"] > 1):
            return "center"
        if near["right"] > 1 or others and me.x0 > left + 3 * size and (
                abs(me.x1 - right) < 1.5 or abs((area.x1 - me.x1) - (left - area.x0)) < 1.5):
            return "right"
    return "left"


def _first_word(row: Row) -> float:
    seen = row.seen
    end = next((i for i, c in enumerate(seen) if c[0].isspace()), len(seen))
    return seen[end - 1][3] - seen[0][2]


def find(pdf, pno: int, span) -> Paragraph | None:
    """The paragraph ``span`` is in: at least two lines set as one text, or None."""
    turn = pdf._level(span)
    if turn is None or span.is_hidden:
        return None
    page = pdf.doc[pno]
    all_rows = rows(pdf, pdf.spans(pno), span)
    me = _row_of(all_rows, span)
    if me is None:
        return None
    cell_of = _cell_finder(page, turn)
    cell = cell_of(me.box)

    def same_cell(r):
        c = cell_of(r.box)
        return c is cell or c is not None and cell is not None and c == cell

    size = me.size
    column = [r for r in all_rows if same_cell(r) and r.x0 < me.x1 + size and r.x1 > me.x0 - size]
    left = min(r.x0 for r in column if r.x0 > me.x0 - 4 * size)
    wide = [r for r in column if abs(r.size - size) < 0.1 * size]
    edge = max(r.x1 for r in wide)
    area = (page.rect * ~page.rotation_matrix * turn).normalize()
    room = (cell.x1 - (left - cell.x0) if cell is not None else area.x1 - (left - area.x0)) - left
    held = sum(abs(r.x1 - edge) < 0.7 for r in wide) > 1  # justified text shows the edge

    def full(r, below):
        """``r`` ended because the next word did not fit."""
        if r.x1 + 0.2 * size + _first_word(below) < edge - 0.5:
            return False
        if held and abs(r.x1 - edge) < 0.7 and r.width > 0.4 * room:
            return True
        return r.width > 0.6 * room and (r.width > 0.9 * room or r.seen[-1][0] not in ".:;。")

    def neighbour(r, step, leading):
        """The next line down (1) or up (-1) in the same column, if it is near enough."""
        near = [q for q in column if q is not r and 0.8 * size < step * (q.y - r.y) < 2.6 * size]
        if not near:
            return None
        q = min(near, key=lambda q: abs(q.y - r.y))
        beside = [o for o in column if o is not q and abs(o.y - q.y) < 0.3 * size]
        if beside or abs(q.size - size) > 0.1 * size or leading and abs(abs(q.y - r.y) - leading) > 0.08 * leading:
            return None
        return q

    if any(o is not me and abs(o.y - me.y) < 0.3 * size for o in column):
        return None
    lines, leading = [me], 0.0
    body = None  # where the lines after the first one start
    while not MARKER.match(lines[0].text):
        q = neighbour(lines[0], -1, leading)
        if q is None or not full(q, lines[0]):
            break
        if abs(q.x0 - lines[0].x0) > 0.15 * size:  # an indented or hanging first line
            if body is None:
                after = neighbour(lines[0], 1, abs(lines[0].y - q.y))
                if after is not None and abs(after.x0 - lines[0].x0) > 0.15 * size:
                    break  # the line itself is the first one
            if abs(q.x0 - lines[0].x0) > 5 * size:
                break
            body = body if body is not None else lines[0].x0
            leading = leading or lines[0].y - q.y
            lines.insert(0, q)
            break
        body = lines[0].x0
        leading = leading or lines[0].y - q.y
        lines.insert(0, q)
    while True:
        q = neighbour(lines[-1], 1, leading)
        if q is None or MARKER.match(q.text) or not full(lines[-1], q):
            break
        if body is None and abs(q.x0 - lines[0].x0) > 5 * size or body is not None and abs(q.x0 - body) > 0.15 * size:
            break
        body = q.x0
        leading = leading or q.y - lines[-1].y
        lines.append(q)
    if len(lines) < 2:
        return None

    # where lines have to end: beyond the longest one, before what did not fit any more
    longest = max(r.x1 for r in lines)
    most = min(max(r.x1, r.x1 + 0.25 * size + _first_word(q)) for r, q in zip(lines, lines[1:]))
    ends = [r.x1 for r in lines[:-1]]
    aligned = max(ends) - min(ends) < 0.7
    right = longest
    if not (aligned and len(ends) > 1):
        hopes = [edge, left + room]
        right = max([h for h in hopes if longest - 0.1 <= h <= most], default=longest)
    justified = aligned and (len(ends) > 1 or held and abs(ends[0] - edge) < 0.7)

    spaced = [r.chars[-1][0].isspace() for r in lines[:-1]]
    by_letter = False
    if not all(spaced):
        def hangul(c):
            return "가" <= c <= "힣"
        inside = [hangul(r.seen[-1][0]) and hangul(q.seen[0][0])
                  for r, q, s in zip(lines, lines[1:], spaced) if not s]
        by_letter = any(inside) and (any(spaced) or _tight(lines))
    text, at = [], []
    for k, r in enumerate(lines):
        first = len(r.chars) - len("".join(c[0] for c in r.chars).lstrip()) if k else 0
        for i, c in enumerate(r.chars[first:], first):
            text.append(" " if c[0].isspace() else c[0])
            at.append((k, i))
        if k < len(lines) - 1 and not spaced[k] and not by_letter:
            text.append(" ")
            at.append(None)
    while text and text[-1] == " ":
        text.pop()
        at.pop()
    return Paragraph(lines, "".join(text), at, body, lines[0].x0, right, leading, justified, by_letter, turn, cell)


def _tight(lines: list[Row]) -> bool:
    """The spaces are hardly stretched: only text broken within words fills its lines so well."""
    def space(r):
        got = [b[2] - a[2] for a, b in zip(r.seen, r.seen[1:]) if a[0].isspace()]
        return median(got) if got else None
    usual, widths = space(lines[-1]), [space(r) for r in lines[:-1]]
    if usual is None or None in widths:
        return False
    return all((w - usual) * sum(c[0].isspace() for c in r.seen) < 1.1 * r.size for w, r in zip(widths, lines))


# ---------------------------------------------------------------------- new text
@dataclass
class _Letter:
    c: str
    span: object                      # whose look it has
    old: tuple[int, int] | None       # where it was: (line, number)
    rise: float = 0.0                 # above the line: superscripts
    marks: tuple = ()                 # numbers of the lines drawn under or through it
    width: float = 0.0


@dataclass
class _Line:
    letters: list = field(default_factory=list)
    kept: int | None = None           # it is this line of the old text
    hard: bool = False                # ends at a line break of the author


def _letters(p: Paragraph, new: str, marks: list) -> list[_Letter]:
    """The characters of ``new``; what was there before keeps its look, what is new takes
    that of the text it replaces or follows."""
    def old(i):
        spot = p.at[i]
        if spot is None:
            return _Letter(" ", old(i - 1).span, None)
        k, n = spot
        c, span, x0, x1 = p.lines[k].chars[n]
        y = (pymupdf.Point(span.origin) * p.turn).y
        mid = (x0 + x1) / 2
        return _Letter(c, span, spot, p.lines[k].y - y if abs(p.lines[k].y - y) > 0.05 else 0.0,
                       tuple(m for m, (line, r) in enumerate(marks) if line == k and r.x0 <= mid <= r.x1))

    out = []
    for what, a0, a1, b0, b1 in SequenceMatcher(None, p.text, new, autojunk=False).get_opcodes():
        if what == "equal":
            out += [old(i) for i in range(a0, a1)]
            continue
        like = old(min(a0, len(p.text) - 1) if what == "replace" else max(0, a0 - 1))
        if what == "insert" and like.rise and a0 < len(p.text):  # not behind a footnote mark
            like = old(a0)
        out += [replace(like, c=c, old=None) for c in new[b0:b1]]
    return out


def _may_break(a: _Letter, b: _Letter, by_letter: bool) -> bool:
    if a.c.isspace():
        return True
    if b.c in NOT_FIRST or a.c in NOT_LAST or b.c.isspace():
        return False
    wide = ord(a.c) > 0x2E80, ord(b.c) > 0x2E80
    return by_letter and any(wide)


def _break(p: Paragraph, letters: list[_Letter], exact: bool) -> list[_Line]:
    """Set ``letters`` into lines. ``exact``: only the text changed, so lines whose text is as
    before stay as they are, whatever the measuring says."""
    lines, i, n = [], 0, len(letters)
    starts = {}
    for k, r in enumerate(p.lines):
        first = next(a[1] for a in p.at if a and a[0] == k)
        starts[k, first] = (k, [(k, j) for j in range(first, len(r.chars))])
    while i < n:
        known = starts.get(letters[i].old) if exact else None
        if known:
            k, all_of_it = known
            if k == len(p.lines) - 1:
                all_of_it = [s for s in all_of_it if s in set(filter(None, p.at))]
            j = i + len(all_of_it)
            same = [q.old for q in letters[i:j]] == all_of_it
            joint = j < n and letters[j].old is None and letters[j].c == " "  # not in the PDF
            word = j + joint
            if same and k < len(p.lines) - 1:  # and the next word is still the one that did not fit
                following = _word(p, k + 1)
                same = word < n and [q.old for q in letters[word:word + len(following)]] == following
            elif same:
                same = j == n or letters[j].c == "\n"
            if same:
                hard = word < n and letters[word].c == "\n"
                lines.append(_Line(letters[i:j], k, hard))
                i = word + hard
                continue
        room = p.right - (p.first if not lines else p.left) + 0.005 * p.lines[0].size
        x, j, stop = 0.0, i, None
        while j < n and letters[j].c != "\n":
            x += letters[j].width
            if x > room and not letters[j].c.isspace():
                break
            if j + 1 < n and _may_break(letters[j], letters[j + 1], p.by_letter):
                stop = j + 1
            j += 1
        else:
            lines.append(_Line(letters[i:j], None, True))
            i = j + 1
            continue
        stop = stop if stop is not None and stop > i else max(j, i + 1)
        lines.append(_Line(letters[i:stop]))
        i = stop
        while i < n and letters[i].c == " ":
            i += 1
    return lines


def _word(p: Paragraph, k: int) -> list[tuple[int, int]]:
    """The places of the characters of the first word of a line (one letter if words break)."""
    out = []
    for spot in p.at:
        if spot and spot[0] == k:
            if p.lines[k].chars[spot[1]][0].isspace():
                break
            out.append(spot)
            if p.by_letter:
                break
    return out


def _look(s) -> tuple:
    return (s.font, round(s.size, 2), s.color, s.flags, round(s.outline, 4), s.outline_only, round(s.slant, 3),
            round(s.opacity, 2), round(s.condensed, 2))


def space_widths(found):
    """From (character before, character after, width) of spaces: a function that tells how wide
    a space between two characters is, or None. Word sets those between Hangul and digits
    wider than the others."""
    exact: dict[tuple, list[float]] = {}
    for a, b, w in found:
        exact.setdefault((ord(a) > 0x2E80, ord(b) > 0x2E80), []).append(w)
    if not exact:
        return None
    usual = median(w for some in exact.values() for w in some)
    middle = {k: median(v) for k, v in exact.items()}
    return lambda a, b: middle.get((ord(a) > 0x2E80, ord(b) > 0x2E80), usual)


def _spaces(p: Paragraph) -> dict:
    """``space_widths`` for each font, by the font size, where they are not stretched."""
    found: dict[str, list[tuple]] = {}
    for r in p.lines[-1:] if p.justified else p.lines:
        for before, a, b in zip(r.seen, r.seen[1:], r.seen[2:]):
            if a[0].isspace():
                found.setdefault(a[1].font, []).append((before[0], b[0], (b[2] - a[2]) / a[1].size))
    return {f: space_widths(w) for f, w in found.items()}


def rewrite(pdf, pno: int, p: Paragraph, new: str, size=None, color=None, family=None, bold=None,
            italic=None, look=None) -> str:
    """Set the paragraph anew with the text ``new`` (line breaks in it are kept): only the lines
    that change are touched. The look arguments are those of ``PdfDocument.replace_span``."""
    from .document import Look

    new = re.sub(r"[ \t]*\r?\n", "\n", new).rstrip()
    if not new.strip():
        spans = [s for r in p.lines for s in r.spans]
        with pdf.one_step():
            for s in sorted(spans, key=lambda s: -(s.origin.x * s.dir[0] + s.origin.y * s.dir[1])):
                pdf.replace_span(pno, s, "")
        return "문단을 지웠습니다."
    look = look or Look()
    plain = look == Look() and all(v is None for v in (size, color, family, bold, italic))
    if plain and new == p.text:
        return "바뀐 글자가 없습니다."
    page = pdf.doc[pno]
    drawings = page.get_drawings()
    marks = [(k, *found) for k, r in enumerate(p.lines) for found in pdf._text_lines(page, r.spans[0], r.spans, drawings)]
    letters = _letters(p, new, [(m[0], m[1]) for m in marks])

    # one font for all the text of a look
    groups: dict[tuple, list[_Letter]] = {}
    for q in letters:
        groups.setdefault(_look(q.span), []).append(q)
    styles, notes, base = {}, {}, p.lines[0].size
    for key, some in groups.items():
        spans = {id(s): s for r in p.lines for s in r.spans if _look(s) == key}
        like = max(spans.values(), key=lambda s: len(s.text.strip()))
        text = "".join(dict.fromkeys(q.c for q in some if not q.c.isspace())) or like.text
        want_bold = like.is_bold if bold is None else bold
        want_italic = like.is_italic if italic is None else italic
        if family:
            choice = pdf.manual_font(text, family, want_bold, want_italic)
        elif (want_bold, want_italic) != (like.is_bold, like.is_italic):
            choice = pdf.restyled_font(pno, like, text, want_bold, want_italic)
        else:
            choice = pdf.pick_font(pno, like, text)
        notes[choice.label] = None
        # smaller parts (superscripts) keep their proportion
        points = like.size if size is None else size * (like.size / base if like.size < 0.8 * base else 1)
        scale, spacing = pdf._style_for(choice, like, points)
        outline, only, slant = choice.style or (like.outline, like.outline_only, like.slant)
        font = choice.font
        if look.weight:
            left = outline + look.weight
            outline = max(0.0, left)
            if left < 0:
                from . import glyphfont
                font = glyphfont.reweighted(font, text, left) or font
        styles[key] = (font, points, like.ink_for(color), scale * look.stretch,
                       spacing * look.stretch + look.spacing, outline, only,
                       slant if look.slant is None else look.slant,
                       like.opacity if look.opacity is None else look.opacity, color or like.color)
    usual = {} if family else _spaces(p)
    for i, q in enumerate(letters):
        font, points, _, scale, spacing, *_ = styles[_look(q.span)]
        if q.c.isspace() and q.span.font in usual:
            around = letters[max(0, i - 1)].c, letters[min(len(letters) - 1, i + 1)].c
            q.width = usual[q.span.font](*around) * points * look.stretch + look.spacing
        else:
            q.width = font.text_length(" " if q.c.isspace() else q.c, fontsize=points) * scale + spacing
    if plain:  # letters that stay beside each other keep their exact distance
        for q, after in zip(letters, letters[1:]):
            if q.old and after.old == (q.old[0], q.old[1] + 1) and not (p.justified and q.c.isspace()):
                row = p.lines[q.old[0]].chars
                step = row[after.old[1]][2] - row[q.old[1]][2]
                if abs(step - q.width) < 0.08 * q.span.size:
                    q.width = step

    lines = _break(p, letters, plain)
    leading = p.leading * (size / base if size else 1)
    ys = [p.lines[0].y + k * leading for k in range(len(lines))]
    if not size:
        for k in range(min(len(lines), len(p.lines))):
            ys[k] = p.lines[k].y
        for k in range(len(p.lines), len(lines)):
            ys[k] = p.lines[-1].y + (k - len(p.lines) + 1) * leading
    stay = {k for k, line in enumerate(lines) if line.kept == k}

    # place the letters of the lines that change
    todo = []
    for k, line in enumerate(lines):
        if k in stay:
            continue
        body = line.letters
        while body and body[-1].c.isspace():
            body = body[:-1]
        if not body:
            continue
        x = p.first if k == 0 or lines[k - 1].hard and p.first > p.left else p.left
        if line.kept is not None:  # moved as it is
            old = p.lines[line.kept]
            xs = [old.chars[q.old[1]][2] for q in body]
            shift = x - xs[0] if (k == 0) != (line.kept == 0) else 0.0
            at = [v + shift for v in xs] + [old.chars[body[-1].old[1]][3] + shift]
        else:
            at, add = [x], [0.0] * len(body)
            if p.justified and k < len(lines) - 1 and not line.hard:
                slack = p.right - x - sum(q.width for q in body)
                gaps = [i for i, q in enumerate(body) if q.c.isspace()] or list(range(len(body) - 1))
                for i in gaps:
                    add[i] = slack / len(gaps)
            for q, more in zip(body, add):
                at.append(at[-1] + q.width + more)
        if len(line.letters) > len(body):  # the space at which the line was broken stays in the text
            body = line.letters[:len(body) + 1]
            at.append(at[-1] + body[-1].width)
        todo.append((ys[k], body, at))

    grown = ys[-1] - p.lines[-1].y
    with pdf.one_step():
        warning = _make_room(pdf, pno, p, grown) if abs(grown) > 0.1 else ""
        page = pdf.doc[pno]
        gone = [s for k, r in enumerate(p.lines) if k not in stay for s in r.spans]
        if gone:
            pdf._remove_text(page, gone)
        back, direction = ~p.turn, p.lines[0].spans[0].dir
        rules = [((r * back).normalize(), d, thick, None) for k, r, d, thick in marks if k not in stay]
        wanted: dict[tuple, list] = {}
        for y, body, at in todo:
            i = 0
            while i < len(body):
                j, key = i, (_look(body[i].span), body[i].rise)
                while j < len(body) and (_look(body[j].span), body[j].rise) == key:
                    j += 1
                font, points, ink, scale, _, outline, only, slant, opacity, rgb = styles[key[0]]
                text = "".join(" " if q.c.isspace() else q.c for q in body[i:j])
                if text.strip():
                    start = pymupdf.Point(at[i], y - key[1]) * back
                    pdf._write(page, start, text, font, points, ink, direction, scale, 0.0,
                               [v - at[i] for v in at[i:j]], outline, only, slant, opacity)
                    if look.underline or look.strike:
                        pdf._add_rules(page, replace(body[i].span, origin=start, opacity=opacity), points, rgb,
                                       at[j] - at[i], look)
                i = j
            for i, q in enumerate(body):
                for m in q.marks if i < len(body) - 1 or not q.c.isspace() else ():
                    old, r, d, thick = marks[m]
                    down = r.y0 - p.lines[old].y
                    runs = wanted.setdefault((round(y, 1), round(down, 1), str(d.get("color") or d.get("fill"))), [])
                    if runs and runs[-1][0] == i - 1:
                        runs[-1][0], runs[-1][1].x1 = i, at[i + 1]
                    else:
                        runs.append([i, pymupdf.Rect(at[i], y + down, at[i + 1], y + down + r.height), (r, d, thick)])
        for runs in wanted.values():
            for _, new_rect, (r, d, thick) in runs:
                rules.append(((r * back).normalize(), d, thick, (new_rect * back).normalize()))
        pdf._redraw_lines(page, rules)
    tall = p.lines[0].size
    p.now = (pymupdf.Rect(min(p.left, p.first), ys[0] - tall, max([p.right, *(at[-1] for _, _, at in todo)]),
                          ys[-1] + 0.3 * tall) * back).normalize()
    note = " / ".join(notes)
    return f"문단 {len(lines)}줄 · {note}" + (f" · ⚠ {warning}" if warning else "")


def _make_room(pdf, pno: int, p: Paragraph, by: float) -> str:
    """Move what stands below the paragraph by ``by``, down to the first wide gap, as the
    program that made the page would. Returns a warning if that is not possible."""
    if p.cell is not None:
        return ("글이 칸보다 길어졌습니다. 표의 선을 끌어 줄 높이를 늘려 주세요."
                if p.lines[-1].y + by + 0.2 * p.lines[-1].size > p.cell.y1 else "")
    from . import pictures, tables

    page = pdf.doc[pno]
    if page.rotation or p.lines[0].spans[0].dir[0] < 0.999:
        return "아래 내용은 옮기지 않았으니 겹치는지 확인해 주세요." if by > 0 else ""
    bottom = p.lines[-1].y
    x0, x1 = min(p.left, p.first), p.right
    all_tables = tables.tables(page)
    held = lambda r: any(t.holds(r) for t in all_tables)  # noqa: E731
    things = [(pymupdf.Rect(s.bbox), "text", s) for s in pdf.spans(pno) if not held(s.bbox)]
    lines = [r for r, kind, _ in things]
    things += [(pymupdf.Rect(t.rect), "table", t) for t in all_tables]
    things += [(pymupdf.Rect(m.shown), "picture", m) for m in pictures.pictures(pdf.doc, pno)
               if not any(t.holds_picture(m.shown) for t in all_tables)]
    below = sorted((t for t in things if t[0].y1 > bottom + 0.4 * p.leading and t[0].y0 > bottom - 0.2 * p.leading),
                   key=lambda t: t[0].y0)
    moving, end = [], bottom + 0.2 * p.lines[-1].size
    absorbed = False
    for box, kind, thing in below:
        if box.y0 - end > 2.5 * p.leading + max(0.0, by):  # a new part of the page, or its foot
            absorbed = True
            break
        moving.append((box, kind, thing))
        end = max(end, box.y1)
    if not moving:
        return "" if bottom + by < page.rect.height - 1.5 * p.leading else "문단이 종이 아래쪽까지 길어졌습니다."
    warn = "아래 내용은 옮기지 못했으니 겹치는지 확인해 주세요." if by > 0 else ""
    if any(b.x0 > x1 + 1 or b.x1 < x0 - 1 for b, *_ in moving) or not absorbed and end + by > page.rect.height - 25:
        return warn  # another column beside it, or no room on the page
    area = pymupdf.Rect(0, bottom + 0.5 * p.leading, page.rect.width, end + 1)
    for d in page.get_drawings():  # other lines and boxes would be left behind
        r = pymupdf.Rect(d["rect"])
        if (r + (-0.1, -0.1, 0.1, 0.1)).intersects(area) and not any((t.rect + (-2, -2, 2, 2)).contains(r) for t in all_tables) \
                and not any(r.height < 2 and b.x0 - 2 < r.x0 and r.x1 < b.x1 + 2 and b.y0 < r.y0 < b.y1 + 2 for b in lines):
            return warn
    pdf.arrange(pno, [(t, 0, by) for _, kind, t in moving if kind == "text"],
                [(t.index, 0, by) for _, kind, t in moving if kind == "picture"],
                [(t, 0, by) for _, kind, t in moving if kind == "table"])
    return ""
