"""Conversion of PDF pages to text, pictures, Word and Excel, and the way back.

Everything runs on this PC. ``progress`` is called as ``progress(done, total)``;
if it returns False the work is cancelled with InterruptedError and no file is left.
"""
from __future__ import annotations

import io
import os
import re
import shutil
import statistics
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Iterable

import pymupdf

from . import fonts, strokes
from .document import _with_visible_gaps

Progress = Callable[[int, int], object]
_BULLET = re.compile(r"\s*(?:[①-⑳㉮-㉻•▪■□○●◎▲△▶▷※◆◇★☆✓∙·*\-–—➢]|\(?\d{1,2}[.)](?!\d)|\(?[가-힣A-Za-z][.)]\s"
                     r"|제\s*\d+\s*[조관장절]|\[|【|<)")
_HANGUL = re.compile(r"[\u1100-\u11ff\u3130-\u318f\uac00-\ud7a3]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_TEXT_FLAGS = (pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP
               | pymupdf.TEXT_COLLECT_STYLES | pymupdf.TEXT_CID_FOR_UNKNOWN_UNICODE)


# ------------------------------------------------------------------- helpers
def _page_numbers(doc: pymupdf.Document, pages: Iterable[int] | None) -> list[int]:
    out = list(range(len(doc))) if pages is None else [int(p) for p in pages]
    if not out:
        raise ValueError("변환할 페이지가 없습니다.")
    if any(not 0 <= p < len(doc) for p in out):
        raise ValueError("문서에 없는 페이지 번호입니다.")
    return out


def _step(progress: Progress | None, done: int, total: int) -> None:
    if progress is not None and progress(done, total) is False:
        raise InterruptedError("변환을 취소했습니다.")


@contextmanager
def _finished_file(path: str | os.PathLike):
    """A temporary file that takes the place of ``path`` only if all went well."""
    target = Path(path)
    fd, tmp = tempfile.mkstemp(suffix=".tmp", dir=str(target.parent))
    os.close(fd)
    try:
        yield tmp
        try:
            os.replace(tmp, target)
        except PermissionError:
            raise RuntimeError(f"'{target.name}' 파일에 쓸 수 없습니다. "
                               "다른 프로그램에서 열려 있으면 닫고 다시 해 주세요.") from None
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


# ------------------------------------------------------------ page contents
@dataclass(frozen=True)
class Style:
    font: str
    size: float
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    color: int = 0


