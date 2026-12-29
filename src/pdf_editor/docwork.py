"""What an assistant may do with a document: read it, mark it, change it, save parts of it.

Shared by the panel inside the program and by the server for the Claude app, so both do the same
thing. Nothing of the user interface is used here. Pages are counted from 1, as people do.

Three kinds of tools:
- reading tools: ``run`` gives their answer, ``told`` a line on it for the person;
- CHANGING tools change the document in memory: ``preview`` says what would happen, ``change`` does
  it as one step to undo;
- SAVING tools write a new file where the caller says: ``save``."""

from __future__ import annotations

import os
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from . import marks, pagetools, reading
from .document import PdfDocument

MAX_TEXT = 60_000  # letters given at once; more is asked for in parts
MAX_HITS = 60
MAX_LINES = 400  # bookmarks, notes or form fields listed at once
MAX_PICTURES = 200  # pages saved as pictures in one go
PICTURE_SIDE = 1600  # the longer side of a page shown as a picture, in dots
TEXT_SIZE, TEXT_LEADING, TEXT_MARGIN = 11.0, 1.5, 56.0  # of pages made by add_text_page, in points

READ, FIND, TABLES, LOOK, REPLACE, SAVE_TABLES = ("read_pages", "find_text", "get_tables", "view_page",
                                                  "replace_text", "save_tables")
OUTLINE, NOTES, FORM, INFO = "get_outline", "list_notes", "list_form_fields", "document_info"
HIGHLIGHT, NOTE, REDACT, FILL, SET_OUTLINE = "highlight_text", "add_note", "redact_text", "fill_form", "set_outline"
DELETE, ROTATE, MOVE, TEXT_PAGE, SET_INFO = ("delete_pages", "rotate_pages", "move_page", "add_text_page",
                                             "set_document_info")
EXTRACT, SAVE_TEXT, SAVE_PICTURES = "extract_pages", "save_text", "save_page_images"

READING = {READ, FIND, TABLES, LOOK, OUTLINE, NOTES, FORM, INFO}
# these change the document in memory: the caller shows what would happen and lets the person decide
CHANGING = {REPLACE, HIGHLIGHT, NOTE, REDACT, FILL, SET_OUTLINE, DELETE, ROTATE, MOVE, TEXT_PAGE, SET_INFO}
# these write a new file: name of the file to offer (``{stem}`` is the name of the PDF), kinds for the file dialog
SAVING: dict[str, tuple[str, str]] = {
    SAVE_TABLES: ("{stem} 표.xlsx", "Excel 파일 (*.xlsx)"),
    EXTRACT: ("{stem} 발췌.pdf", "PDF 파일 (*.pdf)"),
    SAVE_TEXT: ("{stem} 글.txt", "텍스트 파일 (*.txt *.md)"),
    SAVE_PICTURES: ("{stem} 쪽.png", "PNG 그림 (*.png)"),
}
COLORS = {"yellow": ((1, 0.9, 0), "노란색"), "green": ((0.55, 0.9, 0.45), "초록색"),
          "pink": ((1, 0.6, 0.8), "분홍색"), "blue": ((0.5, 0.78, 1), "파란색")}
INFO_KEYS = {"title": "제목", "author": "지은이", "subject": "주제", "keywords": "키워드"}


class Nothing(ValueError):
    """There was nothing to save, so no file was written."""


@dataclass
class Preview:
    """What a changing tool is about to do, for the person to decide on."""
    title: str  # the question, in Korean
    old: str | None = None  # replace_text only: the words now ...
    new: str | None = None  # ... and the words to come
    text: str = ""  # details in Korean; may be empty
    page: int | None = None  # the first page concerned, from 1


def _tool(name: str, about_it: str, required: list[str], /, **fields) -> dict:
    return {"name": name, "description": about_it,
            "input_schema": {"type": "object", "properties": fields, "required": required,
                             "additionalProperties": False}}


def _str(about_it: str, **more) -> dict:
    return {"type": "string", "description": about_it, **more}


def _int(about_it: str, **more) -> dict:
    return {"type": "integer", "description": about_it, **more}


_PAGES = _str('Pages counted from 1, such as "3", "1-5" or "2,4,7-9". Empty: all pages.')
_SOME_PAGES = _str('Pages counted from 1, such as "3", "1-5" or "2,4,7-9".')
_PAGE = _int("Page number, counted from 1.")
ASK_FIRST = (" The person sees what is about to happen and decides before it is done, so say first in one line "
             "what and why.")
WHERE_SAVED = " The person chooses where the file is saved."

