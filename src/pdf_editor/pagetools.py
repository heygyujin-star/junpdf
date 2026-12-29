"""Whole-document tools: watermark, header/footer, crop, compress, combine, split,
redact, sanitize, compare and document properties. No UI code.

Every function takes an open ``pymupdf.Document`` and changes it in place; undo is
up to the caller. ``pages`` lists 0-based page numbers (None = all pages).
"""

from __future__ import annotations

import datetime as _dt
import difflib
import hashlib
import io
import math
import re
import unicodedata
from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

import pymupdf

from . import reading, strokes
from .document import find_korean_font, upright

Color = tuple[float, float, float]
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp"}
# level -> (only images above this dpi are scaled, down to this dpi, JPEG quality)
COMPRESSION = {"low": (250, 200, 85), "medium": (180, 150, 70), "high": (120, 96, 50)}


# ---------------------------------------------------------------------- helpers
def _page_list(doc: pymupdf.Document, pages: Sequence[int] | None) -> list[int]:
    if pages is None:
        return list(range(doc.page_count))
    out = sorted(set(pages))
    if not out:
        raise ValueError("페이지를 하나 이상 고르세요.")
    if out[0] < 0 or out[-1] >= doc.page_count:
        raise ValueError(f"페이지 번호가 문서 범위(1~{doc.page_count})를 벗어났습니다.")
    return out


def _to_display(page: pymupdf.Page) -> pymupdf.Matrix:
    """PDF space (as in the file) -> page as displayed, top-left origin."""
    m = pymupdf.mupdf.FzMatrix()
    pymupdf.mupdf.pdf_page_transform(page._pdf_page(), pymupdf.mupdf.FzRect(), m)
    return pymupdf.Matrix(m.a, m.b, m.c, m.d, m.e, m.f)


def _inherited(doc: pymupdf.Document, xref: int, key: str) -> tuple[str, str]:
    seen = set()
    while xref not in seen:
        seen.add(xref)
        val = doc.xref_get_key(xref, key)
        if val[0] != "null":
            return val
        parent = doc.xref_get_key(xref, "Parent")
        if parent[0] != "xref":
            break
        xref = int(parent[1].split()[0])
    return "null", "null"


def _prepare(page: pymupdf.Page) -> None:
    """Make a page safe to add content to: inherited resources become its own (they
    would be hidden otherwise) and an unbalanced graphics state is closed."""
    doc = page.parent
    if doc.xref_get_key(page.xref, "Resources")[0] == "null":
        kind, val = _inherited(doc, page.xref, "Resources")
        if kind == "xref":  # a copy: the original is shared with other pages
            val = doc.xref_object(int(val.split()[0]), compressed=True)
        doc.xref_set_key(page.xref, "Resources", val if kind != "null" else "<<>>")
    if not page.is_wrapped:
        page.wrap_contents()


@lru_cache(maxsize=16)
def _font_for(chars: str) -> pymupdf.Font:
    """The default Korean font cut down to ``chars``: the whole file has 13 MB."""
    path = find_korean_font()
    if path is None:
        return pymupdf.Font("korea")
    try:
        from fontTools import subset
        opts = subset.Options(font_number=0, notdef_outline=True, layout_features=[],
                              hinting=False)
        font = subset.load_font(path, opts)
        opts.drop_tables += ["MERG", "meta"]  # unknown to fontTools
        cutter = subset.Subsetter(opts)
        cutter.populate(text=chars + " ")
        cutter.subset(font)
        out = io.BytesIO()
        font.flavor = None
        font.save(out)
        return pymupdf.Font(fontbuffer=out.getvalue())
    except Exception:
        return pymupdf.Font(fontfile=path)


def _stamp_text(page: pymupdf.Page, items, font: pymupdf.Font, size: float, color: Color,
                opacity: float = 1.0, overlay: bool = True,
                turn: pymupdf.Matrix = pymupdf.Identity) -> None:
    """Write ``items`` [((x, y) baseline start, text)] in displayed coordinates;
    ``turn`` is an extra matrix, also in displayed coordinates."""
    tw = pymupdf.TextWriter(page.rect, opacity=opacity)
    for at, text in items:
        tw.append(at, text, font=font, fontsize=size)
    wanted = tw.ctm * turn * ~_to_display(page)
    # the shift TextWriter.write_text adds by itself
    corner, rect = page.cropbox_position, page.rect
    delta = rect.height - rect.width if page.rotation in (90, 270) else 0
    own = pymupdf.Matrix(1, 0, 0, 1, corner.x, corner.y + page.mediabox.y0 - delta)
    tw.write_text(page, color=color, opacity=opacity, overlay=overlay, matrix=wanted * ~own)


# ---------------------------------------------------------------------- watermark
def add_watermark(doc: pymupdf.Document, text: str, *, size: float = 60,
                  color: Color = (.6, .6, .6), opacity: float = .3, angle: float = 45,
                  behind: bool = False, pages: Sequence[int] | None = None) -> None:
    """Text in the middle of the pages, turned counter-clockwise by ``angle`` degrees.
    ``behind``: below the page content (hidden where that is opaque, e.g. scans)."""
    lines = unicodedata.normalize("NFC", text).strip().splitlines()
    if not lines:
        raise ValueError("워터마크 글자를 입력하세요.")
    chosen = _page_list(doc, pages)
    font = _font_for("".join(sorted(set("".join(lines)))))
    widths = [font.text_length(t, fontsize=size) for t in lines]
    a = math.radians(angle)
    leading = size * 1.3
    for pno in chosen:
        page = doc[pno]
        _prepare(page)
        mx, my = page.rect.width / 2, page.rect.height / 2
        top = my + size * .35 - (len(lines) - 1) * leading / 2  # .35: half a letter's height
        items = [((mx - w / 2, top + i * leading), t)
                 for i, (t, w) in enumerate(zip(lines, widths)) if t.strip()]
        turn = (pymupdf.Matrix(1, 0, 0, 1, -mx, -my)
                * pymupdf.Matrix(math.cos(a), -math.sin(a), math.sin(a), math.cos(a), 0, 0)
                * pymupdf.Matrix(1, 0, 0, 1, mx, my))
        _stamp_text(page, items, font, size, color, opacity, not behind, turn)