@dataclass
class Box:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def mid(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass
class Frag(Box):
    """A piece of a line of text without wide gaps."""
    runs: list[tuple[str, Style]] = field(default_factory=list)
    block: int = 0
    visible: bool = True
    level: bool = True  # written horizontally

    @property
    def text(self) -> str:
        return "".join(t for t, _ in self.runs)

    @property
    def size(self) -> float:
        n: dict[float, int] = {}
        for t, s in self.runs:
            n[s.size] = n.get(s.size, 0) + len(t.strip())
        return max(n, key=n.get) if n else 10.0


@dataclass
class Picture(Box):
    xrefs: tuple[int, ...] = ()
    drawn: bool = False  # line art: has to be rendered
    behind: bool = False  # rules and frames, put behind the text where they were


@dataclass
class Cell(Box):
    row: int = 0
    col: int = 0
    rows: int = 1
    cols: int = 1
    fill: str | None = None
    items: list[Box] = field(default_factory=list)


@dataclass
class Table(Box):
    xs: list[float] = field(default_factory=list)
    ys: list[float] = field(default_factory=list)
    cells: list[Cell] = field(default_factory=list)


@dataclass
class Columns(Box):
    parts: list[list[Box]] = field(default_factory=list)


@dataclass
class Layout:
    pno: int
    width: float
    height: float
    items: list[Box]
    frags: list[Frag]
    graphic: bool  # a slide or drawing: text placed freely over a picture
    art: list[Picture] = field(default_factory=list)


@contextmanager
def _upright(doc: pymupdf.Document, pno: int):
    """The page without /Rotate, so that all coordinates are those on the screen."""
    if not doc[pno].rotation:
        yield doc[pno]
        return
    with pymupdf.open() as tmp:
        tmp.insert_pdf(doc, from_page=pno, to_page=pno)
        tmp[0].remove_rotation()
        yield tmp[0]


def _outlined(page: pymupdf.Page) -> set[tuple[int, int, int]]:
    """(character, x, y) of letters made bold by drawing them again as outlines."""
    return {(c[0], round(c[2][0]), round(c[2][1]))
            for span in page.get_texttrace() if span["type"] == 1 for c in span["chars"]}


def _read_frags(page: pymupdf.Page, cells: list[Cell]) -> list[Frag]:
    """Text of the page; lines are cut at wide gaps and at borders of table cells."""
    out: list[Frag] = []
    outlined = _outlined(page)

    def cell_of(c) -> int:
        x, y = (c["bbox"][0] + c["bbox"][2]) / 2, (c["bbox"][1] + c["bbox"][3]) / 2
        return next((i for i, k in enumerate(cells) if k.x0 <= x < k.x1 and k.y0 <= y < k.y1), -1)

    for b, block in enumerate(page.get_text("rawdict", flags=_TEXT_FLAGS)["blocks"]):
        for line in block.get("lines", []):
            level = line["dir"][0] > 0.99
            frag, where, end = None, -1, 0.0
            for span in line["spans"]:
                kind = span.get("char_flags", 16)
                visible = bool(kind & (16 | 32)) and span.get("alpha", 255) > 0
                bold = bool(span["flags"] & 16 or kind & 8 or (kind & 48) == 48)
                bold = bold or fonts.split_style(span["font"])[1]
                if outlined and not bold:
                    marks = [(ord(c["c"]), round(c["origin"][0]), round(c["origin"][1])) in outlined
                             for c in span["chars"] if not c["c"].isspace()]
                    bold = sum(marks) > 0.6 * len(marks)
                style = Style(fonts.strip_subset(span["font"]), round(span["size"] * 2) / 2 or 0.5, bold,
                              bool(span["flags"] & 2), bool(kind & 2), bool(kind & 1),
                              span["color"] if visible else 0)
                chars = _with_visible_gaps(span["chars"], line["dir"], span["size"])
                if (frag and chars and level and frag.runs[-1][0][-1:] != " " and not chars[0]["c"].isspace()
                        and chars[0]["bbox"][0] - end > 0.15 * span["size"]):
                    frag.runs.append((" ", frag.runs[-1][1]))  # a gap between two styles
                for c in chars:
                    ch = _CONTROL.sub("", c["c"]).replace("\xa0", " ").replace("\t", " ")
                    if not ch:
                        continue
                    x0, y0, x1, y1 = c["bbox"]
                    here = where if ch.isspace() else (cell_of(c) if cells else -1)
                    wide = level and (x0 - end > 1.5 * span["size"]
                                      or ch == " " and x1 - x0 > 1.8 * span["size"])
                    if frag is None or here != where or wide:
                        if ch.isspace():
                            if wide:
                                frag = None
                            continue
                        frag = Frag(x0, y0, x1, y1, [], b, visible, level)
                        out.append(frag)
                        where = here
                    if frag.runs and frag.runs[-1][1] == style:
                        frag.runs[-1] = (frag.runs[-1][0] + ch, style)
                    else:
                        frag.runs.append((ch, style))
                    end = x1
                    if not ch.isspace():
                        frag.x1 = max(frag.x1, x1)
                        frag.y0, frag.y1 = min(frag.y0, y0), max(frag.y1, y1)
    return [f for f in out if f.text.strip()]


def _merge_values(values: Iterable[float], tolerance: float = 2.0) -> list[float]:
    groups: list[list[float]] = []
    for v in sorted(values):
        if groups and v - groups[-1][-1] <= tolerance:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [sum(g) / len(g) for g in groups]


def _fill_of(rect: pymupdf.Rect, drawings: list[dict]) -> str | None:
    """Colour painted behind a table cell."""
    inner = rect + (1, 1, -1, -1)
    found = None
    for d in drawings:
        if d.get("fill") and (d.get("fill_opacity") or 0) > 0.05 and abs(d["rect"] & inner) > 0.9 * abs(inner):
            found = d
    if not found:
        return None
    alpha = found.get("fill_opacity", 1) or 1
    rgb = [round(255 * (1 - alpha + alpha * v)) for v in found["fill"]]
    return None if min(rgb) > 250 else "%02X%02X%02X" % tuple(rgb)


def _make_table(rects: list[pymupdf.Rect], drawings: list[dict]) -> Table | None:
    rects = [r for r in rects if r.width > 2 and r.height > 2]
    xs = _merge_values(v for r in rects for v in (r.x0, r.x1))
    ys = _merge_values(v for r in rects for v in (r.y0, r.y1))
    if len(xs) < 2 or len(ys) < 2:
        return None

    def nearest(values, v):
        return min(range(len(values)), key=lambda i: abs(values[i] - v))

    cells, taken = [], set()
    for r in rects:
        c0, c1, r0, r1 = nearest(xs, r.x0), nearest(xs, r.x1), nearest(ys, r.y0), nearest(ys, r.y1)
        slots = {(i, j) for i in range(r0, r1) for j in range(c0, c1)}
        if not slots or slots & taken:
            continue
        taken |= slots
        cells.append(Cell(xs[c0], ys[r0], xs[c1], ys[r1], r0, c0, r1 - r0, c1 - c0, _fill_of(r, drawings)))
    return Table(xs[0], ys[0], xs[-1], ys[-1], xs, ys, cells) if cells else None


def _is_chart(table: Table, drawings: list[dict]) -> bool:
    """A schedule or diagram drawn on a grid: arrows, dots and curves among the lines."""
    shapes = arrows = 0
    for d in drawings:
        if not _touch(d["rect"], pymupdf.Rect(table.x0, table.y0, table.x1, table.y1), -1):
            continue
        slanted = any(i[0] == "c" or i[0] == "l" and abs(i[1].x - i[2].x) > 1 and abs(i[1].y - i[2].y) > 1
                      for i in d["items"])
        shapes += slanted
        arrows += slanted and bool(d.get("fill"))
    return shapes > 20 or arrows > 0 and len(table.cells) < 12


def _find_tables(page: pymupdf.Page, drawings: list[dict]) -> list[Table]:
    # tables are recognised by their lines; coloured areas behind text are none
    rules = [d for d in drawings if d.get("color") or (
        d.get("fill") and min(d["fill"]) < 0.98 and min(d["rect"].width, d["rect"].height) < 3)]
    if len(rules) < 2 or len(rules) > 20000:
        return []
    out = []
    # without the layout model: it is slow and misses small tables
    for t in page.find_tables(paths=rules, use_layout=False).tables:
        cells = [pymupdf.Rect(c) for c in t.cells if c]
        if len(cells) > 1:
            table = _make_table(cells, drawings)
            if table and len(table.cells) > 1 and not _is_chart(table, drawings):
                out.append(table)
    return out


def _find_boxes(clusters: list[tuple[pymupdf.Rect, list[dict]]], tables: list[Table], frags: list[Frag],
                drawings: list[dict], height: float) -> list[Table]:
    """Frames around text: treated as tables with one cell."""
    out: list[Table] = []
    for rect, parts in sorted(clusters, key=lambda c: -abs(c[0])):
        if rect.width < 60 or not 12 < rect.height < 0.6 * height:
            continue
        if any(pymupdf.Rect(t.x0, t.y0, t.x1, t.y1).intersects(rect) for t in tables + out):
            continue
        frame = [d for d in parts if d.get("color") or min(d["rect"].width, d["rect"].height) < 3]
        edge = pymupdf.Rect()
        for d in frame:
            edge |= d["rect"]
        if not frame or len(parts) > 12 or max(abs(a - b) for a, b in zip(edge, rect)) > 3:
            continue
        sides = [any(d["rect"].height > 0.9 * rect.height and abs(d["rect"][i] - rect[i]) < 3 for d in frame)
                 for i in (0, 2)]
        inside = [f for f in frags if f.level and pymupdf.Rect(f.x0, f.mid, f.x1, f.mid + 0.1) in rect]
        if all(sides) and inside:
            table = _make_table([rect], drawings)
            if table:
                out.append(table)
    return out


def _find_pictures(page: pymupdf.Page) -> list[Picture]:
    bounds = pymupdf.Rect(0, 0, page.rect.width, page.rect.height)
    pics: list[Picture] = []
    for info in page.get_image_info(xrefs=True):
        r = pymupdf.Rect(info["bbox"]) & bounds
        if r.is_empty or r.width < 4 or r.height < 4:
            continue
        pic = Picture(*r, xrefs=(info["xref"],))
        for other in [p for p in pics if p.x0 < r.x1 + 1 and r.x0 < p.x1 + 1
                      and p.y0 < r.y1 + 1 and r.y0 < p.y1 + 1]:  # strips of one picture
            pics.remove(other)
            pic = Picture(min(pic.x0, other.x0), min(pic.y0, other.y0), max(pic.x1, other.x1),
                          max(pic.y1, other.y1), other.xrefs + pic.xrefs)
        pics.append(pic)
    return pics


def _inside(item: Box, box: Box) -> bool:
    x = (item.x0 + item.x1) / 2
    return box.x0 <= x < box.x1 and box.y0 <= item.mid < box.y1


def _touch(a: pymupdf.Rect, b: pymupdf.Rect, margin: float = 0.5) -> bool:
    """Overlap that also counts for lines, whose rectangle has no area."""
    return (a.x0 < b.x1 + margin and b.x0 < a.x1 + margin and a.y0 < b.y1 + margin and b.y0 < a.y1 + margin)


def _is_art(fig: Box, parts: list[dict], frags: list[Frag]) -> bool:
    """Line art worth keeping: visible, and not just the underline of a text."""
    if not any(d.get("color") or d.get("fill") and min(d["fill"]) < 0.98 for d in parts):
        return False
    return not (fig.height < 3 and any(
        any(s.underline or s.strike for _, s in f.runs) and f.x0 - 3 < fig.x0 and fig.x1 < f.x1 + 3
        and f.y0 < fig.y0 < f.y1 + 3 for f in frags))


def _analyse(doc: pymupdf.Document, pno: int, pictures: bool = True) -> Layout:
    with _upright(doc, pno) as page:
        width, height = page.rect.width, page.rect.height
        area = width * height
        drawings = page.get_drawings()
        tables = _find_tables(page, drawings)
        frags = _read_frags(page, [c for t in tables for c in t.cells])
        pics = _find_pictures(page) if pictures else []

        letters = sum(len(f.text) for f in frags)
        tabled = sum(len(f.text) for f in frags if any(_inside(f, t) for t in tables))
        hidden = bool(frags) and not any(f.visible for f in frags)
        if hidden:  # recognised text over a scan: the text replaces the picture
            pics = [p for p in pics if p.width * p.height < 0.5 * area]
        backs = [Box(*(d["rect"] & page.rect)) for d in drawings if d.get("fill") and min(d["fill"]) < 0.98]
        backs = [b for b in backs + pics if b.width * b.height > 0.25 * area]
        behind = sum(len(f.text) for f in frags if any(_inside(f, b) for b in backs))
        graphic = pictures and not hidden and (
            not frags and bool(pics or drawings)
            or tabled < 0.4 * letters and (behind > 0.3 * letters or len(drawings) > 1000
                                           or width > height and bool(pics or drawings)))
        art: list[Picture] = []

        if not graphic and drawings and len(drawings) < 1000:
            rects = page.cluster_drawings(drawings=drawings)
            clusters = [(r, [d for d in drawings if _touch(d["rect"], r)]) for r in rects]
            tables += _find_boxes(clusters, tables, frags, drawings, height)
            if pictures and not hidden:
                for r, parts in clusters:
                    fig = Picture(*(r & page.rect), drawn=True)
                    curves = sum(i[0] == "c" for d in parts for i in d["items"])
                    if any(_touch(pymupdf.Rect(t.x0, t.y0, t.x1, t.y1), r, -1) for t in tables):
                        continue
                    if (curves < 8 or fig.width < 15 or fig.height < 15 or fig.width * fig.height > 0.6 * area):
                        if _is_art(fig, parts, frags):
                            art.append(Picture(fig.x0 - 1, fig.y0 - 1, fig.x1 + 1, fig.y1 + 1,
                                               drawn=True, behind=True))
                        continue
                    inner = [f for f in frags if _inside(f, fig)]
                    if sum(len(f.text) for f in inner) < 200:  # labels stay part of the figure
                        frags = [f for f in frags if f not in inner]
                        pics = [p for p in pics if not _inside(p, fig)] + [fig]
                graphic = len(art) > 60  # too much to keep in step with the text

    loose: list[Box] = []
    cells = [c for t in tables for c in t.cells]
    for item in [*frags, *pics]:
        home = next((c for c in cells if _inside(item, c)), None)
        if home and isinstance(item, Frag) and home.y1 - item.y1 < 0.35 * item.height:
            # the border of the cell was taken for an underline
            item.runs = [(t, replace(s, underline=False)) for t, s in item.runs]
        (home.items if home else loose).append(item)
    for t in tables:
        for c in t.cells:
            c.items = _arrange(c.items)
    tables = [t for t in tables if any(c.items for c in t.cells)]
    return Layout(pno, width, height, _arrange(loose + tables), frags, graphic, art)


# ------------------------------------------------------------- reading order
def _rows(items: Iterable[Box]) -> list[list[Box]]:
    """Items side by side, from top to bottom."""
    rows: list[list[Box]] = []
    for item in sorted(items, key=lambda i: i.mid):
        if rows and isinstance(item, Frag):
            for other in rows[-1]:
                if (isinstance(other, Frag) and
                        min(item.y1, other.y1) - max(item.y0, other.y0) > 0.5 * min(item.height, other.height)):
                    rows[-1].append(item)
                    break
            else:
                rows.append([item])
        else:
            rows.append([item])
    return [sorted(r, key=lambda i: i.x0) for r in rows]


def _gutter(items: list[Box]) -> float | None:
    """x of an empty strip between two columns of running text."""
    left, right = min(i.x0 for i in items), max(i.x1 for i in items)
    best, end = None, None
    for i in sorted(items, key=lambda i: i.x0):
        if end is not None and i.x0 - end >= 9 and (best is None or i.x0 - end > best[1] - best[0]):
            best = (end, i.x0)
        end = i.x1 if end is None else max(end, i.x1)
    if best is None:
        return None
    x = sum(best) / 2
    for a, b, side in ((left, best[0], [i for i in items if i.x1 <= x]),
                       (best[1], right, [i for i in items if i.x0 >= x])):
        texts = [i for i in side if isinstance(i, Frag)]
        if b - a < 0.2 * (right - left) or len(_rows(texts)) < 4:
            return None
        if statistics.mean(t.width for t in texts) < 0.6 * (b - a):  # labels, not running text
            return None
    return x


def _arrange(items: list[Box]) -> list[Box]:
    """Reading order; text in columns is put into ``Columns`` items."""
    tables = sorted((i for i in items if isinstance(i, Table)), key=lambda t: t.x0)
    for a, b in ((a, b) for i, a in enumerate(tables) for b in tables[i + 1:]):
        if a.x1 <= b.x0 + 1 and min(a.y1, b.y1) - max(a.y0, b.y0) > 0.5 * min(a.height, b.height):
            x, top, bottom = (a.x1 + b.x0) / 2, min(a.y0, b.y0), max(a.y1, b.y1)
            band = [i for i in items if top <= i.mid <= bottom and not i.x0 < x - 1 < x + 1 < i.x1]
            pair = Columns(min(i.x0 for i in band), min(i.y0 for i in band), max(i.x1 for i in band),
                           max(i.y1 for i in band), [_arrange([i for i in band if (i.x0 < x - 1) == side])
                                                     for side in (True, False)])
            return _arrange([i for i in items if not any(i is j for j in band)] + [pair])
    if len(items) < 8:
        return [i for row in _rows(items) for i in row]
    span = max(i.x1 for i in items) - min(i.x0 for i in items)
    out: list[Box] = []
    band: list[Box] = []

    def flush():
        if not band:
            return
        x = _gutter(band)
        if x is None:
            out.extend(i for row in _rows(band) for i in row)
        else:
            parts = [_arrange([i for i in band if i.x1 <= x]), _arrange([i for i in band if i.x0 >= x])]
            out.append(Columns(min(i.x0 for i in band), min(i.y0 for i in band),
                               max(i.x1 for i in band), max(i.y1 for i in band), parts))
        band.clear()

    for item in sorted(items, key=lambda i: i.mid):
        if item.width > 0.6 * span:
            flush()
            out.append(item)
        else:
            band.append(item)
    flush()
    if any(isinstance(i, Columns) for i in out):
        return out
    return [i for row in _rows(items) for i in row]


def _text_rows(items: list[Box]) -> list[tuple[Box, list[str]]]:
    """(place, texts side by side) of all the text, in reading order."""
    out: list[tuple[Box, list[str]]] = []
    run: list[Box] = []

    def flush():
        for row in _rows(run):
            out.append((Box(row[0].x0, min(f.y0 for f in row), row[-1].x1, max(f.y1 for f in row)),
                        [f.text.strip() for f in row]))
        run.clear()

    for item in items:
        if isinstance(item, Frag):
            run.append(item)
            continue
        flush()
        if isinstance(item, Columns):
            for part in item.parts:
                out.extend(_text_rows(part))
        elif isinstance(item, Table):
            for r in range(len(item.ys) - 1):
                cells = sorted((c for c in item.cells if c.row == r), key=lambda c: c.col)
                if cells:
                    out.append((Box(item.x0, item.ys[r], item.x1, item.ys[r + 1]),
                                [_cell_text(c, " ") for c in cells]))
    flush()
    return out


def _cell_text(cell: Cell, newline: str = "\n") -> str:
    return newline.join(" ".join(texts) for _, texts in _text_rows(cell.items))


# --------------------------------------------------------------------- text
def to_text(doc: pymupdf.Document, path: str | os.PathLike, pages: Iterable[int] | None = None) -> None:
    """Plain text (UTF-8 with BOM); table cells are separated by tabs."""
    chunks = []
    for pno in _page_numbers(doc, pages):
        lines: list[str] = []
        last: Box | None = None
        for place, texts in _text_rows(_analyse(doc, pno, pictures=False).items):
            if last is not None and place.y0 - last.y1 > 0.9 * min(place.height, last.height):
                lines.append("")
            lines.append("\t".join(texts))
            last = place
        chunks.append("\n".join(lines))
    with _finished_file(path) as tmp:
        with open(tmp, "w", encoding="utf-8-sig", newline="\r\n") as f:
            f.write("\n\n".join(chunks) + "\n")


# ------------------------------------------------------------------- images
def to_images(doc: pymupdf.Document, out_dir: str | os.PathLike, stem: str, *, fmt: str = "png",
              dpi: int = 200, pages: Iterable[int] | None = None,
              progress: Progress | None = None) -> list[Path]:
    """One picture per page, named ``stem_001.png``. Existing files are kept."""
    fmt = fmt.lower().lstrip(".")
    if fmt == "jpeg":
        fmt = "jpg"
    if fmt not in ("png", "jpg"):
        raise ValueError("그림 형식은 PNG 또는 JPG만 쓸 수 있습니다.")
    numbers = _page_numbers(doc, pages)
    folder = Path(out_dir)
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .") or "page"
    digits = max(3, len(str(len(doc))))
    out: list[Path] = []
    try:
        for i, pno in enumerate(numbers):
            _step(progress, i, len(numbers))
            pix = doc[pno].get_pixmap(dpi=dpi, alpha=False)
            data = pix.tobytes("jpeg", jpg_quality=92) if fmt == "jpg" else pix.tobytes("png")
            base, n = f"{stem}_{pno + 1:0{digits}d}", 1
            while True:
                target = folder / (f"{base}.{fmt}" if n == 1 else f"{base} ({n}).{fmt}")
                try:
                    with open(target, "xb") as f:
                        out.append(target)
                        f.write(data)
                    break
                except FileExistsError:
                    n += 1
        _step(progress, len(numbers), len(numbers))
    except BaseException:
        for p in out:
            p.unlink(missing_ok=True)
        raise
    return out


# --------------------------------------------------------------------- Word
@dataclass
class Para(Box):
    """Rows of one paragraph; a row of several pieces gets tab stops."""
    rows: list[list[Frag]] = field(default_factory=list)

    @property
    def size(self) -> float:
        return max(f.size for f in self.rows[0])

    @property
    def pitch(self) -> float:
        if len(self.rows) > 1:
            return (_row_mid(self.rows[-1]) - _row_mid(self.rows[0])) / (len(self.rows) - 1)
        return 1.25 * max(s.size for f in self.rows[0] for _, s in f.runs)


def _row_mid(row: list[Frag]) -> float:
    return statistics.mean(f.mid for f in row)


def _first_word_width(frag: Frag) -> float:
    text = frag.text.strip()
    word = text.split()[0] if text else ""
    return frag.width * len(word) / max(1, len(text))


def _paragraphs(frags: list[Frag], left: float, right: float) -> list[Para]:
    """Join lines that were broken only because the line was full."""
    out: list[Para] = []
    for row in _rows(frags):
        box = (row[0].x0, min(f.y0 for f in row), row[-1].x1, max(f.y1 for f in row))
        last = out[-1] if out else None
        if last and len(row) == 1 and len(last.rows[-1]) == 1:
            f, prev = row[0], last.rows[-1][0]
            size, pitch = last.size, f.mid - prev.mid
            full = prev.x1 + 0.25 * size + _first_word_width(f) > right
            centred = (prev.x0 - left > size and abs(prev.x0 - left - right + prev.x1) < 1.5 * size
                       and abs(prev.x0 - f.x0) > 0.5 * size)
            if len(last.rows) == 1:
                aligned = -4 * size < f.x0 - prev.x0 < 4 * size
                regular = pitch < 2.1 * size
            else:
                aligned = abs(f.x0 - prev.x0) < 0.6 * size
                regular = abs(pitch - last.pitch) < 0.2 * last.pitch
            if (full and prev.width > 4 * size and not centred and aligned and regular and abs(f.size - size) < 0.12 * size and f.level == prev.level
                    and not _BULLET.match(f.text)):
                last.rows.append(row)
                last.x0, last.x1, last.y1 = min(last.x0, box[0]), max(last.x1, box[2]), box[3]
                continue
        out.append(Para(*box, rows=[row]))
    return out


class _WordWriter:
    def __init__(self) -> None:
        import docx
        from docx.oxml import OxmlElement, parse_xml
        from docx.oxml.ns import qn
        from docx.shared import Pt
        self.element, self.parse, self.qn, self.Pt = OxmlElement, parse_xml, qn, Pt
        self.doc = docx.Document()
        self.faces: dict[tuple, tuple[str, pymupdf.Font | None]] = {}
        self.shape_id = 1000
        self._prepare()

    def _prepare(self) -> None:
        normal = self.doc.styles["Normal"]
        fmt = normal.paragraph_format
        fmt.space_before = fmt.space_after = self.Pt(0)
        fmt.widow_control = False
        ppr = normal.element.get_or_add_pPr()
        for tag in ("w:autoSpaceDE", "w:autoSpaceDN"):  # no extra gaps between Hangul and digits
            el = self.element(tag)
            el.set(self.qn("w:val"), "0")
            ppr.insert_element_before(el, "w:bidi", "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind",
                                      "w:contextualSpacing", "w:mirrorIndents", "w:jc", "w:outlineLvl")
        self._fonts(normal.element.get_or_add_rPr(), "맑은 고딕")
        normal.font.size = self.Pt(10)
        for lang in self.doc.styles.element.iter(self.qn("w:lang")):
            lang.set(self.qn("w:eastAsia"), "ko-KR")
        settings = self.doc.settings.element
        compat = settings.find(self.qn("w:compat"))
        if compat is None:
            compat = self.element("w:compat")
            settings.append(compat)
        mode = self.element("w:compatSetting")
        for k, v in (("name", "compatibilityMode"), ("uri", "http://schemas.microsoft.com/office/word"),
                     ("val", "15")):
            mode.set(self.qn(f"w:{k}"), v)
        compat.append(mode)

    def _fonts(self, rpr, name: str) -> None:
        el = rpr.find(self.qn("w:rFonts"))
        if el is None:
            el = self.element("w:rFonts")
            rpr.insert(0, el)
        for key in list(el.attrib):
            del el.attrib[key]
        for key in ("ascii", "hAnsi", "eastAsia", "cs"):
            el.set(self.qn(f"w:{key}"), name)

    # ---------------------------------------------------------------- fonts
    def face(self, style: Style) -> tuple[str, pymupdf.Font | None]:
        """Name of an installed font for Word, and the font itself for measuring."""
        key = (style.font, style.bold, style.italic)
        if key not in self.faces:
            entry = (fonts.find_system_face(style.font, style.bold, style.italic)
                     or fonts.substitute_face(style.font, style.bold, fonts.looks_serif(style.font)))
            self.faces[key] = ((entry.family.lstrip("@"), fonts.load_face(entry)) if entry and entry.family
                               else (style.font or "맑은 고딕", None))
        return self.faces[key]

    def fit_spacing(self, para: Para) -> float:
        """Character spacing that gives the text the width it has in the PDF."""
        actual = natural = 0.0
        count = 0
        for row in para.rows:
            for f in row:
                width, n = 0.0, 0
                for text, style in f.runs:
                    font = self.face(style)[1]
                    if font is None or (_HANGUL.search(text) and not fonts.covers(font, text)):
                        return 0.0
                    width += font.text_length(text, fontsize=style.size)
                    n += len(text)
                tail = len(f.text) - len(f.text.rstrip())
                if tail:
                    text, style = f.runs[-1]
                    width -= self.face(style)[1].text_length(" ", fontsize=style.size) * tail
                actual, natural, count = actual + f.width, natural + width, count + n - tail
        if count < 2:
            return 0.0
        size = para.size
        spacing = (0.99 * actual - natural) / count
        return max(-0.15 * size, min(0.3 * size, spacing)) if abs(spacing) > 0.01 * size else 0.0

    # ----------------------------------------------------------- paragraphs
    def write_para(self, p, para: Para, left: float, right: float, tallest: float = 1000.0) -> None:
        from docx.enum.text import WD_ALIGN_PARAGRAPH as ALIGN, WD_LINE_SPACING
        fmt, size = p.paragraph_format, para.size
        fmt.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        fmt.line_spacing = self.Pt(round(min(para.pitch, tallest), 1))
        rows = para.rows
        gaps = [(r[0].x0 - left, right - r[-1].x1) for r in rows]
        spacing = self.fit_spacing(para)

        if len(rows[0]) > 1:
            fmt.left_indent = self.Pt(max(0, gaps[0][0]))
            for f in rows[0][1:]:
                fmt.tab_stops.add_tab_stop(self.Pt(max(1, f.x0 - left)))
        elif all(a > 0.8 * size and abs(a - b) < max(4, 0.06 * (a + b)) for a, b in gaps):
            p.alignment = ALIGN.CENTER
        elif all(b < 0.8 * size and a > 0.3 * (right - left) and a > 2 * size for a, b in gaps):
            p.alignment = ALIGN.RIGHT
            fmt.right_indent = self.Pt(max(0, min(b for _, b in gaps)))
        else:
            first = gaps[0][0]
            rest = min(a for a, _ in gaps[1:]) if len(rows) > 1 else first
            fmt.left_indent = self.Pt(max(0, rest))
            if len(rows) == 1 and gaps[0][1] < 1.5 * size and tallest == 1000.0:
                fmt.right_indent = self.Pt(-0.7 * size)  # so that it does not wrap for a hair's breadth
            if abs(first - rest) > 0.5:
                fmt.first_line_indent = self.Pt(first - max(0, rest))
            free = min(b for _, b in gaps)
            if len(rows) > 1 and free > size:  # beside a picture, for example
                fmt.right_indent = self.Pt(free)
                gaps = [(a, b - free) for a, b in gaps]
            if len(rows) > 1 and all(b < 0.6 * size for _, b in gaps[:-1]):
                p.alignment = ALIGN.JUSTIFY

        runs: list[tuple[str, Style]] = []

        def put(text, style):
            if runs and runs[-1][1] == style:
                runs[-1] = (runs[-1][0] + text, style)
            elif text:
                runs.append((text, style))

        cut = False
        trailing = any(r[-1].text.endswith(" ") for r in rows)
        for n, row in enumerate(rows):
            for k, f in enumerate(row):
                if k:
                    put("\t", f.runs[0][1])
                pieces = list(f.runs)
                if k == 0 and pieces:
                    pieces[0] = (pieces[0][0].lstrip(" "), pieces[0][1])
                for text, style in pieces:
                    put(text, style)
            if n + 1 < len(rows) and runs:
                text, style = runs[-1]
                following = rows[n + 1][0].text[:1]
                if text.endswith("-") and len(text) > 1 and text[-2].isalpha() and following.islower():
                    runs[-1] = (text[:-1], style)
                elif text.endswith(" "):
                    pass
                elif not (trailing and _HANGUL.match(text[-1]) and _HANGUL.match(following)):
                    put(" ", style)
                else:  # files that keep the space at line ends tell where a word was cut
                    cut = True
        if runs:
            runs[-1] = (runs[-1][0].rstrip(" "), runs[-1][1])
        if cut:  # let Word break Korean lines between any two syllables, too
            el = self.element("w:wordWrap")
            el.set(self.qn("w:val"), "0")
            p._p.get_or_add_pPr().insert_element_before(
                el, "w:overflowPunct", "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN", "w:bidi", "w:adjustRightInd",
                "w:snapToGrid", "w:spacing", "w:ind", "w:contextualSpacing", "w:mirrorIndents",
                "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment", "w:outlineLvl", "w:rPr")
        for text, style in runs:
            if text:
                self.write_run(p, text, style, spacing)

    def write_run(self, p, text: str, style: Style, spacing: float) -> None:
        from docx.shared import RGBColor
        run = p.add_run(text)
        self._fonts(run._r.get_or_add_rPr(), self.face(style)[0])
        font = run.font
        font.size = self.Pt(style.size)
        font.bold, font.italic = style.bold or None, style.italic or None
        font.underline, font.strike = style.underline or None, style.strike or None
        if style.color:
            font.color.rgb = RGBColor(style.color >> 16 & 255, style.color >> 8 & 255, style.color & 255)
        if abs(spacing) >= 0.05:
            el = self.element("w:spacing")
            el.set(self.qn("w:val"), str(round(spacing * 20)))
            run._r.rPr.insert_element_before(el, "w:w", "w:kern", "w:position", "w:sz", "w:szCs", "w:highlight",
                                             "w:u", "w:effect", "w:bdr", "w:shd", "w:vertAlign", "w:lang")

    def spacer(self, container, height: float):
        """An empty paragraph of a given height."""
        from docx.enum.text import WD_LINE_SPACING
        p = container.add_paragraph()
        p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        p.paragraph_format.line_spacing = self.Pt(max(1, min(1500, round(height, 1))))
        return p

    # ----------------------------------------------------------------- flow
    def write_flow(self, container, items: list[Box], left: float, right: float, top: float,
                   source: pymupdf.Page, new_page: bool = False, in_cell: bool = False,
                   art: Iterable[Picture] = (), tallest: float = 1000.0) -> None:
        """Write items below each other, keeping the vertical distances."""
        y = top
        last = None      # last paragraph written, if nothing followed it
        pending: list[Frag] = []
        rows_y = [(f.y0, f.y1) for f in items if isinstance(f, Frag)]

        def begin(at: float):
            """Start the page with an empty paragraph: Word drops the space above
            the first paragraph of a page."""
            nonlocal new_page, y, last
            if new_page:
                last = self.spacer(container, max(1, at - y))
                last.paragraph_format.page_break_before = True
                y = max(y + 1, at)
                new_page = False

        def flush():
            nonlocal y, last
            for para in _paragraphs(pending, left, text_right):
                start = _row_mid(para.rows[0]) - para.pitch / 2
                begin(start)
                p = container.add_paragraph()
                self.write_para(p, para, left, right, tallest)
                p.paragraph_format.space_before = self.Pt(max(0, round(start - y, 1)))
                y = max(y, start) + para.pitch * len(para.rows)
                last = p
            pending.clear()

        def before_block(block_top: float):
            """The gap above a table: tables have no spacing of their own."""
            nonlocal y, last
            begin(block_top)
            gap = block_top - y
            if last is None:
                self.spacer(container, max(1, gap))
            elif gap > 0:
                last.paragraph_format.space_after = self.Pt(round(gap, 1))
            y = max(y, block_top)

        if art:
            begin(y)
            if last is None:
                last, y = self.spacer(container, 1), y + 1
            for pic in art:
                self.float_picture(last, _picture_bytes(source, pic), pic)
        text_right = max([i.x1 for i in items if isinstance(i, Frag)], default=right)
        if in_cell:
            text_right = max(text_right, right - 6)
        for item in items:
            if isinstance(item, Frag):
                pending.append(item)
                continue
            flush()
            if isinstance(item, Picture):
                data = _picture_bytes(source, item)
                beside = any(min(b, item.y1) - max(a, item.y0) > 2 for a, b in rows_y)
                if beside and not in_cell:  # next to text: fixed place on the page
                    begin(y)
                    if last is None:
                        last = self.spacer(container, 1)
                    self.float_picture(last, data, item)
                    continue
                begin(item.y0)
                p = container.add_paragraph()
                p.paragraph_format.space_before = self.Pt(max(0, round(item.y0 - y, 1)))
                p.paragraph_format.line_spacing = 1.0
                width = min(item.width, right - left)
                p.add_run().add_picture(io.BytesIO(data), width=self.Pt(width),
                                        height=self.Pt(item.height * width / item.width))
                a, b = item.x0 - left, right - item.x1
                if abs(a - b) < 0.06 * (right - left):
                    p.alignment = 1
                else:
                    p.paragraph_format.left_indent = self.Pt(max(0, min(a, right - left - width)))
                y, last = max(y, item.y0) + item.height, p
            elif isinstance(item, Table):
                before_block(item.y0)
                self.write_table(container, item, left, source)
                y, last = item.y1 + 0.5 * len(item.ys), None  # the lines take room in Word
            elif isinstance(item, Columns):
                before_block(item.y0)
                edges = [item.x0]
                for a, b in zip(item.parts, item.parts[1:]):
                    edges.append((max(i.x1 for i in a) + min(i.x0 for i in b)) / 2)
                edges.append(item.x1 + 2)
                cells = [Cell(x0, item.y0, x1, item.y1, 0, i, items=part)
                         for i, (x0, x1, part) in enumerate(zip(edges, edges[1:], item.parts))]
                self.write_table(container, Table(item.x0, item.y0, edges[-1], item.y1, edges,
                                                  [item.y0, item.y1], cells), left, source, borders=False)
                y, last = item.y1, None
        flush()
        begin(y)

    def write_table(self, container, table: Table, left: float, source, borders: bool = True) -> None:
        from docx.table import Table as DocxTable, _Cell
        W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

        def tw(v):
            return max(1, round(v * 20))

        lines = "".join(f'<w:{s} w:val="{"single" if borders else "nil"}" w:sz="4" w:space="0" w:color="auto"/>'
                        for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
        margin = 30 if borders else 0
        xs, ys = table.xs, table.ys
        grid = "".join(f'<w:gridCol w:w="{tw(b - a)}"/>' for a, b in zip(xs, xs[1:]))
        tbl = self.parse(
            f'<w:tbl {W}><w:tblPr><w:tblW w:w="{tw(xs[-1] - xs[0])}" w:type="dxa"/>'
            f'<w:tblInd w:w="{round((table.x0 - left) * 20)}" w:type="dxa"/><w:tblBorders>{lines}</w:tblBorders>'
            f'<w:tblLayout w:type="fixed"/><w:tblCellMar><w:left w:w="{margin}" w:type="dxa"/>'
            f'<w:right w:w="{margin}" w:type="dxa"/></w:tblCellMar></w:tblPr><w:tblGrid>{grid}</w:tblGrid></w:tbl>')
        slots = {(i, j): c for c in table.cells
                 for i in range(c.row, c.row + c.rows) for j in range(c.col, c.col + c.cols)}
        todo = []
        for r in range(len(ys) - 1):
            tr = self.parse(f'<w:tr {W}><w:trPr><w:cantSplit/><w:trHeight w:val="{tw(ys[r + 1] - ys[r])}" '
                            f'w:hRule="atLeast"/></w:trPr></w:tr>')
            j = 0
            while j < len(xs) - 1:
                c = slots.get((r, j))
                span = c.cols if c else 1
                props = f'<w:tcW w:w="{tw(xs[j + span] - xs[j])}" w:type="dxa"/>'
                if span > 1:
                    props += f'<w:gridSpan w:val="{span}"/>'
                if c and c.rows > 1:
                    props += '<w:vMerge w:val="restart"/>' if c.row == r else "<w:vMerge/>"
                if c and c.fill:
                    props += f'<w:shd w:val="clear" w:color="auto" w:fill="{c.fill}"/>'
                if c and borders and c.items:
                    above = min(i.y0 for i in c.items) - c.y0
                    below = c.y1 - max(i.y1 for i in c.items)
                    if above > 0.5 * below or c.height < 30:
                        props += '<w:vAlign w:val="center"/>'
                tc = self.parse(f"<w:tc {W}><w:tcPr>{props}</w:tcPr></w:tc>")
                tr.append(tc)
                todo.append((tc, c if c and c.row == r else None))
                j += span
            tbl.append(tr)
        body = container._element.body if hasattr(container._element, "body") else container._element
        if body.tag == self.qn("w:body"):
            body._insert_tbl(tbl)
        else:
            body.append(tbl)
        out = DocxTable(tbl, container)
        for tc, c in todo:
            if c is None or not c.items:
                self.spacer(_Cell(tc, out), 2)
                continue
            texts = [i for i in c.items if isinstance(i, Frag)]
            first = min(i.y0 for i in c.items)
            if texts:  # the exact line height reaches a little above the letters
                first = min(first, *(f.mid - 0.625 * f.size for f in texts))
            inset = margin / 20
            top = first if 'w:vAlign' in tc.tcPr.xml or not borders else c.y0
            self.write_flow(_Cell(tc, out), c.items, c.x0 + inset, c.x1 - inset, top, source, in_cell=True,
                            tallest=max(4.0, c.height - 1) if borders else 1000.0)
            if tc[-1].tag == self.qn("w:tbl"):  # a cell has to end with a paragraph
                self.spacer(_Cell(tc, out), 1)

    # ------------------------------------------------------------- floating
    _ANCHOR = ('<wp:anchor xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
               'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
               'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
               'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
               'distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="{z}" behindDoc="{behind}" '
               'locked="0" layoutInCell="1" allowOverlap="1"><wp:simplePos x="0" y="0"/>'
               '<wp:positionH relativeFrom="page"><wp:posOffset>{x}</wp:posOffset></wp:positionH>'
               '<wp:positionV relativeFrom="page"><wp:posOffset>{y}</wp:posOffset></wp:positionV>'
               '<wp:extent cx="{w}" cy="{h}"/><wp:effectExtent l="0" t="0" r="0" b="0"/><wp:wrapNone/>'
               '<wp:docPr id="{id}" name="{name} {id}"/><wp:cNvGraphicFramePr/>{graphic}</wp:anchor>')

    def _anchor(self, box: Box, name: str, graphic: str, behind: bool):
        self.shape_id += 1
        emu = [round(v * 12700) for v in (box.x0, box.y0, box.width, box.height)]
        return self.parse(self._ANCHOR.format(z=self.shape_id, behind=int(behind), x=emu[0], y=emu[1], w=emu[2],
                                              h=emu[3], id=self.shape_id, name=name, graphic=graphic))

    def float_picture(self, p, data: bytes, box: Box) -> None:
        run = p.add_run()
        shape = run.add_picture(io.BytesIO(data), width=self.Pt(box.width), height=self.Pt(box.height))
        inline = shape._inline
        anchor = self._anchor(box, "Picture", "", True)
        anchor.append(inline.graphic)
        inline.getparent().replace(inline, anchor)

    def text_box(self, p, frags: list[Frag], source) -> None:
        """A text box where the text stands on the page."""
        from docx.text.paragraph import Paragraph
        x1, x0 = max(f.x1 for f in frags), min(f.x0 for f in frags)
        # lines of a slide are mostly broken on purpose: each stays a paragraph
        paras = [p for row in _rows(frags) for p in _paragraphs(row, x0, x1)]
        top = min(_row_mid(q.rows[0]) - q.pitch / 2 for q in paras)
        bottom = max(_row_mid(q.rows[-1]) + q.pitch / 2 for q in paras)
        slack = 0.5 * paras[0].size
        graphic = ('<a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
                   '<wps:wsp><wps:cNvSpPr txBox="1"/><wps:spPr><a:xfrm><a:off x="0" y="0"/>'
                   f'<a:ext cx="{round((x1 - x0 + slack) * 12700)}" cy="{round((bottom - top) * 12700)}"/></a:xfrm>'
                   '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/><a:ln><a:noFill/></a:ln></wps:spPr>'
                   f'<wps:txbx><w:txbxContent/></wps:txbx><wps:bodyPr wrap="none" lIns="0" tIns="0" rIns="0" '
                   'bIns="0" anchor="t"><a:noAutofit/></wps:bodyPr></wps:wsp></a:graphicData></a:graphic>')
        anchor = self._anchor(Box(x0, top, x1 + slack, bottom), "Text", graphic, False)
        content = next(anchor.iter(self.qn("w:txbxContent")))
        y = top
        for para in paras:
            el = self.element("w:p")
            content.append(el)
            q = Paragraph(el, p._parent)
            self.write_para(q, para, x0, x1)
            start = _row_mid(para.rows[0]) - para.pitch / 2
            q.paragraph_format.space_before = self.Pt(max(0, round(start - y, 1)))
            y = max(y, start) + para.pitch * len(para.rows)
        drawing = self.element("w:drawing")
        drawing.append(anchor)
        p.add_run()._r.append(drawing)

    def write_graphic(self, layout: Layout, doc: pymupdf.Document, new_page: bool) -> None:
        """A slide, drawing or scan: its picture with the text in boxes on top."""
        p = self.spacer(self.doc, 1)
        p.paragraph_format.page_break_before = new_page or None
        texts = [f for f in layout.frags if f.level and f.visible]
        self.float_picture(p, _background(doc, layout.pno, texts, len(texts) == len(layout.frags)),
                           Box(0, 0, layout.width, layout.height))
        for block in dict.fromkeys(f.block for f in texts):
            groups: list[list[Frag]] = []
            for f in (f for f in texts if f.block == block):
                home = next((g for g in groups if min(x.x0 for x in g) < f.x1 and f.x0 < max(x.x1 for x in g)
                             and f.y0 - g[-1].y1 < f.height and not (f.y0 < g[-1].mid < f.y1)), None)
                if home is not None:
                    home.append(f)
                else:
                    groups.append([f])
            for g in groups:
                self.text_box(p, g, None)

    def begin_section(self, first: bool, width: float, height: float, margins: tuple) -> None:
        from docx.enum.section import WD_ORIENT, WD_SECTION
        s = self.doc.sections[0] if first else self.doc.add_section(WD_SECTION.NEW_PAGE)
        limit = 1584  # Word knows no larger paper (22 inches)
        s.page_width, s.page_height = self.Pt(min(limit, width)), self.Pt(min(limit, height))
        s.orientation = WD_ORIENT.LANDSCAPE if width > height else WD_ORIENT.PORTRAIT
        s.left_margin, s.top_margin, s.right_margin, s.bottom_margin = (self.Pt(m) for m in margins)
        s.header_distance = s.footer_distance = self.Pt(min(margins[1], margins[3], 20))


def _without_text(page: pymupdf.Page, frags: list[Frag] | None = None, images: bool = False) -> None:
    """Take the text (all of it, or only ``frags``) off a page of a scratch copy;
    with ``images`` the pictures, too."""
    for annot in list(page.annots() or []):
        if annot.type[0] == pymupdf.PDF_ANNOT_REDACT:
            page.delete_annot(annot)
    for r in [page.rect] if frags is None else [pymupdf.Rect(f.x0, f.y0, f.x1, f.y1) for f in frags]:
        page.add_redact_annot(r, fill=False)
    strokes.protect_line_widths(page)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE if images else pymupdf.PDF_REDACT_IMAGE_NONE,
                          graphics=pymupdf.PDF_REDACT_LINE_ART_NONE, text=pymupdf.PDF_REDACT_TEXT_REMOVE)


def _pixmap_bytes(pix: pymupdf.Pixmap) -> bytes:
    data = pix.tobytes("png")
    if len(data) > 700_000:  # photographs
        data = min(data, pix.tobytes("jpeg", jpg_quality=88), key=len)
    return data


def _background(doc: pymupdf.Document, pno: int, texts: list[Frag], everything: bool) -> bytes:
    with pymupdf.open() as tmp:
        tmp.insert_pdf(doc, from_page=pno, to_page=pno)
        if tmp[0].rotation:
            tmp[0].remove_rotation()
        page = tmp[0]
        if texts:
            _without_text(page, None if everything else texts)
        zoom = min(200 / 72, 5000 / max(page.rect.width, page.rect.height))
        return _pixmap_bytes(page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False))


