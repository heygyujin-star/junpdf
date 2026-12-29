"""Pictures that are part of a page: find them, change how they look, replace and remove them.

The drawing command of the picture is changed where it stands in the page's code, so its
order among the other content, its transparency and its cropping stay as they were. A
picture drawn in several places is one object in the file: where its pixels change, a new
object is made for the one place, so the others keep the old look.

``read_look`` tells how a picture is shown now, ``apply_look`` shows it another way. Every
function that changes the page gives the number the picture has afterwards."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace

import pymupdf

from .pagetools import _to_display

_WS = rb"\x00\t\n\x0c\r "
_TOKEN = re.compile(rb"[" + _WS + rb"]+|%[^\r\n]*|/[^" + _WS + rb"()<>\[\]{}/%]*|<<|>>|<[^<>]*>|"
                    rb"[^" + _WS + rb"()<>\[\]{}/%]+|.", re.S)
_IN_STRING = re.compile(rb"[^()\\]+|\\.|[()]", re.S)
_IMAGE_END = re.compile(rb"[" + _WS + rb"]EI(?=[" + _WS + rb"]|$)")
_NUMBER = b"+-.0123456789"
_NUM = rb"[-+.\d]+[" + _WS + rb"]+"
_BOX_CLIP = re.compile(rb"[" + _WS + rb"]*((?:" + _NUM + rb"){4})re[" + _WS + rb"]+W\*?[" + _WS + rb"]+n")
_ALPHA = b"/PdAlpha"  # names of our own settings of the opacity

_PATH = {b"m", b"l", b"c", b"v", b"y", b"h", b"re"}
_PAINT_PATH = {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"n"}
# settings of the graphics state where only the last value counts
_LAST = {b"w", b"J", b"j", b"M", b"d", b"ri", b"i", b"Tc", b"Tw", b"Tz", b"TL", b"Tf", b"Tr", b"Ts"}
_STROKE, _FILL = {b"G", b"RG", b"K", b"CS"}, {b"g", b"rg", b"k", b"cs"}


@dataclass
class Picture:
    pno: int
    index: int  # place among the pictures of the page, in drawing order
    shown: pymupdf.Rect  # box around the visible part, on the page as displayed
    outline: tuple[tuple[float, float], ...] = ()  # the visible part itself, may be turned


@dataclass(frozen=True)
class Look:
    """How a picture is shown. Lengths in points on the page as displayed.

    ``cx``, ``cy``, ``width`` and ``height`` are those of the whole picture before it is
    turned, with what ``crop`` hides. ``crop`` has the hidden shares at the left, top, right
    and bottom side of the picture itself, whichever way it is turned."""
    cx: float
    cy: float
    width: float
    height: float
    angle: float = 0.0  # degrees, clockwise
    flip_h: bool = False
    flip_v: bool = False
    skew: float = 0.0
    crop: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    opacity: float = 1.0
    brightness: int = 0  # these three from -100 to 100, relative to the picture as it is
    contrast: int = 0
    saturation: int = 0

    def matrix(self) -> pymupdf.Matrix:
        """From the picture as a square of size 1, origin top left, to the page."""
        t = math.radians(self.angle)
        w, h = self.width * (-1 if self.flip_h else 1), self.height * (-1 if self.flip_v else 1)
        a, b = w * math.cos(t), w * math.sin(t)
        c, d = -h * math.sin(t) + self.skew * a, h * math.cos(t) + self.skew * b
        return pymupdf.Matrix(a, b, c, d, self.cx - (a + c) / 2, self.cy - (b + d) / 2)

    def outline(self) -> list[pymupdf.Point]:
        """Corners of the visible part."""
        m, (x0, y0, x1, y1) = self.matrix(), self.crop
        return [pymupdf.Point(x, y) * m for x, y in ((x0, y0), (1 - x1, y0), (1 - x1, 1 - y1), (x0, 1 - y1))]

    @property
    def shown(self) -> pymupdf.Rect:
        return _around(self.outline())

    @property
    def center(self) -> pymupdf.Point:
        """Middle of the visible part."""
        x0, y0, x1, y1 = self.crop
        return pymupdf.Point((x0 + 1 - x1) / 2, (y0 + 1 - y1) / 2) * self.matrix()

    @property
    def quarter(self) -> int:
        """Turned by how many quarters, about."""
        return round(self.angle / 90) % 4

    # what the user means by width, left and so on: as seen on the page
    @property
    def size(self) -> tuple[float, float]:
        """Width and height of the visible part, as seen."""
        x0, y0, x1, y1 = self.crop
        w, h = self.width * (1 - x0 - x1), self.height * (1 - y0 - y1)
        return (h, w) if self.quarter % 2 else (w, h)

    def _sides(self) -> list[int]:
        """Which side of the picture is seen at the left, top, right, bottom."""
        own = [2 if self.flip_h else 0, 3 if self.flip_v else 1, 0 if self.flip_h else 2, 1 if self.flip_v else 3]
        return [own[(i - self.quarter) % 4] for i in range(4)]

    @property
    def seen_crop(self) -> tuple[float, float, float, float]:
        return tuple(self.crop[i] for i in self._sides())

    def cropped(self, left: float, top: float, right: float, bottom: float) -> Look:
        """Hide these shares at the sides as seen. The rest stays where it is."""
        crop = [0.0] * 4
        for side, v in zip(self._sides(), (left, top, right, bottom)):
            crop[side] = v
        return replace(self, crop=tuple(crop))

    def cropped_to(self, corners) -> Look:
        """Show only what is in this area of the page (its corners are given)."""
        back = ~self.matrix()
        r = _around([pymupdf.Point(p) * back for p in corners])
        x0, y0, x1, y1 = self.crop
        r = pymupdf.Rect(max(r.x0, x0), max(r.y0, y0), min(r.x1, 1 - x1), min(r.y1, 1 - y1))
        if r.x1 - r.x0 < 0.01 or r.y1 - r.y0 < 0.01:
            raise ValueError("남길 부분을 그림 안에서 골라 주세요.")
        return replace(self, crop=(r.x0, r.y0, 1 - r.x1, 1 - r.y1))

    def _centered(self, center: pymupdf.Point) -> Look:
        now = self.center
        return replace(self, cx=self.cx + center.x - now.x, cy=self.cy + center.y - now.y)

    def turned(self, degrees: float) -> Look:
        """Turned clockwise around its middle."""
        angle = (self.angle + degrees + 180) % 360 - 180
        return replace(self, angle=180.0 if angle == -180 else angle)._centered(self.center)

    def mirrored(self, vertical: bool = False) -> Look:
        """Left and right (or top and bottom) as seen on the page swapped."""
        flip = {"flip_v": not self.flip_v} if vertical else {"flip_h": not self.flip_h}
        return replace(self, angle=-self.angle, **flip)._centered(self.center)

    def moved_to(self, x: float, y: float) -> Look:
        """The box around the visible part gets this top left corner."""
        r = self.shown
        return replace(self, cx=self.cx + x - r.x0, cy=self.cy + y - r.y0)

    def resized(self, width: float, height: float) -> Look:
        """The visible part gets this size, as seen; its top left corner stays."""
        w, h = self.size
        kx, ky = width / w, height / h
        if self.quarter % 2:
            kx, ky = ky, kx
        r = self.shown
        return replace(self, width=self.width * kx, height=self.height * ky).moved_to(r.x0, r.y0)


@dataclass
class _Level:
    """What was set since a ``q``."""
    start: int
    ctm: pymupdf.Matrix
    clip: tuple | None  # (the clip before, corners of this one)
    shape: list[bytes] = field(default_factory=list)  # cm and clipping, in order
    values: dict[bytes, bytes] = field(default_factory=dict)
    painted: bool = False

    def code(self) -> bytes:
        return b"\n".join([*self.shape, *self.values.values()])


@dataclass
class _Found:
    number: int
    ctm: pymupdf.Matrix
    clip: tuple | None
    box: pymupdf.Rect  # in the units of ctm

    def visible(self) -> list[tuple[float, float]]:
        """Corners of the visible part."""
        return _clipped(_corners(self.box, self.ctm), self.clip)


def _operators(data: bytes):
    """(start of the operands, start, end, operator, operands) of every command."""
    pos, first, args, size = 0, None, [], len(data)
    while pos < size:
        m = _TOKEN.match(data, pos)
        tok, start, pos = m.group(), pos, m.end()
        c = tok[:1]
        if c in b"\x00\t\n\x0c\r %":
            continue
        if first is None:
            first = start
        if c == b"(":
            depth = 1
            while depth and (s := _IN_STRING.match(data, pos)):
                pos = s.end()
                depth += (s.group() == b"(") - (s.group() == b")")
            args.append(b"()")
        elif c in b"/<>[]{}" or c in _NUMBER or tok in (b"true", b"false", b"null"):
            args.append(tok)
        elif tok == b"ID":  # the data of an inline picture follows
            at = pos
            while m := _IMAGE_END.search(data, at):
                after = data[m.end():m.end() + 12]
                if all(b in b"\t\n\r" or 32 <= b < 127 for b in after):
                    break
                at = m.start() + 1
            pos = m.end() if m else size
            yield first, start, pos, b"ID", args
            first, args = None, []
        elif tok == b"BI":  # keep "first" at the BI
            args.append(tok)
        else:
            yield first, start, pos, tok, args
            first, args = None, []


def _numbers(args: list[bytes], n: int) -> list[float] | None:
    try:
        out = [float(a) for a in args[-n:]]
    except ValueError:
        return None
    return out if len(out) == n else None


def _around(points) -> pymupdf.Rect:
    xs, ys = zip(*points)
    return pymupdf.Rect(min(xs), min(ys), max(xs), max(ys))


def _corners(r: pymupdf.Rect, m: pymupdf.Matrix) -> list[tuple[float, float]]:
    return [(x * m.a + y * m.c + m.e, x * m.b + y * m.d + m.f)
            for x, y in ((r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1))]


def _area(shape) -> float:
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(shape, [*shape[1:], *shape[:1]])) / 2


def _clipped(shape, clip: tuple | None) -> list[tuple[float, float]]:
    """The part of a convex shape inside of all the clips. Empty if nothing is left."""
    while clip and shape:
        clip, edge = clip
        turn = _area(edge)
        if not turn:
            return []
        for (ax, ay), (bx, by) in zip(edge, [*edge[1:], *edge[:1]]):
            side = [((bx - ax) * (y - ay) - (by - ay) * (x - ax)) * (1 if turn > 0 else -1) for x, y in shape]
            out = []
            for i, (p, s) in enumerate(zip(shape, side)):
                q, t = shape[i - 1], side[i - 1]
                if (s < 0) != (t < 0):
                    k = t / (t - s)
                    out.append((q[0] + (p[0] - q[0]) * k, q[1] + (p[1] - q[1]) * k))
                if s >= 0:
                    out.append(p)
            shape = out
    return shape


class _Walk:
    """Follows the graphics state through the code of a page."""

    def __init__(self, data: bytes, things: dict[bytes, pymupdf.Rect], target: int = -1,
                 page: list | None = None):
        """``page``: corners of the page; also look for a background that fills it."""
        self.data = data
        self.found: list[_Found] = []
        self.stray: list[tuple[int, int]] = []  # a Q without q
        self.target: tuple[int, int, list[_Level], bool] | None = None
        self.closers: list[tuple[int, int]] = []  # the Q right behind the target
        self.ground: tuple[int, list[_Level]] | None = None  # end of the background, state there
        self.first = False  # nothing but the background is behind the target
        levels = [_Level(0, pymupdf.Matrix(1, 1), None)]
        path_start, points, clipping, number = None, [], False, 0
        text_clip = closing = False
        ground = page is not None  # only the background was drawn so far

        def copies():
            return [_Level(v.start, v.ctm, v.clip, list(v.shape), dict(v.values), v.painted) for v in levels]

        def fills(corners) -> bool:
            return abs(_area(_clipped(_clipped(corners, (None, page)), top.clip) or [(0, 0)])) >= 0.9 * abs(_area(page))
        for first, start, end, op, args in _operators(data):
            top = levels[-1]
            if op == b"Q":
                if len(levels) == 1:
                    self.stray.append((start, end))
                    continue
                levels.pop()
                levels[-1].painted |= top.painted
                if closing:
                    self.closers.append((start, end))
                continue
            closing = False
            if op == b"q":
                levels.append(_Level(start, top.ctm, top.clip))
            elif op == b"cm":
                if v := _numbers(args, 6):
                    top.ctm = pymupdf.Matrix(*v) * top.ctm
                    top.shape.append(data[first:end])
            elif op in _PATH:
                if path_start is None:
                    path_start, points = first, []
                n = {b"re": 4, b"c": 6, b"v": 4, b"y": 4, b"h": 0}.get(op, 2)
                v = _numbers(args, n) if n else None
                if v and op == b"re":
                    x, y, w, h = v
                    v = [x, y, x + w, y, x, y + h, x + w, y + h]
                points += [(v[i], v[i + 1]) for i in range(0, len(v or ()), 2)]
            elif op in (b"W", b"W*"):
                clipping = True
            elif op in _PAINT_PATH:
                if clipping and path_start is not None:
                    top.shape.append(data[path_start:start] + b" n")
                    top.clip = (top.clip, _corners(_around(points or [(0, 0)]), top.ctm))
                if op != b"n":
                    top.painted = True
                    if ground:
                        ground = op not in (b"S", b"s") and bool(points) and fills(_corners(_around(points), top.ctm))
                        if ground:
                            self.ground = end, copies()
                path_start, clipping = None, False
            elif op in _LAST:
                top.values[op] = data[first:end]
                if op == b"Tr" and (v := _numbers(args, 1)) and v[0] >= 4:
                    text_clip = True  # text as a clipping path cannot be repeated
            elif op == b"gs":
                key = data[first:end]
                top.values.pop(key, None)
                top.values[key] = key
            elif op in _STROKE or op in _FILL:
                kind = b"stroke" if op in _STROKE else b"fill"
                top.values.pop(kind + b"+", None)
                top.values.pop(kind, None)
                top.values[kind] = data[first:end]
            elif op in (b"SC", b"SCN", b"sc", b"scn"):
                key = (b"stroke" if op in (b"SC", b"SCN") else b"fill") + b"+"
                top.values.pop(key, None)
                top.values[key] = data[first:end]
            elif op == b"ID" or op == b"Do" and args and args[-1] in things:
                box = pymupdf.Rect(0, 0, 1, 1) if op == b"ID" else things[args[-1]]
                self.found.append(_Found(number, top.ctm, top.clip, box))
                if number == target:
                    self.target = first, end, copies(), text_clip
                    self.first = ground
                    closing = True
                number += 1
                top.painted = True
                if ground := ground and fills(_corners(box, top.ctm)):
                    self.ground = end, copies()
            elif op not in (b"BT", b"ET", b"Td", b"TD", b"Tm", b"T*"):
                top.painted = True
                ground = ground and op in (b"BMC", b"BDC", b"EMC", b"MP", b"DP", b"BX", b"EX")
        self.open = len(levels) - 1


def _things(page: pymupdf.Page) -> dict[bytes, pymupdf.Rect]:
    """Names of what counts as a picture on this page, with its size in its own units:
    images, and groups that hold images but no text."""
    doc, out = page.parent, {}

    def key(name):
        return b"/" + (name if isinstance(name, bytes) else name.encode("utf-8", "surrogateescape"))
    images = page.get_images(full=True)
    for im in images:
        if not im[9]:
            out[key(im[7])] = pymupdf.Rect(0, 0, 1, 1)
    holders = {im[9] for im in images if im[9]}
    for xref, name, invoker, *_ in page.get_xobjects():
        if invoker or xref not in holders or re.search(rb"\bBT\b", doc.xref_stream(xref) or b""):
            continue
        kind, val = doc.xref_get_key(xref, "BBox")
        nums = [float(x) for x in re.findall(r"[-+.\d]+", val)] if kind == "array" else []
        if len(nums) != 4:
            continue
        kind, val = doc.xref_get_key(xref, "Matrix")
        m = [float(x) for x in re.findall(r"[-+.\d]+", val)] if kind == "array" else []
        box = pymupdf.Rect(nums).normalize()
        out[key(name)] = box * pymupdf.Matrix(*m) if len(m) == 6 else box
    return out


def pictures(doc: pymupdf.Document, pno: int) -> list[Picture]:
    """The visible pictures of a page in drawing order. A picture as large as the page
    (a scan, a background) is left out: it would be grabbed by accident."""
    page = doc[pno]
    data = page.read_contents() or b""
    things = _things(page)
    if not things and b"ID" not in data:
        return []
    m = _to_display(page)
    whole = (None, _corners(pymupdf.Rect(0, 0, page.rect.width, page.rect.height), pymupdf.Identity))
    out = []
    for f in _Walk(data, things).found:
        shape = [(x * m.a + y * m.c + m.e, x * m.b + y * m.d + m.f) for x, y in f.visible()]
        seen = _clipped(shape, whole)
        if not seen:
            continue
        box = _around(seen)
        if box.x1 - box.x0 < 1 or box.y1 - box.y0 < 1:
            continue
        if abs(_area(seen)) < 0.9 * page.rect.width * page.rect.height:
            out.append(Picture(pno, f.number, _around(shape), tuple(shape)))
    return out


# ---------------------------------------------------------------------- the page's code
def _code(m: pymupdf.Matrix) -> bytes:
    return " ".join(f"{v:.6f}".rstrip("0").rstrip(".") for v in m).encode()


class _Target:
    """A picture in the code of its page."""

    def __init__(self, doc: pymupdf.Document, pno: int, index: int):
        self.doc, self.page, self.index = doc, doc[pno], index
        self.data = self.page.read_contents() or b""
        self.to_display = _to_display(self.page)
        r = self.page.rect
        page = _corners(pymupdf.Rect(0, 0, r.width, r.height), ~self.to_display)
        self.walk = walk = _Walk(self.data, _things(self.page), index, page)
        if walk.target is None:
            raise ValueError("그림을 찾지 못했습니다.")
        self.start, self.end, self.levels, self.text_clip = walk.target
        self.found = walk.found[index]
        self.command = self.data[self.start:self.end]
        self.inline = self.command.startswith(b"BI")
        self.name = b"" if self.inline else self.command[self.command.rindex(b"/"):].split()[0]
        self.xref = 0 if self.inline else _resource(self.page, "XObject", self.name)
        self.form = bool(self.xref) and doc.xref_get_key(self.xref, "Subtype")[1] == "/Form"

    # ---- its parts
    def own_crop(self) -> bytes | None:
        """The clipping box given right before the picture, in the units of the picture."""
        shapes = [v.shape for v in self.levels if v.shape]
        m = _BOX_CLIP.fullmatch(shapes[-1][-1]) if shapes else None
        return m.group(1) if m else None

    def alphas(self) -> list[tuple[_Level, bytes, float]]:
        """The settings of the opacity in force, in order."""
        out = []
        for level in self.levels:
            for key in level.values:
                if key.endswith(b"gs") and key.startswith(b"/"):
                    v = _opacity(self.page, key[:-2].strip())
                    if v is not None:
                        out.append((level, key, v))
        return out

    def look(self) -> Look:
        box, m = self.found.box, self.found.ctm * self.to_display
        # from the picture as a square of size 1, origin top left
        m = pymupdf.Matrix(box.width, 0, 0, -box.height, box.x0, box.y1) * m
        if abs(m.a * m.d - m.b * m.c) < 1e-6:
            raise ValueError("그림의 크기가 올바르지 않습니다.")
        clip, own = self.found.clip, self.own_crop()
        if own is not None:
            clip = clip[0]
        seen = _clipped(_corners(box, self.found.ctm), clip)
        if not seen:
            raise ValueError("화면에 보이지 않는 그림입니다.")
        back = self.to_display * ~m
        base = _around([pymupdf.Point(p) * back for p in seen])
        base = pymupdf.Rect(max(0, base.x0), max(0, base.y0), min(1, base.x1), min(1, base.y1))
        if base.x1 - base.x0 < 1e-6 or base.y1 - base.y0 < 1e-6:
            raise ValueError("화면에 보이지 않는 그림입니다.")
        self.base = base  # what the page shows without our crop, as shares of the picture
        crop = (0.0, 0.0, 0.0, 0.0)
        if own is not None:
            x, y, w, h = map(float, own.split())
            r = _around([pymupdf.Point((px - box.x0) / box.width, (box.y1 - py) / box.height)
                         for px, py in ((x, y), (x + w, y + h))])
            crop = tuple(0.0 if v < 1e-5 else min(v, 0.99) for v in (
                (r.x0 - base.x0) / base.width, (r.y0 - base.y0) / base.height,
                (base.x1 - r.x1) / base.width, (base.y1 - r.y1) / base.height))
        m = pymupdf.Matrix(base.width, 0, 0, base.height, base.x0, base.y0) * m
        width = math.hypot(m.a, m.b)
        det, angle = m.a * m.d - m.b * m.c, math.degrees(math.atan2(m.b, m.a))
        flip_h = det < 0 and not -90 < angle <= 90
        if flip_h:
            angle += 180 if angle <= 0 else -180
        angle = round(angle, 3)
        alphas = self.alphas()
        skew = (m.c * m.a + m.d * m.b) / width ** 2
        mid = pymupdf.Point(0.5, 0.5) * m
        return Look(mid.x, mid.y, width, abs(det) / width, 180.0 if angle == -180 else angle + 0.0, flip_h,
                    det < 0 and not flip_h, 0.0 if abs(skew) < 1e-5 else skew, crop, alphas[-1][2] if alphas else 1.0)

    def set_crop(self, crop) -> bytes:
        """Take the old crop out of the levels; the code for the new one."""
        if self.own_crop() is not None:
            next(v for v in reversed(self.levels) if v.shape).shape.pop()
        if not any(crop):
            return b""
        b, box = self.base, self.found.box
        x0, x1 = b.x0 + crop[0] * b.width, b.x1 - crop[2] * b.width
        y0, y1 = b.y0 + crop[1] * b.height, b.y1 - crop[3] * b.height
        r = (box.x0 + x0 * box.width, box.y1 - y1 * box.height, (x1 - x0) * box.width, (y1 - y0) * box.height)
        return _code(r) + b" re W n"

    def set_opacity(self, value: float) -> bytes:
        """Take our old setting out of the levels; the code for the new one."""
        left = 1.0
        for level, key, v in self.alphas():
            if key.startswith(_ALPHA):
                del level.values[key]
            else:
                left = v
        if abs(left - value) < 0.002:
            return b""
        name = _ALPHA + str(round(value * 1000)).encode()
        m = pymupdf.mupdf
        setting = m.pdf_new_dict(m.pdf_document_from_fz_document(self.doc.this), 2)
        for key in ("ca", "CA"):
            m.pdf_dict_puts(setting, key, m.pdf_new_real(round(value, 3)))
        m.pdf_dict_puts(_own_resources(self.page, "ExtGState"), name[1:].decode(), setting)
        return name + b" gs"

    # ---- writing
    def _clean(self, a: int, b: int) -> bytes:
        """Part of the code without the Q that belong to nothing."""
        out = []
        for x, y in self.walk.stray:
            if a <= x < b:
                out.append(self.data[a:x])
                a = y
        return b"".join(out) + self.data[a:b]

    def _block(self, turn: pymupdf.Matrix | None, extra: tuple, command: bytes) -> bytes:
        """The picture drawn on its own."""
        return b"\n".join(x for x in (b"q", _code(turn) + b" cm" if turn else b"", *(v.code() for v in self.levels),
                                      *extra, command, b"Q") if x)

    def _write(self, *code: bytes) -> None:
        xref = self.doc.get_new_xref()
        self.doc.update_object(xref, "<<>>")
        self.doc.update_stream(xref, b"\n".join(x for x in code if x))
        self.page.set_contents(xref)

    def _movable(self) -> None:
        if self.text_clip:
            raise ValueError("글자 모양으로 잘린 그림이 있는 쪽이라 고칠 수 없습니다.")

    def redraw(self, turn: pymupdf.Matrix | None = None, extra: tuple = (), command: bytes = b"") -> int:
        """Draw the picture in its place, with the matrix ``turn`` (PDF space) on top."""
        self._movable()
        walk, levels = self.walk, self.levels
        wrap = bool(levels[0].shape or levels[0].values)  # settings made outside any q
        inner = levels[1:]
        left = list(inner)  # levels that already drew something have to stay
        cut = self.start
        while left and not left[-1].painted:
            cut = left.pop().start
        again = inner[:len(inner) - len(walk.closers)]
        after = walk.closers[-1][1] if walk.closers else self.end
        self._write(b"q" if wrap else b"", self._clean(0, cut), b"Q " * (len(left) + wrap),
                    self._block(turn, extra, command or self.command),
                    b"q\n" + self.outer if wrap else b"", *(b"q\n" + v for v in self.codes[:len(again)]),
                    self._clean(after, len(self.data)), b"Q " * (walk.open + wrap))
        return self.index

    def remember(self) -> None:
        """Keep the state of the page around the picture before the levels are changed."""
        self.outer, self.codes = self.levels[0].code(), [v.code() for v in self.levels[1:]]

    def remove(self) -> None:
        self._movable()
        self._write(self._clean(0, self.start), self._clean(self.end, len(self.data)))

    def on_top(self, turn: pymupdf.Matrix | None = None, keep: bool = False) -> int:
        """Draw it after everything else; ``keep``: also where it was."""
        self._movable()
        self._write(b"q", self._clean(0, self.end if keep else self.start), self._clean(self.end, len(self.data)),
                    b"Q " * (self.walk.open + 1), self._block(turn, (), self.command))
        return len(self.walk.found) - (not keep)

    def at_the_back(self) -> int:
        """Draw it before everything else but a background that fills the page."""
        self._movable()
        if self.walk.first:
            return self.index
        at, levels = self.walk.ground or (0, [_Level(0, pymupdf.Identity, None)])
        wrap = bool(levels[0].shape or levels[0].values)
        self._write(b"q" if wrap else b"", self._clean(0, at), b"Q " * (len(levels) - 1 + wrap),
                    self._block(None, (), self.command),
                    b"q\n" + levels[0].code() if wrap else b"", *(b"q\n" + v.code() for v in levels[1:]),
                    self._clean(at, self.start), self._clean(self.end, len(self.data)),
                    b"Q " * (self.walk.open + wrap))
        return len(_Walk(self.data[:at], _things(self.page)).found)

    def drop_unused(self) -> None:
        """Take a picture that was replaced out of the page's list, so that it does not stay
        in the file for nothing."""
        doc, page = self.doc, doc_page(self.page)
        if not self.name or b"#" in self.name or any(
                not invoker and doc.xref_get_key(x, "Resources")[0] == "null" for x, _, invoker, *_ in page.get_xobjects()):
            return
        if any(op == b"Do" and args and args[-1] == self.name for *_, op, args in
               _operators(page.read_contents() or b"")):
            return
        pymupdf.mupdf.pdf_dict_dels(_own_resources(page, "XObject"), self.name[1:].decode("utf-8", "surrogateescape"))


def doc_page(page: pymupdf.Page) -> pymupdf.Page:
    """The page loaded again, after its code changed."""
    return page.parent[page.number]


# ---------------------------------------------------------------------- resources
def _resources(page: pymupdf.Page):
    return pymupdf.mupdf.pdf_dict_get_inheritable(page._pdf_page().obj(), pymupdf.PDF_NAME("Resources"))


def _resource(page: pymupdf.Page, kind: str, name: bytes) -> int:
    m = pymupdf.mupdf
    found = m.pdf_dict_gets(m.pdf_dict_gets(_resources(page), kind), name[1:].decode("utf-8", "surrogateescape"))
    return m.pdf_to_num(found)


def _own_resources(page: pymupdf.Page, kind: str):
    """The page's list of ``kind`` to write to: a copy that no other page uses."""
    m, key, obj = pymupdf.mupdf, pymupdf.PDF_NAME("Resources"), page._pdf_page().obj()
    pdf = m.pdf_document_from_fz_document(page.parent.this)
    old = _resources(page)
    res = m.pdf_copy_dict(old) if m.pdf_is_dict(old) else m.pdf_new_dict(pdf, 4)
    old = m.pdf_dict_gets(res, kind)
    mine = m.pdf_copy_dict(old) if m.pdf_is_dict(old) else m.pdf_new_dict(pdf, 4)
    m.pdf_dict_puts(res, kind, mine)
    m.pdf_dict_put(obj, key, res)
    return m.pdf_dict_gets(m.pdf_dict_get(obj, key), kind)