def add_image_watermark(doc: pymupdf.Document, image_path, *, scale: float = .5,
                        opacity: float = .3, behind: bool = False,
                        pages: Sequence[int] | None = None) -> None:
    """Image in the middle of the pages, ``scale`` = part of the page width."""
    chosen = _page_list(doc, pages)
    if scale <= 0:
        raise ValueError("이미지 크기는 0보다 커야 합니다.")
    name = Path(image_path).name
    try:
        data = Path(image_path).read_bytes()
        pix = pymupdf.Pixmap(data)
        ratio = pix.height / pix.width
    except Exception as e:
        raise ValueError(f"'{name}' 이미지를 읽을 수 없습니다.") from e
    image_xref = 0
    for pno in chosen:
        page = doc[pno]
        _prepare(page)
        pw, ph = page.rect.width, page.rect.height
        w = min(pw * scale, ph / ratio)
        h = w * ratio
        shown = pymupdf.Rect((pw - w) / 2, (ph - h) / 2, (pw + w) / 2, (ph + h) / 2)
        rect = (shown * page.derotation_matrix).normalize()
        source = {"xref": image_xref} if image_xref else {"stream": data}
        with upright(page) as rotation:
            image_xref = page.insert_image(rect, keep_proportion=False, rotate=rotation,
                                           overlay=not behind, **source)
        gs = page._set_opacity(CA=opacity, ca=opacity)
        if gs:
            xref = page.get_contents()[0 if behind else -1]
            stream = doc.xref_stream(xref)
            doc.update_stream(xref, re.sub(rb"\bq\b", f"q /{gs} gs".encode(), stream, count=1))


# ---------------------------------------------------------------------- header, footer
def _fill_in(text: str, number: int, total: int, date: str) -> str:
    text = re.sub(r"\{bates:(\d{1,2})\}", lambda m: str(number).zfill(int(m[1])), text)
    return (text.replace("{page}", str(number)).replace("{total}", str(total))
            .replace("{date}", date))


def add_header_footer(doc: pymupdf.Document, *, header: Sequence[str] = ("", "", ""),
                      footer: Sequence[str] = ("", "", ""), size: float = 9,
                      color: Color = (0, 0, 0), margin: float = 28, start: int = 1,
                      pages: Sequence[int] | None = None) -> None:
    """(left, centre, right) texts at the top and bottom of the pages, ``margin`` points
    from the edges. Placeholders: {page} {total} {date} {bates:N}. The first chosen page
    gets number ``start``; {total} is the number of the last one."""
    header, footer = tuple(header), tuple(footer)
    if not any(t.strip() for t in header + footer):
        raise ValueError("머리글이나 바닥글을 입력하세요.")
    chosen = _page_list(doc, pages)
    date = _dt.date.today().isoformat()
    total = start + len(chosen) - 1
    todo = [[[unicodedata.normalize("NFC", _fill_in(t, start + i, total, date)).strip()
              for t in part] for part in (header, footer)] for i in range(len(chosen))]
    used = {c for parts in todo for part in parts for t in part for c in t} - {"\n", "\r"}
    font = _font_for("".join(sorted(used)))
    leading = size * 1.3
    for pno, parts in zip(chosen, todo):
        page = doc[pno]
        w, h = page.rect.width, page.rect.height
        items = []
        for part, at_top in zip(parts, (True, False)):
            for col, text in enumerate(part):
                lines = text.splitlines()
                y = (margin + size * .88 if at_top
                     else h - margin - size * .22 - (len(lines) - 1) * leading)
                for i, line in enumerate(lines):
                    length = font.text_length(line, fontsize=size)
                    x = (margin, (w - length) / 2, w - margin - length)[col]
                    if line.strip():
                        items.append(((x, y + i * leading), line))
        if items:
            _prepare(page)
            _stamp_text(page, items, font, size, color)


# ---------------------------------------------------------------------- crop
def crop_pages(doc: pymupdf.Document, rect, pages: Sequence[int] | None = None) -> None:
    """Show only ``rect`` (displayed coordinates) of the pages. Nothing is deleted."""
    todo = []
    for pno in _page_list(doc, pages):
        page = doc[pno]
        area = pymupdf.Rect(rect).normalize() & page.rect
        if area.is_empty or area.width < 5 or area.height < 5:
            raise ValueError(f"{pno + 1}쪽에서 자를 영역이 너무 작거나 페이지 밖에 있습니다.")
        todo.append((page.xref, (area * ~_to_display(page)).normalize()))
    for xref, r in todo:
        doc.xref_set_key(xref, "CropBox", f"[{r.x0:.5f} {r.y0:.5f} {r.x1:.5f} {r.y1:.5f}]")


def reset_crop(doc: pymupdf.Document, pages: Sequence[int] | None = None) -> None:
    for pno in _page_list(doc, pages):
        xref = doc[pno].xref
        doc.xref_set_key(xref, "CropBox", "null")
        if _inherited(doc, xref, "CropBox")[0] != "null":  # set for all pages further up
            kind, box = _inherited(doc, xref, "MediaBox")
            doc.xref_set_key(xref, "CropBox", box)


# ---------------------------------------------------------------------- size
def _packed(doc: pymupdf.Document) -> bytes:
    # on a copy: garbage collection renumbers the objects of the document it runs on
    with pymupdf.open("pdf", doc.tobytes()) as copy:
        return copy.tobytes(garbage=4, deflate=True, use_objstms=1)