def _picture_bytes(page: pymupdf.Page, pic: Picture) -> bytes:
    """The picture as it looks on the page; the stored file if it is shown unchanged."""
    dpi = 200.0
    if not pic.drawn:
        infos = [i for i in page.get_image_info(xrefs=True) if i["xref"] in pic.xrefs]
        for i in infos:
            w = pymupdf.Rect(i["bbox"]).width
            if w > 0:
                dpi = max(dpi, min(300.0, i["width"] / w * 72))
        if len(pic.xrefs) == 1 and pic.xrefs[0] and len(infos) == 1:
            i, m = infos[0], infos[0]["transform"]
            upright = m[0] > 0 and m[3] > 0 and abs(m[1]) + abs(m[2]) < 0.01
            whole = max(abs(a - b) for a, b in zip(i["bbox"], (pic.x0, pic.y0, pic.x1, pic.y1))) < 1
            if upright and whole and i["width"] / max(1, pic.width) * 72 < 450:
                raw = page.parent.extract_image(pic.xrefs[0])
                if raw and raw["ext"] in ("png", "jpeg") and not raw["smask"] and raw["colorspace"] in (1, 3):
                    return raw["image"]
    rect = pymupdf.Rect(pic.x0, pic.y0, pic.x1, pic.y1)
    with pymupdf.open() as tmp:
        tmp.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
        if not pic.drawn or pic.behind:
            _without_text(tmp[0], images=pic.behind)
        if pic.behind:  # see-through, so that it does not cover pictures
            return tmp[0].get_pixmap(dpi=round(dpi), clip=rect, alpha=True).tobytes("png")
        return _pixmap_bytes(tmp[0].get_pixmap(dpi=round(dpi), clip=rect, alpha=False))


