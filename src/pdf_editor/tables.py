"""Tables of a page: where they are, moving one with its lines, colours and pictures, and
changing the width of columns and the height of rows.

The lines are moved where they stand in the page's code, so their thickness, dashes and
colours stay as they are. Places are on the page as displayed."""

from __future__ import annotations

import re
from dataclasses import dataclass

import pymupdf

from .pagetools import _to_display
from .pictures import _PAINT_PATH, _PATH, _around, _corners, _numbers, _operators, _things

NEAR = 2.5  # lines closer than this touch
THIN = 3.0  # a filled box thinner than this is a line
Line = tuple[float, float, float]  # place across, start, end


@dataclass(frozen=True)
class Table:
    rect: pymupdf.Rect
    level: tuple[Line, ...]  # height, left, right
    upright: tuple[Line, ...]  # from the left, top, bottom

    def holds(self, r: pymupdf.Rect) -> bool:
        """Whether the middle of a piece of text is in the table."""
        return self.rect.contains(pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2))

    def holds_picture(self, r: pymupdf.Rect) -> bool:
        """A picture belongs to the table if it is in one cell. One behind several cells
        (a watermark) does not."""
        if not _within(r, self.rect):
            return False
        dx, dy = 0.2 * r.width, 0.2 * r.height
        x0, y0, x1, y1 = r.x0 + dx, r.y0 + dy, r.x1 - dx, r.y1 - dy
        return not (any(y0 < y < y1 and a < x1 and b > x0 for y, a, b in self.level)
                    or any(x0 < x < x1 and a < y1 and b > y0 for x, a, b in self.upright))


def _within(r: pymupdf.Rect, area: pymupdf.Rect, room: float = 2.0) -> bool:
    return (r.x0 >= area.x0 - room and r.y0 >= area.y0 - room
            and r.x1 <= area.x1 + room and r.y1 <= area.y1 + room)


def _rules(page: pymupdf.Page, drawings: list[dict] | None) -> tuple[list[Line], list[Line]]:
    level, upright = [], []
    turn = page.rotation_matrix

    def add(a, b):
        r = pymupdf.Rect(min(a.x, b.x), min(a.y, b.y), max(a.x, b.x), max(a.y, b.y))
        w, h = r.x1 - r.x0, r.y1 - r.y0
        if h <= THIN and w > h:
            level.append(((r.y0 + r.y1) / 2, r.x0, r.x1))
        elif w <= THIN and h > w:
            upright.append(((r.x0 + r.x1) / 2, r.y0, r.y1))

    for d in page.get_drawings() if drawings is None else drawings:
        r = (d["rect"] * turn).normalize()
        if d["type"] == "f":
            if min(r.x1 - r.x0, r.y1 - r.y0) <= THIN:
                add(r.tl, r.br)
            elif len(d["items"]) > 1:  # several lines in one drawing
                for i in d["items"]:
                    if i[0] == "re":
                        q = (i[1] * turn).normalize()
                        add(q.tl, q.br)
            continue
        for i in d["items"]:
            if i[0] == "l":
                add(i[1] * turn, i[2] * turn)
            elif i[0] in ("re", "qu"):
                q = i[1] * turn if i[0] == "re" else (i[1] * turn).rect
                q = pymupdf.Rect(q).normalize()
                if min(q.x1 - q.x0, q.y1 - q.y0) <= THIN:
                    add(q.tl, q.br)
                else:
                    for a, b in ((q.tl, q.tr), (q.bl, q.br), (q.tl, q.bl), (q.tr, q.br)):
                        add(a, b)
    return _joined(level), _joined(upright)


def borders(page: pymupdf.Page, axis: int) -> list[float]:
    """Where upright (axis 0) or level lines (axis 1) begin, end or lie."""
    level, upright = _rules(page, None)
    along, across = (upright, level) if axis else (level, upright)
    return [v for v, _, _ in across] + [v for _, a, b in along for v in (a, b)]