def saved_size(doc: pymupdf.Document) -> int:
    """Size in bytes when saved as small as possible without changing anything."""
    return len(_packed(doc))


def compress(doc: pymupdf.Document, level: str) -> None:
    """``level`` is how strongly: "low" (best quality), "medium", "high" (smallest)."""
    if level not in COMPRESSION:
        raise ValueError("압축 정도는 낮음, 보통, 높음 중에서 고르세요.")
    try:
        doc.subset_fonts()
    except Exception:
        pass  # fonts stay as they are
    threshold, target, quality = COMPRESSION[level]
    options = dict(dpi_threshold=threshold, dpi_target=target, quality=quality)
    # recompressing can also make files larger: try it on a copy first
    before = _packed(doc)
    with pymupdf.open("pdf", before) as trial:
        trial.rewrite_images(**options)
        if len(_packed(trial)) >= len(before):
            return
    doc.rewrite_images(**options)


# ---------------------------------------------------------------------- combine
def _password_for(passwords, index: int, path) -> str:
    if not passwords:
        return ""
    if isinstance(passwords, str):
        return passwords
    if isinstance(passwords, Mapping):
        return passwords.get(path) or passwords.get(str(path)) or passwords.get(Path(path)) or ""
    return (passwords[index] or "") if index < len(passwords) else ""


def _toc(src: pymupdf.Document, first: int, last: int, shift: int) -> list:
    """Bookmarks into pages first..last (0-based), page numbers moved by ``shift``."""
    out = []
    for level, title, page, dest in src.get_toc(simple=False):
        kind = dest.get("kind")
        look = {k: dest[k] for k in ("color", "bold", "italic", "collapse") if k in dest}
        if kind in (pymupdf.LINK_URI,):
            out.append([level, title, -1, {"kind": kind, "uri": dest.get("uri", ""), **look}])
        elif first < page <= last + 1:
            to = dest.get("to")
            out.append([level, title, page + shift, {
                "kind": pymupdf.LINK_GOTO, "page": page + shift - 1,
                "to": to if isinstance(to, pymupdf.Point) else pymupdf.Point(0, 0),
                "zoom": dest.get("zoom", 0) or 0, **look}])
    return out


def _fix_levels(toc: list) -> list:
    """Levels have to start with 1 and may only grow by one."""
    last = 0
    for item in toc:
        item[0] = last = min(max(item[0], 1), last + 1)
    return toc


def combine(paths: Sequence, passwords=None) -> pymupdf.Document:
    """One new document from PDF and image files, with a bookmark for each file.
    ``passwords``: {path: password} or a list parallel to ``paths``."""
    if not paths:
        raise ValueError("합칠 파일을 고르세요.")
    out, toc = pymupdf.open(), []
    try:
        for i, path in enumerate(paths):
            p = Path(path)
            is_image = p.suffix.lower() in IMAGE_SUFFIXES
            if not is_image and p.suffix.lower() != ".pdf":
                raise ValueError(f"'{p.name}' 파일은 합칠 수 없는 형식입니다.")
            src = None
            try:
                try:
                    src = pymupdf.open(p)
                    if is_image:
                        data = src.convert_to_pdf()
                        src.close()
                        src = pymupdf.open("pdf", data)
                    if not src.is_pdf:
                        raise RuntimeError("not a PDF")
                    locked = src.needs_pass
                except Exception as e:
                    raise ValueError(f"'{p.name}' 파일을 읽을 수 없습니다.") from e
                if locked:
                    password = _password_for(passwords, i, path)
                    if not src.authenticate(password):
                        raise ValueError(f"'{p.name}' 파일의 비밀번호가 틀렸습니다." if password
                                         else f"'{p.name}' 파일은 비밀번호가 필요합니다.")
                if not src.page_count:
                    raise ValueError(f"'{p.name}' 파일에 페이지가 없습니다.")
                at = out.page_count
                try:
                    out.insert_pdf(src)
                    inner = _toc(src, 0, src.page_count - 1, at)
                except Exception as e:
                    raise ValueError(f"'{p.name}' 파일을 읽을 수 없습니다.") from e
                toc.append([1, p.stem, at + 1])
                toc += [[item[0] + 1, *item[1:]] for item in _fix_levels(inner)]
            finally:
                if src is not None and not src.is_closed:
                    src.close()
        out.set_toc(_fix_levels(toc))
        return out
    except Exception:
        out.close()
        raise


# ---------------------------------------------------------------------- split
def parse_ranges(text: str, page_count: int) -> list[list[int]]:
    """"1-3, 5, 7-" -> [[0, 1, 2], [4], [6, ...]]"""
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"[~∼〜–—−]", "-", text)
    out = []
    for part in re.split(r"[,;]", text):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"([0-9]*)\s*(-?)\s*([0-9]*)", part)
        if not m or not (m[1] or m[3]) or (not m[2] and m[3]):
            raise ValueError(f"'{part}'은(는) 알 수 없는 페이지 범위입니다. 예: 1-3, 5, 7-")
        first = int(m[1]) if m[1] else 1
        last = int(m[3]) if m[3] else (page_count if m[2] else first)
        if not 1 <= first <= page_count or not 1 <= last <= page_count:
            raise ValueError(f"'{part}': 이 문서는 1쪽부터 {page_count}쪽까지 있습니다.")
        if first > last:
            raise ValueError(f"'{part}': 시작 쪽이 끝 쪽보다 큽니다.")
        out.append(list(range(first - 1, last)))
    if not out:
        raise ValueError("페이지 범위를 입력하세요. 예: 1-3, 5, 7-")
    return out