def _word_document(doc: pymupdf.Document, pages: Iterable[int] | None = None, progress: Progress | None = None):
    """An editable document (python-docx).

    Pages of text become paragraphs, tables and pictures; slides, drawings and
    scans become a picture of the page with the text in boxes on top of it.
    """
    numbers = _page_numbers(doc, pages)
    total = len(numbers)
    layouts = []
    for i, pno in enumerate(numbers):  # looking at the pages takes most of the time
        _step(progress, int(0.7 * i), total)
        layouts.append(_analyse(doc, pno))

    sections: list[list[Layout]] = []  # pages of the same size
    for lay in layouts:
        if sections and abs(sections[-1][0].width - lay.width) < 2 and abs(sections[-1][0].height - lay.height) < 2:
            sections[-1].append(lay)
        else:
            sections.append([lay])

    writer = _WordWriter()
    done = 0
    for n, group in enumerate(sections):
        width, height = group[0].width, group[0].height
        content = [i for lay in group if not lay.graphic for i in lay.items]
        left = max(0.0, min([i.x0 for i in content], default=36.0) - 1)
        # the same margin on both sides, unless the text says otherwise
        right = min(width, max([width - left, *(i.x1 + 1 for i in content)]))
        if right - left < 60:
            left, right = 0.0, width
        top = max(0.0, min([i.y0 for i in content], default=36.0) - 3)
        # some room at the bottom, in case the text gets longer in Word
        bottom = max(0.0, min(0.4 * (height - max([i.y1 for i in content], default=height - 36)), 60.0))
        writer.begin_section(n == 0, width, height, (left, top, width - right, bottom))
        for k, lay in enumerate(group):
            _step(progress, max(int(0.7 * total), min(total - 1, int((0.7 + 0.3 * done / total) * total))), total)
            if lay.graphic:
                writer.write_graphic(lay, doc, k > 0)
            else:
                with _upright(doc, lay.pno) as page:
                    writer.write_flow(writer.doc, lay.items, left, right, top, page, new_page=k > 0,
                                      art=lay.art)
            done += 1
    # the document has to end with a paragraph
    if not writer.doc.element.body.xpath("./w:p") or writer.doc.element.body[-2].tag.endswith("}tbl"):
        writer.spacer(writer.doc, 1)
    _step(progress, total, total)
    return writer.doc