def _add_object(page: pymupdf.Page, xref: int) -> bytes:
    """List an image or a group on the page; the command that draws it."""
    m = pymupdf.mupdf
    pdf = m.pdf_document_from_fz_document(page.parent.this)
    m.pdf_dict_puts(_own_resources(page, "XObject"), f"PdPic{xref}", m.pdf_new_indirect(pdf, xref, 0))
    return b"/PdPic%d Do" % xref


def _opacity(page: pymupdf.Page, name: bytes) -> float | None:
    m = pymupdf.mupdf
    setting = m.pdf_dict_gets(m.pdf_dict_gets(_resources(page), "ExtGState"), name[1:].decode("utf-8", "surrogateescape"))
    v = m.pdf_dict_gets(setting, "ca")
    return m.pdf_to_real(v) if m.pdf_is_number(v) else None


# ---------------------------------------------------------------------- images
_SHORT = {b"/BPC": b"/BitsPerComponent", b"/CS": b"/ColorSpace", b"/D": b"/Decode", b"/DP": b"/DecodeParms",
          b"/F": b"/Filter", b"/H": b"/Height", b"/IM": b"/ImageMask", b"/I": b"/Interpolate", b"/W": b"/Width"}
_SHORT_VALUE = {b"/G": b"/DeviceGray", b"/RGB": b"/DeviceRGB", b"/CMYK": b"/DeviceCMYK", b"/I": b"/Indexed",
                b"/AHx": b"/ASCIIHexDecode", b"/A85": b"/ASCII85Decode", b"/LZW": b"/LZWDecode",
                b"/Fl": b"/FlateDecode", b"/RL": b"/RunLengthDecode", b"/CCF": b"/CCITTFaxDecode", b"/DCT": b"/DCTDecode"}