TOOLS = [
    _tool(READ, "Read the text of pages of the document. Each page starts with a line like [3쪽]. A page that is "
          "only a scanned picture has no text: look at it with view_page instead. Long documents come in parts; "
          "ask for the next pages when the answer says more follow.", [], pages=_PAGES),
    _tool(FIND, "Find where a word or phrase stands in the document. Answers with the page and the line of each "
          "place. Letter case and line breaks do not matter.", ["text"],
          text=_str("The exact words to look for.")),
    _tool(TABLES, "Read the tables of one page, cell by cell, with rows as lines and cells separated by ' | '.",
          ["page"], page=_PAGE),
    _tool(LOOK, "See one page as a picture: for scanned pages, charts, stamps, signatures or the layout.",
          ["page"], page=_PAGE),
    _tool(OUTLINE, "Read the bookmarks (table of contents) of the document: each title with its level, shown by "
          "indentation, and the page it leads to. Use it to find your way in a long document before reading.", []),
    _tool(NOTES, "List the notes and marks people put on the pages: sticky notes, highlights, underlines, "
          "strike-outs, text boxes, stamps, drawings. Each comes with its page, its kind, what was written in "
          "it and, for highlights and the like, the words that are marked.", [], pages=_PAGES),
    _tool(FORM, "List the form fields of the document that can be filled in: name, kind (text, checkbox, radio, "
          "choice, list), page, what is filled in now and what can be chosen. Use it before fill_form.", []),
    _tool(INFO, "Facts about the document: title, author, subject, keywords, dates, the program that made it, "
          "number and sizes of pages, turned pages, whether it is protected by a password or signed, how many "
          "bookmarks, notes and form fields it has, and which pages hold pictures or are scans.", []),
    _tool(REPLACE, "Change words in the document: every place where `find` stands gets `replace`, keeping font, "
          "size and position. `find` must be the exact text as read from the document, short enough to stand "
          "in one paragraph. The person sees the change and decides before it is made, so say first in one "
          "line what you are about to change and why.", ["find", "replace"],
          find=_str("Exact text now in the document."),
          replace=_str("Text to stand in its place. Empty removes it.")),
    _tool(HIGHLIGHT, "Mark every place where the text stands with a highlighter, as a reader would: to point "
          "out important parts, risks, dates or figures. With `note`, each highlight also carries that comment, "
          "which shows when the person points at it. The words of the document are not changed." + ASK_FIRST, ["text"],
          text=_str("Exact text as it stands in the document."),
          note=_str("A comment to attach to each highlight."),
          color=_str("Colour of the highlight. Default: yellow.", enum=list(COLORS))),
    _tool(NOTE, "Put a sticky note with a comment on a page: a remark, a question or a suggestion for the "
          "person, without changing the words of the document. It is placed beside the `near` text when that "
          "stands on the page, otherwise in the top right margin." + ASK_FIRST, ["page", "text"],
          page=_PAGE, text=_str("What the note says."),
          near=_str("Exact text on that page to put the note beside.")),
    _tool(REDACT, "Remove every place where the text stands for good and cover it with a black box: for personal "
          "data such as names, phone or registration numbers that must not leave with the file. The words are "
          "deleted from the file itself, not just hidden, and notes or form fields that contain them are "
          "removed too. Letter case does not matter. To put other words in their place, use replace_text "
          "instead." + ASK_FIRST, ["text"],
          text=_str("Exact text to remove, as it stands in the document.")),
    _tool(FILL, "Fill in form fields of the document. Give `fields` as an object of field name and value; take "
          "the names from list_form_fields. Text for text fields, true or false for checkboxes, one of the "
          "listed choices for choice, list and radio fields." + ASK_FIRST, ["fields"],
          fields={"type": "object", "description": 'Field name and its new value, such as {"성명": "홍길동", "동의": true}.',
                  "additionalProperties": {"type": ["string", "boolean"]}}),
    _tool(SET_OUTLINE, "Replace the bookmarks (table of contents) of the document with the given list, in "
          "order. Use it to give a document bookmarks made from its headings, or to tidy the ones it has: all "
          "bookmarks that are there now are dropped, so include those that should stay (see get_outline). An "
          "empty list removes all bookmarks." + ASK_FIRST, ["items"],
          items={"type": "array", "description": "The bookmarks from first to last.",
                 "items": {"type": "object", "required": ["title", "page"], "additionalProperties": False,
                           "properties": {"title": _str("Words of the bookmark."),
                                          "page": _int("Page it leads to, counted from 1."),
                                          "level": _int("1 for a chapter, 2 for a part of the one above, and so on. "
                                                        "Default: 1.")}}}),
    _tool(DELETE, "Delete pages from the document. The pages after them move up, so read page numbers anew "
          "afterwards." + ASK_FIRST, ["pages"], pages=_SOME_PAGES),
    _tool(ROTATE, "Turn pages clockwise by 90, 180 or 270 degrees (270 is a quarter turn to the left): for "
          "pages that lie on their side or stand on their head." + ASK_FIRST, ["degrees"],
          pages=_PAGES, degrees=_int("Degrees to turn clockwise.", enum=[90, 180, 270])),
    _tool(MOVE, "Move one page to another place in the document. `to` is the page number it has afterwards; "
          "the pages between shift by one." + ASK_FIRST, ["page", "to"],
          page=_PAGE, to=_int("Page number the page should have afterwards, counted from 1.")),
    _tool(TEXT_PAGE, "Add a new page that holds the given plain text, such as a summary, a cover note or a "
          "translation. The page has the size of its neighbour; lines are wrapped, line breaks in the text are "
          "kept, and long text runs on over further new pages. Plain text only: no markdown, no tables." + ASK_FIRST,
          ["after", "text"],
          after=_int("Page after which the new page comes, counted from 1. 0 puts it at the front."),
          text=_str("The text of the page.")),
    _tool(SET_INFO, "Set the title, author, subject or keywords in the properties of the document. Only what "
          "is given changes; an empty text clears a value." + ASK_FIRST, [],
          title=_str("Title of the document."), author=_str("Who wrote it."),
          subject=_str("What it is about."), keywords=_str("Keywords, separated by commas.")),
    _tool(SAVE_TABLES, "Save the tables of the given pages as an Excel file, one sheet for each table." + WHERE_SAVED,
          [], pages=_PAGES),
    _tool(EXTRACT, "Save the given pages as a new PDF file of their own, leaving the document as it is." + WHERE_SAVED,
          ["pages"], pages=_SOME_PAGES),
    _tool(SAVE_TEXT, "Save the text of the given pages as a text file, page after page." + WHERE_SAVED, [],
          pages=_PAGES, format=_str('"txt" for plain text (default), "md" for Markdown with a heading for each page.',
                                    enum=["txt", "md"])),
    _tool(SAVE_PICTURES, "Save the given pages as PNG pictures, one file for each page, named after the chosen "
          "file with the page number added." + WHERE_SAVED, [], pages=_PAGES),
]
_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def _is(value, kind: str) -> bool:
    if isinstance(value, bool):  # True is an int for Python, but not for the one who asks
        return kind == "boolean"
    return isinstance(value, _TYPES[kind])


def _checked(value, schema: dict, where: str):
    """The value as the schema wants it, without keys it does not know; ValueError says what is wrong."""
    kinds = schema.get("type", [])
    kinds = [kinds] if isinstance(kinds, str) else kinds
    if kinds and not any(_is(value, k) for k in kinds):
        raise ValueError(f"{where} must be {' or '.join(kinds)}")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{where} must be one of: {', '.join(map(str, schema['enum']))}")
    if isinstance(value, list) and "items" in schema:
        return [_checked(v, schema["items"], f"{where}[{n}]") for n, v in enumerate(value)]
    if isinstance(value, dict):
        fields, rest = schema.get("properties", {}), schema.get("additionalProperties")
        for key in schema.get("required", []):
            if key not in value:
                raise ValueError(f"missing: {where}.{key}")
        out = {}
        for key, v in value.items():
            if key in fields:
                out[key] = _checked(v, fields[key], f"{where}.{key}")
            elif isinstance(rest, dict):  # any key may come, such as the names of form fields
                out[key] = _checked(v, rest, f"{where}.{key}")
        return out
    return value