def _joined(lines: list[Line]) -> list[Line]:
    """Dashes and the borders of single cells put together to whole lines."""
    out: list[list[float]] = []
    lines = sorted(lines)
    start = 0
    for i in range(1, len(lines) + 1):
        if i < len(lines) and lines[i][0] - lines[i - 1][0] < 0.8:
            continue
        run: list[list[float]] = []
        for y, a, b in sorted(lines[start:i], key=lambda v: v[1]):
            if run and a - run[-1][2] <= 4:
                run[-1][2] = max(run[-1][2], b)
            else:
                run.append([y, a, b])
        out += run
        start = i
    return [tuple(v) for v in out if v[2] - v[1] >= 8]


def tables(page: pymupdf.Page, drawings: list[dict] | None = None) -> list[Table]:
    """Grids of lines that touch each other, and boxes around text."""
    level, upright = _rules(page, drawings)
    n = len(level)
    parent = list(range(n + len(upright)))

    def top(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for j, (x, y0, y1) in enumerate(upright):
        for i, (y, x0, x1) in enumerate(level):
            if x0 - NEAR <= x <= x1 + NEAR and y0 - NEAR <= y <= y1 + NEAR:
                parent[top(n + j)] = top(i)
    groups: dict[int, tuple[list, list]] = {}
    for i in range(len(parent)):
        groups.setdefault(top(i), ([], []))[i >= n].append(level[i] if i < n else upright[i - n])
    whole = page.rect.width * page.rect.height
    found: list[tuple[pymupdf.Rect, list, list]] = []
    for h, v in groups.values():
        if len(h) < 2 or not v or len(h) + len(v) < 4:
            continue
        xs, ys = [q for y, a, b in h for q in (a, b)] + [x for x, _, _ in v], [y for y, _, _ in h] + [
            q for x, a, b in v for q in (a, b)]
        r = pymupdf.Rect(min(xs), min(ys), max(xs), max(ys))
        if len(h) == 2 and len(v) == 2 and r.width * r.height > 0.25 * whole:
            continue  # a frame around the page
        found.append((r, h, v))
    out: list[tuple[pymupdf.Rect, list, list]] = []
    for r, h, v in found:  # one within another
        for other in [o for o in out if (o[0] + (1, 1, -1, -1)).intersects(r)]:
            out.remove(other)
            r, h, v = r | other[0], h + other[1], v + other[2]
        out.append((r, h, v))
    return [Table(r, tuple(h), tuple(v)) for r, h, v in out]


# ---------------------------------------------------------------------- moving
def _meet(a: pymupdf.Rect, b: pymupdf.Rect | None) -> pymupdf.Rect:
    """What two boxes share; flat ones (lines) too, unlike ``Rect.__and__``."""
    if b is None:
        return a
    return pymupdf.Rect(max(a.x0, b.x0), max(a.y0, b.y0), min(a.x1, b.x1), min(a.y1, b.y1))


def _num(v: float) -> bytes:
    return (f"{v:.5f}".rstrip("0").rstrip(".") or "0").encode()


def _shifted(code: bytes, m: pymupdf.Matrix, dx: float, dy: float) -> bytes:
    """``code`` drawn (dx, dy) further as displayed; ``m``: its matrix to there."""
    d = pymupdf.Point(dx, dy) * ~pymupdf.Matrix(m.a, m.b, m.c, m.d, 0, 0)
    x, y = _num(d.x), _num(d.y)
    minus = [v[1:] if v[:1] == b"-" else b"-" + v if v != b"0" else v for v in (x, y)]
    return b"\n1 0 0 1 %b %b cm\n%b\n1 0 0 1 %b %b cm\n" % (x, y, code, *minus)


@dataclass
class _State:
    ctm: pymupdf.Matrix
    clip: pymupdf.Rect | None = None  # as displayed, before anything moved
    moved: tuple | None = None  # the move of the clip in force


def move_tables(doc: pymupdf.Document, pno: int, moves: list[tuple[Table, float, float]]) -> int:
    """Move the lines, colours, pictures and notes of tables, but not the text. Returns how
    many drawings were moved."""
    page = doc[pno]
    data, show = page.read_contents() or b"", _to_display(page)
    things, count = _things(page), 0
    out: list[bytes] = []
    done = 0  # what of ``data`` is written already
    stack, now = [], _State(pymupdf.Matrix(1, 1))
    subs: list[tuple[int, list]] = []  # start in the code and points of every part of the path
    path_start, clipping = None, False

    def seen(points) -> pymupdf.Rect:
        return _around([tuple(pymupdf.Point(p) * now.ctm * show) for p in points])

    def home(box, picture=False):
        """The move something at ``box`` takes part in."""
        if now.moved:
            return now.moved
        box = _meet(box, now.clip)
        if box.x1 < box.x0 or box.y1 < box.y0:
            return None
        return next((m for m in moves if (m[0].holds_picture(box) if picture else _within(box, m[0].rect))), None)

    def shifted(move, code: bytes) -> bytes:
        return _shifted(code, now.ctm * show, move[1], move[2])

    def put(start: int, end: int, code: bytes):
        nonlocal done, count
        out.append(data[done:start])
        out.append(code)
        done = end
        count += 1

    for first, start, end, op, args in _operators(data):
        if op == b"q":
            stack.append(_State(now.ctm, now.clip, now.moved))
        elif op == b"Q":
            if stack:
                now = stack.pop()
        elif op == b"cm":
            if v := _numbers(args, 6):
                now.ctm = pymupdf.Matrix(*v) * now.ctm
        elif op in _PATH:
            if path_start is None:
                path_start, subs = first, []
            v = _numbers(args, {b"re": 4, b"c": 6, b"v": 4, b"y": 4, b"h": 0}.get(op, 2)) if op != b"h" else []
            if v and op == b"re":
                x, y, w, h = v
                v = [x, y, x + w, y, x, y + h, x + w, y + h]
            if op in (b"m", b"re") or not subs:
                subs.append((first, []))
            subs[-1][1].extend((v[i], v[i + 1]) for i in range(0, len(v or ()), 2))
        elif op in (b"W", b"W*"):
            clipping = True
        elif op in _PAINT_PATH:
            points = [p for _, q in subs for p in q]
            if path_start is not None and points:
                box = seen(points)
                if clipping:
                    move = home(box)
                    code = data[path_start:end]
                    if move:
                        put(path_start, end, shifted(move, code))
                    elif len(subs) == 1 and abs(now.ctm.b * now.ctm.a) < 1e-9:
                        wide = pymupdf.Rect(box)  # a margin of the page must not cut what comes here
                        for t, dx, dy in moves:
                            if t.rect.intersects(box):
                                wide |= t.rect + (dx - 2, dy - 2, dx + 2, dy + 2)
                        if wide != box and re.search(rb"\bre\s", code):
                            r = _around([tuple(pymupdf.Point(p) * ~(now.ctm * show)) for p in (wide.tl, wide.br)])
                            put(path_start, end, b" ".join(_num(v) for v in (r.x0, r.y0, r.width, r.height))
                                + b" re " + data[subs[0][0]:end].split(b"re", 1)[1])
                            count -= 1
                    now.clip, now.moved = _meet(box, now.clip), move
                elif op != b"n":
                    homes = [home(seen(q)) if q else None for _, q in subs]
                    ends = [s for s, _ in subs[1:]] + [start]
                    parts = [data[a:b] for (a, _), b in zip(subs, ends)]
                    if any(homes):
                        code = []
                        for move in dict.fromkeys(moves.index(h) if h else -1 for h in homes):
                            piece = b"\n".join(p for p, h in zip(parts, homes)
                                               if (moves.index(h) if h else -1) == move) + b"\n" + op
                            code.append(piece if move < 0 else shifted(moves[move], piece))
                        put(path_start, end, b"\n".join(code))
            path_start, clipping = None, False
        elif op == b"ID" or op == b"Do" and args and args[-1] in things:
            box = pymupdf.Rect(0, 0, 1, 1) if op == b"ID" else things[args[-1]]
            move = home(_around(_corners(box, now.ctm * show)), picture=True)
            if move:
                put(first, end, shifted(move, data[first:end]))
        elif op == b"sh" and now.moved:
            put(first, end, shifted(now.moved, data[first:end]))
    if count:
        _replace_code(doc, page, b"".join(out) + data[done:])
        _move_notes(doc, page, lambda box: next((m[1:] for m in moves if _within(box, m[0].rect)), None), show)
    return count


def _replace_code(doc: pymupdf.Document, page: pymupdf.Page, code: bytes) -> None:
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, code)
    page.set_contents(xref)