_ESCAPE = re.compile(rb"\\([0-7]{1,3}|\r\n|.)", re.S)
_ESCAPED = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f", b"\n": b"", b"\r": b"", b"\r\n": b""}


def _from_inline(doc: pymupdf.Document, page: pymupdf.Page, code: bytes) -> int:
    """An image object made of a picture written into the page's code (BI ... EI)."""
    pos, depth, parts, colors = code.index(b"BI") + 2, 0, [], b""
    is_key, key = True, b""
    while True:
        m = _TOKEN.match(code, pos)
        if not m:
            raise ValueError("그림을 읽지 못했습니다.")
        tok, pos = m.group(), m.end()
        if tok[:1] in b"\x00\t\n\x0c\r %":
            continue
        if tok == b"ID":
            break
        if tok == b"(":
            at, deep = pos, 1
            while deep and (s := _IN_STRING.match(code, pos)):
                pos = s.end()
                deep += (s.group() == b"(") - (s.group() == b")")
            tok = b"<" + _ESCAPE.sub(lambda e: bytes([int(e[1], 8) & 255]) if e[1][:1].isdigit()
                                     else _ESCAPED.get(e[1], e[1]), code[at:pos - 1]).hex().encode() + b">"
        if depth == 0 and is_key:
            key = tok = _SHORT.get(tok, tok)
            is_key = False
        else:
            depth += (tok in (b"[", b"<<")) - (tok in (b"]", b">>"))
            if key in (b"/ColorSpace", b"/Filter"):
                tok = _SHORT_VALUE.get(tok, tok)
            if depth == 0:
                is_key = True
                if key == b"/ColorSpace" and tok[:1] == b"/" and not tok.startswith(b"/Device"):
                    colors, tok = tok, b"/DeviceRGB"  # a name of the page, see below
        parts.append(tok)
    xref = doc.get_new_xref()
    doc.update_object(xref, "<</Type/XObject/Subtype/Image " + b" ".join(parts).decode("latin-1") + ">>")
    names = {k: doc.xref_get_key(xref, k) for k in ("Filter", "DecodeParms")}
    doc.update_stream(xref, code[pos + 1:-3], compress=False)
    for k, (kind, v) in names.items():
        if kind != "null":
            doc.xref_set_key(xref, k, v)
    if colors:
        m = pymupdf.mupdf
        space = m.pdf_dict_gets(m.pdf_dict_gets(_resources(page), "ColorSpace"), colors[1:].decode("latin-1"))
        if not space.m_internal:
            raise ValueError("그림의 색 정보를 읽지 못했습니다.")
        m.pdf_dict_puts(m.pdf_new_indirect(m.pdf_document_from_fz_document(doc.this), xref, 0), "ColorSpace", space)
    return xref


