"""JunPDF for the Claude apps: the document tools of docwork as a local MCP server.

Run as ``python -m pdf_editor.mcp_server``. It speaks JSON-RPC 2.0 over stdin and stdout, one object
on each line, and works on files by their path: the window of the program need not be open.
Nothing but answers may go to stdout, so everything else that is printed is sent to stderr."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

from . import docwork
from .document import PdfDocument

NAME = "junpdf"
VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18")  # of the protocol, oldest first
KEEP = 4  # documents held open at once
MAX_PICTURE = 900_000  # bytes; a larger PNG is sent as JPEG, as the apps refuse answers over about 1 MB
OPEN_DOCUMENTS, SHOW = "open_documents", "show_in_junpdf"

INSTRUCTIONS = (
    "JunPDF (준PDF) reads and changes PDF files on this computer. Give every tool the absolute path of the "
    "PDF as `file`. Pages are counted from 1. Start with read_pages, which also tells the number of pages; "
    "use view_page for scanned pages and for anything that must be seen. No tool ever touches the original "
    "file: tools that change something (replace_text, highlight_text, add_note, redact_text, fill_form, "
    "set_outline, delete_pages, rotate_pages, move_page, add_text_page, set_document_info) write a changed "
    "copy beside it as '<name> (수정).pdf' and tell its path; to make several changes one after the other, "
    "give the path of that copy to the next tool. Tools that save something (save_tables, extract_pages, "
    "save_text, save_page_images) write new files beside the PDF and tell their paths. open_documents tells "
    "which files the person has open in the JunPDF window, for when they say 'this PDF'.")

_FILE = {"type": "string", "description": r"Absolute path of a PDF file on this computer, such as C:\Users\me\Documents\report.pdf."}
_PASSWORD = {"type": "string", "description": "Password of the PDF. Only for a protected file; ask the person for it."}

# what the tools do here differs from the panel inside the program, where the person is asked first and
# chooses the place of a file: here a copy is written, so the last sentence of each is told anew
_COPY = (" The original file is never changed: the result is saved beside it as '<name> (수정).pdf', and the "
         "answer tells what was done and the path of the new file. To go on changing, give that path as `file`.")
_BESIDE = " The file is written beside the PDF as '{}', never over a file that is there, and the answer tells its path."
_ABOUT = {
    docwork.REPLACE: (
        "Change words in a PDF: every place where `find` stands gets `replace`, keeping font, size and "
        "position. Use it to correct a date, a name, a figure or a typo. `find` must be the exact text as "
        "read from the document, short enough to stand in one paragraph. The original file is never "
        "changed: the result is saved beside it as '<name> (수정).pdf', and the answer tells how many "
        "places were changed, on which pages, and the path of the new file. Nothing found writes no file."),
    docwork.SAVE_TABLES: (
        "Save the tables of the given pages of a PDF as an Excel file, one sheet for each table. The file "
        "is written beside the PDF as '<name> 표.xlsx', never over a file that is there, and the answer tells "
        "its path. Use it when the person wants the tables in Excel; to only read a table, use get_tables."),
    docwork.SAVE_PICTURES: (
        "Save the given pages of a PDF as PNG pictures, one file for each page. The files are written beside "
        "the PDF as '<name> 쪽-<page>.png', never over a file that is there, and the answer tells their names. "
        "To only look at a page yourself, use view_page."),
}


def _about(tool: dict) -> str:
    """What a tool does, as it is true here."""
    name, said = tool["name"], tool["description"]
    if name in _ABOUT:
        return _ABOUT[name]
    if name in docwork.SAVING:
        offered = docwork.SAVING[name][0].format(stem="<name>")
        return said.replace(docwork.WHERE_SAVED, _BESIDE.format(offered))
    return said.replace(docwork.ASK_FIRST, _COPY)


class Failure(Exception):
    """What went wrong, in words for the model."""


def _schema(tool: dict) -> dict:
    inner = tool["input_schema"]
    return {"type": "object", "properties": {"file": _FILE, **inner["properties"], "password": _PASSWORD},
            "required": ["file", *inner["required"]], "additionalProperties": False}


def tools() -> list[dict]:
    """The tools as MCP lists them."""
    out = []
    for t in docwork.TOOLS:
        reads = t["name"] in docwork.READING  # the others write a new file, never over one that is there
        out.append({"name": t["name"], "description": _about(t),
                    "inputSchema": _schema(t),
                    "annotations": {"readOnlyHint": reads, "destructiveHint": False, "openWorldHint": False}})
    out.append({
        "name": OPEN_DOCUMENTS,
        "description": "List the PDF files the person has open in the JunPDF window now: path, page shown, "
                       "number of pages, which one is in front, and whether it has changes not saved yet. "
                       "Use it to learn which file 'this PDF' or 'the open document' means, then give its "
                       "path to the other tools. The other tools read the file on disk, so changes not "
                       "saved in the window are not seen by them.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False}})
    out.append({
        "name": SHOW,
        "description": "Open a PDF file in the JunPDF window so the person can see it, for instance the "
                       "changed copy that another tool wrote. Starts JunPDF if it is not running.",
        "inputSchema": {"type": "object",
                        "properties": {"file": _FILE,
                                       "page": {"type": "integer", "description": "Page the person should look at, counted from 1."}},
                        "required": ["file"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False}})
    return out


# ---------------------------------------------------------------------- documents
def _path(args: dict) -> Path:
    file = args.get("file")
    if not isinstance(file, str) or not file.strip():
        raise Failure("missing: file (the absolute path of a PDF)")
    path = Path(file.strip().strip('"'))
    if not path.is_absolute():
        raise Failure(f"file must be an absolute path such as C:\\folder\\name.pdf, not: {file}")
    if path.suffix.lower() != ".pdf":
        raise Failure(f"not a PDF file: {path.name} (only .pdf files can be used)")
    if not path.is_file():
        raise Failure(f"no such file: {path} (check the path with the person)")
    return path


def _password(args: dict) -> str | None:
    password = args.get("password")
    if password is not None and not isinstance(password, str):
        raise Failure("password must be string")
    return password or None


def _open(path: Path, password: str | None) -> PdfDocument:
    try:
        locked = PdfDocument.needs_password(path)
    except Exception as ex:
        raise Failure(f"cannot open {path.name}: it is damaged or not a PDF ({ex})") from None
    if locked and not password:
        raise Failure(f"{path.name} needs a password: ask the person for it and give it as `password`")
    pdf = PdfDocument()
    try:
        pdf.open(path, password if locked else None)  # a password a file does not need would be saved into copies
    except PermissionError:
        raise Failure(f"wrong password for {path.name}") from None
    except Exception as ex:
        raise Failure(f"cannot open {path.name}: {ex}") from None
    if pdf.locked and password:
        pdf.unlock(password)
    return pdf


class Shelf:
    """Documents kept open between calls, each as long as its file stays as it was."""

    def __init__(self, keep: int = KEEP):
        self.keep = keep
        self.held: dict[str, tuple] = {}  # path -> (stamp, password, document, about)

    def get(self, path: Path, password: str | None) -> tuple[PdfDocument, str]:
        key = os.path.normcase(str(path))
        st = path.stat()
        stamp = (st.st_mtime_ns, st.st_size)
        had = self.held.pop(key, None)
        if had and had[:2] == (stamp, password):
            self.held[key] = had  # the newest stand last
            return had[2], had[3]
        if had:
            had[2].close()
        pdf = _open(path, password)
        self.held[key] = (stamp, password, pdf, docwork.about(pdf))
        while len(self.held) > self.keep:
            self.held.pop(next(iter(self.held)))[2].close()
        return pdf, self.held[key][3]

    def close(self) -> None:
        for had in self.held.values():
            had[2].close()
        self.held.clear()


shelf = Shelf()


# ---------------------------------------------------------------------- tools
def _text(text: str) -> list[dict]:
    return [{"type": "text", "text": text}]


def _picture(png: bytes) -> dict:
    data, kind = png, "image/png"
    if len(png) > MAX_PICTURE:
        import pymupdf
        pix = pymupdf.Pixmap(png)
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)
        data, kind = pix.tobytes("jpeg", jpg_quality=80), "image/jpeg"
    return {"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": kind}


def _numbers(pages: list[int]) -> str:
    return ", ".join(map(str, sorted(set(pages))))


def _replace(path: Path, password: str | None, find: str, new: str) -> str:
    if not find.strip():
        raise Failure("find must not be empty")
    if not docwork.count(shelf.get(path, password)[0], find):
        return (f'not found: "{find}" does not stand in {path.name}. Nothing was changed and no file was '
                "written. Read the page again and give the text exactly as it stands there.")
    pdf = _open(path, password)  # a copy of our own: the one on the shelf stays as the file is
    try:
        if pdf.locked:
            raise Failure(f"{path.name} does not allow changes without its owner password: ask the person "
                          "for it and give it as `password`")
        found = docwork.count(pdf, find)
        done = docwork.replace(pdf, find, new)
        if not done:
            return (f'"{find}" was found on page {_numbers(found)} but could not be changed there (text in '
                    "a picture or a form cannot be changed). No file was written.")
        target = docwork.free_name(path.with_name(f"{path.stem} (수정).pdf"))
        signed = pdf.signed
        pdf.save(target)
    finally:
        pdf.close()
    lines = [f"changed {done} place{'s' if done != 1 else ''} on page {_numbers(found)}",
             f"saved as: {target}", f"the original was not changed: {path}"]
    if done < len(found):
        lines.insert(1, f"{len(found) - done} of {len(found)} places could not be changed; find them again in the new file")
    if signed:
        lines.append("note: the original carries a digital signature, which the changed copy no longer has")
    return "\n".join(lines)


def _change(path: Path, password: str | None, name: str, asked: dict) -> str:
    """Do a changing tool on a copy of our own and save that beside the file."""
    pdf = _open(path, password)  # the one on the shelf stays as the file is
    try:
        if pdf.locked:
            raise Failure(f"{path.name} does not allow changes without its owner password: ask the person "
                          "for it and give it as `password`")
        signed = pdf.signed
        said, _ = docwork.change(pdf, name, asked)  # ValueError tells why not; then no file is written
        target = docwork.free_name(path.with_name(f"{path.stem} (수정).pdf"))
        pdf.save(target)
    finally:
        pdf.close()
    lines = [said, f"saved as: {target}", f"the original was not changed: {path}"]
    if signed:
        lines.append("note: the original carries a digital signature, which the changed copy no longer has")
    return "\n".join(lines)


def _save(path: Path, password: str | None, name: str, asked: dict) -> str:
    """Write what a saving tool makes beside the file."""
    pdf, _ = shelf.get(path, password)
    target = docwork.free_name(path.with_name(docwork.save_name(name, asked, path.stem)))
    try:
        return docwork.save(pdf, name, asked, target)[0]
    except docwork.Nothing as ex:  # not a mistake of the one who asked
        return str(ex)


def _open_documents() -> str:
    from . import single
    found = single.open_documents()
    if found is None:
        return ("JunPDF is not running, so no document is open in it. Ask the person for the path of the "
                "file, or open one for them with show_in_junpdf.")
    if not found:
        return "JunPDF is running, but no document is open in it."
    lines = [f"{len(found)} open in JunPDF:"]
    for d in found:
        where = d.get("path") or f"{d.get('name')} (not saved yet: there is no file to read)"
        marks = [f"page {d.get('page')} of {d.get('pages')}"]
        if d.get("current"):
            marks.append("in front")
        if d.get("modified"):
            marks.append("has changes not saved yet")
        lines.append(f"- {where} | " + ", ".join(marks))
    lines.append("The tools read the file as it is on disk: changes not saved in the window are not in it. "
                 "Ask the person to save first if that matters.")
    return "\n".join(lines)


def start_window(file: Path) -> None:
    """Start JunPDF with the file, as a program of its own that stays when this one ends."""
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([sys.executable, "-P", "-m", "pdf_editor", str(file)], creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _show(args: dict) -> str:
    from . import single
    path, page = _path(args), args.get("page")
    if page is not None and (isinstance(page, bool) or not isinstance(page, int) or page < 1):
        raise Failure("page must be a whole number from 1")
    if single.hand_over([str(path)]):
        said = f"opened in the JunPDF window: {path}"
    else:
        start_window(path)
        said = f"JunPDF was not running; it is starting now with: {path}"
    if page is not None:  # the window takes only files so far
        said += f"\nJunPDF cannot be sent to a page from here: tell the person to look at page {page}."
    return said


def call(name: str, args) -> list[dict]:
    """Run a tool. The answer as MCP content; Failure or ValueError tell what is wrong."""
    if not isinstance(args, dict):
        raise Failure("the arguments must be an object")
    if name == OPEN_DOCUMENTS:
        return _text(_open_documents())
    if name == SHOW:
        return _text(_show(args))
    asked = docwork.check(name, args)
    path, password = _path(args), _password(args)
    if name == docwork.REPLACE:  # tells more than the others when only some places could be changed
        return _text(_replace(path, password, asked["find"], asked["replace"]))
    if name in docwork.CHANGING:
        return _text(_change(path, password, name, asked))
    if name in docwork.SAVING:
        return _text(_save(path, password, name, asked))
    pdf, about = shelf.get(path, password)
    found = docwork.run(pdf, name, asked)
    if isinstance(found, bytes):
        return [_picture(found), *_text(f"page {asked['page']} of {pdf.page_count} of {path.name}")]
    return _text(f"{about}\n\n{found}" if name == docwork.READ else found)


# ---------------------------------------------------------------------- protocol
def _version() -> str:
    try:
        from importlib.metadata import version
        return version("pdf-editor")
    except Exception:
        return "0"


def _error(code: int, text: str) -> dict:
    return {"error": {"code": code, "message": text}}


def _answer(method: str, params: dict) -> dict:
    if method == "initialize":
        wanted = params.get("protocolVersion")
        return {"result": {"protocolVersion": wanted if wanted in VERSIONS else VERSIONS[-1],
                           "capabilities": {"tools": {}},
                           "serverInfo": {"name": NAME, "title": "준PDF", "version": _version()},
                           "instructions": INSTRUCTIONS}}
    if method == "ping":
        return {"result": {}}
    if method == "tools/list":
        return {"result": {"tools": tools()}}
    if method == "tools/call":
        name = params.get("name")
        if name not in {t["name"] for t in tools()}:
            return _error(-32602, f"unknown tool: {name}")
        try:
            return {"result": {"content": call(name, params.get("arguments") or {}), "isError": False}}
        except (Failure, ValueError) as ex:
            said = str(ex)
        except Exception as ex:  # a tool that fails must not end the server
            said = f"{name} failed: {type(ex).__name__}: {ex}"
        return {"result": {"content": _text(said), "isError": True}}
    return _error(-32601, f"method not found: {method}")


def handle(message) -> dict | list | None:
    """The answer to one message, or None when it wants none."""
    if isinstance(message, list):  # a batch, allowed by the 2025-03-26 protocol
        answers = [a for a in map(handle, message) if a is not None]
        return answers or (None if message else {"jsonrpc": "2.0", "id": None, **_error(-32600, "empty batch")})
    if not isinstance(message, dict):
        return {"jsonrpc": "2.0", "id": None, **_error(-32600, "the request must be an object")}
    method = message.get("method")
    if not isinstance(method, str):
        if "result" in message or "error" in message:
            return None  # an answer to something we never asked
        return {"jsonrpc": "2.0", "id": message.get("id"), **_error(-32600, "the request has no method")}
    if "id" not in message:
        return None  # a notification
    params = message.get("params")
    try:
        answer = _answer(method, params if isinstance(params, dict) else {})
    except Exception as ex:
        answer = _error(-32603, f"{type(ex).__name__}: {ex}")
    return {"jsonrpc": "2.0", "id": message["id"], **answer}


def serve(lines, out) -> None:
    """Answer the requests read as lines of bytes until there are no more."""
    for line in lines:
        line = line.strip().removeprefix(b"\xef\xbb\xbf")
        if not line:
            continue
        try:
            message = json.loads(line.decode("utf-8"))
        except ValueError as ex:
            answer = {"jsonrpc": "2.0", "id": None, **_error(-32700, f"not JSON: {ex}")}
        else:
            answer = handle(message)
        if answer is not None:
            out.write(json.dumps(answer, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")
            out.flush()


def _pipes():
    """Stdin and stdout as bytes, for us alone: whatever else prints goes to stderr from here on."""
    if sys.stdin is None or sys.stdout is None:  # pythonw started without pipes
        return None
    sys.stdout.flush()
    lines = os.fdopen(os.dup(sys.stdin.fileno()), "rb")
    out = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    if os.name == "nt":
        import msvcrt
        msvcrt.setmode(out.fileno(), os.O_BINARY)  # no line ends changed on the way
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
        os.dup2(sys.stderr.fileno(), 1)  # prints of libraries written in C
    except (OSError, ValueError, AttributeError):
        pass
    sys.stdout = sys.stderr
    return lines, out


def main() -> int:
    pipes = _pipes()
    if pipes is None:
        return 1
    try:
        serve(*pipes)
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    finally:
        shelf.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
