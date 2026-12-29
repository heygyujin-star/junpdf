"""PDF document model: all editing operations, independent of the UI.

Coordinates passed to editing methods are *page* coordinates (PDF points,
unrotated page space, origin top-left) unless a method says otherwise.
Use ``display_to_page`` to convert from what the user sees on a rotated page.
"""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

import pymupdf

from . import fonts, glyphfont, paragraph, reading, strokes, textmap

KOREAN_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\malgun.ttf",
    r"C:\Windows\Fonts\gulim.ttc",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
]
FONT_NAME = "kofont"
FAKE_BOLD = 0.0286   # outline thickness / font size, as Word draws it
FAKE_ITALIC = 0.2126  # 12 degrees
MAX_UNDO = 30


def find_korean_font() -> str | None:
    for path in KOREAN_FONT_CANDIDATES:
        if os.path.exists(path):
            return path
    return None


Color = tuple[float, float, float]


@contextmanager
def upright(page: pymupdf.Page) -> Iterator[int]:
    """Take the rotation off for a moment (yields it): PyMuPDF puts images, drawings and
    embedded pages in the wrong place on pages that are both cropped and rotated.
    Page coordinates mean unrotated space, so they are the same with and without."""
    rotation = page.rotation
    if rotation:
        page.set_rotation(0)
    try:
        yield rotation
    finally:
        if rotation:
            page.set_rotation(rotation)


@dataclass
class SpanInfo:
    text: str
    bbox: pymupdf.Rect
    origin: pymupdf.Point
    size: float
    color: Color
    font: str = ""
    flags: int = 0
    dir: tuple[float, float] = (1.0, 0.0)
    chars: list = field(default_factory=list)
    outline: float = 0.0        # simulated bold: outline thickness / font size
    outline_only: bool = False
    slant: float = 0.0          # simulated italic: sideways shift per unit of height
    opacity: float = 1.0
    condensed: float = 1.0      # width of the letters against their height, 1 as designed
    ink: tuple | None = None    # the colour as the page has it, if that is gray or CMYK

    def ink_for(self, color: Color | None) -> tuple:
        """What to write with: the same ink as before if the colour stays."""
        return color if color is not None and color != self.color else self.ink or self.color

    @property
    def is_bold(self) -> bool:
        return bool(self.flags & 16) or self.outline > 0

    @property
    def is_italic(self) -> bool:
        return bool(self.flags & 2) or abs(self.slant) > 0

    @property
    def is_hidden(self) -> bool:
        """Not drawn: it lies over a picture of the text (a scan, some Excel files)."""
        return self.opacity < 0.02


@dataclass
class FontChoice:
    font: pymupdf.Font
    label: str          # human readable, shown to the user
    original: bool      # True if this is the span's own font (embedded or same installed font)
    # simulated bold / italic replacing that of the span: (outline, outline only, slant)
    style: tuple[float, bool, float] | None = None


@dataclass
class Look:
    """Finer changes to the look of text; the defaults leave it as it is."""
    weight: float = 0.0            # strokes thicker (or thinner) by this part of the font size
    slant: float | None = None     # sideways shift per unit of height
    stretch: float = 1.0           # width of the letters, compared with now
    spacing: float = 0.0           # points added between letters
    opacity: float | None = None
    underline: bool = False        # lines to add
    strike: bool = False


def _int_to_rgb(value: int) -> Color:
    return ((value >> 16 & 255) / 255, (value >> 8 & 255) / 255, (value & 255) / 255)