def _new_image(doc: pymupdf.Document, pix: pymupdf.Pixmap, jpeg: bool) -> int:
    """An image object made of pixels (grey or RGB, without transparency)."""
    xref = doc.get_new_xref()
    space = "DeviceGray" if pix.n == 1 else "DeviceRGB"
    doc.update_object(xref, f"<</Type/XObject/Subtype/Image/Width {pix.width}/Height {pix.height}"
                            f"/BitsPerComponent 8/ColorSpace/{space}>>")
    if jpeg:
        doc.update_stream(xref, pix.tobytes("jpeg", jpg_quality=93), compress=False)
        doc.xref_set_key(xref, "Filter", "/DCTDecode")
    else:
        doc.update_stream(xref, pix.samples)
    return xref


def _is_stencil(doc: pymupdf.Document, xref: int) -> bool:
    return doc.xref_get_key(xref, "ImageMask")[1] == "true"


def _pixels(doc: pymupdf.Document, xref: int) -> tuple[pymupdf.Pixmap, pymupdf.Pixmap | None]:
    """(grey or RGB pixels, transparency by color as a mask or None)"""
    pix, mask = pymupdf.Pixmap(doc, xref), None
    if pix.colorspace is None:
        raise ValueError("그림의 색 정보를 읽지 못했습니다.")
    if pix.alpha:
        mask, pix = pymupdf.Pixmap(None, pix), pymupdf.Pixmap(pix, 0)
    if pix.colorspace.name != "DeviceGray":
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    return pix, mask