def _move_notes(doc: pymupdf.Document, page: pymupdf.Page, move_of, show: pymupdf.Matrix) -> None:
    """Move comments, links and form fields by ``move_of(box)``: (dx, dy) or None."""
    back = ~pymupdf.Matrix(show.a, show.b, show.c, show.d, 0, 0)
    for xref in [a[0] for a in page.annot_xrefs()]:
        kind, val = doc.xref_get_key(xref, "Rect")
        nums = [float(v) for v in re.findall(r"[-+.\d]+", val)] if kind == "array" else []
        if len(nums) != 4:
            continue
        box = _around([tuple(pymupdf.Point(p) * show) for p in (nums[:2], nums[2:])])
        move = move_of(box)
        if move is None:
            continue
        d = pymupdf.Point(move) * back
        for key in ("Rect", "QuadPoints", "L", "Vertices", "CL"):
            kind, val = doc.xref_get_key(xref, key)
            v = [float(q) for q in re.findall(r"[-+.\d]+", val)] if kind == "array" else []
            if v:
                doc.xref_set_key(xref, key, "[" + " ".join(f"{q + (d.y if i % 2 else d.x):.4f}" for i, q in enumerate(v)) + "]")


# ---------------------------------------------------------------------- columns and rows
SAME = 2.0  # borders of different rows closer than this are one border
ROOM = 2.0  # kept between a border and the text