def check(name: str, args) -> dict:
    """The input of a tool as asked for, or ValueError that says what is wrong with it."""
    tool = next((t for t in TOOLS if t["name"] == name), None)
    if tool is None:
        raise ValueError(f"unknown tool: {name}")
    if not isinstance(args, dict):
        raise ValueError("the input must be an object")
    fields = tool["input_schema"]["properties"]
    for key in tool["input_schema"]["required"]:
        if key not in args:
            raise ValueError(f"missing: {key}")
    # keys that are not asked for are left out: the caller may have set some, such as the file
    return {key: _checked(value, fields[key], key) for key, value in args.items() if key in fields}


def page_list(pdf: PdfDocument, pages: str = "") -> list[int]:
    """Page indexes from 0 for what was asked; ValueError tells how pages are written."""
    if not pages.strip():
        return list(range(pdf.page_count))
    try:
        return sorted({p for part in pagetools.parse_ranges(pages, pdf.page_count) for p in part})
    except ValueError:
        raise ValueError(f'cannot use pages "{pages}": write them like "3", "1-5" or "2,4,7-9"; '
                         f"the document has pages 1 to {pdf.page_count}") from None


def _index(pdf: PdfDocument, page: int) -> int:
    if not 1 <= page <= pdf.page_count:
        raise ValueError(f"the document has pages 1 to {pdf.page_count}")
    return page - 1


def _numbers(pnos: Iterable[int]) -> str:
    """Page indexes as people write them: "1, 2" or "3-6, 9"."""
    runs: list[list[int]] = []
    for p in sorted({p + 1 for p in pnos}):
        if runs and p == runs[-1][1] + 1:
            runs[-1][1] = p
        else:
            runs.append([p, p])
    return ", ".join(str(a) if a == b else f"{a}, {b}" if b == a + 1 else f"{a}-{b}" for a, b in runs)