def _tuned(pix: pymupdf.Pixmap, brightness: int, contrast: int, saturation: int) -> pymupdf.Pixmap:
    import numpy as np  # comes with pymupdf

    out = np.empty((pix.height, pix.width * pix.n), np.uint8)
    rows = np.frombuffer(pix.samples_mv, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width * pix.n]
    # brightness moves toward white or black, contrast away from or toward the middle
    x = np.arange(256, dtype=np.float32)
    k = contrast / 100
    x = (x - 127.5) * (1 + k if k < 0 else 1 / max(0.02, 1 - k)) + 127.5
    k = brightness / 100
    x = np.clip(x, 0, 255)
    x = x + (255 - x) * k if k > 0 else x * (1 + k)
    table = np.clip(np.rint(x), 0, 255).astype(np.uint8)
    k = saturation / 100
    k = 1 + (k if k < 0 else 2 * k)
    for y in range(0, pix.height, 256):  # in strips: large scans would take a lot of memory
        part = rows[y:y + 256]
        if saturation and pix.n == 3:
            c = part.reshape(part.shape[0], -1, 3).astype(np.float32)
            grey = c @ np.array((.299, .587, .114), np.float32)
            part = np.clip(np.rint(grey[..., None] + (c - grey[..., None]) * k), 0, 255).astype(np.uint8)
            part = part.reshape(part.shape[0], -1)
        out[y:y + 256] = table[part]
    return pymupdf.Pixmap(pymupdf.csGRAY if pix.n == 1 else pymupdf.csRGB, pix.width, pix.height, out.tobytes(), 0)