def _write_new(folder: Path, name: str, data: bytes) -> Path:
    n = 1
    while True:
        path = folder / (f"{name}.pdf" if n == 1 else f"{name} ({n}).pdf")
        try:
            with open(path, "xb") as f:  # x: never overwrites
                f.write(data)
            return path
        except FileExistsError:
            n += 1


def _split(doc: pymupdf.Document, parts: list[list[int]], out_dir, stem: str) -> list[Path]:
    folder = Path(out_dir)
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", stem).strip() or "문서"
    digits = len(str(doc.page_count))
    files = []
    for pages in parts:
        first, last = pages[0], pages[-1]
        with pymupdf.open() as out:
            out.insert_pdf(doc, from_page=first, to_page=last)
            toc = _fix_levels(_toc(doc, first, last, -first))
            if toc:
                out.set_toc(toc)
            try:
                out.subset_fonts()
            except Exception:
                pass
            data = out.tobytes(garbage=3, deflate=True, use_objstms=1)
        name = f"{stem}_{first + 1:0{digits}d}"
        if last > first:
            name += f"-{last + 1:0{digits}d}"
        files.append(_write_new(folder, name, data))
    return files


def split_every(doc: pymupdf.Document, n: int, out_dir, stem: str) -> list[Path]:
    """Files of ``n`` pages each, named "stem_01-05.pdf"."""
    if n < 1:
        raise ValueError("나눌 쪽 수는 1 이상이어야 합니다.")
    total = doc.page_count
    return _split(doc, [list(range(i, min(i + n, total))) for i in range(0, total, n)],
                  out_dir, stem)


def split_ranges(doc: pymupdf.Document, text: str, out_dir, stem: str) -> list[Path]:
    """One file for each range in ``text`` ("1-3, 5, 7-")."""
    return _split(doc, parse_ranges(text, doc.page_count), out_dir, stem)


# ---------------------------------------------------------------------- redact
@contextmanager
def _held(page: pymupdf.Page, kinds: Sequence[int]) -> Iterator[None]:
    """Hide annotations of these kinds from MuPDF for a moment."""
    doc = page.parent
    held = [(xref, doc.xref_get_key(xref, "Subtype")[1])
            for xref, kind, _ in page.annot_xrefs() if kind in kinds and xref]
    for xref, _ in held:
        doc.xref_set_key(xref, "Subtype", "/PdfEdHeld")
    try:
        yield
    finally:
        for xref, name in held:
            doc.xref_set_key(xref, "Subtype", name)


def _apply(page: pymupdf.Page, areas, images: int, graphics: int, text: int,
           keep_links: bool = False) -> None:
    # redaction marks the file already had must not be carried out along with ours
    kinds = [pymupdf.PDF_ANNOT_REDACT] + [pymupdf.PDF_ANNOT_LINK] * keep_links
    with _held(page, kinds):
        for area in areas:
            page.add_redact_annot(area, fill=False, cross_out=False)
        strokes.protect_line_widths(page)
        page.apply_redactions(images=images, graphics=graphics, text=text)


def _cover(page: pymupdf.Page, quads, fill) -> None:
    if fill is None or not quads:
        return
    _prepare(page)
    shape = page.new_shape()
    for q in quads:
        shape.draw_quad(q)
    shape.finish(fill=fill, color=None, width=0)
    shape.commit()


def _line_art_mode(page: pymupdf.Page, rect: pymupdf.Rect) -> int:
    """Drawings that reach out of ``rect`` can only be removed as a whole. Do so when a
    part inside could tell something (outlined letters, curves), but not for frames,
    rules and backgrounds that merely pass through."""
    for d in page.get_drawings():
        box = pymupdf.Rect(d["rect"])
        if rect.contains(box) or not _touches(box, rect):
            continue
        for item in d["items"]:
            if item[0] == "re":
                part = pymupdf.Rect(item[1])
            elif item[0] == "qu":
                part = pymupdf.Quad(item[1]).rect
            else:
                xs, ys = [p.x for p in item[1:]], [p.y for p in item[1:]]
                part = pymupdf.Rect(min(xs), min(ys), max(xs), max(ys))
            if _touches(part, rect) and (item[0] == "c" or rect.contains(part)):
                return pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED
    return pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED


def _outlined_inside(page: pymupdf.Page, rect: pymupdf.Rect) -> list[pymupdf.Rect]:
    """Areas for removing outlined drawings inside ``rect``: MuPDF counts them as covered
    only with room for the longest possible corner tips (10 line widths) around them."""
    out = []
    for d in page.get_drawings():
        box, width = pymupdf.Rect(d["rect"]), d.get("width") or 0
        if "s" in d["type"] and rect.contains(box):
            room = 12 * max(width, .1) + 1
            out.append(box + (-room, -room, room, room))
    return out


def _touches(a: pymupdf.Rect, b: pymupdf.Rect) -> bool:
    """Like Rect.intersects, but also for lines (rects without a width or height)."""
    return a.x0 < b.x1 and b.x0 < a.x1 and a.y0 < b.y1 and b.y0 < a.y1


def _delete_annots(page: pymupdf.Page, wanted) -> int:
    """Delete annotations and form fields for which ``wanted(annot)`` is true."""
    count = 0
    for xref in [a.xref for a in page.annots() or [] if wanted(a)]:
        for annot in page.annots():
            if annot.xref == xref:
                page.delete_annot(annot)
                count += 1
                break
    for xref in [w.xref for w in page.widgets() or [] if wanted(w)]:
        for widget in page.widgets():
            if widget.xref == xref:
                page.delete_widget(widget)
                count += 1
                break
    return count