def _with_visible_gaps(chars: list, direction, size: float) -> list:
    """Many PDFs draw a word gap by moving the pen instead of writing a space.
    Add a space character there, so the text reads as it looks on the page."""
    dx, dy = direction
    if len(chars) < 2 or min(abs(dx), abs(dy)) > 0.01:
        return chars
    gaps = []
    for a, b in zip(chars, chars[1:]):
        box = pymupdf.Rect(a["bbox"])
        width = box.width if abs(dx) > abs(dy) else box.height
        adv = (b["origin"][0] - a["origin"][0]) * dx + (b["origin"][1] - a["origin"][1]) * dy
        gaps.append((adv - width, width))
    usual = max(0.0, sorted(g for g, _ in gaps)[(len(gaps) - 1) // 2])
    if len(gaps) < 3:
        usual = 0.0
    out = []
    for i, ch in enumerate(chars):
        out.append(ch)
        if i == len(gaps) or ch["c"].isspace() or chars[i + 1]["c"].isspace():
            continue
        gap, width = gaps[i]
        if 0.15 * size < gap - usual:
            x, y = ch["origin"]
            at = width + usual
            x, y = x + dx * at, y + dy * at
            out.append({"c": " ", "origin": (x, y), "bbox": (x, y, x, y), "synthetic": True, "gap": True})
    return out


def _joined_pieces(line: dict, names: dict[str, str]) -> list[dict]:
    """The spans of a line, with those put together that only are apart because their
    font is spread over nameless pieces (``names``, see ``fonts.nameless_fonts``)."""
    out: list[dict] = []
    for s in line["spans"]:
        s = {**s, "font": names.get(s.get("font", ""), s.get("font", ""))}
        last = out[-1] if out else None
        if (last and s["font"] == last["font"] and s["font"] in names.values() and s["color"] == last["color"]
                and abs(s["size"] - last["size"]) < 0.01 * s["size"]):
            last["chars"] = [*last["chars"], *s["chars"]]
            last["bbox"] = tuple(pymupdf.Rect(last["bbox"]) | pymupdf.Rect(s["bbox"]))
        else:
            out.append(s)
    return out


def _follows(a: dict, b: dict, direction, room: float) -> bool:
    """Whether the character ``b`` stands right behind ``a`` on the same line; behind a space
    the gap may be wider, as in justified text. A space that MuPDF made up for a gap only
    counts if that is no wider than between words."""
    (dx, dy), size = direction, room / 0.12
    x, y = b["origin"][0] - a["origin"][0], b["origin"][1] - a["origin"][1]
    box = pymupdf.Rect(a["bbox"])
    if any(c.get("synthetic") and pymupdf.Rect(c["bbox"]).width > 0.4 * size for c in (a, b)):
        return False
    gap = x * dx + y * dy - (box.width if abs(dx) > abs(dy) else box.height)
    return (min(abs(dx), abs(dy)) < 0.01 and abs(x * dy - y * dx) < 0.02 * size
            and -room < gap < (size if any(c["c"].isspace() and not c.get("synthetic") for c in (a, b)) else room))


def _whole_lines(blocks: list[dict]) -> list[dict]:
    """The blocks of a page with the lines put together that were cut between two letters, as
    in PDFs that place every letter or number by itself."""
    out = []
    for block in blocks:
        lines: list[dict] = []
        for line in block.get("lines", []):
            last = lines[-1] if lines else None
            if last and line["spans"] and last["spans"] and last["dir"] == line["dir"]:
                a, b = last["spans"][-1], line["spans"][0]
                if a["chars"] and b["chars"]:
                    size = b["size"]
                    if (_follows(a["chars"][-1], b["chars"][0], line["dir"], 0.12 * size)
                            and abs(a["size"] - size) < 0.02 * size):
                        lines[-1] = {**last, "spans": [*last["spans"], *line["spans"]]}
                        continue
            lines.append(line)
        out.append({**block, "lines": lines})
    return out


def _one_look(spans: list[dict], line: dict) -> list[dict]:
    """The spans of a line, with neighbours of the same look as one."""
    out: list[dict] = []
    for s in spans:
        last = out[-1] if out else None
        if (last and s.get("chars") and last.get("chars") and all(s.get(k) == last.get(k) for k in ("font", "flags", "color"))
                and abs(s["size"] - last["size"]) < 0.015 * s["size"]
                and _follows(last["chars"][-1], s["chars"][0], line["dir"], 0.12 * s["size"])):
            out[-1] = {**last, "chars": [*last["chars"], *s["chars"]],
                       "bbox": tuple(pymupdf.Rect(last["bbox"]) | pymupdf.Rect(s["bbox"]))}
        else:
            out.append(s)
    return out


def _border_runs(chars: list, borders: set) -> list[list]:
    """``chars`` cut where a border around the letters (simulated bold) starts or ends."""
    if not borders:
        return [chars]
    out: list[list] = []
    last = None
    for c in chars:
        bold = last if c["c"].isspace() else fonts.spot(c) in borders
        if out and (bold == last or last is None):
            out[-1].append(c)
        else:
            out.append([c])
        last = bold
    return out


def _real_size(chars: list, size: float, widths: dict) -> float:
    """The height of the letters. MuPDF's size is the mean of height and width, so it is
    too small for condensed text."""
    for c in chars:
        along = widths.get((round(c["origin"][0], 1), round(c["origin"][1], 1), ord(c["c"])))
        if along and not c["c"].isspace():
            return size * size / along if 0.015 < abs(along / size - 1) < 0.7 else size
    return size


def _split_by_style(chars: list, outlines: dict, slants: dict,
                    opacities: dict | None = None) -> list[tuple[list, tuple]]:
    """Cut a span where simulated bold or italic starts or ends (the font is the same
    there), or the opacity changes. Returns (characters, (outline, outline only, slant,
    opacity)) pieces."""
    if not outlines and not slants and not opacities:
        return [(chars, (0.0, False, 0.0, 1.0))]
    out: list = []
    for ch in chars:
        x, y = ch["origin"]
        outline = None
        if outlines:
            for dx in (0, -0.1, 0.1):
                for dy in (0, -0.1, 0.1):
                    outline = outline or outlines.get((round(x + dx, 1), round(y + dy, 1), ord(ch["c"])))
        slant, width = slants.get((round(x, 2), round(y, 2)), (0.0, 0.0))
        seen = opacities.get((round(x, 1), round(y, 1), ord(ch["c"])), 1.0) if opacities else 1.0
        if seen < 0.02 and outline and outline[1]:
            outline = None
        style = (*(outline or (0.0, False)), slant, seen)
        if ch["c"].isspace() and out:  # a space looks the same either way
            style = out[-1][1]
        if slant:  # the box of a skewed glyph is too wide to measure by
            x0, y0, x1, y1 = ch["bbox"]
            if y1 - y0 > 0 and not ch.get("gap"):
                ch = {**ch, "drawn": ch["bbox"], "bbox": (x, y0, x + width, y1)}
        last = out[-1][1] if out else None
        if last and abs(last[0] - style[0]) < 0.003 and last[1] == style[1] and abs(last[2] - style[2]) < 0.02 \
                and abs(last[3] - style[3]) < 0.01:
            out[-1][0].append(ch)
        else:
            out.append(([ch], style))
    return out


class PdfDocument:
    def __init__(self) -> None:
        self.doc: pymupdf.Document | None = None
        self.path: Path | None = None
        self.password: str | None = None
        self.protection: dict | None = None  # passwords and permissions to save with
        self.modified = False
        self.locked = False  # the file limits what may be done, and its edit password was not given
        self.signed = False  # has digital signatures, which any change breaks
        self.stamp: tuple | None = None  # state of the file when it was read or written
        self.revision = 0  # counts the changes
        self._keep = False  # save with the passwords and limits the file came with
        self._undo: list[bytes] = []
        self._redo: list[bytes] = []
        self._in_step = False
        self._mapped: tuple = (None, set())  # fonts whose table of characters was looked at
        self.font_file = find_korean_font()

    # ------------------------------------------------------------------ open/save
    @staticmethod
    def needs_password(path: str | os.PathLike) -> bool:
        with pymupdf.open(path) as d:
            return d.needs_pass

    @staticmethod
    def _stamp_of(path: str | os.PathLike) -> tuple | None:
        try:
            st = os.stat(path)
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size

    def changed_outside(self) -> bool:
        """Whether another program wrote the file since it was read or saved here."""
        now = self._stamp_of(self.path) if self.path else None
        return now is not None and self.stamp is not None and now != tuple(self.stamp)

    def open(self, path: str | os.PathLike, password: str | None = None) -> None:
        stamp = self._stamp_of(path)
        self._read(Path(path).read_bytes(), password)
        self.path, self.stamp = Path(path), stamp

    def restore(self, data: bytes, path: Path | None, password: str | None, stamp: tuple | None) -> None:
        """Take up unsaved work again from a copy of it (see recovery.py)."""
        self._read(data, password)
        self.path, self.stamp, self.modified = path, stamp, True

    def _read(self, data: bytes, password: str | None) -> None:
        doc = pymupdf.open(stream=data, filetype="pdf")
        if doc.needs_pass:
            if not password or not doc.authenticate(password):
                doc.close()
                raise PermissionError("비밀번호가 틀렸습니다.")
        owner = bool(password) and doc.authenticate(password) & 4
        limited = bool(doc.metadata and doc.metadata.get("encryption"))
        textmap.repair(doc)
        self._replace_doc(doc)
        self.password = password
        self._keep = limited
        self.locked = limited and not owner
        self.signed = self._has_signature(doc)
        self.revision += 1
        # saving keeps the password the file came with
        self.protection = {"user": password, "owner": password, "permissions": doc.permissions} if password else None
        self.modified = False
        self._undo.clear()
        self._redo.clear()

    def new_blank(self, width: float = 595, height: float = 842) -> None:
        doc = pymupdf.open()
        doc.new_page(width=width, height=height)
        self._replace_doc(doc)
        self.path = self.stamp = None
        self.password = self.protection = None
        self._keep = self.locked = self.signed = False
        self.modified = True
        self.revision += 1
        self._undo.clear()
        self._redo.clear()

    def save(self, path: str | os.PathLike | None = None) -> Path:
        assert self.doc is not None
        target = Path(path) if path else self.path
        if target is None:
            raise ValueError("저장할 경로가 없습니다.")
        try:
            self.doc.subset_fonts()
        except Exception:
            pass
        # write to a temp file first so a failed save never destroys the original
        fd, tmp = tempfile.mkstemp(suffix=".pdf", dir=str(target.parent))
        os.close(fd)
        try:
            # object streams: without them tagged files grow to twice their size
            self.doc.save(tmp, garbage=3, deflate=True, use_objstms=1, **self._encryption())
            os.replace(tmp, target)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        self.path = target
        self.stamp = self._stamp_of(target)
        self.signed = False  # broken by writing the file anew; no need to tell again
        self.modified = False
        return target

    def _encryption(self) -> dict:
        if self._keep:
            return {"encryption": pymupdf.PDF_ENCRYPT_KEEP}
        p = self.protection
        if not p or not (p["user"] or p["owner"]):
            return {"encryption": pymupdf.PDF_ENCRYPT_NONE}
        return {"encryption": pymupdf.PDF_ENCRYPT_AES_256, "user_pw": p["user"] or "",
                "owner_pw": p["owner"] or p["user"], "permissions": p["permissions"]}

    def is_protected(self) -> bool:
        return self._keep or bool(self.protection)

    def protect(self, user: str, owner: str, permissions: int = -1) -> None:
        """Set the passwords the file gets when it is saved; empty ones take them off."""
        self.protection = ({"user": user, "owner": owner, "permissions": permissions}
                           if user or owner else None)
        self._keep = self.locked = False
        self.modified = True
        self.revision += 1

    def unlock(self, owner: str) -> bool:
        """Lift the limits of the file with its edit password. False if that is wrong."""
        with pymupdf.open(stream=self._snapshot(), filetype="pdf") as d:
            if not owner or not d.authenticate(owner) & 4:
                return False
        self.locked = False
        return True

    @staticmethod
    def _has_signature(doc: pymupdf.Document) -> bool:
        return doc.get_sigflags() > 0 and any(doc.xref_get_key(x, "ByteRange")[0] == "array"
                                              for x in range(1, doc.xref_length()))

    def copy_bytes(self) -> bytes:
        """The document as it would be saved, passwords included."""
        return self.doc.tobytes(**self._encryption())

    def adopt(self, doc: pymupdf.Document) -> None:
        """Take over a document made elsewhere, as a new unsaved file."""
        self._replace_doc(doc)
        self.path = self.stamp = self.password = self.protection = None
        self._keep = self.locked = self.signed = False
        self.modified = True
        self.revision += 1
        self._undo.clear()
        self._redo.clear()

    def close(self) -> None:
        if self.doc is not None:
            self.doc.close()
        self.doc = None
        self.path = None
        self.modified = False
        self._undo.clear()
        self._redo.clear()

    def _replace_doc(self, doc: pymupdf.Document) -> None:
        if self.doc is not None:
            self.doc.close()
        self.doc = doc

    # ------------------------------------------------------------------ undo/redo
    def _load_bytes(self, data: bytes) -> None:
        doc = pymupdf.open(stream=data, filetype="pdf")
        if doc.needs_pass and self.password:
            doc.authenticate(self.password)
        self._replace_doc(doc)

    def _snapshot(self) -> bytes:
        return self.doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_KEEP)  # KEEP: limits can be saved again

    def checkpoint(self) -> None:
        """Call before every modification."""
        assert self.doc is not None
        if self._in_step:  # part of a larger change that already has its step
            return
        self._undo.append(self._snapshot())
        if len(self._undo) > MAX_UNDO:
            self._undo.pop(0)
        self._redo.clear()
        self.modified = True
        self.revision += 1

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self._snapshot())
        self._load_bytes(self._undo.pop())
        self.modified = True
        self.revision += 1
        return True

    def take_back(self, modified: bool) -> None:
        """Undo the last step for good, as another try takes its place."""
        self.undo()
        self._redo.clear()
        self.modified = modified

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self._snapshot())
        self._load_bytes(self._redo.pop())
        self.modified = True
        self.revision += 1
        return True

    # ------------------------------------------------------------------ info / render
    @property
    def page_count(self) -> int:
        return self.doc.page_count if self.doc else 0

    def page(self, pno: int) -> pymupdf.Page:
        return self.doc[pno]

    def render(self, pno: int, zoom: float) -> pymupdf.Pixmap:
        page = self.doc[pno]
        return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), annots=True, alpha=False)

    def display_size(self, pno: int) -> tuple[float, float]:
        r = self.doc[pno].rect  # already accounts for rotation
        return r.width, r.height

    def display_to_page(self, pno: int, x: float, y: float) -> pymupdf.Point:
        page = self.doc[pno]
        return pymupdf.Point(x, y) * page.derotation_matrix

    def display_rect_to_page(self, pno: int, rect: pymupdf.Rect) -> pymupdf.Rect:
        page = self.doc[pno]
        return (pymupdf.Rect(rect) * page.derotation_matrix).normalize()

    # ------------------------------------------------------------------ text
    def _text_font_kwargs(self, text: str) -> dict:
        if self.font_file:
            return {"fontname": FONT_NAME, "fontfile": self.font_file}
        if any(ord(c) > 0x7F for c in text):
            return {"fontname": "korea"}  # built-in CJK fallback
        return {"fontname": "helv"}

    def new_text_font(self, text: str, family: str | None = None, bold: bool = False,
                      italic: bool = False) -> FontChoice | None:
        """Font for newly added text: ``family``, or the default Korean font.
        None if the default font is not installed."""
        if family:
            return self.manual_font(text, family, bold, italic)
        default = fonts.default_family(self.font_file)
        if default is None:
            return None
        label = f"기본 글꼴 '{default}'"
        try:
            choice = self.manual_font(text, default, bold, italic)
            choice.label = choice.label.replace(f"직접 고른 글꼴 '{default}'", label)
        except ValueError:  # no font at all has one of the characters
            f = fonts.load_face(fonts.family_face(default, bold, italic))
            choice = f and FontChoice(f, label + " · 일부 글자는 글꼴에 없어 빈칸으로 나올 수 있습니다", False)
        return choice

    def add_text(self, pno: int, point: pymupdf.Point, text: str,
                 size: float = 12, color: Color = (0, 0, 0), family: str | None = None,
                 bold: bool = False, italic: bool = False) -> str:
        """``point`` is the top-left of the text block in page coordinates.
        Returns a note saying which font was used."""
        if not text.strip():
            return ""
        choice = self.new_text_font(text, family, bold, italic)
        self.checkpoint()
        page = self.doc[pno]
        # insert_text takes the baseline of the first line
        # shift down in *display* space so rotated pages work too
        disp = point * page.rotation_matrix
        baseline = pymupdf.Point(disp.x, disp.y + size * 0.88) * page.derotation_matrix
        if choice is None:
            page.insert_text(baseline, text, fontsize=size, color=color,
                             rotate=page.rotation, **self._text_font_kwargs(text))
            return "기본 글꼴"
        across = pymupdf.Point(1, 0) * page.derotation_matrix - pymupdf.Point(0, 0) * page.derotation_matrix
        outline, outline_only, slant = choice.style or (0.0, False, 0.0)
        self._write(page, baseline, text, choice.font, size, color, (across.x, across.y),
                    outline=outline, outline_only=outline_only, slant=slant,
                    leading=self._leading(choice.font))
        note = choice.label
        if not page.rect.contains(self._text_area(choice.font, disp, text, size)):
            note += " · ⚠ 글자가 종이 밖으로 나갑니다"
        return note

    @staticmethod
    def _leading(font: pymupdf.Font) -> float:
        """Line distance / font size of added text."""
        return min(1.5, max(1.2, font.ascender - font.descender))

    @classmethod
    def _text_area(cls, font: pymupdf.Font, disp: pymupdf.Point, text: str, size: float) -> pymupdf.Rect:
        """Area of added text as displayed, from its top-left corner ``disp``."""
        lines = text.rstrip().split("\n")
        width = max(font.text_length(t.rstrip(), fontsize=size) for t in lines)
        return pymupdf.Rect(disp.x, disp.y, disp.x + width,
                            disp.y + size * (1.1 + (len(lines) - 1) * cls._leading(font)))

    @staticmethod
    def preview_add(page_pdf: bytes, point: pymupdf.Point, text: str, size: float, color: Color,
                    family: str | None, bold: bool, italic: bool,
                    zoom: float) -> tuple[pymupdf.Pixmap, str]:
        """What ``add_text`` would give: (picture around the text, font note)."""
        trial = PdfDocument()
        trial.doc = pymupdf.open(stream=page_pdf, filetype="pdf")
        try:
            note = trial.add_text(0, point, text, size, color, family, bold, italic)
            page = trial.doc[0]
            disp = point * page.rotation_matrix
            choice = trial.new_text_font(text, family, bold, italic) if note else None
            area = (trial._text_area(choice.font, disp, text, size) if choice
                    else pymupdf.Rect(disp.x, disp.y, disp.x + size * 12, disp.y + size * 1.1))
            pad = size * 0.8
            area = (area + (-pad, -pad, pad, pad)) & page.rect
            return (page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=area, alpha=False),
                    note or "글자를 입력하면 놓일 모습이 보입니다.")
        finally:
            trial.close()

    def spans(self, pno: int) -> list[SpanInfo]:
        out = []
        page = self.doc[pno]
        outlines, slants = strokes.char_outlines(page), strokes.char_slants(page)
        opacities, names = strokes.char_opacity(page), fonts.nameless_fonts(page)
        widths, borders = strokes.char_widths(page), fonts.border_spots(page) if names else set()
        inks = strokes.printed_inks(page)
        if names:  # the tag of a font tells which pieces belong together
            pymupdf.TOOLS.set_subset_fontnames(True)
        try:
            blocks = _whole_lines(page.get_text("rawdict")["blocks"])
        finally:
            pymupdf.TOOLS.set_subset_fontnames(False)
        for block in blocks:
            for line in block.get("lines", []):
                for s in _one_look(_joined_pieces(line, names) if names else line["spans"], line):
                    chars = _with_visible_gaps(s.get("chars", []), line.get("dir", (1, 0)), s["size"])
                    for part, style in (x for run in _border_runs(chars, borders)
                                        for x in _split_by_style(run, outlines, slants, opacities)):
                        text = "".join(c["c"] for c in part)
                        if not text.strip():
                            continue
                        box = pymupdf.Rect(s["bbox"])
                        if len(part) != len(chars):
                            box = pymupdf.Rect(part[0].get("drawn", part[0]["bbox"]))
                            for c in part:
                                if not c.get("gap"):
                                    box |= pymupdf.Rect(c.get("drawn", c["bbox"]))
                        real = _real_size(part, s["size"], widths)
                        out.append(SpanInfo(text, box, pymupdf.Point(part[0]["origin"]), real, _int_to_rgb(s["color"]), s.get("font", ""),
                                            s.get("flags", 0), tuple(line.get("dir", (1, 0))), part,
                                            *style, (s["size"] / real) ** 2, self._ink_of(s["color"], inks)))
        return out

    @staticmethod
    def _ink_of(value: int, inks: dict) -> tuple | None:
        seen = value >> 16 & 255, value >> 8 & 255, value & 255
        if seen in inks:
            return inks[seen]
        near = [k for k in inks if max(abs(a - b) for a, b in zip(k, seen)) <= 1]  # rounded another way
        return inks[near[0]] if len(near) == 1 else None

    def span_at(self, pno: int, point: pymupdf.Point) -> SpanInfo | None:
        best = None
        for span in self.spans(pno):
            if span.bbox.contains(point):
                best = span
        return best

    # -- keeping the original look ---------------------------------------
    def pick_font(self, pno: int, span: SpanInfo, text: str | None = None) -> FontChoice:
        """Choose the font for rewriting ``span`` with ``text`` (default: its own text)."""
        text = span.text if text is None else text
        page = self.doc[pno]
        name = fonts.strip_subset(span.font) or "이름 없음"
        bold, italic = bool(span.flags & 16), bool(span.flags & 2)

        pieces = fonts.piece_source(self.doc, page, span.font, text, span.chars)
        if pieces is not None:
            choice = self._pieced_font(page, pieces, span, name, text)
            if choice is not None:
                return choice

        emb = fonts.embedded_font(self.doc, page, span.font, span.chars, span.size)
        if emb is not None and fonts.covers(emb, text):
            return FontChoice(emb, f"원래 글꼴 {name} (PDF에 들어 있는 글꼴)", True)

        # embedded without a usable character map: rebuild it from the drawn glyphs
        src = fonts.rebuilt_source(self.doc, page, span.font, span.chars, span.size, text)
        if src is not None and all(c.isspace() or src.has(ord(c)) for c in text):
            built = glyphfont.build_font(src, "", name, glyphfont.weight_of(name, bold), False, italic)
            if built is not None:
                return FontChoice(built[0], f"원래 글꼴 {name} (PDF에 들어 있는 글꼴)", True)

        b14 = fonts.base14_font(span.font)
        if b14 is not None and fonts.covers(b14, text):
            return FontChoice(b14, f"원래 글꼴 {name} (PDF 표준 글꼴)", True)

        weight = glyphfont.weight_of(name, bold)
        serif = fonts.looks_serif(span.font)

        def borrow(source):
            """``source`` plus look-alike glyphs for the characters it lacks."""
            built = glyphfont.build_font(source, text, name, weight, fonts.serif_hint(span.font), italic,
                                         fonts.kin_of(source, span.font, bold, italic, text, weight))
            if built is None:
                return None
            f, borrowed, donors = built
            note = (f"'{borrowed}'만 닮은 '{', '.join(donors)}'로 채움" if borrowed
                    else "는 같은 글꼴에서 채움")
            return f, note

        face = fonts.find_system_face(span.font, bold, italic)
        similar = None
        if face is not None:
            f = fonts.load_face(face)
            fit = fonts.fit_spacing(f, span.chars, span.size) if f is not None else None
            own = f is not None and fonts.covers(f, span.text) and (fit is None or fit[2])
            if own and fonts.covers(f, text):
                return FontChoice(f, f"원래 글꼴 {name} (설치된 '{f.name}')", True)
            if own and src is None:  # e.g. Hangul typed into an Arial text
                source = fonts.face_source(face, text)
                got = borrow(source) if source is not None else None
                if got is not None:
                    return FontChoice(got[0], f"원래 글꼴 {name} (설치된 글꼴, {got[1]})", True)
            if f is not None and fonts.covers(f, text):
                similar = f

        # the subset in the PDF lacks some characters: keep its glyphs, borrow the rest
        if src is not None:
            got = borrow(src)
            if got is not None:
                return FontChoice(got[0], f"원래 글꼴 {name} (PDF에 없는 글자 {got[1]})", True)
        if similar is not None:
            return FontChoice(similar, f"{name}과 비슷한 글꼴 '{similar.name}'로 대체", False)
        if serif and weight >= 600:  # Batang has no bold face
            built = glyphfont.build_font(None, text, name, weight, serif, italic)
            if built is not None:
                f, _, donors = built
                return FontChoice(f, f"원래 글꼴 {name}이(가) 이 컴퓨터에 없어 "
                                     f"'{', '.join(donors)}'로 대체", False)
        sub = fonts.substitute_face(span.font, bold, serif)
        f = fonts.load_face(sub) if sub else None
        if f is None or not fonts.covers(f, text):
            f = pymupdf.Font(fontfile=self.font_file) if self.font_file else pymupdf.Font("korea")
        return FontChoice(f, f"원래 글꼴 {name}이(가) 이 컴퓨터에 없어 '{f.name}'로 대체", False)

    @staticmethod
    def _pieced_font(page: pymupdf.Page, pieces, span: SpanInfo, name: str, text: str) -> FontChoice | None:
        """The font of a browser's PDF, put together from its pieces."""
        weight = fonts.weight_in_description(page, span.font) or glyphfont.weight_of(name, False)
        kin = None
        if any(not c.isspace() and not pieces.has(ord(c)) for c in text):
            kin = fonts.kin_of(pieces, span.font, weight >= 600, span.is_italic and not span.slant, text, weight)
        built = glyphfont.build_font(pieces, text, name, weight, fonts.serif_hint(span.font), False, kin)
        if built is None:
            return None
        f, borrowed, donors = built
        note = f"PDF에 없는 글자 '{borrowed}'만 닮은 '{', '.join(donors)}'로 채움" if borrowed else "PDF에 들어 있는 글꼴"
        return FontChoice(f, f"원래 글꼴 {name} ({note})", True)

    def manual_font(self, text: str, family: str, bold: bool,
                    italic: bool = False) -> FontChoice:
        """The installed ``family`` the user picked; characters it lacks are borrowed."""
        face = fonts.family_face(family, bold, italic)
        if face is None:
            raise ValueError(f"'{family}' 글꼴을 찾을 수 없습니다.")
        f = fonts.load_face(face)
        # no bold or italic face: simulate it
        style = (FAKE_BOLD if bold and not face.bold else 0.0, False,
                 FAKE_ITALIC if italic and not face.italic else 0.0)
        if f is not None and fonts.covers(f, text):
            return FontChoice(f, f"직접 고른 글꼴 '{family}'", False, style)
        source = fonts.face_source(face, text)
        built = source and glyphfont.build_font(source, text, family, 700 if bold else 400,
                                                fonts.serif_hint(family), face.italic)
        if not built:
            raise ValueError(f"'{family}' 글꼴로는 이 글자를 쓸 수 없습니다. 다른 글꼴을 골라 주세요.")
        f, borrowed, donors = built
        note = f" (없는 글자 '{borrowed}'만 '{', '.join(donors)}'로 채움)" if borrowed else ""
        return FontChoice(f, f"직접 고른 글꼴 '{family}'{note}", False, style)

    def restyled_font(self, pno: int, span: SpanInfo, text: str, bold: bool, italic: bool) -> FontChoice:
        """The span's own font made bold / italic or plain: a real face of the family
        if it is installed, otherwise simulated on the original glyphs."""
        face = fonts.styled_face(span.font, bold, italic)
        if face is not None:
            f = fonts.load_face(face)
            if f is not None and fonts.covers(f, text):
                return FontChoice(f, f"원래 글꼴과 같은 '{face.family}' (설치된 글꼴)", False, (0.0, False, 0.0))
        choice = self.pick_font(pno, span, text)
        real_bold, real_italic = bool(span.flags & 16), bool(span.flags & 2)
        outline = (span.outline or (0.0 if real_bold else FAKE_BOLD)) if bold else 0.0
        slant = (span.slant or (0.0 if real_italic else FAKE_ITALIC)) if italic else 0.0
        note = choice.label
        if (real_bold and not bold) or (real_italic and not italic):
            what = " · ".join(w for w, on in (("굵기", real_bold and not bold),
                                              ("기울임", real_italic and not italic)) if on)
            note += f" · 이 글꼴은 {what}을 뺀 모양이 컴퓨터에 없어 그대로 둡니다. 글꼴을 직접 골라 주세요."
        return FontChoice(choice.font, note, choice.original, (outline, span.outline_only and bold, slant))

    def page_copy(self, pno: int) -> bytes:
        """The page as a PDF of its own, to try an edit on."""
        with pymupdf.open() as out:
            out.insert_pdf(self.doc, from_page=pno, to_page=pno)
            return out.tobytes()

    @staticmethod
    def preview_replace(page_pdf: bytes, span: SpanInfo, new_text: str, size: float, color: Color,
                        family: str | None, bold: bool | None, italic: bool | None,
                        zoom: float, look: Look | None = None, align: str = "auto") -> tuple[pymupdf.Pixmap, str]:
        """What ``replace_span`` would give: (picture around the text, font note)."""
        trial = PdfDocument()
        trial.doc = pymupdf.open(stream=page_pdf, filetype="pdf")
        try:
            note = trial.replace_span(0, span, new_text, size, color, family, bold, italic, look, align)
            page = trial.doc[0]
            area = pymupdf.Rect(span.bbox)
            for s in trial.spans(0):  # show all of the new text, however long
                if (abs((s.origin - span.origin) * pymupdf.Point(-span.dir[1], span.dir[0])) < 0.5
                        and s.bbox.intersects(area + (-span.size, 0, span.size, 0))):
                    for q in trial.line_of(0, s):
                        area |= q.bbox
            pad = span.size * 0.8
            area = (area + (-pad, -pad, pad, pad)) * page.rotation_matrix
            area = area.normalize() & page.rect
            return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=area, alpha=False), note
        finally:
            trial.close()

    @staticmethod
    def preview_paragraph(page_pdf: bytes, para: paragraph.Paragraph, new_text: str, zoom: float,
                          **style) -> tuple[pymupdf.Pixmap, str]:
        """What ``replace_paragraph`` would give."""
        trial = PdfDocument()
        trial.doc = pymupdf.open(stream=page_pdf, filetype="pdf")
        try:
            note = trial.replace_paragraph(0, para, new_text, **style)
            page, pad = trial.doc[0], 0.8 * para.lines[0].size
            area = (para.bbox | para.now) if para.now else para.bbox
            area = ((area + (-pad, -pad, pad, pad)) * page.rotation_matrix).normalize() & page.rect
            return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=area, alpha=False), note
        finally:
            trial.close()

    def _write(self, page: pymupdf.Page, origin: pymupdf.Point, text: str, font: pymupdf.Font,
               size: float, color: Color, direction=(1.0, 0.0), scale: float = 1.0,
               spacing: float = 0.0, positions: list[float] | None = None,
               outline: float = 0.0, outline_only: bool = False, slant: float = 0.0,
               opacity: float = 1.0, leading: float = 1.2) -> None:
        """``positions``: where each character of a one-line text starts, as a
        distance along the line from ``origin`` (default: laid out from the font)."""
        fonts.use_real_widths(font)
        tw = pymupdf.TextWriter(page.rect)
        line_h = size * leading
        for i, line in enumerate(text.split("\n")):
            x, y = origin.x, origin.y + i * line_h
            if not line:
                continue
            x += slant * i * line_h / scale  # the skew is around the first line
            if positions is not None:
                # MuPDF writes the moves between letters as whole 1/1000 em, cut off: over a line
                # that adds up. So ``pen`` follows where viewers will be, ``told`` what MuPDF thinks.
                start, unit = 0, size * scale / 1000
                pen = told = at = positions[0]
                for j, c in enumerate(line):  # write runs that need no repositioning at once
                    move = round((positions[j] - pen) / unit)
                    if move:
                        tw.append((x + at / scale, y), line[start:j], font=font, fontsize=size)
                        pen += move * unit
                        told += (move + (0.3 if move > 0 else -0.3)) * unit
                        start, at = j, told
                    # the PDF stores widths cut to 1/1000 em, so that is what viewers advance
                    width = font.text_length(c, fontsize=1) * 1000
                    pen += int(width + 1e-3) * unit
                    told += width * unit
                tw.append((x + at / scale, y), line[start:], font=font, fontsize=size)
            elif abs(spacing) < 0.01:
                tw.append((x, y), line, font=font, fontsize=size)
            else:  # character spacing: place glyph by glyph
                for c in line:
                    tw.append((x, y), c, font=font, fontsize=size)
                    x += font.text_length(c, fontsize=size) + spacing / scale
        dx, dy = direction
        # PDF space has y upwards
        mat = pymupdf.Matrix(scale, 0, slant, 1, 0, 0) * pymupdf.Matrix(dx, -dy, dy, dx, 0, 0)
        at = origin * tw.ictm
        mat = pymupdf.Matrix(1, 0, 0, 1, -at.x, -at.y) * mat * pymupdf.Matrix(1, 0, 0, 1, at.x, at.y)
        mat = mat * self._placement(page, tw)
        if max(abs(a - b) for a, b in zip(mat, pymupdf.Identity)) < 1e-6:
            mat = None
        if not outline:
            tw.write_text(page, color=color, matrix=mat, opacity=opacity)
            self._plain_spaces(page, font)
            return
        tw.write_text(page, color=color, matrix=mat, opacity=opacity, render_mode=1 if outline_only else 2)
        self._plain_spaces(page, font)
        # write_text picks its own outline width: put the original one in its place
        xref = page.get_contents()[-1]
        width = f"{outline * size:.5f} w".encode()
        self.doc.update_stream(xref, re.sub(rb"(?m)^[\d.]+ w$", width, self.doc.xref_stream(xref)))

    def _plain_spaces(self, page: pymupdf.Page, font: pymupdf.Font) -> None:
        """Many fonts draw the space and the no-break space, or the two hyphens, with one glyph,
        and PyMuPDF notes the rarer one: the text would be found and copied wrongly."""
        pairs = [(font.has_glyph(usual), rare, usual) for usual, rare in ((0x20, 0xA0), (0x2D, 0xAD))
                 if font.has_glyph(usual) and font.has_glyph(usual) == font.has_glyph(rare)]
        if not pairs:
            return
        if self._mapped[0] is not self.doc:
            self._mapped = self.doc, set()
        used = re.findall(rb"/(\S+) [\d.]+ Tf", self.doc.xref_stream(page.get_contents()[-1]) or b"")
        for xref, _, _, _, label, *_ in page.get_fonts():
            if label.encode() not in used or xref in self._mapped[1]:
                continue
            self._mapped[1].add(xref)
            kind, value = self.doc.xref_get_key(xref, "ToUnicode")
            if kind != "xref" or not self.doc.xref_get_key(xref, "Encoding")[1].startswith("/Identity"):
                continue
            table = int(value.split()[0])
            code = fixed = self.doc.xref_stream(table) or b""
            for glyph, rare, usual in pairs:
                fixed = re.sub(rb"(?mi)^<%04x> <%04x>" % (glyph, rare), b"<%04x> <%04x>" % (glyph, usual), fixed)
            if fixed != code:
                self.doc.update_stream(table, fixed)

    @staticmethod
    def _placement(page: pymupdf.Page, tw: pymupdf.TextWriter) -> pymupdf.Matrix:
        """What TextWriter.write_text leaves out on cropped or rotated pages: to be
        applied after the matrix of the text itself."""
        ctm = pymupdf.mupdf.FzMatrix()
        pymupdf.mupdf.pdf_page_transform(page._pdf_page(), pymupdf.mupdf.FzRect(), ctm)
        to_display = pymupdf.Matrix(ctm.a, ctm.b, ctm.c, ctm.d, ctm.e, ctm.f)
        wanted = tw.ctm * page.rotation_matrix * ~to_display
        # the shift write_text makes by itself
        corner, rect = page.cropbox_position, page.rect
        delta = rect.height - rect.width if page.rotation in (90, 270) else 0
        own = pymupdf.Matrix(1, 0, 0, 1, corner.x, corner.y + page.mediabox.y0 - delta)
        return wanted * ~own

    @staticmethod
    def _apply_redactions(page: pymupdf.Page, **options) -> None:
        strokes.protect_line_widths(page)
        page.apply_redactions(**options)

    def _redact_span_area(self, page: pymupdf.Page, rect: pymupdf.Rect, direction) -> None:
        r = pymupdf.Rect(rect)
        if abs(direction[0]) >= abs(direction[1]):  # horizontal: trim top/bottom a little
            d = r.height * 0.15
            r = pymupdf.Rect(r.x0, r.y0 + d, r.x1, r.y1 - d)
        else:
            d = r.width * 0.15
            r = pymupdf.Rect(r.x0 + d, r.y0, r.x1 - d, r.y1)
        page.add_redact_annot(r)

    def _style_for(self, choice: FontChoice, span: SpanInfo, size: float) -> tuple[float, float]:
        """Horizontal scale and character spacing of the original text."""
        if not choice.original:
            return 1.0, 0.0
        fit = fonts.fit_spacing(choice.font, span.chars, span.size)
        if not fit or not fit[2]:  # too short or uneven, but the width of the glyphs shows
            scale = fonts.drawn_scale(choice.font, span.chars, span.size)
            return (scale if scale and 0.3 < scale < 3 and abs(scale - 1) >= 0.02 else 1.0), 0.0
        scale, tc, _ = fit
        if abs(scale - 1) < 0.01:
            scale = 1.0
        # glyph widths in PDFs are rounded to 1/1000 em: ignore that noise
        if abs(tc) < max(0.05, 0.005 * span.size):
            tc = 0.0
        return scale, tc * size / span.size

    @staticmethod
    def _positions_for(span: SpanInfo, new: str, font: pymupdf.Font, size: float,
                       scale: float, spacing: float) -> list[float] | None:
        """Character positions that leave the unchanged start and end of the text
        exactly as they were spaced, laying out only what was changed."""
        old = span.text
        if not new or "\n" in new or len(span.chars) != len(old):
            return None
        k = size / span.size
        dx, dy = span.dir
        pos = [((c["origin"][0] - span.origin.x) * dx + (c["origin"][1] - span.origin.y) * dy) * k
               for c in span.chars]

        spaces = paragraph.space_widths((old[i - 1], old[i + 1], pos[i + 1] - pos[i])
                                        for i in range(1, len(old) - 1) if old[i].isspace())

        def advance(i):
            c = new[i]
            if c.isspace() and spaces and 0 < i < len(new) - 1:  # as wide as the others in the text
                return spaces(new[i - 1], new[i + 1])
            return font.text_length(c, fontsize=size) * scale + spacing

        limit = min(len(old), len(new))
        pre = 0
        while pre < limit and old[pre] == new[pre]:
            pre += 1
        suf = 0
        while suf < limit - pre and old[-1 - suf] == new[-1 - suf]:
            suf += 1
        out = pos[:pre]
        x = pos[pre] if pre < len(old) else pos[-1] + font.text_length(old[-1], fontsize=size) * scale + spacing
        for i in range(pre, len(new) - suf):
            out.append(x)
            x += advance(i)
        if suf:
            first = len(old) - suf
            out += [x + p - pos[first] for p in pos[first:]]
        return out

    def replace_span(self, pno: int, span: SpanInfo, new_text: str,
                     size: float | None = None, color: Color | None = None,
                     family: str | None = None, bold: bool | None = None,
                     italic: bool | None = None, look: Look | None = None, align: str = "auto") -> str:
        """Remove an existing text span and write ``new_text`` in its place with the
        same font, size, colour, horizontal scaling, spacing and direction.
        ``family`` overrides the automatic choice of font; ``bold`` and ``italic``
        change the style (None: as it was); ``look`` has the finer settings.
        ``align``: the side of the line that stays in place ("left", "center", "right"), or
        "auto" for the one the page was set with.
        Returns a note saying which font was used."""
        size = size or span.size
        paint = span.ink_for(color)
        color = span.color if color is None else color
        bold = span.is_bold if bold is None else bold
        italic = span.is_italic if italic is None else italic
        if not new_text.strip():
            choice = None
        elif family:
            choice = self.manual_font(new_text, family, bold, italic)
        elif (bold, italic) != (span.is_bold, span.is_italic):
            choice = self.restyled_font(pno, span, new_text, bold, italic)
        else:
            choice = self.pick_font(pno, span, new_text)
        page = self.doc[pno]
        if choice is None:
            paper = self._colours_at(page, span.bbox)[0] if span.is_hidden else None
            cover = self._cover_of(page, span, paper) if paper else None
            self.checkpoint()
            self._remove_text(page, [span])
            if paper:
                with upright(page):
                    page.draw_rect(cover, color=None, fill=paper)
            self._adjust_lines(page, span, self._line_around(pno, span)[0], lambda x: None)
            return "글자를 지웠습니다."
        look = look or Look()
        if span.is_hidden:
            return self._replace_pictured(page, span, new_text, choice, size, color, look)
        scale, spacing = self._style_for(choice, span, size)
        positions = (self._positions_for(span, new_text, choice.font, size, scale, spacing)
                     if choice.original else None)
        one_line = "\n" not in new_text
        old_scale = scale
        if look.stretch != 1 or look.spacing:
            scale, spacing = scale * look.stretch, spacing * look.stretch + look.spacing
            if positions is not None:
                positions = [x * look.stretch + i * look.spacing for i, x in enumerate(positions)]
            elif one_line:
                positions = [choice.font.text_length(new_text[:i], fontsize=size) * scale + i * spacing
                             for i in range(len(new_text))]
        relaid = positions is None or scale != old_scale or bool(look.spacing)
        laid = positions if positions is not None else [
            choice.font.text_length(new_text[:i], fontsize=size) * scale for i in range(len(new_text))]
        end = laid[-1] + choice.font.text_length(new_text[-1], fontsize=size) * scale
        outline, outline_only, slant = choice.style or (span.outline, span.outline_only, span.slant)
        slant = slant if look.slant is None else look.slant
        font = choice.font
        if look.weight:
            left = outline + look.weight
            outline = max(0.0, left)
            if left < 0:  # thinner than the letters of the font itself
                font = glyphfont.reweighted(font, new_text, left) or font
        there = self.spans(pno)
        line, pushes, back = self._line_around(pno, span, there), [], 0.0
        if one_line:
            delta = end - self._end_of(span, choice.font if choice.original else None, old_scale)
            if abs(delta) >= 0.1 and self._level(span) is not None:
                back = delta * {"center": 0.5, "right": 1.0}.get(
                    self.alignment(pno, span, there) if align == "auto" else align, 0.0)
            pushes = self._plan_pushes(page, span, line[1], delta, back)
            if back:  # what stands before it in the line gives way to the left
                pushes = [(s, -back) for s in line[0] if self._along(span, s)[0] < -0.1] + pushes
        movers = self._prepare_moves(pno, [s for s, _ in pushes])

        self.checkpoint()
        page = self.doc[pno]
        self._remove_text(page, [span, *(s for s, _ in pushes)])
        dx, dy = span.dir
        start = span.origin - pymupdf.Point(dx, dy) * back
        self._write(page, start, new_text, font, size, paint, span.dir, scale, spacing,
                    positions, outline, outline_only, slant,
                    span.opacity if look.opacity is None else look.opacity)
        for (s, shift), moving in zip(pushes, movers):
            self._write_moved(page, s, moving, dx * shift, dy * shift)
        if one_line and (new_text != span.text or relaid or pushes):
            self._adjust_lines(page, span, line[0],
                               self._line_mapping(span, new_text, laid, end, relaid, pushes, back), back)
        if one_line:
            self._add_rules(page, replace(span, origin=start), size, color, end, look)

        note = choice.label
        if any(not c.original for c in movers):
            note += " · 뒤로 밀린 글자 일부는 원래 글꼴을 못 써서 비슷한 글꼴로 바뀌었습니다"
        last = max([end - back, *(self._along(span, s)[1] + shift for s, shift in pushes)])
        tip = (span.origin + pymupdf.Point(dx, dy) * last) * page.rotation_matrix
        if one_line and not page.rect.contains(tip):
            note += " · ⚠ 줄이 길어져 종이 밖으로 나갑니다"
        return note

    def _replace_pictured(self, page: pymupdf.Page, span: SpanInfo, new_text: str, choice: FontChoice,
                          size: float, color: Color, look: Look) -> str:
        """The visible letters are part of a picture: cover them and write over it."""
        paper, ink = self._colours_at(page, span.bbox)
        cover = self._cover_of(page, span, paper)
        if color == span.color:
            color = ink
        natural = choice.font.text_length(span.text, fontsize=span.size)
        width = span.bbox.width if abs(span.dir[0]) > abs(span.dir[1]) else span.bbox.height
        scale = min(1.3, max(0.7, width / natural)) if natural else 1.0
        outline, only, slant = choice.style or (
            span.outline or (FAKE_BOLD if span.is_bold and not choice.font.is_bold else 0.0), False, span.slant)
        self.checkpoint()
        page = self.doc[page.number]
        self._remove_text(page, [span])
        with upright(page):
            page.draw_rect(cover, color=None, fill=paper)
        self._write(page, span.origin, new_text, choice.font, size, color, span.dir, scale * look.stretch,
                    look.spacing, None, max(0.0, outline + look.weight), only,
                    slant if look.slant is None else look.slant, 1.0 if look.opacity is None else look.opacity)
        if "\n" not in new_text:
            end = (choice.font.text_length(new_text, fontsize=size) * scale * look.stretch
                   + look.spacing * (len(new_text) - 1))
            self._add_rules(page, replace(span, opacity=1.0), size, color, end, look)
        return f"그림 속 글자라서 가리고 새로 썼습니다. 글꼴: '{choice.font.name}'"

    @staticmethod
    def _cover_of(page: pymupdf.Page, span: SpanInfo, paper: Color) -> pymupdf.Rect:
        """The box of ``span``, a little larger where its pictured letters stick out."""
        box = pymupdf.Rect(span.bbox) + (-0.5, 0, 0.5, 0)
        want, step = [round(255 * v) for v in paper], 0.03 * span.size

        def clean(strip):
            area = (strip * page.rotation_matrix).normalize() & page.rect
            if area.is_empty:
                return True
            data = page.get_pixmap(dpi=300, clip=area, alpha=False).samples
            return all(max(data[i::3]) - want[i] < 24 and want[i] - min(data[i::3]) < 24 for i in range(3))

        for side in range(4):
            grown = pymupdf.Rect(box)
            for _ in range(8):  # stop at the first empty strip; give up if there is none (a line, a neighbour)
                strip = pymupdf.Rect(grown)
                if side < 2:
                    strip[side + 2] = grown[side]
                    strip[side] = grown[side] - step
                else:
                    strip[side - 2] = grown[side]
                    strip[side] = grown[side] + step
                if clean(strip):
                    box = grown
                    break
                grown = grown | strip
        return box

    @staticmethod
    def _colours_at(page: pymupdf.Page, box: pymupdf.Rect) -> tuple[Color, Color]:
        """(background, letters) of an area as it is seen."""
        from collections import Counter
        area = (pymupdf.Rect(box) * page.rotation_matrix).normalize() & page.rect
        pix = page.get_pixmap(dpi=200, clip=area, alpha=False)
        data = pix.samples
        dots = Counter(zip(data[0::3], data[1::3], data[2::3]))
        paper = max(dots, key=lambda c: sum(n for d, n in dots.items() if max(abs(a - b) for a, b in zip(c, d)) < 12)
                    if dots[c] > 0.01 * pix.width * pix.height else dots[c] * 0.01)
        far = sorted(dots.items(), key=lambda d: -sum(abs(a - b) for a, b in zip(d[0], paper)))
        left, total = max(1, 0.04 * pix.width * pix.height), [0, 0, 0, 0]
        for dot, n in far:  # the strongest colour: the edges of letters are blends
            for i in range(3):
                total[i] += dot[i] * n
            total[3] += n
            if total[3] >= left:
                break
        return tuple(v / 255 for v in paper), tuple(v / total[3] / 255 for v in total[:3])

    def _add_rules(self, page: pymupdf.Page, span: SpanInfo, size: float, color: Color, end: float,
                   look: Look) -> None:
        dx, dy = span.dir
        with upright(page):
            for wanted, off in ((look.underline, 0.12), (look.strike, -0.3)):
                if wanted:  # ``off`` below the baseline
                    a = span.origin + pymupdf.Point(-dy, dx) * (off * size)
                    page.draw_line(a, a + pymupdf.Point(dx, dy) * end, color=color, width=0.055 * size,
                                   stroke_opacity=span.opacity if look.opacity is None else look.opacity)

    @contextmanager
    def one_step(self) -> Iterator[None]:
        """Several changes as one step to undo; all are taken back if one fails."""
        self.checkpoint()
        outer, self._in_step = self._in_step, True
        try:
            yield
        except BaseException:
            self._in_step = outer
            if not outer:
                self.undo()
                self._redo.clear()
            raise
        finally:
            self._in_step = outer

    @staticmethod
    def part_of(span: SpanInfo, keep) -> list[SpanInfo]:
        """The runs of ``span`` whose characters ``keep(char)`` accepts, as spans."""
        out, run = [], []
        for c in [*span.chars, None]:
            if c is not None and keep(c):
                run.append(c)
                continue
            while run and run[-1]["c"].isspace():
                run.pop()
            while run and run[0]["c"].isspace():
                run.pop(0)
            if run:
                box = pymupdf.Rect(run[0].get("drawn", run[0]["bbox"]))
                for r in run:
                    if not r.get("gap"):
                        box |= pymupdf.Rect(r.get("drawn", r["bbox"]))
                out.append(replace(span, text="".join(r["c"] for r in run), chars=run, bbox=box,
                                   origin=pymupdf.Point(run[0]["origin"])))
            run = []
        return out

    def spans_in(self, pno: int, rects: list[pymupdf.Rect]) -> list[SpanInfo]:
        """The text within ``rects`` (on the page as displayed), cut where they end."""
        turn = self.doc[pno].rotation_matrix

        def inside(c):
            x0, y0, x1, y1 = c["bbox"]
            at = pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2) * turn
            return any(r.contains(at) for r in rects)

        return [p for s in self.spans(pno) for p in self.part_of(s, inside)]

    def restyle(self, pno: int, spans: list[SpanInfo], size: float | None = None, color: Color | None = None,
                family: str | None = None, bold: bool | None = None, italic: bool | None = None,
                look: Look | None = None) -> str:
        """Change the look of ``spans`` (None: as it is) and keep the text."""
        notes: dict[str, None] = {}
        with self.one_step():
            # from the end of each line, as wider text pushes what follows it
            for s in sorted(spans, key=lambda s: -(s.origin.x * s.dir[0] + s.origin.y * s.dir[1])):
                notes[self.replace_span(pno, s, s.text, size, color, family, bold, italic, look)] = None
        return " / ".join(notes)

    @staticmethod
    def preview_restyle(page_pdf: bytes, spans: list[SpanInfo], zoom: float, **style) -> tuple[pymupdf.Pixmap, str]:
        trial = PdfDocument()
        trial.doc = pymupdf.open(stream=page_pdf, filetype="pdf")
        try:
            note = trial.restyle(0, spans, **style)
            page, area = trial.doc[0], pymupdf.Rect(spans[0].bbox)
            for s in spans:
                area |= s.bbox
            pad = spans[0].size
            area = ((area + (-pad, -pad, 4 * pad, pad)) * page.rotation_matrix).normalize() & page.rect
            return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=area, alpha=False), note
        finally:
            trial.close()

    def _remove_text(self, page: pymupdf.Page, spans: list[SpanInfo]) -> None:
        for s in spans:
            for r in self._cores(s):
                page.add_redact_annot(r)
        self._apply_redactions(page, images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)

    @staticmethod
    def _cores(span: SpanInfo) -> list[pymupdf.Rect]:
        """Areas that touch each character of ``span`` in its middle, so that letters
        standing close beside, above or below it stay."""
        mids, half = [], 0.02 * span.size
        for c in span.chars:
            if not c.get("gap"):
                b = pymupdf.Rect(c["bbox"])
                if b.x1 > b.x0 and b.y1 > b.y0:
                    mids.append(((b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2))
        if not mids:
            return [pymupdf.Rect(span.bbox)]
        spots = [pymupdf.Rect(x - half, y - half, x + half, y + half) for x, y in mids]
        if min(abs(span.dir[0]), abs(span.dir[1])) > 0.001:
            return spots
        area = spots[0]
        for s in spots:
            area |= s
        return [area]

    # -- neighbours on the same line --------------------------------------
    @staticmethod
    def _level(span: SpanInfo) -> pymupdf.Matrix | None:
        """Turns page coordinates so that the text runs to the right, as on a page turned
        by 90 degrees. None for slanted text."""
        dx, dy = round(span.dir[0]), round(span.dir[1])
        if abs(span.dir[0] - dx) > 0.001 or abs(span.dir[1] - dy) > 0.001:
            return None
        return pymupdf.Matrix(dx, -dy, dy, dx, 0, 0)

    @staticmethod
    def _leveled(s: SpanInfo, turn: pymupdf.Matrix) -> SpanInfo:
        """The place of a span in the coordinates of ``_level``."""
        return replace(s, bbox=(pymupdf.Rect(s.bbox) * turn).normalize(), origin=s.origin * turn, dir=(1.0, 0.0),
                       chars=[{**c, "origin": tuple(pymupdf.Point(c["origin"]) * turn)} for c in s.chars])

    @staticmethod
    def _along(ref: SpanInfo, s: SpanInfo) -> tuple[float, float]:
        """Start and end of ``s`` as distances along the line of ``ref``."""
        dx, dy = ref.dir
        o = s.origin - ref.origin
        start = o.x * dx + o.y * dy
        corners = [(p.x - ref.origin.x) * dx + (p.y - ref.origin.y) * dy
                   for p in (s.bbox.tl, s.bbox.tr, s.bbox.bl, s.bbox.br)]
        return start, max(corners)

    @staticmethod
    def _end_of(span: SpanInfo, font: pymupdf.Font | None, scale: float) -> float:
        """Where the pen was after the last character, as a distance along the line; by
        the widths of ``font`` if it is the one the text was written with."""
        dx, dy = span.dir
        last = next((c for c in reversed(span.chars) if not c.get("gap")), None)
        if last is None:
            return 0.0
        at = pymupdf.Point(last["origin"]) - span.origin
        b = pymupdf.Rect(last["bbox"])
        if font is not None and font.has_glyph(ord(last["c"])):
            width = font.text_length(last["c"], fontsize=span.size) * scale
        elif abs(dx) > 0.999 or abs(dy) > 0.999:
            width = b.width if abs(dx) > abs(dy) else b.height
        else:
            width = 0.9 * span.size
        return at.x * dx + at.y * dy + width

    def _line_around(self, pno: int, span: SpanInfo, there: list[SpanInfo] | None = None) -> tuple[list[SpanInfo], list[SpanInfo]]:
        """(spans joined to ``span`` without a wide gap, itself included;
        every span after it on the same line), both in reading order."""
        dx, dy = span.dir
        same = []
        for s in self.spans(pno) if there is None else there:
            o = s.origin - span.origin
            off = abs(-o.x * dy + o.y * dx)
            big, small = max(s.size, span.size), min(s.size, span.size)
            # superscripts and footnote marks are smaller and sit off the baseline
            reach = 0.6 if small < 0.8 * big else 0.25
            if abs(s.dir[0] - dx) < 0.01 and abs(s.dir[1] - dy) < 0.01 and off < reach * big:
                same += self._around_part(s, span)
        same.sort(key=lambda s: self._along(span, s)[0])
        me = next((i for i, s in enumerate(same) if abs(s.origin - span.origin) < 0.1), None)
        if me is None:
            return [span], []

        def joined(a, b):
            return self._along(span, b)[0] - self._along(span, a)[1] < 1.0 * max(a.size, b.size)

        lo = hi = me
        while lo > 0 and joined(same[lo - 1], same[lo]):
            lo -= 1
        while hi + 1 < len(same) and joined(same[hi], same[hi + 1]):
            hi += 1
        # overlapping text (shadows, stamps) is not a follower
        edge = self._along(span, span)[1] - 0.5 * span.size
        after = [s for s in same[me + 1:] if self._along(span, s)[0] > edge]
        return same[lo:hi + 1], after

    def _around_part(self, whole: SpanInfo, span: SpanInfo) -> list[SpanInfo]:
        """``whole`` cut into what is before, in and after ``span``, if that is a part of it."""
        at = [tuple(round(v, 1) for v in c["origin"]) for c in whole.chars]
        mine = {tuple(round(v, 1) for v in c["origin"]) for c in span.chars}
        inside = [i for i, p in enumerate(at) if p in mine]
        if not inside or len(inside) == len(at) or len(inside) < len(mine) or whole.font != span.font:
            return [whole]
        places = {id(c): i for i, c in enumerate(whole.chars)}
        return [*self.part_of(whole, lambda c: places[id(c)] < inside[0]), span,
                *self.part_of(whole, lambda c: places[id(c)] > inside[-1])]

    # -- the text as it was set ---------------------------------------------
    def alignment(self, pno: int, span: SpanInfo, there: list[SpanInfo] | None = None) -> str:
        """The side at which the line of ``span`` is held: "left", "center" or "right"."""
        return paragraph.alignment(self, pno, span, there)

    def paragraph_at(self, pno: int, span: SpanInfo) -> paragraph.Paragraph | None:
        """The text of several lines that ``span`` is a part of, or None."""
        return paragraph.find(self, pno, span)

    def replace_paragraph(self, pno: int, para: paragraph.Paragraph, new_text: str, **style) -> str:
        """Set a paragraph anew with other text and the look arguments of ``replace_span``."""
        return paragraph.rewrite(self, pno, para, new_text, **style)

    def line_of(self, pno: int, span: SpanInfo) -> list[SpanInfo]:
        return self._line_around(pno, span)[0]

    def _rules_across(self, page: pymupdf.Page, span: SpanInfo) -> list[float]:
        """Where rules across the text (table borders) meet the line, along its direction."""
        turn = self._level(span)
        if turn is None:
            return []
        span = self._leveled(span, turn)
        y, out = span.origin.y - 0.3 * span.size, []
        for d in page.get_drawings():
            for item in d["items"]:
                if item[0] == "l":
                    box = pymupdf.Rect(min(item[1].x, item[2].x), min(item[1].y, item[2].y),
                                       max(item[1].x, item[2].x), max(item[1].y, item[2].y))
                elif item[0] == "re":
                    box = pymupdf.Rect(item[1])
                else:
                    continue
                box = (box * turn).normalize()
                if box.y0 <= y <= box.y1 and box.height > 0.8 * span.size:
                    if box.width < 3:
                        out.append(box.x0 - span.origin.x)
                    elif item[0] == "re":  # a cell drawn as a box
                        out += [box.x0 - span.origin.x, box.x1 - span.origin.x]
        return out

    def _plan_pushes(self, page: pymupdf.Page, span: SpanInfo, after: list[SpanInfo],
                     delta: float, back: float = 0.0) -> list[tuple[SpanInfo, float]]:
        """How far each following span moves when ``span`` becomes ``delta`` longer.
        Text right behind it keeps its distance; text after a wide gap (columns) only
        moves as far as needed, and nothing is pushed across a table border. ``back``: how
        far the whole line goes the other way, to stay centered or at the right."""
        if abs(delta) < 0.1 or not after:
            return []
        rules = self._rules_across(page, span)
        out, end, shift = [], self._along(span, span)[1], delta - back
        for s in after:
            start, stop = self._along(span, s)
            if any(end - 1 <= x <= start + 1 for x in rules):
                break
            if start - end >= 1.0 * max(s.size, span.size):  # separate piece of text
                shift = max(0.0, shift - (start - end) + 0.5 * s.size)
                if shift == 0:
                    break
            out.append((s, shift))
            end = max(end, stop)
        return out

    # -- moving text without changing it ----------------------------------
    def _prepare_moves(self, pno: int, spans: list[SpanInfo]) -> list[FontChoice]:
        """Fonts for rewriting ``spans`` as they are; call before removing them."""
        found: dict[str, FontChoice] = {}
        out = []
        for s in spans:
            c = found.get(s.font)
            if c is None or not c.original or not fonts.covers(c.font, s.text):
                c = found[s.font] = self.pick_font(pno, s)
            out.append(c)
        return out

    def _write_moved(self, page: pymupdf.Page, s: SpanInfo, choice: FontChoice,
                     dx: float, dy: float) -> None:
        scale, spacing = self._style_for(choice, s, s.size)
        positions = self._positions_for(s, s.text, choice.font, s.size, scale, spacing)
        self._write(page, s.origin + (dx, dy), s.text, choice.font, s.size, s.ink_for(None), s.dir,
                    scale, spacing, positions, s.outline, s.outline_only, s.slant, s.opacity)

    def move_text(self, pno: int, spans: list[SpanInfo], dx: float, dy: float) -> str:
        """Move text by (dx, dy) in page coordinates, with its underlines."""
        return self.move_texts(pno, [(s, dx, dy) for s in spans])

    def move_texts(self, pno: int, moves: list[tuple[SpanInfo, float, float]],
                   in_table: list[tuple[SpanInfo, float, float]] | None = None) -> str:
        """Move each span by its own (dx, dy) in page coordinates, as one step. ``in_table``:
        more of them, whose underlines were moved with the lines of their table."""
        moves = [m for m in moves if abs(m[1]) >= 0.01 or abs(m[2]) >= 0.01]
        every = moves + (in_table or [])
        if not every:
            return ""
        spans = [s for s, _, _ in every]
        if any(s.is_hidden for s, _, _ in moves):
            raise ValueError("그림 속에 있는 글자라서 옮길 수 없습니다. 고치거나 지울 수만 있습니다.")
        choices = self._prepare_moves(pno, spans)
        there = self.spans(pno)
        lines = [self._line_around(pno, s, there)[0] for s, _, _ in moves]
        self.checkpoint()
        page = self.doc[pno]
        drawings = page.get_drawings() if moves else []
        found = []
        for (s, dx, dy), line in zip(moves, lines):
            turn = self._level(s)
            if turn is None:
                continue
            # an underline may run under several of them
            boxes = [self._leveled(q, turn).bbox for q, x, y in moves if abs(x - dx) + abs(y - dy) < 0.01]
            lo, hi = min(b.x0 for b in boxes) - 1.5, max(b.x1 for b in boxes) + 1.5
            for r, d, thick in self._text_lines(page, s, line, drawings):
                at = (r * ~turn).normalize()
                if r.x0 >= lo and r.x1 <= hi and all(at != f[0] for f in found):
                    found.append((at, d, thick, at + (dx, dy, dx, dy)))
        self._remove_text(page, spans)
        for (s, dx, dy), c in zip(every, choices):
            self._write_moved(page, s, c, dx, dy)
        self._redraw_lines(page, found)
        names = sorted({c.label for c in choices if not c.original})
        return " · ".join(names)

    def arrange(self, pno: int, texts: list[tuple[SpanInfo, float, float]],
                images: list[tuple[int, float, float]], moved_tables: list[tuple] = ()) -> tuple[str, list[int]]:
        """Move text and pictures, each by its own distance on the page as displayed, as one
        step. ``moved_tables``: tables that move with all that is in them, also (table, dx,
        dy). Returns a note on replaced fonts and the new numbers of the pictures."""
        from . import pictures, tables  # import this module

        zero = self.display_to_page(pno, 0, 0)
        numbers = [i for i, _, _ in images]
        turn = self.doc[pno].rotation_matrix
        inside = []
        for s in self.spans(pno) if moved_tables else []:
            box = (pymupdf.Rect(s.bbox) * turn).normalize()
            t = next((t for t in moved_tables if t[0].holds(box)), None)
            if t:
                inside.append((s, *(self.display_to_page(pno, *t[1:]) - zero)))
        with self.one_step():
            if moved_tables and not tables.move_tables(self.doc, pno, list(moved_tables)):
                raise ValueError("이 표의 선은 옮길 수 없는 방식으로 그려져 있습니다. Alt를 누르고 끌면 글자만 옮깁니다.")
            shown = {m.index: m.shown for m in pictures.pictures(self.doc, pno)} if images else {}
            for k, (i, dx, dy) in enumerate(images):
                old, now = shown[i], numbers[k]
                if abs(dx) < 0.01 and abs(dy) < 0.01:
                    continue
                new = pictures.place_picture(self.doc, pno, now, old, old + (dx, dy, dx, dy))
                for q, n in enumerate(numbers):  # the numbers follow the drawing order
                    if now < n <= new:
                        numbers[q] = n - 1
                    elif new <= n < now:
                        numbers[q] = n + 1
                numbers[k] = new
            note = self.move_texts(pno, [(s, *(self.display_to_page(pno, dx, dy) - zero)) for s, dx, dy in texts], inside)
        return note, numbers

    def resize_table(self, pno: int, plan, by: float) -> str:
        """Move a border of a table (``plan``: ``tables.Resize``) by ``by`` as one step; the
        text of the cells stays at its side. Returns a note on replaced fonts."""
        from . import tables  # imports this module

        by = max(plan.least, min(plan.most, by))
        turn, zero, texts = self.doc[pno].rotation_matrix, self.display_to_page(pno, 0, 0), []
        for s in self.spans(pno):
            box = (pymupdf.Rect(s.bbox) * turn).normalize()
            d = plan.shift_of(box, by) if plan.table.holds(box) else None
            if d:
                texts.append((s, *(self.display_to_page(pno, *d) - zero)))
        with self.one_step():
            tables.resize(self.doc, pno, plan, by)
            page = self.doc[pno]
            there = plan.at + by
            if not any(abs(v - there) <= tables.SAME for v in tables.borders(page, plan.axis)):
                raise ValueError("이 표의 선은 고칠 수 없는 방식으로 그려져 있어 크기를 바꿀 수 없습니다.")
            return self.move_texts(pno, [], texts)

    # -- underlines and strikethroughs: separate drawings in a PDF ---------
    def _text_lines(self, page: pymupdf.Page, span: SpanInfo, line: list[SpanInfo],
                    drawings: list[dict] | None = None) -> list[tuple]:
        """(rect, drawing, thickness) of the lines drawn under or through ``line``; the
        rect is in the coordinates of ``_level``."""
        turn = self._level(span)
        if turn is None:
            return []
        span, line = self._leveled(span, turn), [self._leveled(s, turn) for s in line]
        base = span.origin.y
        lo, hi = min(s.bbox.x0 for s in line) - 1.5, max(s.bbox.x1 for s in line) + 1.5
        out = []
        for d in page.get_drawings() if drawings is None else drawings:
            r = (d["rect"] * turn).normalize()
            thick = r.height if d["type"] == "f" else (d.get("width") or 1.0)
            if (all(i[0] in ("l", "re") for i in d["items"])
                    and (d["type"] == "f" or len(d["items"]) == 1)
                    and r.height < 0.12 * span.size and thick < 0.15 * span.size
                    and r.width > 0.5 * span.size
                    and base - 0.5 * span.size < r.y0 and r.y1 < base + 0.35 * span.size
                    and r.x0 > lo and r.x1 < hi):
                out.append((pymupdf.Rect(r), d, thick))
        return out

    def _line_mapping(self, span: SpanInfo, new: str, positions: list[float], new_end: float,
                      relaid: bool, pushes: list[tuple[SpanInfo, float]], back: float = 0.0):
        """Function from an old x coordinate on the line to its new place, both in the
        coordinates of ``_level``."""
        turn = self._level(span)
        if turn is None:
            return None  # its lines are left alone
        span = self._leveled(span, turn)
        pushes = [(self._leveled(s, turn), by) for s, by in pushes]
        x0, old = span.origin.x, span.text
        starts = [c["origin"][0] - x0 for c in span.chars] + [span.bbox.x1 - x0]
        limit = min(len(old), len(new))
        pre = 0
        while pre < limit and old[pre] == new[pre]:
            pre += 1
        suf = 0
        while suf < limit - pre and old[-1 - suf] == new[-1 - suf]:
            suf += 1
        # the part that changed: [start, old_stop) became [start, old_stop + delta)
        start, old_stop = starts[pre], starts[len(old) - suf]
        delta = (positions[len(new) - suf] if suf else new_end) - old_stop

        def moved(x):
            rel = x - x0
            if rel < -1.0:
                return x - back
            if rel > starts[-1] + 1.0:  # under the text that follows
                shift = -back
                for s, by in pushes:
                    if s.bbox.x0 <= x + 1.0:
                        shift = by
                return x + shift
            return inside(x, rel) - back

        def inside(x, rel):
            if relaid:  # every character moved: go by the nearest character boundary
                i = min(range(len(starts)), key=lambda k: abs(starts[k] - rel))
                j = i if i <= pre else i + len(new) - len(old) if i >= len(old) - suf else pre
                return x0 + [*positions, new_end][j]
            if rel <= start + 1.0 and rel < old_stop - 1.0:
                return x
            if rel >= old_stop - 1.0:
                return x + delta
            return min(x, x0 + max(start, old_stop + delta))
        return moved

    def _adjust_lines(self, page: pymupdf.Page, span: SpanInfo, line: list[SpanInfo], mapping,
                      back: float = 0.0) -> None:
        """Stretch, shrink or shift the lines under the text; a mapping to None means
        the text of ``span`` is gone, and so are the lines that only belonged to it."""
        todo, turn = [], self._level(span)
        if turn is None:
            return
        found = self._text_lines(page, span, line)
        span = self._leveled(span, turn)
        for r, d, thick in found:
            if mapping(r.x0) is None:
                if r.x0 > span.bbox.x0 - 1.5 and r.x1 < span.bbox.x1 + 1.5:
                    todo.append(((r * ~turn).normalize(), d, thick, None))
                continue
            # a line that starts exactly where the change starts stays there
            nx0 = r.x0 - back if abs(r.x0 - span.bbox.x0) < 1.0 else mapping(r.x0)
            nx1 = mapping(r.x1)
            if abs(nx0 - r.x0) > 0.05 or abs(nx1 - r.x1) > 0.05:
                new = pymupdf.Rect(nx0, r.y0, nx1, r.y1) if nx1 - nx0 >= 0.5 else None
                todo.append(((r * ~turn).normalize(), d, thick, new and (new * ~turn).normalize()))
        self._redraw_lines(page, todo)

    def _redraw_lines(self, page: pymupdf.Page, todo: list[tuple]) -> None:
        if not todo:
            return
        for r, *_ in todo:
            pad = (1, 0.6) if r.width >= r.height else (0.6, 1)
            page.add_redact_annot(r + (-pad[0], -pad[1], *pad), fill=False)
        self._apply_redactions(page, images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                              text=pymupdf.PDF_REDACT_TEXT_NONE)
        with upright(page):
            for _, d, thick, new in todo:
                if new is None:
                    continue
                if d["type"] == "f":
                    page.draw_rect(new, color=None, fill=d["fill"],
                                   fill_opacity=d.get("fill_opacity") or 1)
                    continue
                mid = (new.tl + new.br) / 2
                ends = (((new.x0, mid.y), (new.x1, mid.y)) if new.width >= new.height
                        else ((mid.x, new.y0), (mid.x, new.y1)))
                page.draw_line(*ends, color=d["color"], width=thick,
                               dashes=d.get("dashes"), stroke_opacity=d.get("stroke_opacity") or 1)

    def is_scanned(self, pno: int) -> bool:
        """True if the page is only a picture, with no text to edit."""
        page = self.doc[pno]
        return not page.get_text().strip() and bool(page.get_images())

    def search(self, needle: str) -> list[tuple[int, pymupdf.Rect]]:
        hits = []
        if not needle:
            return hits
        for pno in range(self.page_count):
            for r in reading.search(self.doc[pno], needle):
                hits.append((pno, r))
        return hits

    def replace_all(self, needle: str, new_text: str) -> int:
        """Replace every occurrence of ``needle``, each as if edited by hand: paragraphs are set
        anew, centered text stays centered. Returns the number replaced."""
        hits = self.search(needle)
        if not hits:
            return 0
        by_page: dict[int, list] = {}
        for pno, r in hits:
            by_page.setdefault(pno, []).append(r)
        # spaces of a paragraph may be line ends on the page
        pattern = re.compile(r"\s+".join(re.escape(w) for w in needle.split(" ")), re.IGNORECASE)
        done = 0
        with self.one_step():
            for pno, rects in by_page.items():
                there, units, rest = self.spans(pno), {}, []
                for r in rects:
                    mid = pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
                    span = next((s for s in reversed(there) if s.bbox.contains(mid)), None)
                    para = span and self.paragraph_at(pno, span)
                    if para and pattern.search(para.text):
                        units[tuple(para.bbox)] = para
                    elif span and pattern.search(span.text):
                        units[tuple(span.bbox)] = span
                    else:  # it starts in one piece of text and ends in another
                        rest.append(r)
                for r in sorted(rest, key=lambda r: (-round(r.y0), -r.x0)):
                    done += self._replace_across(pno, r, new_text)
                # from below and from the end of the line, as changes move what follows
                order = sorted(units.items(), key=lambda u: (-round(u[0][1]), -u[0][0]))
                for box, unit in order:
                    text, n = pattern.subn(lambda _: new_text, unit.text)
                    done += n
                    if isinstance(unit, paragraph.Paragraph):
                        self.replace_paragraph(pno, unit, text)
                    else:
                        alone = sum(abs(other[1] - box[1]) < 1 for other, _ in order) == 1
                        self.replace_span(pno, unit, text, align="auto" if alone else "left")
        return done

    def _replace_across(self, pno: int, r: pymupdf.Rect, new_text: str) -> int:
        """Replace what is in ``r``, which runs over several pieces of a line: the first one
        gets the new text, the others lose their part, and what follows moves up."""
        def inside(ch) -> bool:
            box = pymupdf.Rect(ch["bbox"])
            return r.contains((box.tl + box.br) / 2)
        hit = [s for s in self.spans(pno) if any(inside(c) for c in s.chars if not c["c"].isspace())]
        if not hit or any(s.is_hidden or s.dir != hit[0].dir for s in hit) or self._level(hit[0]) is None:
            return self._replace_spots(pno, [r], new_text)
        first = hit[0]
        hit.sort(key=lambda s: self._along(first, s)[0])
        for k, s in reversed(list(enumerate(hit))):
            at = [i for i, c in enumerate(s.chars) if inside(c)]
            text = "".join(c["c"] for c in s.chars)
            left = text[:at[0]] + ("" if k else new_text) + text[at[-1] + 1:]
            joined, after = self._line_around(pno, s)
            self.replace_span(pno, s, left, align="left")
            if not left.strip():  # nothing was written that could have taken the rest along
                room = self._end_of(s, None, 1.0)
                follow = [x for x in after if any(x.origin == j.origin for j in joined)]
                if follow:
                    self.move_texts(pno, [(x, -s.dir[0] * room, -s.dir[1] * room) for x in follow])
        return 1

    def _replace_spots(self, pno: int, rects: list[pymupdf.Rect], new_text: str) -> int:
        """Write ``new_text`` in place of whatever text is in ``rects``."""
        page = self.doc[pno]
        jobs = []
        for r in rects:
            span = self.span_at(pno, pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2))
            if span is None:
                origin = pymupdf.Point(r.x0, r.y1 - r.height * 0.2)
                jobs.append((r, origin, None, r.height * 0.8, (0, 0, 0), (1.0, 0.0)))
                continue
            # origin of the first matched character
            origin = span.origin
            for ch in span.chars:
                cb = pymupdf.Rect(ch["bbox"])
                if abs(cb.x0 - r.x0) < 1.0 and abs(cb.y0 - r.y0) < cb.height:
                    origin = pymupdf.Point(ch["origin"])
                    break
            jobs.append((r, origin, span, span.size, span.ink_for(None), span.dir))
        choices = [self.pick_font(pno, s, new_text) if (s and new_text) else None
                   for _, _, s, *_ in jobs]
        for r, *_rest in jobs:
            self._redact_span_area(page, r, _rest[-1])
        self._apply_redactions(page, images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        if not new_text:
            return len(rects)
        for (r, origin, span, size, color, direction), choice in zip(jobs, choices):
            if choice is None:
                f = pymupdf.Font(fontfile=self.font_file) if self.font_file else pymupdf.Font("korea")
                self._write(page, origin, new_text, f, size, color, direction)
            else:
                scale, spacing = self._style_for(choice, span, size)
                self._write(page, origin, new_text, choice.font, size, color, direction,
                            scale, spacing, None, span.outline, span.outline_only, span.slant, span.opacity)
        return len(rects)

    # ------------------------------------------------------------------ annotations
    def _finish(self, annot: pymupdf.Annot, color: Color | None = None,
                fill: Color | None = None, width: float | None = None,
                opacity: float | None = None) -> None:
        if color is not None or fill is not None:
            annot.set_colors(stroke=color, fill=fill)
        if width is not None:
            annot.set_border(width=width)
        if opacity is not None:
            annot.set_opacity(opacity)
        annot.update()

    def _quads_in(self, page: pymupdf.Page, rect: pymupdf.Rect) -> list:
        words = page.get_text("words")
        return [pymupdf.Rect(w[:4]).quad for w in words
                if pymupdf.Rect(w[:4]).intersects(rect)]

    def add_markup(self, pno: int, rect: pymupdf.Rect, kind: str = "highlight",
                   color: Color = (1, 0.9, 0)) -> None:
        """kind: highlight | underline | strikeout. Marks the words inside ``rect``;
        if there is no text there, highlights the area itself."""
        self.checkpoint()
        page = self.doc[pno]
        quads = self._quads_in(page, rect)
        target = quads if quads else rect
        fn = {"highlight": page.add_highlight_annot,
              "underline": page.add_underline_annot,
              "strikeout": page.add_strikeout_annot}[kind]
        if not quads and kind != "highlight":
            fn = page.add_highlight_annot
        annot = fn(target)
        self._finish(annot, color=color)

    def add_rect(self, pno: int, rect: pymupdf.Rect, color: Color = (1, 0, 0),
                 width: float = 2, fill: Color | None = None) -> None:
        self.checkpoint()
        annot = self.doc[pno].add_rect_annot(rect)
        self._finish(annot, color=color, fill=fill, width=width)

    def add_ellipse(self, pno: int, rect: pymupdf.Rect, color: Color = (1, 0, 0),
                    width: float = 2) -> None:
        self.checkpoint()
        annot = self.doc[pno].add_circle_annot(rect)
        self._finish(annot, color=color, width=width)

    def add_line(self, pno: int, p1: pymupdf.Point, p2: pymupdf.Point,
                 color: Color = (1, 0, 0), width: float = 2, arrow: bool = False) -> None:
        self.checkpoint()
        annot = self.doc[pno].add_line_annot(p1, p2)
        if arrow:
            annot.set_line_ends(pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_OPEN_ARROW)
        self._finish(annot, color=color, width=width)

    def add_ink(self, pno: int, points: list[pymupdf.Point], color: Color = (0, 0, 1),
                width: float = 2) -> None:
        if len(points) < 2:
            return
        self.checkpoint()
        annot = self.doc[pno].add_ink_annot([[(p.x, p.y) for p in points]])
        self._finish(annot, color=color, width=width)

    def add_note(self, pno: int, point: pymupdf.Point, text: str) -> None:
        self.checkpoint()
        annot = self.doc[pno].add_text_annot(point, text, icon="Comment")
        annot.update()

    def annot_at(self, pno: int, point: pymupdf.Point) -> pymupdf.Annot | None:
        page = self.doc[pno]
        found = None
        for annot in page.annots() or []:
            if annot.rect.contains(point):
                found = annot
        self._annot_page = page  # Annot keeps only a weak ref to its page
        return found

    def delete_annot_at(self, pno: int, point: pymupdf.Point) -> bool:
        annot = self.annot_at(pno, point)
        if annot is None:
            return False
        xref = annot.xref
        self.checkpoint()
        page = self.doc[pno]
        for a in page.annots() or []:
            if a.xref == xref:
                page.delete_annot(a)
                return True
        return False

    # ------------------------------------------------------------------ area edits
    def erase_area(self, pno: int, rect: pymupdf.Rect) -> None:
        """Permanently remove text, images and drawings inside ``rect``; backgrounds and
        frames that only pass through are kept outside of it."""
        from .pagetools import redact_rect  # imports this module

        self.checkpoint()
        redact_rect(self.doc, pno, rect, fill=(1, 1, 1), comments=False)

    def whiteout(self, pno: int, rect: pymupdf.Rect, fill: Color = (1, 1, 1)) -> None:
        """Paint over an area (content stays underneath)."""
        self.checkpoint()
        page = self.doc[pno]
        with upright(page):
            page.draw_rect(rect, color=None, fill=fill, overlay=True)

    def insert_image(self, pno: int, rect: pymupdf.Rect, image_path: str) -> None:
        self.checkpoint()
        page = self.doc[pno]
        with upright(page) as rotation:
            page.insert_image(rect, filename=image_path, keep_proportion=True,
                              rotate=rotation)

    def place_picture(self, pno: int, index: int, old, new) -> None:
        """Move or stretch a picture of the page; displayed coordinates."""
        from .pictures import place_picture  # imports this module

        self.checkpoint()
        place_picture(self.doc, pno, index, old, new)

    def bring_picture_to_front(self, pno: int, index: int) -> None:
        from .pictures import bring_to_front

        self.checkpoint()
        bring_to_front(self.doc, pno, index)

    def remove_picture(self, pno: int, index: int) -> None:
        from .pictures import remove_picture

        self.checkpoint()
        remove_picture(self.doc, pno, index)

    # ------------------------------------------------------------------ pages
    def rotate_page(self, pno: int, degrees: int) -> None:
        self.checkpoint()
        page = self.doc[pno]
        page.set_rotation((page.rotation + degrees) % 360)

    def delete_pages(self, pnos: list[int]) -> None:
        if len(set(pnos)) >= self.page_count:
            raise ValueError("모든 페이지를 지울 수는 없습니다.")
        self.checkpoint()
        self.doc.delete_pages(sorted(set(pnos)))

    def insert_blank(self, after: int) -> int:
        self.checkpoint()
        ref = self.doc[min(max(after, 0), self.page_count - 1)].rect
        new_no = after + 1
        self.doc.new_page(pno=new_no, width=ref.width, height=ref.height)
        return new_no

    def duplicate_page(self, pno: int) -> int:
        self.checkpoint()
        to = pno + 1 if pno + 1 < self.page_count else -1  # -1 = append
        self.doc.fullcopy_page(pno, to)
        return pno + 1

    def move_page(self, pno: int, to: int) -> int:
        """Move page ``pno`` so that it ends up at index ``to``."""
        to = max(0, min(to, self.page_count - 1))
        if to == pno:
            return pno
        self.checkpoint()
        # pymupdf.move_page(pno, to) inserts *before* ``to``
        if to < pno:
            self.doc.move_page(pno, to)
        elif to + 1 < self.page_count:
            self.doc.move_page(pno, to + 1)
        else:
            self.doc.move_page(pno, -1)  # -1 = append at the end
        return to

    def insert_pdf(self, path: str, at: int, password: str | None = None) -> int:
        """Insert all pages of another PDF before index ``at``. Returns count."""
        src = pymupdf.open(path)
        try:
            if src.needs_pass and not src.authenticate(password or ""):
                raise PermissionError("추가할 파일의 비밀번호가 틀렸습니다.")
            self.checkpoint()
            self.doc.insert_pdf(src, start_at=at)
            return src.page_count
        finally:
            src.close()

    def insert_image_page(self, path: str, at: int) -> None:
        """Insert an image file as a new page."""
        self.checkpoint()
        img = pymupdf.open(path)
        try:
            pdfbytes = img.convert_to_pdf()
        finally:
            img.close()
        with pymupdf.open("pdf", pdfbytes) as imgpdf:
            self.doc.insert_pdf(imgpdf, start_at=at)

    def extract_pages(self, pnos: list[int], path: str) -> None:
        out = pymupdf.open()
        try:
            for p in sorted(set(pnos)):
                out.insert_pdf(self.doc, from_page=p, to_page=p)
            out.save(path, garbage=3, deflate=True, use_objstms=1)
        finally:
            out.close()

    def export_page_image(self, pno: int, path: str, dpi: int = 150) -> None:
        self.doc[pno].get_pixmap(dpi=dpi, annots=True).save(path)