def _recolored(doc: pymupdf.Document, xref: int, look: Look, max_side: int | None) -> int:
    """A new image object with the colors changed."""
    if _is_stencil(doc, xref):
        raise ValueError("한 가지 색으로 찍는 그림이라 밝기·대비·채도를 바꿀 수 없습니다.")
    pix, mask = _pixels(doc, xref)
    if max_side:
        n = 0
        while max(pix.width, pix.height) >> n > max_side:
            n += 1
        if n:
            pix.shrink(n)
    photo = any(f in doc.xref_get_key(xref, "Filter")[1] for f in ("DCTDecode", "JPXDecode"))
    new = _new_image(doc, _tuned(pix, look.brightness, look.contrast, look.saturation), photo)
    for key in ("SMask", "Mask", "Interpolate", "OC"):
        kind, val = doc.xref_get_key(xref, key)
        if kind in ("xref", "bool"):
            doc.xref_set_key(new, key, val)
    if mask:
        doc.xref_set_key(new, "SMask", f"{_new_image(doc, pymupdf.Pixmap(pymupdf.csGRAY, mask.width, mask.height, bytes(mask.samples), 0), False)} 0 R")
    kind, val = doc.xref_get_key(new, "SMask")
    if kind == "xref":
        old = int(val.split()[0])
        if doc.xref_get_key(old, "Matte")[0] != "null":  # the pixels just read are free of it
            soft = _copy_object(doc, old)
            doc.xref_set_key(soft, "Matte", "null")
            doc.xref_set_key(new, "SMask", f"{soft} 0 R")
    return new