def _without_replacement_text(data: bytes) -> bytes:
    """PDF code without the /ActualText and /Alt entries of marked content."""
    out, last = [], 0
    for m in re.finditer(rb"/(?:ActualText|Alt)\s*(?=[(<])(?!\s*<<)", data):
        if m.start() < last:
            continue
        i = m.end()
        if data[i:i + 1] == b"<":
            end = data.find(b">", i) + 1
        else:
            depth, end = 0, i
            while end < len(data):
                c = data[end:end + 1]
                end += 2 if c == b"\\" else 1
                depth += (c == b"(") - (c == b")")
                if not depth:
                    break
        if end <= i:
            break
        out.append(data[last:m.start()])
        last = end
    return b"".join(out) + data[last:]


def _forget_marked_text(page: pymupdf.Page) -> None:
    """The same as _forget_replacement_text, for the content of the page itself."""
    doc = page.parent

    def clean_object(xref: int) -> None:
        code = doc.xref_object(xref, compressed=True)
        if "/ActualText" in code or "/Alt" in code:
            for key in ("ActualText", "Alt"):
                if doc.xref_get_key(xref, key)[0] != "null":
                    doc.xref_set_key(xref, key, "null")

    forms = [x[0] for x in page.get_xobjects()]
    for xref in [*page.get_contents(), *forms]:
        data = doc.xref_stream(xref) or b""
        clean = _without_replacement_text(data)
        if clean != data:
            doc.update_stream(xref, clean)
    for owner in [page.xref, *forms]:
        path = "Resources/Properties"
        kind, val = doc.xref_get_key(owner, "Resources")
        if kind == "xref":
            owner, path = int(val.split()[0]), "Properties"
        kind, val = doc.xref_get_key(owner, path)
        if kind == "xref":
            owner, path = int(val.split()[0]), ""
            val = doc.xref_object(owner, compressed=True)
        if kind == "null":
            continue
        code = val.encode("utf-8", "surrogateescape")
        clean = _without_replacement_text(code)
        if clean != code:
            clean = clean.decode("utf-8", "surrogateescape")
            if path:
                doc.xref_set_key(owner, path, clean)
            else:
                doc.update_object(owner, clean)
        for ref in re.findall(r"(\d+) 0 R", val):
            clean_object(int(ref))


def _forget_replacement_text(doc: pymupdf.Document, page_xrefs: set[int]) -> None:
    """Tagged PDFs may repeat the words of a page in the structure tree (/ActualText, and
    /Alt for pictures), where they would survive a redaction and even be extracted."""
    if doc.xref_get_key(doc.pdf_catalog(), "StructTreeRoot")[0] == "null":
        return
    for xref in range(1, doc.xref_length()):
        try:
            keys = doc.xref_get_keys(xref)
        except Exception:
            continue
        if "S" not in keys or not {"ActualText", "Alt", "E"} & set(keys):
            continue
        kind, val = doc.xref_get_key(xref, "Pg")
        if kind == "xref" and int(val.split()[0]) not in page_xrefs:
            continue
        for key in ("ActualText", "Alt", "E"):
            if key in keys:
                doc.xref_set_key(xref, key, "null")


def redact_rect(doc: pymupdf.Document, pno: int, rect, fill: Color | None = (0, 0, 0),
                comments: bool = True) -> None:
    """Remove everything inside ``rect`` (unrotated page coordinates) for good: text,
    image pixels, drawings and (with ``comments``) annotations, form fields and links."""
    page = doc[pno]
    rect = pymupdf.Rect(rect).normalize()
    if rect.is_empty:
        raise ValueError("지울 영역이 비어 있습니다.")
    with upright(page):
        if comments:
            _delete_annots(page, lambda a: a.rect.intersects(rect))
        for link in page.get_links() if comments else ():
            if pymupdf.Rect(link["from"]).intersects(rect):
                page.delete_link(link)
        _apply(page, [rect], pymupdf.PDF_REDACT_IMAGE_PIXELS, _line_art_mode(page, rect),
               pymupdf.PDF_REDACT_TEXT_REMOVE, keep_links=not comments)
        outlined = _outlined_inside(page, rect)
        if outlined:
            _apply(page, outlined, pymupdf.PDF_REDACT_IMAGE_NONE,
                   pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED, pymupdf.PDF_REDACT_TEXT_NONE,
                   keep_links=True)
        _forget_marked_text(page)
        _cover(page, [rect.quad], fill)
    _forget_replacement_text(doc, {page.xref})


def _needle_pattern(needle: str) -> tuple[re.Pattern, set[int]]:
    if not needle.strip():
        raise ValueError("지울 글자를 입력하세요.")
    return reading.needle_pattern(needle)


def _part(q: pymupdf.Quad, left: float, right: float, top: float, bottom: float) -> pymupdf.Quad:
    """The part of a quad between fractions of its width and height."""
    def at(x, y):
        a, b = q.ul + (q.ur - q.ul) * x, q.ll + (q.lr - q.ll) * x
        return a + (b - a) * y
    return pymupdf.Quad(at(left, top), at(right, top), at(left, bottom), at(right, bottom))


def _find(page: pymupdf.Page, pattern: re.Pattern, breaks: set[int]
          ) -> tuple[int, list[pymupdf.Quad], list[pymupdf.Quad]]:
    """(hits, quads that touch only the matching letters, quads that hide them)"""
    hits, exact, covers = reading.find(page, pattern, breaks), [], []
    for parts in hits:
        for run in parts:
            qs = [pymupdf.recover_char_quad(d, s, c) for _, d, s, c in run]
            exact += [_part(q, .3, .7, .4, .6) for q in qs]
            covers.append(_part(pymupdf.Quad(qs[0].ul, qs[-1].ur, qs[0].ll, qs[-1].lr),
                                0, 1, .04, .96))
    return len(hits), exact, covers