def to_docx(doc: pymupdf.Document, path: str | os.PathLike, pages: Iterable[int] | None = None,
            progress: Progress | None = None) -> None:
    """An editable Word document."""
    made = _word_document(doc, pages, progress)
    with _finished_file(path) as tmp:
        made.save(tmp)


def to_hwp(doc: pymupdf.Document, path: str | os.PathLike, pages: Iterable[int] | None = None,
           progress: Progress | None = None) -> None:
    """An editable Hangul document, HWP or HWPX by the name of the file."""
    from . import hwp, hwpx
    total = len(_page_numbers(doc, pages))
    steps = max(1, total) * 2  # looking at the pages is one half, writing the file the other
    made = hwpx.from_word(_word_document(doc, pages, lambda i, n: progress is None or progress(i, steps)))
    data, _ = hwp.from_hwpx(made, Path(path).name, lambda: progress is None or progress(total, steps))
    _step(progress, steps, steps)
    with _finished_file(path) as tmp:
        Path(tmp).write_bytes(data)


# -------------------------------------------------------------------- Excel
_NUMBER = re.compile(r"-?(?:\d{1,3}(?:,\d{3})+|0|[1-9]\d{0,6})(?:\.(\d{1,10}))?(%)?")


def _number(text: str) -> tuple[float | int, str] | None:
    """(value, number format) if the text can only be an amount.

    Codes with leading zeros, phone numbers, dates and long digit strings stay text.
    """
    m = _NUMBER.fullmatch(text)
    if not m:
        return None
    decimals, percent = m.groups()
    plain = text.replace(",", "").rstrip("%")
    if len(re.sub(r"\D", "", plain)) > 15:
        return None
    fmt = "#,##0" if "," in text else "0"
    if decimals:
        fmt += "." + "0" * len(decimals)
    value: float | int = float(plain) if decimals else int(plain)
    if percent:
        value = round(value / 100, len(decimals or "") + 2)
        fmt += "%"
    return value, fmt