def _copy_object(doc: pymupdf.Document, xref: int) -> int:
    new = doc.get_new_xref()
    doc.update_object(new, "<<>>")
    doc.xref_copy(xref, new)
    return new


def _form_images(doc: pymupdf.Document, page: pymupdf.Page, form: int) -> list[tuple[str, int]]:
    """(name, xref) of the images a group is made of. None may be hidden in further groups,
    and there may be no drawings among them."""
    groups = [x for x, _, invoker, *_ in page.get_xobjects() if invoker == form]
    paints = {op for *_, op, _ in _operators(doc.xref_stream(form) or b"")} & (_PAINT_PATH - {b"n"} | {b"sh", b"ID"})
    if groups or paints or doc.xref_get_key(form, "Resources")[0] == "null":
        raise ValueError("그림과 도형이 함께 묶인 그림이라 이 작업은 할 수 없습니다.")
    return [(im[7], im[0]) for im in page.get_images(full=True) if im[9] == form]


def _recolored_form(doc: pymupdf.Document, page: pymupdf.Page, form: int, look: Look, max_side: int | None) -> int:
    m = pymupdf.mupdf
    images = _form_images(doc, page, form)
    new = {name: _recolored(doc, xref, look, max_side) for name, xref in images}
    pdf, copy = m.pdf_document_from_fz_document(doc.this), _copy_object(doc, form)
    obj = m.pdf_new_indirect(pdf, copy, 0)
    res = m.pdf_copy_dict(m.pdf_dict_gets(obj, "Resources"))
    names = m.pdf_copy_dict(m.pdf_dict_gets(res, "XObject"))
    for name, xref in new.items():
        m.pdf_dict_puts(names, name, m.pdf_new_indirect(pdf, xref, 0))
    m.pdf_dict_puts(res, "XObject", names)
    m.pdf_dict_puts(obj, "Resources", res)
    return copy


# ---------------------------------------------------------------------- changing a picture
def read_look(doc: pymupdf.Document, pno: int, index: int) -> Look:
    return _Target(doc, pno, index).look()


def apply_look(doc: pymupdf.Document, pno: int, index: int, look: Look, max_side: int | None = None) -> int:
    """Show the picture as ``look`` says. ``max_side``: pixels are enough where colors
    change (for a preview)."""
    t = _Target(doc, pno, index)
    old = t.look()
    if look == old:
        return index
    if not (look.width > 0.01 and look.height > 0.01) or min(look.crop) < 0 or \
            look.crop[0] + look.crop[2] > 0.995 or look.crop[1] + look.crop[3] > 0.995:
        raise ValueError("그림의 크기가 올바르지 않습니다.")
    t._movable()
    t.remember()
    command = b""
    if look.brightness or look.contrast or look.saturation:
        if t.form:
            t.xref = _recolored_form(doc, t.page, t.xref, look, max_side)
        else:
            t.xref = _recolored(doc, t.xref or _from_inline(doc, t.page, t.command), look, max_side)
        command = _add_object(t.page, t.xref)
    if t.form and look.opacity != old.opacity and doc.xref_get_key(t.xref, "Group")[0] == "null":
        # as one piece, or its parts would shine through each other
        t.xref = _copy_object(doc, t.xref)
        doc.xref_set_key(t.xref, "Group", "<</S/Transparency>>")
        command = _add_object(t.page, t.xref)
    place = [replace(v, crop=(0.0,) * 4, opacity=1.0, brightness=0, contrast=0, saturation=0) for v in (old, look)]
    turn = None if place[0] == place[1] else t.to_display * ~old.matrix() * look.matrix() * ~t.to_display
    crop = t.set_crop(look.crop)
    t.redraw(turn, (crop, t.set_opacity(look.opacity)), command)
    if command:
        t.drop_unused()
    return index


def place_picture(doc: pymupdf.Document, pno: int, index: int, old, new) -> int:
    """Move and stretch a picture so that ``old`` (its ``shown``) becomes ``new``."""
    old, new = pymupdf.Rect(old), pymupdf.Rect(new)
    if old.is_empty or new.is_empty:
        raise ValueError("그림의 크기가 올바르지 않습니다.")
    kx, ky = new.width / old.width, new.height / old.height
    shift = pymupdf.Matrix(kx, 0, 0, ky, new.x0 - old.x0 * kx, new.y0 - old.y0 * ky)
    t = _Target(doc, pno, index)
    t.remember()
    return t.redraw(t.to_display * shift * ~t.to_display)


