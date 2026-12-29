"""Lining up text and pictures of a page. All places are on the page as displayed."""

from __future__ import annotations

from dataclasses import dataclass

import pymupdf

Shift = tuple[float, float]
MARGIN = 56.7  # 20 mm, used where a page has nothing else to line up with


@dataclass(frozen=True)
class Item:
    kind: str  # "text" or "image"
    index: int  # place in the viewer's list of text boxes, number of the picture
    rect: pymupdf.Rect
    size: float = 0.0  # font size
    base: float | None = None  # height of the baseline; None for pictures and turned text

    @property
    def key(self) -> tuple[str, int]:
        return self.kind, self.index


def _joined(a: Item, b: Item) -> bool:
    """Whether two pieces of text belong to one line, without a wide gap between them."""
    if a.base is None or b.base is None:
        return False
    big = max(a.size, b.size)
    gap = max(a.rect.x0, b.rect.x0) - min(a.rect.x1, b.rect.x1)
    return abs(a.base - b.base) < 0.25 * big and gap < big


def units(items: list[Item]) -> list[list[Item]]:
    """What moves as one: the pieces of a line (a bold word is one of its own), or one picture."""
    out: list[list[Item]] = []
    for it in items:
        near = [u for u in out if any(_joined(it, o) for o in u)]
        out = [u for u in out if not any(u is n for n in near)]
        out.append([it, *(o for u in near for o in u)])
    return sorted(out, key=lambda u: min(i.index for i in u))


def box(items: list[Item]) -> pymupdf.Rect:
    out = pymupdf.Rect(items[0].rect)
    for i in items[1:]:
        out |= i.rect
    return out


def text_area(others: list[Item], page: pymupdf.Rect) -> pymupdf.Rect:
    """The part of the page in use by ``others``; the page less a margin if that is too little."""
    inside = [i for i in others if page.contains(i.rect)]
    area = box(inside) if inside else pymupdf.Rect()
    if area.width < 0.4 * page.width:
        area.x0, area.x1 = page.x0 + MARGIN, page.x1 - MARGIN
    if area.height < 0.4 * page.height:
        area.y0, area.y1 = page.y0 + MARGIN, page.y1 - MARGIN
    return area


def align(groups: list[list[Item]], how: str, area: pymupdf.Rect | None = None) -> list[Shift]:
    """How far each of ``groups`` has to go; to the outermost of them if there is no ``area``."""
    boxes = [box(g) for g in groups]
    to = area or box([i for g in groups for i in g])
    if how == "bottom" and area is None and all(i.base is not None for g in groups for i in g):
        bases = [max(i.base for i in g) for g in groups]  # text of any size stands on one line
        return [(0.0, max(bases) - b) for b in bases]
    where = {
        "left": lambda b: (to.x0 - b.x0, 0.0),
        "center": lambda b: ((to.x0 + to.x1 - b.x0 - b.x1) / 2, 0.0),
        "right": lambda b: (to.x1 - b.x1, 0.0),
        "top": lambda b: (0.0, to.y0 - b.y0),
        "middle": lambda b: (0.0, (to.y0 + to.y1 - b.y0 - b.y1) / 2),
        "bottom": lambda b: (0.0, to.y1 - b.y1),
    }[how]
    return [where(b) for b in boxes]


def rows(groups: list[list[Item]], across: bool) -> list[list[int]]:
    """Numbers of ``groups`` in reading order. Those beside each other count as one when the
    distances down the page are at stake (and those above each other across it)."""
    def ends(i):
        b = box(groups[i])
        return (b.x0, b.x1) if across else (b.y0, b.y1)

    out: list[list[int]] = []
    for i in sorted(range(len(groups)), key=lambda i: sum(ends(i))):
        a0, a1 = ends(i)
        if out:
            b0, b1 = min(ends(k)[0] for k in out[-1]), max(ends(k)[1] for k in out[-1])
            if min(a1, b1) - max(a0, b0) > 0.7 * min(a1 - a0, b1 - b0):
                out[-1].append(i)
                continue
        out.append([i])
    return out


def distribute(groups: list[list[Item]], across: bool, area: pymupdf.Rect | None = None,
               gap: float | None = None) -> list[Shift]:
    """Equal distances between ``groups``, or ``gap`` after the first one."""
    lines = rows(groups, across)
    need = 2 if gap is not None or area is not None else 3
    if len(lines) < need:
        raise ValueError(f"{'가로로 나란한' if across else '위아래로 놓인'} 것을 {need}개 이상 골라야 간격을 맞출 수 있습니다.")
    spans = []
    for line in lines:
        b = box([i for k in line for i in groups[k]])
        spans.append((b.x0, b.x1) if across else (b.y0, b.y1))
    at = spans[0][0]
    if gap is None:
        end = max(b for _, b in spans)
        if area is not None:
            at, end = (area.x0, area.x1) if across else (area.y0, area.y1)
        gap = (end - at - sum(b - a for a, b in spans)) / (len(spans) - 1)
    out: list[Shift] = [(0.0, 0.0)] * len(groups)
    for line, (a, b) in zip(lines, spans):
        for k in line:
            out[k] = (at - a, 0.0) if across else (0.0, at - a)
        at += b - a + gap
    return out
