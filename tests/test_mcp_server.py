"""The server for the Claude apps answers over pipes, and the apps are told where it is."""

import base64
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pymupdf
import pytest

from pdf_editor import claude_link, docwork, mcp_server, single

FONT = r"C:\Windows\Fonts\malgun.ttf"
pytestmark = pytest.mark.skipif(not os.path.exists(FONT), reason="needs Malgun Gothic")
ROWS = [["품목", "수량", "금액"], ["볼트", "10", "5000"], ["너트", "20", "3000"]]
READING = ["read_pages", "find_text", "get_tables", "view_page", "get_outline", "list_notes", "list_form_fields",
           "document_info"]
CHANGING = ["replace_text", "highlight_text", "add_note", "redact_text", "fill_form", "set_outline", "delete_pages",
            "rotate_pages", "move_page", "add_text_page", "set_document_info"]
SAVING = ["save_tables", "extract_pages", "save_text", "save_page_images"]


def make_pdf(path: Path, password: str | None = None) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    font = pymupdf.Font(fontfile=FONT)
    tw = pymupdf.TextWriter(page.rect)
    tw.append((72, 100), "공사 계약서", font=font, fontsize=16)
    tw.append((72, 140), "계약일: 2024년 3월 1일", font=font, fontsize=11)
    tw.append((72, 170), "Hello JunPDF", font=font, fontsize=11)
    tw.write_text(page)
    page = doc.new_page()
    tw = pymupdf.TextWriter(page.rect)
    for r, row in enumerate(ROWS):
        for c, cell in enumerate(row):
            page.draw_rect(pymupdf.Rect(72 + c * 100, 100 + r * 30, 172 + c * 100, 130 + r * 30), width=0.7)
            tw.append((80 + c * 100, 120 + r * 30), cell, font=font, fontsize=11)
    tw.write_text(page)
    path.parent.mkdir(parents=True, exist_ok=True)
    if password:
        doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw=password)
    else:
        doc.save(path)
    doc.close()
    return path


@pytest.fixture
def pdf(tmp_path):
    yield make_pdf(tmp_path / "문서 폴더" / "계약서.pdf")
    mcp_server.shelf.close()