def replace_picture(doc: pymupdf.Document, pno: int, index: int, stream: bytes, keep_proportion: bool = True) -> int:
    """Another picture (the bytes of its file) in the place of this one: as large as fits
    into the visible part, turned the same way, with the same opacity."""
    t = _Target(doc, pno, index)
    t._movable()
    old = t.look()
    if t.found.ctm.a * t.found.ctm.d == t.found.ctm.b * t.found.ctm.c:
        raise ValueError("그림의 크기가 올바르지 않습니다.")
    t.remember()
    with pymupdf.open() as made:
        page = made.new_page()
        try:
            xref = page.insert_image(page.rect, stream=stream, keep_proportion=False)
        except Exception as ex:
            raise ValueError("그림 파일을 열 수 없습니다.") from ex
        w, h = (int(made.xref_get_key(xref, k)[1]) for k in ("Width", "Height"))
        m = pymupdf.mupdf
        source = m.pdf_new_indirect(m.pdf_document_from_fz_document(made.this), xref, 0)
        xref = m.pdf_to_num(m.pdf_graft_object(m.pdf_document_from_fz_document(doc.this), source))
    x0, y0, x1, y1 = old.crop
    room = old.width * (1 - x0 - x1), old.height * (1 - y0 - y1)
    k = min(room[0] / w, room[1] / h)
    size = (w * k, h * k) if keep_proportion else room
    mid = old.center
    new = Look(mid.x, mid.y, *size, old.angle)
    t.set_crop((0, 0, 0, 0))
    ctm = pymupdf.Matrix(1, 0, 0, -1, 0, 1) * new.matrix() * ~t.to_display * ~t.found.ctm
    t.redraw(None, (_code(ctm) + b" cm",), _add_object(t.page, xref))
    t.drop_unused()
    return index


def duplicate_picture(doc: pymupdf.Document, pno: int, index: int, shift: float = 14) -> int:
    """The same picture once more, a little aside and in front."""
    t = _Target(doc, pno, index)
    r, page = _around(t.found.visible()) * t.to_display, t.page.rect
    r.normalize()
    dx = shift if r.x1 + shift <= page.width or r.x0 < shift else -shift
    dy = shift if r.y1 + shift <= page.height or r.y0 < shift else -shift
    return t.on_top(t.to_display * pymupdf.Matrix(1, 0, 0, 1, dx, dy) * ~t.to_display, keep=True)


def remove_picture(doc: pymupdf.Document, pno: int, index: int) -> None:
    _Target(doc, pno, index).remove()


def bring_to_front(doc: pymupdf.Document, pno: int, index: int) -> int:
    """Draw the picture last. It becomes the last one of the page."""
    return _Target(doc, pno, index).on_top()


def send_to_back(doc: pymupdf.Document, pno: int, index: int) -> int:
    """Draw the picture first, but before a background that fills the page."""
    return _Target(doc, pno, index).at_the_back()


# ---------------------------------------------------------------------- taking a picture out
def _alone(doc: pymupdf.Document, index: int, scale: float) -> bytes:
    """The picture as the first page of ``doc`` shows it, with nothing else, as PNG."""
    t = _Target(doc, 0, index)
    t._movable()
    r = (_around(t.found.visible()) * t.to_display).normalize()
    t._write(t._block(None, (), t.command))
    scale = min(scale, 6000 / max(r.width, r.height))
    return doc[0].get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=r, alpha=True, annots=False).tobytes("png")


def _with_alpha(doc: pymupdf.Document, xref: int) -> bytes:
    """An image object as PNG, with its transparency."""
    pix, mask = _pixels(doc, xref)
    for key in ("SMask", "Mask"):
        kind, val = doc.xref_get_key(xref, key)
        if kind == "xref":
            mask = pymupdf.Pixmap(doc, int(val.split()[0]))
            break
    if mask is None:
        return pix.tobytes("png")
    if mask.n > 1:
        mask = pymupdf.Pixmap(pymupdf.csGRAY, mask)
    w, h = max(pix.width, mask.width), max(pix.height, mask.height)
    pix, mask = (p if (p.width, p.height) == (w, h) else pymupdf.Pixmap(p, w, h, None) for p in (pix, mask))
    return pymupdf.Pixmap(pix, mask).tobytes("png")


def picture_file(doc: pymupdf.Document, pno: int, index: int, as_seen: bool = False) -> tuple[bytes, str]:
    """(bytes, "jpg" or "png") of the picture: the file it was made of where that is stored,
    else a PNG. ``as_seen``: turned, cropped and so on like on the page, always PNG."""
    with pymupdf.open() as one:  # a copy, some of this changes the document
        one.insert_pdf(doc, from_page=pno, to_page=pno, annots=False, links=False)
        t = _Target(one, 0, index)
        look = t.look()
        plain = look == Look(look.cx, look.cy, look.width, look.height)
        xref = t.xref
        if t.form:
            try:
                images = _form_images(one, t.page, xref)
            except ValueError:
                images = []
            xref = images[0][1] if len(images) == 1 and plain else 0
        elif t.inline:
            xref = _from_inline(one, t.page, t.command)
        if not xref or _is_stencil(one, xref):
            return _alone(one, index, 300 / 72), "png"
        if as_seen:
            if not plain:
                px = max(int(one.xref_get_key(xref, "Width")[1]) / look.width,
                         int(one.xref_get_key(xref, "Height")[1]) / look.height)
                return _alone(one, index, max(1.0, px)), "png"
            return _with_alpha(one, xref), "png"
        if all(one.xref_get_key(xref, k)[0] == "null" for k in ("SMask", "Mask", "Decode")):
            stored = one.extract_image(xref)
            if stored and stored["ext"] in ("jpeg", "jpg", "png"):
                return stored["image"], stored["ext"].replace("jpeg", "jpg")
        return _with_alpha(one, xref), "png"