def _merged(values) -> list[float]:
    """Places closer than ``SAME`` taken as one."""
    runs: list[list[float]] = []
    for v in sorted(values):
        if runs and v - runs[-1][0] <= SAME:
            runs[-1].append(v)
        else:
            runs.append([v])
    return [sum(r) / len(r) for r in runs]


def grid(t: Table, axis: int) -> list[float]:
    """Places of the borders between columns (axis 0) or rows (axis 1), the sides included."""
    return _merged([v for v, _, _ in (t.level if axis else t.upright)] + [t.rect[axis], t.rect[axis + 2]])


def cells(t: Table) -> list[pymupdf.Rect]:
    """The cells; one that spans several columns or rows is one cell."""
    xs, ys = grid(t, 0), grid(t, 1)
    n = len(xs) - 1
    parent = list(range(n * (len(ys) - 1)))

    def top(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, x in enumerate(xs[1:-1]):
        walls = [w for w in t.upright if abs(w[0] - x) <= SAME]
        for j in range(len(ys) - 1):
            middle = (ys[j] + ys[j + 1]) / 2
            if not any(a <= middle <= b for _, a, b in walls):
                parent[top(j * n + i)] = top(j * n + i + 1)
    for j, y in enumerate(ys[1:-1]):
        walls = [w for w in t.level if abs(w[0] - y) <= SAME]
        for i in range(n):
            middle = (xs[i] + xs[i + 1]) / 2
            if not any(a <= middle <= b for _, a, b in walls):
                parent[top(j * n + i)] = top((j + 1) * n + i)
    out: dict[int, pymupdf.Rect] = {}
    for k in range(len(parent)):
        i, j = k % n, k // n
        r = pymupdf.Rect(xs[i], ys[j], xs[i + 1], ys[j + 1])
        out[top(k)] = out[top(k)] | r if top(k) in out else r
    return list(out.values())


class Resize:
    """Moving the border at ``at`` between two columns (axis 0) or rows (axis 1). With
    ``push`` all that comes after it moves too, so the table grows; without, the cells after
    it get smaller. ``contents``: boxes of the text and the pictures in the table."""

    def __init__(self, table: Table, axis: int, at: float, push: bool,
                 contents: list[pymupdf.Rect], page: pymupdf.Rect):
        self.table, self.axis = table, axis
        places = grid(table, axis)
        self.at = min(places, key=lambda v: abs(v - at))
        self.push = push and self.at != places[0]
        self.before = max((v for v in places if v < self.at), default=self.at)
        self.cells = cells(table)
        held: list[list[pymupdf.Rect]] = [[] for _ in self.cells]
        for r in contents:
            i = self.cell_of(r)
            if i is not None:
                held[i].append(r)
        self.sides = [self._side(c, h) for c, h in zip(self.cells, held)]
        if axis == 0:
            self._compare(held)
        # how far the border may go: the contents of all cells must still fit
        end = table.rect[axis + 2] if self.push else self.at
        self.least, self.most = min(0.0, -self.at), max(0.0, page[axis + 2] - end)
        for c, h, side in zip(self.cells, held, self.sides):
            lo, hi = c[axis], c[axis + 2]
            grows = self.edge(hi, 1) - self.edge(lo, 1)
            if not grows:
                continue
            need = min(hi - lo, 5.0)
            if h:
                a, b = min(r[axis] for r in h) - lo, hi - max(r[axis + 2] for r in h)
                a, b = (a if side == 0 else min(a, ROOM)), (b if side == 1 else min(b, ROOM))
                need = max(need, max(r[axis + 2] for r in h) - min(r[axis] for r in h) + a + b)
            free = max(0.0, hi - lo - need)
            if grows > 0:
                self.least = max(self.least, -free)
            else:
                self.most = min(self.most, free)

    def cell_of(self, r: pymupdf.Rect) -> int | None:
        """Number of the cell with the middle of ``r``."""
        p = pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
        hits = [(c.width * c.height, i) for i, c in enumerate(self.cells)
                if c.x0 <= p.x <= c.x1 and c.y0 <= p.y <= c.y1]
        return min(hits)[1] if hits else None

    def _side(self, c: pymupdf.Rect, held: list[pymupdf.Rect]) -> float:
        """Where the contents of a cell are lined up: 0 at the start, 0.5 in the middle, 1 at
        the end. They keep to that side."""
        k = self.axis
        if not held:
            return 0.0
        lines: list[list[float]] = []  # lines of text: start, end, bottom
        for r in sorted(held, key=lambda r: (r.y0 + r.y1) / 2):
            if k == 0 and lines and (r.y0 + r.y1) / 2 < lines[-1][2]:
                lines[-1] = [min(lines[-1][0], r.x0), max(lines[-1][1], r.x1), max(lines[-1][2], r.y1)]
            else:
                lines.append([r.x0, r.x1, r.y1])
        if k:
            lines = [[min(r.y0 for r in held), max(r.y1 for r in held), 0]]
        middle, near = (c[k] + c[k + 2]) / 2, 2.0 if k else 1.5
        first, last = min(v[0] for v in lines), max(v[1] for v in lines)
        filled = len(lines) > 1 and max(v[0] for v in lines) - first < 1 and first - c[k] < 12
        if all(abs((a + b) / 2 - middle) <= near for a, b, _ in lines) and not filled:
            return 0.5
        a, b = first - c[k], c[k + 2] - last
        if min(a, b) > 0.5 * max(a, b) and not filled:
            return 0.5  # nearly in the middle
        return 0.0 if a <= b or filled else 1.0

    def _compare(self, held: list[list[pymupdf.Rect]]) -> None:
        """Texts of a column that start at one place but end at different ones are lined up at
        the left, even if one of them happens to be in the middle of its cell; and so on."""
        spots = [(c.x0, c.x1, min(r.x0 for r in h), max(r.x1 for r in h)) if h else None
                 for c, h in zip(self.cells, held)]
        for i, s in enumerate(spots):
            others = [o for j, o in enumerate(spots) if s and o and j != i
                      and abs(o[0] - s[0]) <= SAME and abs(o[1] - s[1]) <= SAME]
            if any(abs(o[2] - s[2]) < 0.7 and abs(o[3] - s[3]) > 3 for o in others):
                self.sides[i] = 0.0
            elif any(abs(o[3] - s[3]) < 0.7 and abs(o[2] - s[2]) > 3 for o in others):
                self.sides[i] = 1.0

    def edge(self, v: float, by: float) -> float:
        """How far a border at ``v`` goes."""
        return by if abs(v - self.at) <= SAME or self.push and v > self.at else 0.0

    def along(self, v: float, by: float) -> float:
        """The same for a point of a line that may be drawn in pieces, such as dashes."""
        if self.push and self.before < v < self.at - SAME:
            return by * (v - self.before) / (self.at - self.before)
        return self.edge(v, by)

    def shift(self, i: int, by: float) -> float:
        """How far the contents of cell ``i`` go."""
        c = self.cells[i]
        a, b = self.edge(c[self.axis], by), self.edge(c[self.axis + 2], by)
        return a + (b - a) * self.sides[i]

    def shift_of(self, r: pymupdf.Rect, by: float) -> tuple[float, float] | None:
        """(dx, dy) of something that lies in a cell."""
        i = self.cell_of(r)
        d = 0.0 if i is None else self.shift(i, by)
        return ((0.0, d) if self.axis else (d, 0.0)) if d else None

    def way(self, box: pymupdf.Rect, by: float):
        """How far the points of a drawing in ``box`` go, by their place."""
        k, o, i = self.axis, 1 - self.axis, self.cell_of(box)
        if i is not None:
            c = self.cells[i]
            if (box[k] > c[k] + SAME and box[k + 2] < c[k + 2] - SAME
                    and box[o] > c[o] + 0.8 and box[o + 2] < c[o + 2] - 0.8):
                d = self.shift(i, by)  # not a border: goes with the text
                return lambda v: d
        return lambda v: self.along(v, by)

    def way_of_clip(self, box: pymupdf.Rect, by: float):
        """The same for a box that things are cut to. It must not cut the contents."""
        k, i = self.axis, self.cell_of(box)
        c, d = (self.cells[i], self.shift(i, by)) if i is not None else (self.table.rect, 0.0)
        if box[k] < c[k] - SAME or box[k + 2] > c[k + 2] + SAME:
            c, d = self.table.rect, 0.0  # around several cells
        places = grid(self.table, k)

        def side(v, border, pick):
            if any(abs(v - p) <= SAME for p in places):
                return self.edge(v, by)
            return pick(0.0, self.edge(border, by), d)
        first, last = side(box[k], c[k], min), side(box[k + 2], c[k + 2], max)
        middle = (box[k] + box[k + 2]) / 2
        return lambda v: first if v < middle else last


def resize(doc: pymupdf.Document, pno: int, plan: Resize, by: float) -> int:
    """Move a border with the lines, colours, pictures and notes that depend on it, but not
    the text. Returns how many drawings were changed."""
    page, k, t = doc[pno], plan.axis, plan.table
    data, show, things = page.read_contents() or b"", _to_display(page), _things(page)
    grown = pymupdf.Rect(t.rect)
    grown[k + 2] += plan.edge(grown[k + 2], by)
    grown[k] += plan.edge(grown[k], by)
    out: list[bytes] = []
    done = count = 0
    stack, now = [], _State(pymupdf.Matrix(1, 1))
    subs: list[list[tuple]] = []  # the operators of every part of the path
    clipping = False

    def put(start: int, end: int, code: bytes):
        nonlocal done, count
        out.append(data[done:start])
        out.append(code)
        done = end
        count += 1

    def redraw(part, way):
        """Write the operators of a part of a path with its points moved."""
        m = now.ctm * show
        for first, end, op, points in part:
            seen = [pymupdf.Point(p) * m for p in points]
            if op == b"re":
                seen = [seen[0], seen[3]]
            gone = [way(p[k]) for p in seen]
            if not any(abs(d) > 1e-4 for d in gone):
                continue
            new = [pymupdf.Point(p.x, p.y + d) if k else pymupdf.Point(p.x + d, p.y) for p, d in zip(seen, gone)]
            new = [p * ~m for p in new]
            if op == b"re":
                new[1] = new[1] - new[0]
            put(first, end, b" ".join(_num(v) for p in new for v in p) + b" " + op)

    for first, start, end, op, args in _operators(data):
        if op == b"q":
            stack.append(_State(now.ctm, now.clip))
        elif op == b"Q":
            if stack:
                now = stack.pop()
        elif op == b"cm":
            if v := _numbers(args, 6):
                now.ctm = pymupdf.Matrix(*v) * now.ctm
        elif op in _PATH:
            v = _numbers(args, {b"re": 4, b"c": 6, b"v": 4, b"y": 4}.get(op, 2)) if op != b"h" else []
            if v and op == b"re":
                x, y, w, h = v
                v = [x, y, x + w, y, x, y + h, x + w, y + h]
            if op in (b"m", b"re") or not subs:
                subs.append([])
            if v:
                subs[-1].append((first, end, op, [(v[i], v[i + 1]) for i in range(0, len(v), 2)]))
        elif op in (b"W", b"W*"):
            clipping = True
        elif op in _PAINT_PATH:
            m = now.ctm * show
            level = min(abs(m.a) + abs(m.d), abs(m.b) + abs(m.c)) < 1e-6 * (abs(m.a) + abs(m.b))
            boxes = [_around([tuple(pymupdf.Point(p) * m) for o in part for p in o[3]]) if part else None
                     for part in subs]
            real = [b for b in boxes if b is not None]
            if real and level:
                if clipping:
                    whole = pymupdf.Rect(min(b.x0 for b in real), min(b.y0 for b in real),
                                         max(b.x1 for b in real), max(b.y1 for b in real))
                    way = None
                    if _within(whole, t.rect):
                        way = plan.way_of_clip(whole, by)
                    elif _within(t.rect, whole):  # a margin of the page must not cut the table
                        less = min(0.0, grown[k] - 2 - whole[k])
                        more = max(0.0, grown[k + 2] + 2 - whole[k + 2])
                        middle = (whole[k] + whole[k + 2]) / 2

                        def way(v, less=less, more=more, middle=middle):
                            return less if v < middle else more
                    if way:
                        for part in subs:
                            redraw(part, way)
                    now.clip = _meet(whole, now.clip)
                elif op != b"n":
                    for part, box in zip(subs, boxes):
                        if box is None:
                            continue
                        box = _meet(box, now.clip)
                        if box.x1 >= box.x0 and box.y1 >= box.y0 and _within(box, t.rect):
                            redraw(part, plan.way(box, by))
            elif real and clipping:
                now.clip = _meet(_around([tuple(p) for b in real for p in (b.tl, b.br)]), now.clip)
            subs, clipping = [], False
        elif op == b"ID" or op == b"Do" and args and args[-1] in things:
            box = pymupdf.Rect(0, 0, 1, 1) if op == b"ID" else things[args[-1]]
            box = _meet(_around(_corners(box, now.ctm * show)), now.clip)
            d = plan.shift_of(box, by) if box.x1 >= box.x0 and box.y1 >= box.y0 and t.holds_picture(box) else None
            if d:
                put(first, end, _shifted(data[first:end], now.ctm * show, *d))
    if count:
        _replace_code(doc, page, b"".join(out) + data[done:])
        _move_notes(doc, page, lambda box: plan.shift_of(box, by) if _within(box, t.rect) else None, show)
    return count