def _s(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def about(pdf: PdfDocument) -> str:
    """A few lines on the document, to start from."""
    scanned = [p + 1 for p in range(pdf.page_count) if pdf.is_scanned(p)]
    lines = [f"file: {pdf.path.name if pdf.path else '(not saved yet)'}", f"pages: {pdf.page_count}"]
    title = (pdf.doc.metadata or {}).get("title")
    if title:
        lines.append(f"title: {title}")
    if scanned:
        lines.append("scanned pages without text: " + ", ".join(map(str, scanned[:40]))
                     + (" ..." if len(scanned) > 40 else ""))
    return "\n".join(lines)


def read_pages(pdf: PdfDocument, pages: str = "") -> str:
    out, used, wanted = [], 0, page_list(pdf, pages)
    for n, pno in enumerate(wanted):
        if pdf.is_scanned(pno):
            text = "(scanned picture without text - use view_page)"
        else:
            text = pdf.doc[pno].get_text("text", sort=True).strip() or "(empty page)"
        if out and used + len(text) > MAX_TEXT:
            rest = wanted[n:]
            out.append(f"[more follow: pages {rest[0] + 1}-{rest[-1] + 1} were not read yet]")
            break
        out.append(f"[{pno + 1}쪽]\n{text[:MAX_TEXT]}")
        used += len(text)
    return "\n\n".join(out)


def _line_at(page: pymupdf.Page, r: pymupdf.Rect) -> str:
    wide = pymupdf.Rect(page.rect.x0, r.y0 + 1, page.rect.x1, r.y1 - 1)
    return " ".join(page.get_text("text", clip=wide, sort=True).split())[:200]


def find_text(pdf: PdfDocument, text: str) -> str:
    hits = pdf.search(text)
    if not hits:
        return "not found"
    lines = [f"{len(hits)} places"]
    lines += [f"[{pno + 1}쪽] {_line_at(pdf.doc[pno], r)}" for pno, r in hits[:MAX_HITS]]
    if len(hits) > MAX_HITS:
        lines.append(f"... and {len(hits) - MAX_HITS} more")
    return "\n".join(lines)


def tables(pdf: PdfDocument, pno: int) -> list[list[list[str]]]:
    """The tables of a page as rows of cell texts."""
    found = []
    for t in pdf.doc[pno].find_tables().tables:
        rows = [[" ".join((c or "").split()) for c in row] for row in t.extract()]
        keep = [c for c in range(max(map(len, rows), default=0)) if any(row[c:c + 1] and row[c] for row in rows)]
        rows = [[row[c] if c < len(row) else "" for c in keep] for row in rows if any(row)]
        if rows:  # without the columns and rows that hold nothing
            found.append(rows)
    return found


def get_tables(pdf: PdfDocument, page: int) -> str:
    found = tables(pdf, _index(pdf, page))
    if not found:
        return "no table on this page"
    return "\n\n".join(f"table {n} ({len(rows)} rows)\n" + "\n".join(" | ".join(row) for row in rows)
                       for n, rows in enumerate(found, 1))


def view_page(pdf: PdfDocument, page: int) -> bytes:
    """The page as a PNG picture."""
    w, h = pdf.display_size(_index(pdf, page))
    zoom = min(2.0, PICTURE_SIDE / max(w, h))
    return pdf.render(page - 1, zoom).tobytes("png")


def count(pdf: PdfDocument, find: str) -> list[int]:
    """Pages (from 1) of each place where the words stand."""
    return [pno + 1 for pno, _ in pdf.search(find)]


def replace(pdf: PdfDocument, find: str, new: str) -> int:
    return pdf.replace_all(find, new)


def save_tables(pdf: PdfDocument, pages: str, path: str | os.PathLike) -> int:
    """Write the tables of the pages into an Excel file. Returns how many; none writes no file."""
    from openpyxl import Workbook
    book, made = Workbook(), 0
    book.remove(book.active)
    for pno in page_list(pdf, pages):
        for n, rows in enumerate(tables(pdf, pno), 1):
            sheet = book.create_sheet(f"{pno + 1}쪽-{n}")
            for row in rows:
                sheet.append(row)
            made += 1
    if made:
        book.save(path)
    return made


# ---------------------------------------------------------------------- more to read
def get_outline(pdf: PdfDocument) -> str:
    toc = pdf.doc.get_toc()
    if not toc:
        return "no bookmarks"
    lines = [_s(len(toc), "bookmark")]
    lines += [f"{'  ' * (level - 1)}{title} - page {page}" for level, title, page in toc[:MAX_LINES]]
    if len(toc) > MAX_LINES:
        lines.append(f"... and {len(toc) - MAX_LINES} more")
    return "\n".join(lines)


def _marked_words(page: pymupdf.Page, annot: pymupdf.Annot) -> str:
    """The words under a highlight, underline or strike-out."""
    points, found = annot.vertices or [], []
    for n in range(0, len(points) - 3, 4):
        box = pymupdf.Quad(points[n:n + 4]).rect
        inner = box + (1, 1, -1, -1)  # the letters beside and the lines above and below touch the edge
        found.append(page.get_text("text", clip=box if inner.is_empty else inner))
    return " ".join(" ".join(found).split())[:300]


def list_notes(pdf: PdfDocument, pages: str = "") -> str:
    lines = []
    for pno in page_list(pdf, pages):
        page = pdf.doc[pno]
        for a in page.annots() or []:
            kind = a.type[1]
            if kind in ("Popup", "Link", "Widget"):
                continue
            line = f"[{pno + 1}쪽] {'Note' if kind == 'Text' else kind}"
            words = _marked_words(page, a) if kind in marks.TEXT_MARKS else ""
            if words:
                line += f' on "{words}"'
            said, by = " ".join((a.info.get("content") or "").split()), a.info.get("title") or ""
            if said:
                line += f": {said[:1000]}"
            lines.append(line + (f" (by {by})" if by else ""))
    if not lines:
        return "no notes or marks"
    more = [f"... and {len(lines) - MAX_LINES} more"] if len(lines) > MAX_LINES else []
    return "\n".join([_s(len(lines), "note or mark") if len(lines) == 1 else f"{len(lines)} notes and marks",
                      *lines[:MAX_LINES], *more])


_FIELD_KINDS = {"Text": "text", "CheckBox": "checkbox", "RadioButton": "radio", "ComboBox": "choice",
                "ListBox": "list"}


@dataclass
class _Field:
    """A form field by its name; it may show at several places."""
    name: str
    kind: str  # text, checkbox, radio, choice, list, or what else PDF has
    pages: list[int]
    value: str
    choices: list[str]
    readonly: bool
    label: str

    @property
    def shown(self) -> str:
        """The value as told to people and to the model."""
        if self.kind == "checkbox":
            return "not checked" if self.value in ("", "Off") else "checked"
        return "" if self.kind == "radio" and self.value == "Off" else self.value.strip()


def _fields(pdf: PdfDocument) -> dict[str, _Field]:
    found: dict[str, _Field] = {}
    for pno in range(pdf.page_count):
        for w in pdf.doc[pno].widgets() or []:
            name, kind = w.field_name or "", _FIELD_KINDS.get(w.field_type_string, w.field_type_string.lower())
            value = "" if w.field_value is None else str(w.field_value)
            choices = [str(c[1] if isinstance(c, (list, tuple)) else c) for c in (w.choice_values or [])]
            f = found.setdefault(name, _Field(name, kind, [], value, choices, False, w.field_label or ""))
            f.pages.append(pno)
            f.readonly |= bool((w.field_flags or 0) & pymupdf.PDF_FIELD_IS_READ_ONLY)
            if kind == "radio":  # one button for each choice: what it stands for is its own "on" state
                on = w.on_state()
                if on and on is not True and str(on) not in f.choices:
                    f.choices.append(str(on))
                if value not in ("", "Off"):
                    f.value = value
    return found


def list_form_fields(pdf: PdfDocument) -> str:
    found = list(_fields(pdf).values())
    if not found:
        return "no form fields"
    lines = [_s(len(found), "form field")]
    for f in found[:MAX_LINES]:
        line = f'"{f.name}" ({f.kind}, page {_numbers(f.pages)}): {f.shown or "(empty)"}'
        if f.choices:
            line += " | choices: " + ", ".join(f.choices)
        if f.label and f.label != f.name:
            line += f" | label: {f.label}"
        lines.append(line + (" | read-only" if f.readonly else ""))
    if len(found) > MAX_LINES:
        lines.append(f"... and {len(found) - MAX_LINES} more")
    return "\n".join(lines)


def _grouped(values: list) -> list[tuple[object, list[int]]]:
    """Each value with the page indexes that have it, in order of first sight."""
    groups: dict = {}
    for pno, value in enumerate(values):
        groups.setdefault(value, []).append(pno)
    return list(groups.items())


def document_info(pdf: PdfDocument) -> str:
    doc, info = pdf.doc, pagetools.document_info(pdf.doc)
    lines = [f"file: {pdf.path.name if pdf.path else '(not saved yet)'}", f"pages: {pdf.page_count}"]
    lines += [f"{key}: {info[key]}" for key in ("title", "author", "subject", "keywords", "creator", "producer",
                                                 "created", "modified", "format") if info[key]]
    if pdf.is_protected() or pdf.locked:
        lines.append("protected: yes" + (", and changes need the owner password" if pdf.locked else ""))
    else:
        lines.append("protected: no")
    if pdf.signed:
        lines.append("digitally signed: yes (any change breaks the signature)")
    pages = [doc[p] for p in range(pdf.page_count)]
    notes = sum(a.type[1] not in ("Popup", "Link", "Widget") for page in pages for a in page.annots() or [])
    lines.append(f"bookmarks: {len(doc.get_toc())}, notes and marks: {notes}, form fields: {len(_fields(pdf))}")
    sizes = _grouped([(round(page.rect.width / 72 * 25.4), round(page.rect.height / 72 * 25.4)) for page in pages])
    lines.append("page sizes: " + "; ".join(
        f"{w} x {h} mm{'' if len(sizes) == 1 else ' on page ' + _numbers(pnos)}" for (w, h), pnos in sizes[:12])
        + (" ..." if len(sizes) > 12 else ""))
    turned = [(turn, pnos) for turn, pnos in _grouped([page.rotation for page in pages]) if turn]
    if turned:
        lines.append("turned pages: " + "; ".join(f"{_numbers(pnos)} by {turn} degrees" for turn, pnos in turned))
    pictures = [(p, len(page.get_images())) for p, page in enumerate(pages)]
    having = [(p, n) for p, n in pictures if n]
    if having:
        lines.append(f"pictures: {sum(n for _, n in having)} on page {_numbers(p for p, _ in having)}")
    scanned = [p for p in range(pdf.page_count) if pdf.is_scanned(p)]
    if scanned:
        lines.append("scanned pages without text: " + _numbers(scanned))
    return "\n".join(lines)


def run(pdf: PdfDocument, name: str, args: dict):
    """Run a tool that only reads. Text, or the bytes of a PNG picture."""
    if name == READ:
        return read_pages(pdf, args.get("pages", ""))
    if name == FIND:
        return find_text(pdf, args["text"])
    if name == TABLES:
        return get_tables(pdf, args["page"])
    if name == LOOK:
        return view_page(pdf, args["page"])
    if name == OUTLINE:
        return get_outline(pdf)
    if name == NOTES:
        return list_notes(pdf, args.get("pages", ""))
    if name == FORM:
        return list_form_fields(pdf)
    if name == INFO:
        return document_info(pdf)
    raise ValueError(f"not a reading tool: {name}")


def told(name: str, args: dict) -> str:
    """A line for the person on a reading tool that just ran."""
    if name == READ:
        return f"{args['pages']}쪽을 읽었습니다." if args.get("pages", "").strip() else "모든 쪽을 읽었습니다."
    if name == NOTES:
        return (f"{args['pages']}쪽의 메모와 표시를 읽었습니다." if args.get("pages", "").strip()
                else "메모와 표시를 읽었습니다.")
    return {FIND: f"‘{args.get('text', '')}’을(를) 찾아봤습니다.", TABLES: f"{args.get('page')}쪽의 표를 읽었습니다.",
            LOOK: f"{args.get('page')}쪽을 그림으로 봤습니다.", OUTLINE: "책갈피를 읽었습니다.",
            FORM: "입력란을 읽었습니다.", INFO: "문서 정보를 읽었습니다."}[name]


# ---------------------------------------------------------------------- changing
# Each tool is planned first: what was asked is looked at, a Preview is made, and a function is
# handed back that does it and tells (in English for the model, in Korean for the person).
Plan = tuple[Preview, Callable[[], tuple[str, str]]]


def _not_found(text: str) -> ValueError:
    return ValueError(f'not found: "{text}" does not stand in the document. Read the page again and give the '
                      "text exactly as it stands there.")


def _places(pdf: PdfDocument, text: str) -> list[tuple[int, list[pymupdf.Rect]]]:
    """Each place where the words stand: its page and one rectangle for each line it runs over."""
    if not text.strip():
        raise ValueError("the text to look for must not be empty")
    found = []
    for pno in range(pdf.page_count):
        page = pdf.doc[pno]
        if not reading.search(page, text):  # quick for the many pages without it
            continue
        for parts in reading.find(page, *reading.needle_pattern(text)):
            rects = []
            for part in parts:
                r = pymupdf.Rect(part[0][3]["bbox"])
                for entry in part[1:]:
                    r |= pymupdf.Rect(entry[3]["bbox"])
                rects.append(r)
            found.append((pno, rects))
    return found


def _short(text: str, most: int = 40) -> str:
    text = " ".join(text.split())
    return text if len(text) <= most else text[:most - 1] + "…"


def _plan_replace(pdf: PdfDocument, args: dict) -> Plan:
    find, new = args["find"], args["replace"]
    if not find.strip():
        raise ValueError("find must not be empty")
    pages = count(pdf, find)
    if not pages:
        raise _not_found(find)
    where = _numbers(p - 1 for p in pages)

    def do():
        done = replace(pdf, find, new)
        if not done:
            raise ValueError(f'"{find}" was found on page {where} but could not be changed there (text in a '
                             "picture or a form cannot be changed)")
        missed = (f"; {len(pages) - done} of {len(pages)} places could not be changed, find them again"
                  if done < len(pages) else "")
        return f"changed {_s(done, 'place')} on page {where}{missed}", f"{where}쪽 {done}곳을 바꿨습니다."
    return Preview(f"이렇게 바꿀까요? · {where}쪽 {len(pages)}곳", find, new, "", pages[0]), do


def _plan_highlight(pdf: PdfDocument, args: dict) -> Plan:
    text, note = args["text"], args.get("note", "").strip()
    color, color_name = COLORS[args.get("color", "yellow")]
    places = _places(pdf, text)
    if not places:
        raise _not_found(text)
    where, n = _numbers(pno for pno, _ in places), len(places)

    def do():
        for pno, rects in places:
            page = pdf.doc[pno]  # kept while its mark is made: the mark belongs to it
            annot = page.add_highlight_annot([r.quad for r in rects])
            annot.set_colors(stroke=color)
            if note:
                annot.set_info(content=note)
            annot.update()
        return (f"highlighted {_s(n, 'place')} on page {where}" + (" with the note" if note else ""),
                f"{where}쪽 {n}곳에 형광펜을 칠했습니다.")
    return Preview(f"‘{_short(text)}’ {n}곳에 {color_name} 형광펜을 칠할까요? · {where}쪽",
                   text=f"메모: {note}" if note else "", page=places[0][0] + 1), do


def _note_point(pdf: PdfDocument, pno: int, near: str) -> tuple[pymupdf.Point, bool]:
    """Where a note goes on the page, and whether that is beside the ``near`` text."""
    page = pdf.doc[pno]
    rects = reading.search(page, near) if near.strip() else []
    if rects:  # above the end of the words, so the words stay readable
        return pymupdf.Point(rects[0].x1, max(0, rects[0].y0 - 12)), True
    width, _ = pdf.display_size(pno)
    there = sum(a.type[1] == "Text" for a in page.annots() or [])  # notes already there are not covered
    return pymupdf.Point(width - 36, 24 + 26 * there) * page.derotation_matrix, False


def _plan_note(pdf: PdfDocument, args: dict) -> Plan:
    pno, text, near = _index(pdf, args["page"]), args["text"].strip(), args.get("near", "")
    if not text:
        raise ValueError("text must not be empty")
    point, beside = _note_point(pdf, pno, near)
    spot = f"‘{_short(near)}’ 옆" if beside else "오른쪽 위 여백"

    def do():
        pdf.add_note(pno, point, text)
        said = f"added a note on page {pno + 1}"
        if near.strip() and not beside:
            said += f'; "{near}" does not stand on that page, so the note is in the top right margin'
        return said, f"{pno + 1}쪽에 메모를 붙였습니다."
    return Preview(f"{pno + 1}쪽에 메모를 붙일까요? · {spot}", text=text, page=pno + 1), do


def _mentions(pdf: PdfDocument, text: str) -> list[tuple[int, pymupdf.Rect]]:
    """Page and place of the notes and form fields that hold the words: a redaction removes them whole."""
    pattern, _ = reading.needle_pattern(text)

    def has(*values) -> bool:
        return any(pattern.search(unicodedata.normalize("NFC", str(v))) for v in values if v)

    found = []
    for pno in range(pdf.page_count):
        page = pdf.doc[pno]
        found += [(pno, a.rect) for a in page.annots() or []
                  if has(a.info.get("content"), a.info.get("subject"), a.info.get("title"))]
        found += [(pno, w.rect) for w in page.widgets() or [] if has(w.field_value, w.field_label)]
    return found


def _plan_redact(pdf: PdfDocument, args: dict) -> Plan:
    text = args["text"].strip()
    if not text:
        raise ValueError("the text to remove must not be empty")
    held = _mentions(pdf, text)
    # what a form field shows is text of the page as well: it goes with its field and is not counted twice
    pages = [pno for pno, rects in _places(pdf, text)
             if not any(p == pno and r.intersects(box) for p, box in held for r in rects)]
    extra = [pno for pno, _ in held]
    if not pages and not extra:
        raise _not_found(text)
    where, n = _numbers(pages + extra), len(pages) + len(extra)

    def do():
        done = pagetools.redact_text(pdf.doc, text)  # the same as "글자 찾아 교정" of the program
        if not done:
            raise ValueError(f'"{text}" could not be removed')
        return (f"removed {_s(done, 'place')} on page {where} for good; the text is gone from the document",
                f"{where}쪽 {done}곳을 가렸습니다.")
    return Preview(f"‘{_short(text)}’ {n}곳을 가릴까요? (되살릴 수 없게 지워집니다) · {where}쪽",
                   text=f"메모·입력란 {len(extra)}곳도 함께 지워집니다." if extra else "",
                   page=min(pages + extra) + 1), do


_YES, _NO = {"true", "yes", "on", "y", "1", "checked", "예", "네"}, {"false", "no", "off", "n", "0", "", "아니오"}


def _field_value(f: _Field, value):
    """What to give the field, or ValueError that tells what it takes."""
    if f.readonly:
        raise ValueError(f'form field "{f.name}" is read-only and cannot be filled')
    if f.kind == "checkbox":
        if isinstance(value, str) and value.strip().lower() in _YES | _NO:
            return value.strip().lower() in _YES
        if not isinstance(value, bool):
            raise ValueError(f'form field "{f.name}" is a checkbox: give true or false')
        return value
    if f.kind not in ("text", "radio", "choice", "list"):
        raise ValueError(f'form field "{f.name}" is a {f.kind} field and cannot be filled')
    if not isinstance(value, str):
        raise ValueError(f'form field "{f.name}" is a {f.kind} field: give text, not true or false')
    if f.kind != "text" and f.choices and value not in f.choices:
        raise ValueError(f'form field "{f.name}" takes one of: {", ".join(f.choices)}')
    return value


def _set_field(doc: pymupdf.Document, w: pymupdf.Widget, value) -> None:
    if value == "":  # PyMuPDF leaves a field as it is when given no text, so MuPDF is told itself
        try:
            pymupdf.mupdf.pdf_set_field_value(pymupdf._as_pdf_document(doc), pymupdf.mupdf.pdf_annot_obj(w._annot),
                                              "", 1)
            return
        except Exception:  # another PyMuPDF than the one this was written for: a blank looks empty too
            value = " "
    w.field_value = value
    w.update()


def _ko_value(f: _Field, value) -> str:
    if f.kind == "checkbox":
        checked = value if isinstance(value, bool) else value not in ("", "Off")
        return "체크" if checked else "체크 안 함"
    return str(value) if value not in ("", None) and (f.kind != "radio" or value != "Off") else "(비어 있음)"


def _plan_fill(pdf: PdfDocument, args: dict) -> Plan:
    known, wanted = _fields(pdf), {}
    if not known:
        raise ValueError("the document has no form fields to fill in")
    if not args["fields"]:
        raise ValueError("fields must name at least one form field and its value")
    for name, value in args["fields"].items():
        if name not in known:
            names = ", ".join(f'"{n}"' for n in list(known)[:60])
            raise ValueError(f'no form field named "{name}"; the fields are: {names}')
        wanted[name] = _field_value(known[name], value)
    lines = [f"{name}: {_ko_value(known[name], known[name].value)} → {_ko_value(known[name], value)}"
             for name, value in wanted.items()]

    def do():
        for pno in sorted({p for name in wanted for p in known[name].pages}):
            page = pdf.doc[pno]  # kept while its fields are written: they belong to it
            for w in page.widgets() or []:
                if w.field_name not in wanted:
                    continue
                value = wanted[w.field_name]
                if known[w.field_name].kind == "radio":  # the button that stands for the choice is pressed
                    if str(w.on_state()) != value:
                        continue
                    value = True
                _set_field(pdf.doc, w, value)
        return (f"filled {_s(len(wanted), 'form field')}: {', '.join(wanted)}",
                f"입력란 {len(wanted)}곳을 채웠습니다.")
    first = min(p for name in wanted for p in known[name].pages) + 1
    return Preview(f"입력란 {len(wanted)}곳을 이렇게 채울까요?", text="\n".join(lines), page=first), do


def _plan_outline(pdf: PdfDocument, args: dict) -> Plan:
    toc = []
    for n, item in enumerate(args["items"], 1):
        title, level = " ".join(item["title"].split()), item.get("level", 1)
        if not title:
            raise ValueError(f"bookmark {n} has no title")
        if not 1 <= item["page"] <= pdf.page_count:
            raise ValueError(f'bookmark {n} "{title}": the document has pages 1 to {pdf.page_count}')
        toc.append([max(1, level), title, item["page"]])
    level = 0
    for entry in toc:  # a level may only go one deeper than the one before
        entry[0] = level = min(entry[0], level + 1)
    had = len(pdf.doc.get_toc())

    def do():
        marks.set_bookmarks(pdf, [list(entry) for entry in toc])
        if not toc:
            return "removed all bookmarks", "책갈피를 모두 지웠습니다."
        return (f"the document now has {_s(len(toc), 'bookmark')}" + (f" in place of the {had} before" if had else ""),
                f"책갈피 {len(toc)}개를 넣었습니다.")
    if not toc:
        if not had:
            raise ValueError("the document has no bookmarks to remove; give the bookmarks it should have as items")
        return Preview(f"책갈피 {had}개를 모두 지울까요?"), do
    lines = [f"{'　' * (lv - 1)}{title} · {page}쪽" for lv, title, page in toc[:60]]
    if len(toc) > 60:
        lines.append(f"… 그 밖에 {len(toc) - 60}개")
    title = f"지금 있는 책갈피 {had}개를 이 {len(toc)}개로 바꿀까요?" if had else f"책갈피 {len(toc)}개를 넣을까요?"
    return Preview(title, text="\n".join(lines), page=toc[0][2]), do


def _plan_delete(pdf: PdfDocument, args: dict) -> Plan:
    if not args["pages"].strip():
        raise ValueError("pages must say which pages to delete")
    pnos = page_list(pdf, args["pages"])
    if len(pnos) >= pdf.page_count:
        raise ValueError("cannot delete every page of the document")
    where = _numbers(pnos)

    def do():
        pdf.delete_pages(pnos)
        return (f"deleted page {where}; the document now has {_s(pdf.page_count, 'page')} and the pages after "
                "them have moved up", f"{where}쪽을 지웠습니다.")
    return Preview(f"{where}쪽을 지울까요? ({len(pnos)}쪽)" if len(pnos) > 1 else f"{where}쪽을 지울까요?",
                   page=pnos[0] + 1), do


def _plan_rotate(pdf: PdfDocument, args: dict) -> Plan:
    pnos, degrees = page_list(pdf, args.get("pages", "")), args["degrees"]
    every = len(pnos) == pdf.page_count and pdf.page_count > 1
    where = _numbers(pnos)
    ko = "모든 쪽" if every else f"{where}쪽"
    turn = {90: "오른쪽으로 90도", 180: "180도", 270: "왼쪽으로 90도"}[degrees]

    def do():
        for pno in pnos:
            pdf.rotate_page(pno, degrees)
        return f"turned page {where} clockwise by {degrees} degrees", f"{ko}을 {turn} 돌렸습니다."
    return Preview(f"{ko}을 {turn} 돌릴까요?", page=pnos[0] + 1), do


def _plan_move(pdf: PdfDocument, args: dict) -> Plan:
    pno, to = _index(pdf, args["page"]), _index(pdf, args["to"])
    if pno == to:
        raise ValueError(f"page {pno + 1} already stands there")

    def do():
        pdf.move_page(pno, to)
        return (f"moved page {pno + 1}: it is page {to + 1} now, and the pages between have shifted by one",
                f"{pno + 1}쪽을 {to + 1}쪽 자리로 옮겼습니다.")
    return Preview(f"{pno + 1}쪽을 {to + 1}쪽 자리로 옮길까요?", page=pno + 1), do


def _wrapped(text: str, font: pymupdf.Font, size: float, width: float) -> list[str]:
    """The text in lines that fit the width. Korean breaks anywhere; a Latin word goes down whole."""
    widths: dict[str, float] = {}

    def wide(ch: str) -> float:
        if ch not in widths:
            widths[ch] = font.glyph_advance(ord(ch)) * size
        return widths[ch]

    lines = []
    for para in text.replace("\r\n", "\n").replace("\r", "\n").expandtabs(4).split("\n"):
        line, used = "", 0.0
        for ch in para:
            if line and used + wide(ch) > width and not ch.isspace():
                cut = line.rfind(" ") + 1
                in_word = ch.isascii() and line[-1].isascii() and not line[-1].isspace()
                head, line = (line[:cut], line[cut:]) if cut and in_word else (line, "")
                lines.append(head.rstrip())
                used = sum(map(wide, line))
            line += ch
            used += wide(ch)
        lines.append(line.rstrip())
    return lines


def _plan_text_page(pdf: PdfDocument, args: dict) -> Plan:
    after, text = args["after"], args["text"].strip("\n")
    if not 0 <= after <= pdf.page_count:
        raise ValueError(f"after must be from 0 (the front) to {pdf.page_count} (the end)")
    if not text.strip():
        raise ValueError("text must not be empty")
    size = pdf.doc[max(after, 1) - 1].rect  # as the page before it, or the first one
    margin, step = min(TEXT_MARGIN, size.width / 8, size.height / 8), TEXT_SIZE * TEXT_LEADING
    on_page = int((size.height - 2 * margin) // step)
    if on_page < 1 or size.width - 2 * margin < TEXT_SIZE * 2:
        raise ValueError("the pages of this document are too small to hold text")

    def do():
        font = pagetools._font_for(text)  # only the letters used: the whole Korean font has 13 MB
        lines = _wrapped(text, font, TEXT_SIZE, size.width - 2 * margin)
        made = 0
        for start in range(0, len(lines), on_page):
            page = pdf.doc.new_page(pno=after + made, width=size.width, height=size.height)
            writer = pymupdf.TextWriter(page.rect)
            for n, line in enumerate(lines[start:start + on_page]):
                if line:
                    writer.append((margin, margin + TEXT_SIZE * font.ascender + n * step), line, font=font,
                                  fontsize=TEXT_SIZE)
            writer.write_text(page)
            made += 1
        first, last = after + 1, after + made
        where = str(first) if made == 1 else f"{first}-{last}"
        return (f"added {_s(made, 'new page')} with the text: page {where} of {pdf.page_count} now",
                f"글이 담긴 새 쪽을 {where}쪽에 넣었습니다.")
    spot = "맨 앞" if after == 0 else f"{after}쪽 뒤"
    return Preview(f"{spot}에 이 글이 담긴 새 쪽을 넣을까요?", text=text if len(text) <= 1500 else text[:1500] + " …",
                   page=max(after, 1)), do


def _plan_info(pdf: PdfDocument, args: dict) -> Plan:
    given = {key: " ".join(args[key].split()) for key in INFO_KEYS if key in args}
    if not given:
        raise ValueError("give at least one of: title, author, subject, keywords")
    now = pdf.doc.metadata or {}
    lines = [f"{INFO_KEYS[key]}: {now.get(key) or '(없음)'} → {value or '(지움)'}" for key, value in given.items()]

    def do():
        pagetools.set_document_info(pdf.doc, **given)
        return f"set {', '.join(given)} of the document", "문서 정보를 바꿨습니다."
    return Preview("문서 정보를 이렇게 바꿀까요?", text="\n".join(lines), page=None), do


_PLANS: dict[str, Callable[[PdfDocument, dict], Plan]] = {
    REPLACE: _plan_replace, HIGHLIGHT: _plan_highlight, NOTE: _plan_note, REDACT: _plan_redact, FILL: _plan_fill,
    SET_OUTLINE: _plan_outline, DELETE: _plan_delete, ROTATE: _plan_rotate, MOVE: _plan_move,
    TEXT_PAGE: _plan_text_page, SET_INFO: _plan_info}


def _plan(pdf: PdfDocument, name: str, args: dict) -> Plan:
    if name not in _PLANS:
        raise ValueError(f"not a changing tool: {name}")
    return _PLANS[name](pdf, args)


def preview(pdf: PdfDocument, name: str, args: dict) -> Preview:
    """What a changing tool would do, without doing it. ValueError tells the model why it cannot be done."""
    return _plan(pdf, name, args)[0]


def change(pdf: PdfDocument, name: str, args: dict) -> tuple[str, str]:
    """Do what a changing tool asks, as one step to undo. (result for the model, note for the person)"""
    _, do = _plan(pdf, name, args)
    with pdf.one_step():  # taken back whole if it fails halfway
        return do()


# ---------------------------------------------------------------------- saving
def save_name(name: str, args: dict, stem: str) -> str:
    """The file name to offer for what a saving tool writes."""
    offered = SAVING[name][0].format(stem=stem)
    return offered[:-4] + ".md" if name == SAVE_TEXT and args.get("format") == "md" else offered


def _page_texts(pdf: PdfDocument, pnos: list[int]) -> list[tuple[int, str]]:
    return [(pno, pdf.doc[pno].get_text("text", sort=True).strip()) for pno in pnos]


def save(pdf: PdfDocument, name: str, args: dict, path: str | os.PathLike) -> tuple[str, str]:
    """Write the file of a saving tool. (result for the model, note for the person)
    ValueError when it cannot be done; Nothing, a kind of it, when there is nothing to save."""
    path = Path(path)
    pnos = page_list(pdf, args.get("pages", ""))
    where = _numbers(pnos)
    if name == SAVE_TABLES:
        made = save_tables(pdf, args.get("pages", ""), path)
        if not made:
            raise Nothing("no table was found on these pages, so no file was written")
        return f"saved {_s(made, 'table')}, one on each sheet, as: {path}", f"표 {made}개를 저장했습니다: {path.name}"
    if name == EXTRACT:
        if not args.get("pages", "").strip():
            raise ValueError("pages must say which pages to save")
        pdf.extract_pages(pnos, str(path))
        return (f"saved page {where} as a new PDF of {_s(len(pnos), 'page')}: {path}",
                f"{where}쪽을 새 PDF로 저장했습니다: {path.name}")
    if name == SAVE_TEXT:
        texts = [(pno, text) for pno, text in _page_texts(pdf, pnos) if text]
        if not texts:
            raise Nothing("these pages hold no text (they may be scanned pictures), so no file was written")
        if args.get("format") == "md" or (not args.get("format") and path.suffix.lower() == ".md"):
            body = "\n\n".join(f"## {pno + 1}쪽\n\n{text}" for pno, text in texts)
        else:
            body = "\n\n".join(f"[{pno + 1}쪽]\n{text}" for pno, text in texts)
        path.write_text(body + "\n", encoding="utf-8")
        return (f"saved the text of page {_numbers(pno for pno, _ in texts)} as: {path}",
                f"{where}쪽의 글을 저장했습니다: {path.name}")
    if name == SAVE_PICTURES:
        if len(pnos) > MAX_PICTURES:
            raise ValueError(f"too many pages at once: save at most {MAX_PICTURES} pages as pictures in one go")
        made = []
        for pno in pnos:  # never over a picture that is there already
            made.append(free_name(path.with_name(f"{path.stem}-{pno + 1}.png")))
            pdf.export_page_image(pno, str(made[-1]))
        names = ", ".join(p.name for p in made[:20]) + (" ..." if len(made) > 20 else "")
        return (f"saved {_s(len(made), 'picture')} of page {where} in {path.parent}: {names}",
                f"{where}쪽을 그림 {len(made)}개로 저장했습니다: {made[0].name}" + (" 등" if len(made) > 1 else ""))
    raise ValueError(f"not a saving tool: {name}")


def free_name(path: Path) -> Path:
    """The path, or the first one like it with a number that is not taken yet."""
    out, n = path, 2
    while out.exists():
        out = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return out