def to_xlsx(doc: pymupdf.Document, path: str | os.PathLike, pages: Iterable[int] | None = None,
            progress: Progress | None = None) -> None:
    """One sheet per page: tables as cells, other text in rows, in reading order."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    numbers = _page_numbers(doc, pages)
    book = Workbook()
    book.remove(book.active)
    thin = Side(style="thin", color="808080")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    def put(cell, text: str) -> None:
        text = _CONTROL.sub("", text)[:32767]
        number = _number(text.strip())
        if number:
            cell.value, cell.number_format = number
        elif text:
            cell.value = text
            cell.data_type = "s"  # never a formula, whatever it starts with
            if text[0] in "=+-@":
                cell.quotePrefix = True

    for i, pno in enumerate(numbers):
        _step(progress, i, len(numbers))
        name, n = f"{pno + 1}쪽", 2
        while name in book.sheetnames:
            name, n = f"{pno + 1}쪽 ({n})", n + 1
        sheet = book.create_sheet(name)
        widths: dict[int, float] = {}
        row = 1

        def write(items: list[Box]) -> None:
            nonlocal row
            run: list[Box] = []

            def flush():
                nonlocal row
                for _, texts in _text_rows(run):
                    for c, text in enumerate(texts):
                        put(sheet.cell(row, c + 1), text)
                    row += 1
                run.clear()

            for item in items:
                if isinstance(item, Frag):
                    run.append(item)
                    continue
                flush()
                if isinstance(item, Columns):
                    for part in item.parts:
                        write(part)
                elif isinstance(item, Table) and len(item.cells) == 1:
                    write(item.cells[0].items)  # only a frame around text
                elif isinstance(item, Table):
                    if row > 1:
                        row += 1
                    for c in range(len(item.xs) - 1):
                        widths[c + 1] = max(widths.get(c + 1, 0), (item.xs[c + 1] - item.xs[c]) / 5.5)
                    for cell in item.cells:
                        target = sheet.cell(row + cell.row, cell.col + 1)
                        text = _cell_text(cell)
                        put(target, text)
                        styles = [s for f in cell.items if isinstance(f, Frag) for _, s in f.runs]
                        target.font = Font(bold=bool(styles) and all(s.bold for s in styles))
                        target.alignment = Alignment(wrap_text=True, vertical="center",
                                                     horizontal="center" if cell.cols > 1 else None)
                        for r in range(cell.rows):
                            for c in range(cell.cols):
                                part = sheet.cell(row + cell.row + r, cell.col + 1 + c)
                                part.border = border
                                if cell.fill:
                                    part.fill = PatternFill("solid", fgColor=cell.fill)
                        if cell.rows > 1 or cell.cols > 1:
                            sheet.merge_cells(start_row=row + cell.row, start_column=cell.col + 1,
                                              end_row=row + cell.row + cell.rows - 1,
                                              end_column=cell.col + cell.cols)
                    row += len(item.ys)  # one empty row below
            flush()

        write(_analyse(doc, pno, pictures=False).items)
        for c, w in widths.items():
            sheet.column_dimensions[get_column_letter(c)].width = max(6, min(80, w))
    _step(progress, len(numbers), len(numbers))
    with _finished_file(path) as tmp:
        book.save(tmp)


# ------------------------------------------------------------- pictures -> PDF
def from_images(paths: Iterable[str | os.PathLike]) -> pymupdf.Document:
    """A document with one page per picture (per frame for TIFF files).

    The page has the size the picture says it has, but no more than A4.
    """
    out = pymupdf.open()
    try:
        for path in paths:
            path = Path(path)
            try:
                data = path.read_bytes()
            except OSError:
                raise ValueError(f"'{path.name}' 파일을 읽을 수 없습니다.") from None
            try:
                _add_picture_pages(out, data)
            except Exception:
                raise ValueError(f"'{path.name}'은(는) 열 수 없는 그림 파일입니다.") from None
        if not len(out):
            raise ValueError("그림 파일을 하나 이상 골라 주세요.")
    except BaseException:
        out.close()
        raise
    return out


def _add_picture_pages(out: pymupdf.Document, data: bytes) -> None:
    if data[:4] in (b"II*\0", b"MM\0*"):
        with pymupdf.open(stream=data, filetype="tiff") as frames:
            for frame in frames:
                rect = frame.rect
                info = frame.get_image_info()
                zoom = info[0]["width"] / rect.width if info else 200 / 72
                pix = frame.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
                page = _picture_page(out, rect.width, rect.height)
                page.insert_image(page.rect, pixmap=pix)
        return
    m = pymupdf.mupdf
    image = m.fz_new_image_from_buffer(m.fz_new_buffer_from_copied_data(data))
    # MuPDF's numbers for the EXIF orientation of photos; the others are mirrored
    turn = {2: 90, 3: 180, 4: 270}.get(m.fz_image_orientation(image), 0)
    w, h = image.w(), image.h()
    xres, yres = m.fz_image_resolution(image)
    w, h = w * 72 / xres, h * 72 / yres
    if turn in (90, 270):
        w, h = h, w
    page = _picture_page(out, w, h)
    page.insert_image(page.rect, stream=data, rotate=turn, keep_proportion=False)


def _picture_page(out: pymupdf.Document, width: float, height: float) -> pymupdf.Page:
    long, short = max(width, height), min(width, height)
    scale = min(1.0, 841.89 / long, 595.28 / short)
    return out.new_page(width=max(10, width * scale), height=max(10, height * scale))


# --------------------------------------------------------------- Office -> PDF
_OFFICE = {
    ".docx": "Word", ".doc": "Word", ".rtf": "Word",
    ".xlsx": "Excel", ".xls": "Excel", ".xlsm": "Excel", ".xlsb": "Excel",
    ".pptx": "PowerPoint", ".ppt": "PowerPoint",
}
OFFICE_TYPES = tuple(_OFFICE)
_PROCESS = {"Word": "WINWORD.EXE", "Excel": "EXCEL.EXE", "PowerPoint": "POWERPNT.EXE"}
OFFICE_TIMEOUT = 600  # seconds
_MAIN_WINDOWS = {"XLMAIN", "OpusApp", "PPTFrameClass"}


def _running(program: str) -> set[int]:
    """Process numbers of an Office program."""
    text = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {_PROCESS[program]}", "/FO", "CSV", "/NH"],
                          capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    return {int(n) for n in re.findall(rb'\.EXE","(\d+)"', text, re.IGNORECASE)}


def _window_process(hwnd: int) -> int:
    import ctypes
    from ctypes import wintypes
    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return pid.value


def _stop_hidden(pid: int | None) -> None:
    """End the Office instance we started, unless the user has a window open in it."""
    if not pid:
        return
    import ctypes
    from ctypes import wintypes
    user, kernel = ctypes.windll.user32, ctypes.windll.kernel32
    shown = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def look(hwnd, _):
        name = ctypes.create_unicode_buffer(64)
        user.GetClassNameW(wintypes.HWND(hwnd), name, 64)
        if name.value in _MAIN_WINDOWS and user.IsWindowVisible(wintypes.HWND(hwnd)) and _window_process(hwnd) == pid:
            shown.append(hwnd)
        return True
    user.EnumWindows(look, 0)
    if shown:
        return
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x100001, False, pid)  # terminate, wait
    if handle:
        kernel.TerminateProcess(wintypes.HANDLE(handle), 1)
        kernel.WaitForSingleObject(wintypes.HANDLE(handle), 3000)  # its files are free then
        kernel.CloseHandle(wintypes.HANDLE(handle))


def _picture_ends(source: str) -> dict[str, tuple[int, int, bool]]:
    """Last row and column covered by pictures and drawings, by sheet name, read from the
    file: asking Excel takes a minute for some thousand pictures. The third
    value is False if some have a size instead of an end: that is estimated."""
    import posixpath
    import xml.etree.ElementTree as ET
    import zipfile

    def local(e):
        return e.tag.rsplit("}", 1)[-1]

    def rels(z, part):
        name = posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")
        if name not in z.namelist():
            return {}
        return {e.get("Id"): posixpath.normpath(posixpath.join("/", posixpath.dirname(part), e.get("Target"))).lstrip("/")
                for e in ET.fromstring(z.read(name)) if e.get("TargetMode") != "External"}
    try:
        with zipfile.ZipFile(source) as z:
            out, parts = {}, rels(z, "xl/workbook.xml")
            for sheet in ET.fromstring(z.read("xl/workbook.xml")).iter():
                if local(sheet) != "sheet":
                    continue
                part = parts.get(next(v for k, v in sheet.attrib.items() if k.endswith("}id")), "")
                row, col, exact = 0, 0, True
                for name in rels(z, part).values():
                    if not re.search(r"drawings/drawing[^/]*\.xml$", name):
                        continue
                    for a in ET.fromstring(z.read(name)):
                        found = {local(c): c for c in a}
                        end = found.get("to", found.get("from"))
                        if end is not None:
                            at = {local(c): int(c.text) + 1 for c in end if local(c) in ("row", "col")}
                            if "to" not in found:
                                exact = False
                                if "ext" in found:  # counted in small cells
                                    at["row"] += int(found["ext"].get("cy")) // (12700 * 10) + 1
                                    at["col"] += int(found["ext"].get("cx")) // (12700 * 30) + 1
                            row, col = max(row, at["row"]), max(col, at["col"])
                out[sheet.get("name")] = row, col, exact
            return out
    except (zipfile.BadZipFile, KeyError, TypeError, ValueError, StopIteration, ET.ParseError):
        return {}


def _trim_sheets(book, source: str) -> bool:
    """Leave out what is only formatted: some sheets have borders down to the last of a
    million rows and would print as ten thousands of empty pages. False if no visible
    sheet has any content."""
    anything = book.Charts.Count > 0
    ends = _picture_ends(source)
    for i in range(1, book.Worksheets.Count + 1):
        sheet = book.Worksheets.Item(i)
        if sheet.Visible != -1:
            continue

        def last(order):
            # "*" in formulas, part of a cell, backwards from the first cell
            return sheet.Cells.Find("*", sheet.Range("A1"), -4123, 2, order, 2)
        cell = last(1)
        row, col = (cell.Row, last(2).Column) if cell is not None else (0, 0)
        count = sheet.Shapes.Count
        anything = anything or bool(row or count)
        try:
            chosen = sheet.PageSetup.PrintArea
            area = sheet.Range(chosen) if chosen else sheet.UsedRange
            if area.Areas.Count > 1:
                continue
            top, left = area.Row, area.Column
            bottom, right = top + area.Rows.Count - 1, left + area.Columns.Count - 1
            if bottom <= row + 200 and right <= col + 15:
                continue  # some empty lines of a form belong to it
            down, across, exact = ends.get(sheet.Name, (0, 0, False))
            if not exact and (count <= 300 or sheet.Name not in ends):
                down = across = 0
                for k in range(1, count + 1):
                    corner = sheet.Shapes.Item(k).BottomRightCell
                    down, across = max(down, corner.Row), max(across, corner.Column)
            row = max(bottom if bottom <= row + 200 else row, down)
            col = max(right if right <= col + 15 else col, across)
            if chosen:  # never more than the print area of the author
                row, col = min(row, bottom), min(col, right)
            if row >= top and col >= left:
                sheet.PageSetup.PrintArea = sheet.Range(
                    sheet.Cells.Item(top, left), sheet.Cells.Item(row, col)).Address()
        except Exception:
            continue  # a protected sheet prints as it is
    return anything


def _export_office(program: str, source: str, target: str, state: dict) -> None:
    """Runs in a thread of its own, with an Office instance of its own."""
    import comtypes
    import comtypes.client
    comtypes.CoInitializeEx(comtypes.COINIT_APARTMENTTHREADED)
    app = book = books = None
    try:
        before = _running(program)
        if program == "PowerPoint" and before:
            # PowerPoint only ever runs once: it would be the one the user works in
            raise RuntimeError("PowerPoint가 열려 있습니다. 작업을 저장하고 닫은 뒤 다시 해 주세요.")
        try:
            app = comtypes.client.CreateObject(f"{program}.Application", clsctx=comtypes.CLSCTX_LOCAL_SERVER,
                                               dynamic=True)
        except OSError:
            raise RuntimeError(f"이 PC에 Microsoft {program}이(가) 설치되어 있지 않아 변환할 수 없습니다.") from None
        books = {"Word": "Documents", "Excel": "Workbooks", "PowerPoint": "Presentations"}[program]
        books = getattr(app, books)
        # (Word always starts anew; a hidden PowerPoint does not tell its window)
        if books.Count or program == "Excel" and _window_process(app.Hwnd) in before:
            app = None  # not ours: leave it alone
            raise RuntimeError(f"사용 중인 {program}과(와) 따로 실행할 수 없습니다. {program}을(를) 닫고 다시 해 주세요.")
        state["own"] = True
        new = {_window_process(app.Hwnd)} if program == "Excel" else _running(program) - before
        state["pid"] = new.pop() if len(new) == 1 else None
        app.DisplayAlerts = 1 if program == "PowerPoint" else 0
        app.AutomationSecurity = 3  # no macros
        # a wrong password instead of none: protected files fail instead of asking
        if program == "Word":
            book = books.Open(source, False, True, False, "\x01")
            book.ExportAsFixedFormat(target, 17)
        elif program == "Excel":
            book = books.Open(source, 0, True, 5, "\x01", "\x01", True)
            anything = _trim_sheets(book, source)
            try:
                book.ExportAsFixedFormat(0, target)
            except Exception:
                if anything:
                    raise
                raise RuntimeError("Excel 파일에 인쇄할 내용이 없습니다.") from None
        else:
            book = books.Open(source, -1, 0, 0)
            book.SaveAs(target, 32)
    finally:
        try:
            if book is not None:
                if program == "PowerPoint":
                    book.Close()
                else:
                    book.Close(False)
        except Exception:
            pass
        try:
            if app is not None and state.get("own"):
                if books.Count:  # the user opened a file in it meanwhile
                    app.Visible = True
                else:
                    app.Quit()
        except Exception:
            pass
        book = books = app = None
        comtypes.CoUninitialize()


def from_office(path: str | os.PathLike, waiting: Callable[[], bool] | None = None) -> pymupdf.Document:
    """Convert a Word, Excel or PowerPoint file with the Office installed on this PC.

    A hidden Office instance works on a copy of the file; documents the user has
    open are not touched. ``waiting()`` is called all the time; False cancels.
    """
    path = Path(path)
    kind = path.suffix.lower()
    if kind in (".hwp", ".hwpx"):
        raise RuntimeError("한글(HWP) 파일은 바로 변환할 수 없습니다. "
                           "한글에서 'PDF로 저장하기'로 저장한 뒤 그 파일을 열어 주세요.")
    program = _OFFICE.get(kind)
    if program is None:
        raise ValueError(f"변환할 수 없는 파일 형식입니다: {kind or path.name}")
    if not path.is_file():
        raise ValueError(f"'{path.name}' 파일을 찾을 수 없습니다.")
    if os.name != "nt":
        raise RuntimeError("Office 파일 변환은 Windows에서만 할 수 있습니다.")

    with tempfile.TemporaryDirectory(prefix="pdf-editor-", ignore_cleanup_errors=True) as folder:
        source, target = os.path.join(folder, "source" + kind), os.path.join(folder, "out.pdf")
        try:
            shutil.copyfile(path, source)
        except OSError:
            raise RuntimeError(f"'{path.name}' 파일을 읽을 수 없습니다. 다른 프로그램에서 열려 있으면 닫아 주세요.") from None
        errors: list[BaseException] = []
        state: dict = {}

        def work():
            try:
                _export_office(program, source, target, state)
            except BaseException as e:
                errors.append(e)

        t = threading.Thread(target=work, name="office", daemon=True)
        t.start()
        until, cancelled = time.monotonic() + OFFICE_TIMEOUT, False
        while t.is_alive() and time.monotonic() < until and not cancelled:
            t.join(0.05)
            cancelled = waiting is not None and not waiting()
        if t.is_alive():
            _stop_hidden(state.get("pid"))
            t.join(5)
            if cancelled:
                raise InterruptedError
            raise RuntimeError(f"{program}에서 '{path.name}' 파일을 변환하는 데 너무 오래 걸려 멈췄습니다. "
                               "인쇄 영역을 정하거나 필요한 시트만 남겨 다시 해 주세요.")
        if errors:
            if isinstance(errors[0], RuntimeError):
                raise RuntimeError(f"'{path.name}': {errors[0]}") from errors[0]
            raise RuntimeError(f"{program}에서 '{path.name}' 파일을 변환하지 못했습니다. "
                               "암호가 걸려 있거나 손상된 파일인지 확인해 주세요.") from errors[0]
        if not os.path.exists(target):
            raise RuntimeError(f"{program}에서 '{path.name}' 파일을 변환하지 못했습니다.")
        made = pymupdf.open(stream=Path(target).read_bytes(), filetype="pdf")
        if not len(made):  # Excel at times writes a file without pages instead of failing
            made.close()
            raise RuntimeError(f"'{path.name}': {program} 파일에 인쇄할 내용이 없습니다.")
        return made