def ask(method, params=None, id=1):
    return mcp_server.handle({"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}})


def tool(name, **args):
    """(text of the answer, isError, content)"""
    result = ask("tools/call", {"name": name, "arguments": args})["result"]
    return "\n".join(c["text"] for c in result["content"] if c["type"] == "text"), result["isError"], result["content"]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------------- over real pipes
class Client:
    def __init__(self, exe: Path):
        self.p = subprocess.Popen([str(exe), "-P", "-m", "pdf_editor.mcp_server"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.n = 0

    def send(self, raw: bytes) -> dict:
        self.p.stdin.write(raw + b"\n")
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        assert line.endswith(b"\n") and not line.endswith(b"\r\n")
        return json.loads(line.decode("utf-8"))

    def ask(self, method, params=None) -> dict:
        self.n += 1
        msg = {"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}}
        answer = self.send(json.dumps(msg, ensure_ascii=False).encode("utf-8"))
        assert answer["id"] == self.n and answer["jsonrpc"] == "2.0"
        return answer

    def tool(self, name, **args) -> dict:
        return self.ask("tools/call", {"name": name, "arguments": args})["result"]

    def note(self, method):
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}).encode() + b"\n")
        self.p.stdin.flush()

    def end(self) -> tuple[int, bytes]:
        self.p.stdin.close()
        rest = self.p.stdout.read()
        self.p.stderr.read()
        return self.p.wait(20), rest


@pytest.mark.parametrize("exe", ["python.exe", "pythonw.exe"])
def test_round_trip_over_pipes(exe, pdf):
    exe = Path(sys.executable).with_name(exe)
    if not exe.exists():
        pytest.skip(f"no {exe.name}")
    c = Client(exe)
    try:
        first = c.ask("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                     "clientInfo": {"name": "test", "version": "1"}})["result"]
        assert first["protocolVersion"] == "2025-03-26" and first["capabilities"] == {"tools": {}}
        assert first["serverInfo"]["name"] == "junpdf" and first["serverInfo"]["version"] and first["instructions"]
        c.note("notifications/initialized")  # no answer: the next line read belongs to the ping
        assert c.ask("ping")["result"] == {}
        names = [t["name"] for t in c.ask("tools/list")["result"]["tools"]]
        assert names == READING + CHANGING + SAVING + ["open_documents", "show_in_junpdf"]

        read = c.tool("read_pages", file=str(pdf), pages="1")
        assert not read["isError"] and "계약일: 2024년 3월 1일" in read["content"][0]["text"]
        seen = c.tool("view_page", file=str(pdf), page=1)["content"][0]
        assert seen["type"] == "image" and seen["mimeType"] == "image/png"
        assert base64.b64decode(seen["data"]).startswith(b"\x89PNG")

        before = digest(pdf)
        done = c.tool("replace_text", file=str(pdf), find="2024년", replace="2025년")
        copy = pdf.with_name("계약서 (수정).pdf")
        assert not done["isError"] and str(copy) in done["content"][0]["text"]
        assert digest(pdf) == before and copy.exists()
        assert "2025년 3월 1일" in c.tool("read_pages", file=str(copy))["content"][0]["text"]

        marked = c.tool("highlight_text", file=str(copy), text="계약일", note="확인")  # on with the copy
        second = copy.with_name("계약서 (수정) (수정).pdf")
        assert not marked["isError"] and str(second) in marked["content"][0]["text"] and second.exists()
        assert 'Highlight on "계약일": 확인' in c.tool("list_notes", file=str(second))["content"][0]["text"]

        missing = c.tool("read_pages", file=str(pdf.with_name("없는 파일.pdf")))
        assert missing["isError"] and "no such file" in missing["content"][0]["text"]
        assert c.ask("resources/list")["error"]["code"] == -32601
        assert c.send(b"this is not json")["error"]["code"] == -32700
        assert c.ask("ping")["result"] == {}  # still alive
    finally:
        code, rest = c.end()
    assert code == 0 and rest == b""


# ---------------------------------------------------------------------- the protocol
def test_initialize_settles_the_version():
    assert ask("initialize", {"protocolVersion": "2024-11-05"})["result"]["protocolVersion"] == "2024-11-05"
    assert ask("initialize", {"protocolVersion": "2099-01-01"})["result"]["protocolVersion"] == "2025-06-18"
    assert ask("initialize")["result"]["protocolVersion"] == "2025-06-18"


def test_notifications_get_no_answer():
    assert mcp_server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert mcp_server.handle({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}}) is None
    assert mcp_server.handle({"jsonrpc": "2.0", "id": 5, "result": {}}) is None
    assert mcp_server.handle(7)["error"]["code"] == -32600
    both = mcp_server.handle([{"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"jsonrpc": "2.0", "method": "x"}])
    assert both == [{"jsonrpc": "2.0", "id": 1, "result": {}}]


def test_tools_are_listed_with_file_and_password():
    listed = {t["name"]: t for t in ask("tools/list")["result"]["tools"]}
    assert set(READING) == docwork.READING and set(CHANGING) == docwork.CHANGING
    assert set(SAVING) == set(docwork.SAVING)
    for name in READING + CHANGING + SAVING:
        schema, said = listed[name]["inputSchema"], listed[name]["description"]
        assert schema["required"][0] == "file" and "password" in schema["properties"]
        assert "password" not in schema["required"] and len(said) > 40
        assert listed[name]["annotations"]["readOnlyHint"] is (name in READING)
        assert listed[name]["annotations"]["destructiveHint"] is False
        # nobody is asked first here and no place is chosen: a copy or a new file is written and told
        assert "decides" not in said and "chooses" not in said
        if name in CHANGING:
            assert "original file is never changed" in said and "(수정).pdf" in said, name
        if name in SAVING:
            assert "beside the PDF as '<name> " in said and "never over" in said, name
    assert "'<name> 발췌.pdf'" in listed["extract_pages"]["description"]
    assert listed["rotate_pages"]["inputSchema"]["properties"]["degrees"]["enum"] == [90, 180, 270]
    assert listed["rotate_pages"]["inputSchema"]["required"] == ["file", "degrees"]
    assert listed["find_text"]["inputSchema"]["required"] == ["file", "text"]
    assert listed["show_in_junpdf"]["inputSchema"]["required"] == ["file"]
    assert listed["open_documents"]["inputSchema"]["properties"] == {}
    assert ask("tools/call", {"name": "delete_everything", "arguments": {}})["error"]["code"] == -32602


# ---------------------------------------------------------------------- the tools
def test_reading_tools(pdf):
    text, error, _ = tool("read_pages", file=str(pdf))
    assert not error and "pages: 2" in text and "[1쪽]" in text and "공사 계약서" in text and "[2쪽]" in text
    text, error, _ = tool("find_text", file=str(pdf), text="hello junpdf")
    assert not error and "1 places" in text and "[1쪽]" in text
    text, error, _ = tool("get_tables", file=str(pdf), page=2)
    assert not error and "볼트 | 10 | 5000" in text
    text, error, content = tool("view_page", file=str(pdf), page=2)
    assert not error and content[0]["type"] == "image" and "page 2 of 2" in text


def test_a_large_picture_is_sent_smaller(monkeypatch):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 400, 400))
    pix.set_rect(pix.irect, (200, 30, 30))
    png = pix.tobytes("png")
    assert mcp_server._picture(png)["mimeType"] == "image/png"
    monkeypatch.setattr(mcp_server, "MAX_PICTURE", 10)
    small = mcp_server._picture(png)
    assert small["mimeType"] == "image/jpeg" and base64.b64decode(small["data"]).startswith(b"\xff\xd8")


def test_replace_writes_a_copy_and_leaves_the_original(pdf):
    before = digest(pdf)
    text, error, _ = tool("replace_text", file=str(pdf), find="Hello JunPDF", replace="안녕하세요")
    copy = pdf.with_name("계약서 (수정).pdf")
    assert not error and "changed 1 place on page 1" in text and str(copy) in text
    assert digest(pdf) == before
    with pymupdf.open(copy) as d:
        assert "안녕하세요" in d[0].get_text() and "Hello" not in d[0].get_text()
    assert "Hello JunPDF" in tool("read_pages", file=str(pdf))[0]  # the one kept open was not changed either

    text, error, _ = tool("replace_text", file=str(pdf), find="Hello JunPDF", replace="Hi")
    second = pdf.with_name("계약서 (수정) (2).pdf")
    assert not error and str(second) in text and second.exists()
    with pymupdf.open(copy) as d:
        assert "안녕하세요" in d[0].get_text()  # never written over


def test_replace_of_nothing_writes_nothing(pdf):
    before = sorted(p.name for p in pdf.parent.iterdir())
    text, error, _ = tool("replace_text", file=str(pdf), find="없는 말", replace="x")
    assert not error and text.startswith("not found")
    assert sorted(p.name for p in pdf.parent.iterdir()) == before
    assert tool("replace_text", file=str(pdf), find="Hello")[1]  # replace is missing


def test_save_tables(pdf):
    from openpyxl import load_workbook
    text, error, _ = tool("save_tables", file=str(pdf), pages="2")
    book = pdf.with_name("계약서 표.xlsx")
    assert not error and "saved 1 table" in text and str(book) in text
    rows = [[str(c) for c in row] for row in load_workbook(book).worksheets[0].iter_rows(values_only=True)]
    assert rows == ROWS
    assert str(pdf.with_name("계약서 표 (2).xlsx")) in tool("save_tables", file=str(pdf))[0]
    text, error, _ = tool("save_tables", file=str(pdf), pages="1")
    assert not error and "no table" in text and not pdf.with_name("계약서 표 (3).xlsx").exists()


def field(page, name, kind, rect, **more):
    w = pymupdf.Widget()
    w.field_name, w.field_type, w.rect = name, kind, pymupdf.Rect(rect)
    for key, value in more.items():
        setattr(w, key, value)
    page.add_widget(w)


def copy_of(path: Path, text: str) -> Path:
    """The changed copy an answer tells of; the answer must name it and the original."""
    made = text.split("saved as: ")[1].splitlines()[0]
    assert f"the original was not changed: {path}" in text
    return Path(made)


def test_more_is_read(pdf):
    with pymupdf.open(pdf) as d:
        d.set_toc([[1, "계약", 1], [2, "품목", 2]])
        d.set_metadata({"title": "공사 계약서"})
        field(d[0], "성명", pymupdf.PDF_WIDGET_TYPE_TEXT, (72, 300, 272, 320), field_value="홍길동")
        d[0].add_text_annot((300, 100), "날짜 확인").update()
        d.saveIncr()
    text, error, _ = tool("get_outline", file=str(pdf))
    assert not error and text == "2 bookmarks\n계약 - page 1\n  품목 - page 2"
    text, error, _ = tool("list_notes", file=str(pdf), pages="1")
    assert not error and text == "1 note or mark\n[1쪽] Note: 날짜 확인"
    text, error, _ = tool("list_form_fields", file=str(pdf))
    assert not error and text == '1 form field\n"성명" (text, page 1): 홍길동'
    text, error, _ = tool("document_info", file=str(pdf))
    assert not error and "title: 공사 계약서" in text and "pages: 2" in text and "210 x 297 mm" in text
    assert "bookmarks: 2, notes and marks: 1, form fields: 1" in text


def test_changes_go_into_a_copy_and_can_follow_one_another(pdf):
    before = digest(pdf)
    text, error, _ = tool("highlight_text", file=str(pdf), text="계약일", note="날짜 확인", color="pink")
    first = copy_of(pdf, text)
    assert not error and "highlighted 1 place on page 1 with the note" in text
    assert first == pdf.with_name("계약서 (수정).pdf")

    steps = [("add_note", {"page": 2, "text": "수량을 다시 세어 주세요", "near": "볼트"}, "added a note on page 2"),
             ("redact_text", {"text": "Hello JunPDF"}, "removed 1 place on page 1 for good"),
             ("set_outline", {"items": [{"title": "계약", "page": 1}, {"title": "품목", "page": 2, "level": 2}]},
              "now has 2 bookmarks"),
             ("set_document_info", {"title": "공사 계약서", "author": "한빛"}, "set title, author"),
             ("add_text_page", {"after": 2, "text": "요약: 볼트 10개, 너트 20개."}, "added 1 new page with the text: page 3"),
             ("rotate_pages", {"pages": "2", "degrees": 90}, "turned page 2 clockwise by 90 degrees"),
             ("move_page", {"page": 3, "to": 1}, "moved page 3: it is page 1 now"),
             ("delete_pages", {"pages": "3"}, "deleted page 3; the document now has 2 pages")]
    last = first
    for name, args, word in steps:
        text, error, _ = tool(name, file=str(last), **args)
        assert not error and word in text, text
        made = copy_of(last, text)
        assert made.name == last.stem + " (수정).pdf" and made.exists()
        last = made
    assert digest(pdf) == before and "Hello JunPDF" in tool("read_pages", file=str(pdf))[0]
    with pymupdf.open(first) as d:  # each copy holds what was done up to it, and no more
        assert "Hello JunPDF" in d[0].get_text() and d.page_count == 2 and not d.get_toc()
    with pymupdf.open(last) as d:
        assert d.page_count == 2 and d.get_toc() == [[1, "계약", 2], [2, "품목", -1]]  # the page of the second is gone
        assert d.metadata["title"] == "공사 계약서" and d.metadata["author"] == "한빛"
        assert d[0].get_text().strip() == "요약: 볼트 10개, 너트 20개."
        page = d[1]
        assert "Hello" not in page.get_text() and "공사 계약서" in page.get_text()
        assert [(a.type[1], a.info["content"]) for a in page.annots()] == [("Highlight", "날짜 확인")]
    text, error, _ = tool("list_notes", file=str(last))
    assert not error and text == '1 note or mark\n[2쪽] Highlight on "계약일": 날짜 확인'  # the note left with page 3


def test_a_form_is_filled_in_a_copy(pdf):
    with pymupdf.open(pdf) as d:
        field(d[0], "성명", pymupdf.PDF_WIDGET_TYPE_TEXT, (72, 300, 272, 320))
        field(d[0], "동의", pymupdf.PDF_WIDGET_TYPE_CHECKBOX, (72, 330, 86, 344), field_value=False)
        d.saveIncr()
    before = digest(pdf)
    text, error, _ = tool("fill_form", file=str(pdf), fields={"성명": "홍길동", "동의": True})
    assert not error and "filled 2 form fields: 성명, 동의" in text
    with pymupdf.open(copy_of(pdf, text)) as d:
        assert {w.field_name: w.field_value for w in d[0].widgets()} == {"성명": "홍길동", "동의": "Yes"}
    assert digest(pdf) == before and '"성명" (text, page 1): (empty)' in tool("list_form_fields", file=str(pdf))[0]


def test_a_change_that_cannot_be_made_writes_nothing(pdf):
    before, names = digest(pdf), sorted(p.name for p in pdf.parent.iterdir())
    for name, args, word in (("highlight_text", {"text": "없는 말"}, "not found"),
                             ("redact_text", {"text": "없는 말"}, "not found"),
                             ("add_note", {"page": 5, "text": "x"}, "pages 1 to 2"),
                             ("fill_form", {"fields": {"성명": "x"}}, "no form fields"),
                             ("fill_form", {"fields": "성명"}, "fields must be object"),
                             ("set_outline", {"items": [{"title": "a", "page": 9}]}, "pages 1 to 2"),
                             ("delete_pages", {"pages": "1-2"}, "every page"),
                             ("rotate_pages", {"degrees": 45}, "one of: 90, 180, 270"),
                             ("move_page", {"page": 1, "to": 1}, "already"),
                             ("add_text_page", {"after": 3, "text": "x"}, "from 0"),
                             ("set_document_info", {}, "at least one")):
        text, error, _ = tool(name, file=str(pdf), **args)
        assert error and word in text, (name, text)
    assert digest(pdf) == before and sorted(p.name for p in pdf.parent.iterdir()) == names


def test_pages_text_and_pictures_are_saved_beside_the_file(pdf):
    before = digest(pdf)
    text, error, _ = tool("extract_pages", file=str(pdf), pages="2")
    part = pdf.with_name("계약서 발췌.pdf")
    assert not error and f"saved page 2 as a new PDF of 1 page: {part}" in text
    with pymupdf.open(part) as d:
        assert d.page_count == 1 and "볼트" in d[0].get_text()
    assert str(pdf.with_name("계약서 발췌 (2).pdf")) in tool("extract_pages", file=str(pdf), pages="1")[0]
    assert tool("extract_pages", file=str(pdf))[1]  # which pages must be said

    text, error, _ = tool("save_text", file=str(pdf))
    plain = pdf.with_name("계약서 글.txt")
    assert not error and str(plain) in text and plain.read_text("utf-8").startswith("[1쪽]\n공사 계약서")
    text, error, _ = tool("save_text", file=str(pdf), pages="1", format="md")
    marked = pdf.with_name("계약서 글.md")
    assert not error and str(marked) in text and marked.read_text("utf-8").startswith("## 1쪽\n\n공사 계약서")
    assert tool("save_text", file=str(pdf), format="docx")[1]

    text, error, _ = tool("save_page_images", file=str(pdf))
    assert not error and "saved 2 pictures of page 1, 2" in text and "계약서 쪽-1.png, 계약서 쪽-2.png" in text
    assert str(pdf.parent) in text
    assert all(pdf.with_name(f"계약서 쪽-{n}.png").read_bytes().startswith(b"\x89PNG") for n in (1, 2))
    text, error, _ = tool("save_page_images", file=str(pdf), pages="2")
    assert not error and "계약서 쪽-2 (2).png" in text
    assert digest(pdf) == before


def test_nothing_to_save_is_told_without_a_file(pdf):
    with pymupdf.open(pdf) as d:
        d.new_page()
        d.saveIncr()
    names = sorted(p.name for p in pdf.parent.iterdir())
    text, error, _ = tool("save_text", file=str(pdf), pages="3")
    assert not error and "no text" in text and "no file was written" in text
    assert sorted(p.name for p in pdf.parent.iterdir()) == names


def test_errors_are_answers(pdf, tmp_path):
    def wrong(name, **args):
        text, error, _ = tool(name, **args)
        assert error, text
        for value in args.values():  # what was given may be said again; the rest is English
            text = text.replace(str(value), "").replace(Path(str(value)).name, "")
        assert text.isascii(), text
        return text

    assert "no such file" in wrong("read_pages", file=str(tmp_path / "없는.pdf"))
    assert "absolute" in wrong("read_pages", file="계약서.pdf")
    note = tmp_path / "note.txt"
    note.write_text("x")
    assert "not a PDF" in wrong("read_pages", file=str(note))
    assert "missing: file" in wrong("read_pages")
    assert "pages 1 to 2" in wrong("view_page", file=str(pdf), page=3)
    assert "pages 1 to 2" in wrong("get_tables", file=str(pdf), page=0)
    assert "pages 1 to 2" in wrong("read_pages", file=str(pdf), pages="5-9")
    assert "pages 1 to 2" in wrong("save_tables", file=str(pdf), pages="x")
    assert "page must be integer" in wrong("view_page", file=str(pdf), page="1")
    assert "missing: text" in wrong("find_text", file=str(pdf))
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf at all")
    assert "cannot open" in wrong("read_pages", file=str(broken))


def test_password(tmp_path):
    locked = make_pdf(tmp_path / "잠긴 문서.pdf", password="열쇠1234")
    try:
        text, error, _ = tool("read_pages", file=str(locked))
        assert error and "needs a password" in text
        text, error, _ = tool("read_pages", file=str(locked), password="nope")
        assert error and "wrong password" in text
        text, error, _ = tool("read_pages", file=str(locked), password="열쇠1234")
        assert not error and "공사 계약서" in text
        text, error, _ = tool("replace_text", file=str(locked), password="열쇠1234", find="Hello", replace="Bye")
        assert not error, text
        with pymupdf.open(locked.with_name("잠긴 문서 (수정).pdf")) as d:
            assert d.needs_pass and d.authenticate("열쇠1234") and "Bye JunPDF" in d[0].get_text()
        text, error, _ = tool("delete_pages", file=str(locked), password="열쇠1234", pages="2")
        assert not error, text
        with pymupdf.open(locked.with_name("잠긴 문서 (수정) (2).pdf")) as d:  # the copy keeps the password
            assert d.needs_pass and d.authenticate("열쇠1234") and d.page_count == 1
        assert tool("delete_pages", file=str(locked), pages="2")[1]
    finally:
        mcp_server.shelf.close()


def test_a_password_that_is_not_needed_is_not_saved_into_the_copy(pdf):
    text, error, _ = tool("replace_text", file=str(pdf), password="extra", find="Hello", replace="Bye")
    assert not error
    with pymupdf.open(pdf.with_name("계약서 (수정).pdf")) as d:
        assert not d.needs_pass and not d.is_encrypted


def test_documents_are_kept_open_until_the_file_changes(pdf, monkeypatch):
    opened = []
    real = mcp_server._open
    monkeypatch.setattr(mcp_server, "_open", lambda *a: opened.append(a) or real(*a))
    tool("read_pages", file=str(pdf))
    tool("find_text", file=str(pdf), text="Hello")
    tool("view_page", file=str(pdf), page=1)
    assert len(opened) == 1
    first = mcp_server.shelf.get(pdf, None)[0]
    make_pdf(pdf)
    os.utime(pdf, ns=(1, 1))  # surely another time than before
    assert "pages: 2" in tool("read_pages", file=str(pdf))[0]
    assert len(opened) == 2 and (first.doc is None or first.doc.is_closed)
    assert mcp_server.shelf.get(pdf, None)[0] is not first and len(mcp_server.shelf.held) == 1


def test_only_a_few_documents_are_kept(tmp_path):
    shelf = mcp_server.Shelf(keep=2)
    files = [make_pdf(tmp_path / f"{n}.pdf") for n in range(3)]
    docs = [shelf.get(f, None)[0] for f in files]
    assert len(shelf.held) == 2 and (docs[0].doc is None or docs[0].doc.is_closed) and docs[2].page_count == 2
    shelf.close()
    assert not shelf.held


# ---------------------------------------------------------------------- the window (never a real one)
def test_open_documents(monkeypatch, pdf):
    monkeypatch.setattr(single, "open_documents", lambda: None)
    text, error, _ = tool("open_documents")
    assert not error and "not running" in text
    monkeypatch.setattr(single, "open_documents", lambda: [])
    assert "no document is open" in tool("open_documents")[0]
    found = [{"path": str(pdf), "name": "계약서.pdf", "page": 2, "pages": 2, "modified": True, "current": True},
             {"path": None, "name": "새 문서", "page": 1, "pages": 1, "modified": True, "current": False}]
    monkeypatch.setattr(single, "open_documents", lambda: found)
    text, error, _ = tool("open_documents")
    assert not error and str(pdf) in text and "page 2 of 2" in text and "in front" in text
    assert "not saved yet" in text and "새 문서" in text and "on disk" in text


def test_show_in_junpdf(monkeypatch, pdf):
    given, started = [], []
    monkeypatch.setattr(single, "hand_over", lambda files: given.append(files) or True)
    monkeypatch.setattr(mcp_server, "start_window", started.append)
    text, error, _ = tool("show_in_junpdf", file=str(pdf))
    assert not error and "opened" in text and given == [[str(pdf)]] and not started

    monkeypatch.setattr(single, "hand_over", lambda files: False)
    text, error, _ = tool("show_in_junpdf", file=str(pdf), page=2)
    assert not error and "starting" in text and "page 2" in text and started == [pdf]
    assert tool("show_in_junpdf", file=str(pdf.with_name("없음.pdf")))[1] and len(started) == 1
    assert tool("show_in_junpdf", file=str(pdf), page=0)[1] and len(started) == 1


def test_the_window_is_started_with_the_running_program(monkeypatch, pdf):
    calls = []
    monkeypatch.setattr(mcp_server.subprocess, "Popen", lambda cmd, **kw: calls.append((cmd, kw)))
    mcp_server.start_window(pdf)
    assert calls[0][0] == [sys.executable, "-P", "-m", "pdf_editor", str(pdf)]


# ---------------------------------------------------------------------- telling the Claude apps
CMD = (r"C:\Program Files\JunPDF\JunPDF.exe", ["-P", "-m", "pdf_editor.mcp_server"])


def target(path, kind=claude_link.DESKTOP):
    return claude_link.Target(kind, "시험", path, True, False)


def test_command_prefers_the_program_without_a_console(monkeypatch, tmp_path):
    exe, args = claude_link.command()
    assert args == ["-P", "-m", "pdf_editor.mcp_server"] and Path(exe).exists()
    (tmp_path / "python.exe").write_bytes(b"")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python.exe"))
    assert claude_link.command()[0] == str(tmp_path / "python.exe")
    (tmp_path / "pythonw.exe").write_bytes(b"")
    assert claude_link.command()[0] == str(tmp_path / "pythonw.exe")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "JunPDF.exe"))
    assert claude_link.command()[0] == str(tmp_path / "JunPDF.exe")


def test_connect_makes_a_fresh_file(tmp_path):
    path = tmp_path / "새 폴더" / "claude_desktop_config.json"
    assert claude_link.connect(target(path), CMD) is True
    assert json.loads(path.read_text("utf-8")) == {"mcpServers": {"junpdf": {"command": CMD[0], "args": CMD[1]}}}
    assert claude_link.is_connected(path, cmd=CMD) and not path.with_name(path.name + ".bak").exists()
    assert [p.name for p in path.parent.iterdir()] == [path.name]  # no temp file left


def test_connect_keeps_what_else_is_in_the_file(tmp_path):
    path = tmp_path / "claude_desktop_config.json"
    was = {"coworkUserFilesPath": "C:\\Users\\나\\문서", "mcpServers": {"other": {"command": "npx", "args": ["-y", "x"]}},
           "preferences": {"theme": "dark", "n": 1.5, "list": [1, 2]}}
    raw = (json.dumps(was, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    path.write_bytes(raw)
    assert claude_link.connect(target(path), CMD) is True
    now = json.loads(path.read_text("utf-8"))
    assert list(now) == list(was) and now["preferences"] == was["preferences"]
    assert now["mcpServers"] == {"other": was["mcpServers"]["other"], "junpdf": {"command": CMD[0], "args": CMD[1]}}
    backup = path.with_name(path.name + ".bak")
    assert backup.read_bytes() == raw

    stamp = path.stat().st_mtime_ns
    assert claude_link.connect(target(path), CMD) is False  # the same command: nothing to do
    assert path.stat().st_mtime_ns == stamp

    assert claude_link.connect(target(path), ("D:\\new\\JunPDF.exe", CMD[1])) is True  # moved: written anew
    assert json.loads(path.read_text("utf-8"))["mcpServers"]["junpdf"]["command"] == "D:\\new\\JunPDF.exe"
    assert backup.read_bytes() == raw  # the copy stays the first one

    assert claude_link.disconnect(target(path)) is True
    assert path.read_bytes() == raw  # as it was, to the letter
    assert claude_link.disconnect(target(path)) is False


def test_the_look_of_the_file_is_kept(tmp_path):
    path = tmp_path / "c.json"
    path.write_bytes(b'\xef\xbb\xbf{\r\n    "a": 1\r\n}')
    claude_link.connect(target(path), CMD)
    raw = path.read_bytes()
    assert raw.startswith(b'\xef\xbb\xbf{\r\n    "a": 1,\r\n    "mcpServers": {\r\n        "junpdf"') and raw.endswith(b"}")
    assert b"\n" not in raw.replace(b"\r\n", b"")


def test_claude_code_entry(tmp_path):
    path = tmp_path / ".claude.json"
    path.write_text(json.dumps({"numStartups": 3, "projects": {"C:/x": {"mcpServers": {}}}}, indent=2), "utf-8")
    assert claude_link.connect(target(path, claude_link.CODE), CMD)
    now = json.loads(path.read_text("utf-8"))
    assert now["mcpServers"] == {"junpdf": {"type": "stdio", "command": CMD[0], "args": CMD[1]}}
    assert now["numStartups"] == 3 and now["projects"] == {"C:/x": {"mcpServers": {}}}
    assert claude_link.is_connected(path, claude_link.CODE, CMD)


@pytest.mark.parametrize("bad", [b"{ not json", b'["a list"]', b'{"mcpServers": "text"}'])
def test_a_file_that_cannot_be_read_is_left_alone(tmp_path, bad):
    path = tmp_path / "claude_desktop_config.json"
    path.write_bytes(bad)
    with pytest.raises(claude_link.LinkError) as told:
        claude_link.connect(target(path), CMD)
    assert "설정 파일" in str(told.value) and str(path) in str(told.value)
    with pytest.raises(claude_link.LinkError):
        claude_link.disconnect(target(path))
    assert path.read_bytes() == bad and [p.name for p in tmp_path.iterdir()] == [path.name]
    assert claude_link.is_connected(path, cmd=CMD) is False


def test_disconnect_without_a_file_does_nothing(tmp_path):
    path = tmp_path / "nothing" / "claude_desktop_config.json"
    assert claude_link.disconnect(target(path)) is False and not path.parent.exists()


def test_where_the_desktop_app_keeps_its_file(tmp_path):
    local, roaming = tmp_path / "Local", tmp_path / "Roaming"
    env = {"LOCALAPPDATA": str(local), "APPDATA": str(roaming)}
    name = "claude_desktop_config.json"
    assert claude_link.desktop_config(env) == (roaming / "Claude" / name, False)  # nothing installed

    (roaming / "Claude").mkdir(parents=True)
    assert claude_link.desktop_config(env) == (roaming / "Claude" / name, True)  # classic installer

    inside = local / "Packages" / claude_link.PACKAGE / "LocalCache" / "Roaming" / "Claude"
    inside.mkdir(parents=True)
    assert claude_link.desktop_config(env) == (inside / name, True)  # the Store version: the real folder

    (inside / ".user-data-left.claude_pzs8sxrjxfjjc").write_text("{}")
    (roaming / "Claude" / ".user-data-left.claude_pzs8sxrjxfjjc").write_text("{}")
    assert claude_link.desktop_config(env) == (roaming / "Claude" / name, False)  # the data went elsewhere

    data = local / "Claude-Data" / "claude_pzs8sxrjxfjjc"
    data.mkdir(parents=True)
    assert claude_link.desktop_config(env) == (data / name, True)  # newer versions
    (data / name).write_text("{}")
    assert claude_link.desktop_config(env) == (data / name, True)


def test_where_claude_code_keeps_its_file(tmp_path, monkeypatch):
    monkeypatch.setattr(claude_link.shutil, "which", lambda name: None)
    assert claude_link.code_config({}, tmp_path) == (tmp_path / ".claude.json", False)
    (tmp_path / ".claude").mkdir()
    assert claude_link.code_config({}, tmp_path) == (tmp_path / ".claude.json", True)
    other = tmp_path / "설정"
    assert claude_link.code_config({"CLAUDE_CONFIG_DIR": str(other)}, tmp_path)[0] == other / ".claude.json"


def test_targets_tell_how_things_stand(tmp_path, monkeypatch):
    desk, code = tmp_path / "claude_desktop_config.json", tmp_path / ".claude.json"
    monkeypatch.setattr(claude_link, "desktop_config", lambda: (desk, True))
    monkeypatch.setattr(claude_link, "code_config", lambda: (code, False))
    found = claude_link.targets()
    assert [(t.kind, t.name, t.path, t.installed, t.connected) for t in found] == [
        ("desktop", "클로드 앱", desk, True, False), ("code", "클로드 코드", code, False, False)]
    claude_link.connect(found[0])
    assert [t.connected for t in claude_link.targets()] == [True, False]
    claude_link.disconnect(found[0])
    assert [t.connected for t in claude_link.targets()] == [False, False]