def redact_text(doc: pymupdf.Document, needle: str, fill: Color | None = (0, 0, 0),
                pages: Sequence[int] | None = None) -> int:
    """Remove every occurrence of ``needle`` (any case) for good. Returns how many.
    Comments and form fields that contain it are deleted and counted too."""
    pattern, breaks = _needle_pattern(needle)

    def mentions(a) -> bool:
        values = ((a.field_value, a.field_label) if isinstance(a, pymupdf.Widget)
                  else (a.info.get("content"), a.info.get("subject"), a.info.get("title")))
        return any(pattern.search(unicodedata.normalize("NFC", str(v))) for v in values if v)

    count, changed = 0, set()
    for pno in _page_list(doc, pages):
        page = doc[pno]
        with upright(page):
            count += _delete_annots(page, mentions)
            hits, exact, covers = _find(page, pattern, breaks)
            if not hits:
                continue
            count += hits
            changed.add(page.xref)
            # first the letters, touching nothing on the lines around them ...
            _apply(page, exact, pymupdf.PDF_REDACT_IMAGE_NONE, pymupdf.PDF_REDACT_LINE_ART_NONE,
                   pymupdf.PDF_REDACT_TEXT_REMOVE)
            # ... then what is below: a scanned page has the words in its image as well
            _apply(page, covers, pymupdf.PDF_REDACT_IMAGE_PIXELS,
                   pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED, pymupdf.PDF_REDACT_TEXT_NONE)
            _forget_marked_text(page)
            _cover(page, covers, fill)
    if changed:
        _forget_replacement_text(doc, changed)
    return count


# ---------------------------------------------------------------------- sanitize
def sanitize(doc: pymupdf.Document) -> None:
    """Remove what readers do not see: properties, XMP, attachments, scripts, invisible
    text (also the text layer of scans), thumbnails and private data of programs."""
    for page in doc:
        _delete_annots(page, lambda a: a.type[0] == pymupdf.PDF_ANNOT_FILE_ATTACHMENT
                       if isinstance(a, pymupdf.Annot) else False)
        if any(t["type"] == 3 or t["opacity"] == 0 for t in page.get_texttrace()):
            _apply(page, [page.rect * page.derotation_matrix], pymupdf.PDF_REDACT_IMAGE_NONE,
                   pymupdf.PDF_REDACT_LINE_ART_NONE, pymupdf.PDF_REDACT_TEXT_REMOVE_INVISIBLE,
                   keep_links=True)
    for name in doc.embfile_names():
        doc.embfile_del(name)
    doc.set_metadata({})
    doc.del_xml_metadata()

    catalog = doc.pdf_catalog()
    for key in ("Names/JavaScript", "Names/EmbeddedFiles", "AF", "Collection"):
        if doc.xref_get_key(catalog, key)[0] != "null":
            doc.xref_set_key(catalog, key, "null")

    def runs_script(owner: int, key: str) -> bool:
        kind, val = doc.xref_get_key(owner, key)
        if kind == "xref":
            val = doc.xref_object(int(val.split()[0]), compressed=True)
        return kind != "null" and re.search(r"/JavaScript\b|/JS\b", val) is not None

    for xref in range(1, doc.xref_length()):
        try:
            keys = doc.xref_get_keys(xref)
        except Exception:
            continue
        if not keys:
            continue
        if doc.xref_get_key(xref, "S")[1] == "/JavaScript":
            doc.update_object(xref, "<<>>")
            continue
        for key in ("Metadata", "PieceInfo", "Thumb", "AA", "JS"):
            if key in keys:
                doc.xref_set_key(xref, key, "null")
        for key in ("A", "OpenAction", "Next"):
            if key in keys and runs_script(xref, key):
                doc.xref_set_key(xref, key, "null")


# ---------------------------------------------------------------------- compare
def _anchors(a: list, b: list, k: int, a0: int, a1: int, b0: int, b1: int) -> list[tuple[int, int]]:
    """Longest increasing series of k-word sequences that occur once on both sides."""
    def once(s, lo, hi):
        grams = [tuple(s[i:i + k]) for i in range(lo, hi - k + 1)]
        n = Counter(grams)
        return {g: lo + i for i, g in enumerate(grams) if n[g] == 1}
    left, right = once(a, a0, a1), once(b, b0, b1)
    pairs = sorted((i, right[g]) for g, i in left.items() if g in right)

    tails, ends, back = [], [], []
    for n, (_, j) in enumerate(pairs):
        at = bisect_left(tails, j)
        back.append(ends[at - 1] if at else -1)
        if at == len(tails):
            tails.append(j)
            ends.append(n)
        else:
            tails[at], ends[at] = j, n
    out, n = [], ends[-1] if ends else -1
    while n >= 0:
        out.append(pairs[n])
        n = back[n]
    return out[::-1]


def _match_words(a: list, b: list) -> list[tuple[int, int]]:
    """Pairs of equal words in order; quick for long texts, unlike plain difflib."""
    out, stack = [], [(0, len(a), 0, len(b))]
    while stack:
        a0, a1, b0, b1 = stack.pop()
        while a0 < a1 and b0 < b1 and a[a0] == b[b0]:
            out.append((a0, b0))
            a0, b0 = a0 + 1, b0 + 1
        while a0 < a1 and b0 < b1 and a[a1 - 1] == b[b1 - 1]:
            a1, b1 = a1 - 1, b1 - 1
            out.append((a1, b1))
        if a0 == a1 or b0 == b1:
            continue
        work = (a1 - a0) * (b1 - b0)
        found = []
        if work > 250_000:
            for k in (4, 2, 1):
                found = _anchors(a, b, k, a0, a1, b0, b1)
                if found:
                    break
        if found:
            i, j = a0, b0
            for x, y in found:
                stack.append((i, x, j, y))
                out.append((x, y))
                i, j = x + 1, y + 1
            stack.append((i, a1, j, b1))
        elif work <= 4_000_000:
            m = difflib.SequenceMatcher(None, a[a0:a1], b[b0:b1], autojunk=work > 250_000)
            for block in m.get_matching_blocks():
                out += [(a0 + block.a + n, b0 + block.b + n) for n in range(block.size)]
    return sorted(out)


def _slide(pairs: list[tuple[int, int]], words: list) -> list[tuple[int, int]]:
    """Text put in between can often be read in several ways ("end. | New end. |"): move
    such gaps on the second side to where a page or line starts."""
    pairs = list(pairs)

    def score(n: int) -> int:
        if n == 0 or words[n][0] != words[n - 1][0]:
            return 2
        r, before = words[n][1], words[n - 1][1]
        return int(r is not None and before is not None and abs(r.y1 - before.y1) > 3)

    for k in range(len(pairs) - 1):
        (i, j), (i2, j2) = pairs[k], pairs[k + 1]
        if i2 != i + 1 or j2 == j + 1:
            continue
        gap = j2 - j - 1
        left = right = 0
        while (left <= k and pairs[k - left] == (i - left, j - left)
               and words[j - left][2] == words[j + gap - left][2]):
            left += 1
        while (k + 1 + right < len(pairs) and pairs[k + 1 + right] == (i2 + right, j2 + right)
               and words[j2 + right][2] == words[j + 1 + right][2]):
            right += 1
        move = max(range(-left, right + 1), key=lambda m: (score(j + 1 + m), -abs(m)))
        for m in range(1, -move + 1):
            pairs[k + 1 - m] = (i + 1 - m, j + gap + 1 - m)
        for m in range(move):
            pairs[k + 1 + m] = (i2 + m, j + 1 + m)
    return pairs


def _pair_pages(n: int, m: int, common: Counter) -> list[tuple[int | None, int | None]]:
    """Pages that belong together, in order: the pairing with most words in common."""
    best = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            best[i][j] = max(best[i + 1][j], best[i][j + 1], best[i + 1][j + 1] + common[i, j])
    pairs, i, j = [], 0, 0
    while i < n and j < m:
        if common[i, j] and best[i][j] == best[i + 1][j + 1] + common[i, j]:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    out, i, j = [], 0, 0
    for x, y in [*pairs, (n, m)]:
        while i < x and j < y:  # nothing in common, but at the same place
            out.append((i, j))
            i, j = i + 1, j + 1
        out += [(k, None) for k in range(i, x)] + [(None, k) for k in range(j, y)]
        if x < n or y < m:
            out.append((x, y))
        i, j = x + 1, y + 1
    return out


def _words(doc: pymupdf.Document) -> list[tuple[int, pymupdf.Rect | None, str]]:
    """(page, rect as displayed, word). A page without text counts as one "word"
    made from its looks."""
    out = []
    for page in doc:
        found = False
        for box, word in reading.words(page):
            r = box * page.rotation_matrix
            r.normalize()
            if r.intersects(page.rect):
                found = True
                out.append((page.number, r, unicodedata.normalize("NFC", word)))
        if not found:
            pix = page.get_pixmap(dpi=30, colorspace=pymupdf.csGRAY)
            out.append((page.number, None, "\0" + hashlib.md5(pix.samples).hexdigest()))
    return out


def _flat_copy(doc: pymupdf.Document) -> pymupdf.Document:
    copy = pymupdf.open("pdf", doc.tobytes())
    copy.bake()  # show_pdf_page leaves out annotations and form fields
    return copy


_HEAD, _GAP = 26, 12
_NO_TEXT = "(글자 없는 페이지)"


def compare(old: pymupdf.Document, new: pymupdf.Document
            ) -> tuple[pymupdf.Document, list[tuple[int, str, str]]]:
    """Both documents side by side with removed words in red and added ones in green,
    and the list of changes [(result page, "삭제" | "추가" | "변경", text)]."""
    with _flat_copy(old) as left, _flat_copy(new) as right:
        a, b = _words(left), _words(right)
        matches = _match_words([w[2] for w in a], [w[2] for w in b])
        matches = _slide(matches, b)
        matches = [(i, j) for j, i in _slide([(j, i) for i, j in matches], a)]
        rows = _pair_pages(left.page_count, right.page_count,
                           Counter((a[i][0], b[j][0]) for i, j in matches))
        row_a = {p: n for n, (p, _) in enumerate(rows) if p is not None}
        row_b = {p: n for n, (_, p) in enumerate(rows) if p is not None}
        same_a, same_b = {i for i, _ in matches}, {j for _, j in matches}

        # An edited line is often written again at the end of the page: words that
        # are still in their place did not change, whatever their order in the file.
        waiting = defaultdict(list)
        for j, (p, r, w) in enumerate(b):
            if j not in same_b and r is not None:
                waiting[row_b[p], w].append(j)
        for i, (p, r, w) in enumerate(a):
            if i in same_a or r is None:
                continue
            near = [j for j in waiting[row_a[p], w]
                    if abs(b[j][1].y1 - r.y1) < 2 and abs(b[j][1].x0 - r.x0) < 60]
            if near:
                j = min(near, key=lambda n: abs(b[n][1].x0 - r.x0))
                waiting[row_a[p], w].remove(j)
                same_a.add(i)
                same_b.add(j)

        changes = _changes(a, b, matches, same_a, same_b, row_a, row_b)
        out = pymupdf.open()
        try:
            for x, y in rows:
                _side_by_side(out, left, right, x, y)
            marks = defaultdict(list)
            for i, (p, r, _) in enumerate(a):
                if i not in same_a and r is not None:
                    marks[row_a[p], 0].append(r)
            for j, (p, r, _) in enumerate(b):
                if j not in same_b and r is not None:
                    marks[row_b[p], 1].append(r)
            for (row, side), rects in marks.items():
                page = out[row]
                source = left[rows[row][0]] if side == 0 else None
                shift = 0 if side == 0 else _left_width(left, right, *rows[row]) + _GAP
                limit = (source or right[rows[row][1]]).rect
                shape = page.new_shape()
                for r in rects:
                    shape.draw_rect((r & limit) + (shift, _HEAD, shift, _HEAD))
                tint = (.9, .1, .1) if side == 0 else (.05, .65, .2)
                shape.finish(fill=tint, color=None, width=0, fill_opacity=.32)
                shape.commit()
        except Exception:
            out.close()
            raise
    return out, changes


def _left_width(left, right, x: int | None, y: int | None) -> float:
    return left[x].rect.width if x is not None else right[y].rect.width


def _side_by_side(out: pymupdf.Document, left, right, x: int | None, y: int | None) -> None:
    lw = _left_width(left, right, x, y)
    rw = right[y].rect.width if y is not None else lw
    h = max(d[n].rect.height for d, n in ((left, x), (right, y)) if n is not None)
    page = out.new_page(width=lw + _GAP + rw, height=h + _HEAD)
    page.draw_rect(page.rect, color=None, fill=(.88, .89, .91))
    labels = []
    for src, n, at, w, name in ((left, x, 0, lw, "이전"), (right, y, lw + _GAP, rw, "새 파일")):
        labels.append(((at + 10, 17.5), f"{name} · {n + 1}쪽" if n is not None
                       else f"{name} · 해당 쪽 없음"))
        if n is None:
            continue
        r = src[n].rect
        area = pymupdf.Rect(at, _HEAD, at + r.width, _HEAD + r.height)
        page.draw_rect(area, color=None, fill=(1, 1, 1))
        if src[n].get_contents():
            with upright(src[n]) as rotation:
                page.show_pdf_page(area, src, n, rotate=-rotation)
    _stamp_text(page, labels, _font_for("".join(sorted(set("이전새 파일해당쪽없음·0123456789")))),
                11, (.2, .22, .26))


def _changes(a, b, matches, same_a, same_b, row_a, row_b) -> list[tuple[int, str, str]]:
    found = []  # [row, place, removed words, added words]
    i = j = 0
    for x, y in [*matches, (len(a), len(b))]:
        runs = {}
        for side, words, same, rows, lo, hi in ((0, a, same_a, row_a, i, x),
                                                (1, b, same_b, row_b, j, y)):
            for n in range(lo, hi):
                if n not in same:
                    p, r, w = words[n]
                    run = runs.setdefault(rows[p], [None, [], []])
                    run[0] = run[0] or r
                    run[1 + side].append((r, _NO_TEXT if w[0] == "\0" else w))
        found += [[row, *run] for row, run in runs.items()]
        i, j = x + 1, y + 1

    # a word edited in place: removed here, added at the end of the page's content
    for one in found:
        if one[2] and not one[3]:
            r = one[2][0][0]
            for other in found:
                if other[0] == one[0] and other[3] and not other[2] and r is not None:
                    s = other[3][0][0]
                    if s is not None and abs(s.y1 - r.y1) < 3 and s.x0 < one[2][-1][0].x1 \
                            and r.x0 < other[3][-1][0].x1:
                        one[3], other[3] = other[3], []
                        break

    def text(words) -> str:
        t = " ".join(w for _, w in words)
        return t if len(t) <= 300 else t[:299] + "…"

    out = []
    for row, place, gone, added in sorted(
            found, key=lambda f: (f[0], (f[1].y0, f[1].x0) if f[1] is not None else (0, 0))):
        if gone and added:
            old, new = text(gone), text(added)
            out.append((row, "변경", f"{old} → {new}" if old != new or old != _NO_TEXT
                        else "글자 없는 페이지의 모양이 다릅니다"))
        elif gone:
            out.append((row, "삭제", text(gone)))
        elif added:
            out.append((row, "추가", text(added)))
    return out


# ---------------------------------------------------------------------- properties
def _date(value: str | None) -> str:
    m = re.match(r"(?:D:)?(\d{4})(\d\d)?(\d\d)?(\d\d)?(\d\d)?", value or "")
    if not m:
        return ""
    y, mo, d, h, mi = m.groups()
    return f"{y}-{mo or '01'}-{d or '01'}" + (f" {h}:{mi or '00'}" if h else "")


def document_info(doc: pymupdf.Document) -> dict:
    """Keys: title author subject keywords creator producer created modified format
    encryption (texts), pages (int), page_size ((width, height) of page 1 in mm)."""
    meta = doc.metadata or {}
    info = {k: meta.get(k) or "" for k in
            ("title", "author", "subject", "keywords", "creator", "producer")}
    size = doc[0].rect if doc.page_count else pymupdf.Rect()
    info.update(created=_date(meta.get("creationDate")), modified=_date(meta.get("modDate")),
                format=meta.get("format") or "", encryption=meta.get("encryption") or "",
                pages=doc.page_count,
                page_size=(round(size.width / 72 * 25.4, 1), round(size.height / 72 * 25.4, 1)))
    return info


def set_document_info(doc: pymupdf.Document, title: str | None = None, author: str | None = None,
                      subject: str | None = None, keywords: str | None = None) -> None:
    """None keeps a value, "" clears it."""
    meta = {k: v for k, v in (doc.metadata or {}).items() if k not in ("format", "encryption")}
    given = dict(title=title, author=author, subject=subject, keywords=keywords)
    meta.update({k: v for k, v in given.items() if v is not None})
    meta["modDate"] = pymupdf.get_pdf_now()
    doc.set_metadata(meta)
    doc.del_xml_metadata()  # viewers prefer XMP, which still has the old values
