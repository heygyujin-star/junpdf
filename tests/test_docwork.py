"""The tools an assistant has for a document: what they read, what they change, what they save."""

import os

import pymupdf
import pytest
from openpyxl import load_workbook

from pdf_editor import docwork
from pdf_editor.document import PdfDocument

FONT = "C:/Windows/Fonts/malgun.ttf"
pytestmark = pytest.mark.skipif(not os.path.exists(FONT), reason="needs Malgun Gothic")


def field(page, name, kind, rect, **more):
    w = pymupdf.Widget()
    w.field_name, w.field_type, w.rect = name, kind, pymupdf.Rect(rect)
    for key, value in more.items():
        setattr(w, key, value)
    page.add_widget(w)


def make_pdf(path, form: bool = False) -> str:
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((72, 100), "계약자 홍길동은 2025년 3월 1일부터 일한다.", fontname="mg", fontfile=FONT, fontsize=12)
    p.insert_text((72, 130), "Total amount: 1,200,000 won", fontsize=12)
    for x in (72, 172, 272, 372):  # a table of 3 x 2
        p.draw_line((x, 200), (x, 240))
    for y in (200, 220, 240):
        p.draw_line((72, y), (372, y))
    for r, row in enumerate((("name", "count", "price"), ("bolt", "12", "300"))):
        for c, text in enumerate(row):
            p.insert_text((78 + c * 100, 214 + r * 20), text, fontsize=10)
    if form:
        field(p, "성명", pymupdf.PDF_WIDGET_TYPE_TEXT, (72, 300, 272, 320))
        field(p, "동의", pymupdf.PDF_WIDGET_TYPE_CHECKBOX, (72, 330, 86, 344), field_value=False)
        field(p, "지역", pymupdf.PDF_WIDGET_TYPE_COMBOBOX, (72, 360, 272, 380), choice_values=["서울", "청주"],
              field_value="서울")
    p = d.new_page()
    p.insert_text((72, 100), "Second page, signed by 홍길동 in 2025.", fontname="mg", fontfile=FONT, fontsize=12)
    p = d.new_page(width=400, height=300)
    p.insert_text((40, 60), "Third page", fontsize=12)
    d.save(str(path))
    d.close()
    return str(path)


@pytest.fixture
def pdf(tmp_path):
    doc = PdfDocument()
    doc.open(make_pdf(tmp_path / "계약서.pdf"))
    yield doc
    doc.close()


@pytest.fixture
def form(tmp_path):
    doc = PdfDocument()
    doc.open(make_pdf(tmp_path / "신청서.pdf", form=True))
    yield doc
    doc.close()


def texts(pdf) -> list[str]:
    return [pdf.doc[p].get_text() for p in range(pdf.page_count)]


def state(pdf) -> tuple:
    """What undo must bring back: the pages with their words, turns, marks, fields, and the bookmarks."""
    pages = [(page.get_text(), page.rotation, tuple(page.rect),
              [(a.type[1], a.info.get("content")) for a in page.annots() or []],
              [(w.field_name, w.field_value) for w in page.widgets() or []]) for page in pdf.doc]
    return pages, pdf.doc.get_toc(), {k: pdf.doc.metadata.get(k) for k in docwork.INFO_KEYS}


def does(pdf, name, args):
    """Preview, change and undo of a changing tool; the answers of preview and change, with the document
    left changed. Checks that the preview changes nothing and that all of it is one step to undo."""
    args = docwork.check(name, args)
    before, steps, revision = state(pdf), len(pdf._undo), pdf.revision
    shown = docwork.preview(pdf, name, args)
    assert state(pdf) == before and len(pdf._undo) == steps and pdf.revision == revision
    assert isinstance(shown, docwork.Preview) and shown.title and not shown.title.isascii()
    said = docwork.change(pdf, name, args)
    assert len(pdf._undo) == steps + 1 and pdf.modified and state(pdf) != before
    assert said[0] and said[1] and not said[1].isascii()  # for the model, and in Korean for the person
    after = state(pdf)
    assert pdf.undo() and state(pdf) == before and len(pdf._undo) == steps
    assert pdf.redo() and state(pdf) == after
    return shown, said


def cannot(pdf, name, args, *words):
    before, steps = state(pdf), len(pdf._undo)
    for work in (docwork.preview, docwork.change):
        with pytest.raises(ValueError) as told:
            work(pdf, name, docwork.check(name, args))
        said = str(told.value)
        assert all(w in said for w in words), said
    assert state(pdf) == before and len(pdf._undo) == steps  # nothing done, nothing to undo


# ---------------------------------------------------------------------- the list of tools
def test_every_tool_has_its_kind():
    names = [t["name"] for t in docwork.TOOLS]
    assert len(names) == len(set(names)) == 23
    assert set(names) == docwork.READING | docwork.CHANGING | set(docwork.SAVING)
    assert not docwork.READING & docwork.CHANGING and not docwork.CHANGING & set(docwork.SAVING)
    assert docwork.SAVE_TABLES not in docwork.CHANGING and docwork.REPLACE in docwork.CHANGING
    for t in docwork.TOOLS:
        assert t["description"].isascii() or t["name"] in (docwork.READ, docwork.FILL), t["name"]
        assert len(t["description"]) > 60 and t["input_schema"]["type"] == "object"
        assert set(t["input_schema"]["required"]) <= set(t["input_schema"]["properties"])
    for name, (offered, kinds) in docwork.SAVING.items():
        assert "{stem}" in offered and "(*." in kinds
    assert docwork.save_name("save_tables", {}, "계약서") == "계약서 표.xlsx"
    assert docwork.save_name("save_text", {"format": "md"}, "a") == "a 글.md"
    assert docwork.save_name("save_text", {}, "a") == "a 글.txt"


def test_input_is_checked():
    ok = docwork.check
    assert ok("find_text", {"text": "a", "file": "x"}) == {"text": "a"}
    assert ok("rotate_pages", {"degrees": 90}) == {"degrees": 90}
    assert ok("fill_form", {"fields": {"성명": "홍길동", "동의": True}}) == {"fields": {"성명": "홍길동", "동의": True}}
    assert ok("set_outline", {"items": [{"title": "a", "page": 1, "colour": "red"}]}) == {
        "items": [{"title": "a", "page": 1}]}  # what is not asked for is dropped inside as well
    assert ok("highlight_text", {"text": "a", "color": "pink"})["color"] == "pink"
    wrong = [("find_text", {}, "missing: text"), ("find_text", {"text": 3}, "text must be string"),
             ("view_page", {"page": "1"}, "page must be integer"), ("view_page", {"page": True}, "integer"),
             ("view_page", {"page": 1.5}, "integer"), ("nothing", {}, "unknown tool"),
             ("find_text", "text", "object"),
             ("rotate_pages", {"degrees": 45}, "degrees must be one of: 90, 180, 270"),
             ("rotate_pages", {"degrees": "90"}, "integer"),
             ("highlight_text", {"text": "a", "color": "red"}, "color must be one of: yellow, green, pink, blue"),
             ("save_text", {"format": "docx"}, "format must be one of"),
             ("fill_form", {"fields": [["a", "b"]]}, "fields must be object"),
             ("fill_form", {"fields": {"a": 3}}, "fields.a must be string or boolean"),
             ("set_outline", {"items": {"title": "a"}}, "items must be array"),
             ("set_outline", {"items": ["a"]}, "items[0] must be object"),
             ("set_outline", {"items": [{"title": "a"}]}, "missing: items[0].page"),
             ("set_outline", {"items": [{"title": "a", "page": "1"}]}, "items[0].page must be integer"),
             ("set_outline", {"items": [{"title": "a", "page": 1, "level": True}]}, "items[0].level"),
             ("move_page", {"page": 1}, "missing: to"), ("add_text_page", {"after": 0, "text": 1}, "string")]
    for name, args, word in wrong:
        with pytest.raises(ValueError) as told:
            ok(name, args)
        assert word in str(told.value) and str(told.value).isascii(), (name, str(told.value))


# ---------------------------------------------------------------------- reading
def test_outline_is_read(pdf):
    assert docwork.run(pdf, "get_outline", {}) == "no bookmarks"
    pdf.doc.set_toc([[1, "첫 장", 1], [2, "둘째 절", 2], [1, "끝", 3]])
    assert docwork.run(pdf, "get_outline", {}) == "3 bookmarks\n첫 장 - page 1\n  둘째 절 - page 2\n끝 - page 3"


def test_notes_are_listed_with_the_words_they_mark(pdf):
    assert docwork.run(pdf, "list_notes", {}) == "no notes or marks"
    docwork.change(pdf, "highlight_text", {"text": "홍길동", "note": "이름 확인"})
    docwork.change(pdf, "add_note", {"page": 3, "text": "서명이 빠졌습니다"})
    found = docwork.run(pdf, "list_notes", {})
    assert found.splitlines() == ["3 notes and marks", '[1쪽] Highlight on "홍길동": 이름 확인',
                                  '[2쪽] Highlight on "홍길동": 이름 확인', "[3쪽] Note: 서명이 빠졌습니다"]
    assert docwork.run(pdf, "list_notes", {"pages": "3"}).splitlines()[1:] == ["[3쪽] Note: 서명이 빠졌습니다"]
    with pytest.raises(ValueError, match="pages 1 to 3"):
        docwork.run(pdf, "list_notes", {"pages": "9"})


def test_form_fields_are_listed(form, pdf):
    assert docwork.run(pdf, "list_form_fields", {}) == "no form fields"
    assert docwork.run(form, "list_form_fields", {}).splitlines() == [
        "3 form fields", '"성명" (text, page 1): (empty)', '"동의" (checkbox, page 1): not checked',
        '"지역" (choice, page 1): 서울 | choices: 서울, 청주']


def test_document_info_is_told(form, pdf):
    pdf.doc.set_metadata({"title": "근로 계약서", "author": "한빛"})
    pdf.doc.set_toc([[1, "첫 장", 1]])
    pdf.doc[1].set_rotation(90)
    pdf.doc[2].insert_image(pymupdf.Rect(10, 10, 60, 60), pixmap=pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 8, 8)))
    lines = docwork.run(pdf, "document_info", {}).splitlines()
    assert lines[:4] == ["file: 계약서.pdf", "pages: 3", "title: 근로 계약서", "author: 한빛"]
    assert "protected: no" in lines and "bookmarks: 1, notes and marks: 0, form fields: 0" in lines
    assert "page sizes: 210 x 297 mm on page 1; 297 x 210 mm on page 2; 141 x 106 mm on page 3" in lines
    assert "turned pages: 2 by 90 degrees" in lines and "pictures: 1 on page 3" in lines
    assert "form fields: 3" in docwork.run(form, "document_info", {})


def test_a_protected_document_says_so(tmp_path):
    path = tmp_path / "locked.pdf"
    with pymupdf.open(make_pdf(tmp_path / "a.pdf")) as d:
        d.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw")
    doc = PdfDocument()
    doc.open(path, "pw")
    assert "protected: yes" in docwork.run(doc, "document_info", {})
    doc.close()


def test_what_was_read_is_told_in_korean():
    assert docwork.told("read_pages", {}) == "모든 쪽을 읽었습니다."
    assert docwork.told("read_pages", {"pages": "1-3"}) == "1-3쪽을 읽었습니다."
    assert docwork.told("find_text", {"text": "계약"}) == "‘계약’을(를) 찾아봤습니다."
    assert docwork.told("get_tables", {"page": 3}) == "3쪽의 표를 읽었습니다."
    assert docwork.told("view_page", {"page": 2}) == "2쪽을 그림으로 봤습니다."
    assert docwork.told("get_outline", {}) == "책갈피를 읽었습니다."
    for name in docwork.READING:
        assert docwork.told(name, {}).endswith("니다.")
    with pytest.raises(ValueError):
        docwork.run(None, "replace_text", {})


# ---------------------------------------------------------------------- changing
def test_replace(pdf):
    shown, said = does(pdf, "replace_text", {"find": "2025", "replace": "2026"})
    assert shown == docwork.Preview("이렇게 바꿀까요? · 1, 2쪽 2곳", "2025", "2026", "", 1)
    assert said == ("changed 2 places on page 1, 2", "1, 2쪽 2곳을 바꿨습니다.")
    assert "2026년 3월" in texts(pdf)[0] and docwork.count(pdf, "2025") == []
    cannot(pdf, "replace_text", {"find": "없는 말", "replace": "x"}, "not found", "exactly as it stands")
    cannot(pdf, "replace_text", {"find": " ", "replace": "x"}, "empty")


def test_highlight(pdf):
    shown, said = does(pdf, "highlight_text", {"text": "홍길동", "note": "이름 확인", "color": "green"})
    assert shown.title == "‘홍길동’ 2곳에 초록색 형광펜을 칠할까요? · 1, 2쪽"
    assert (shown.old, shown.new, shown.text, shown.page) == (None, None, "메모: 이름 확인", 1)
    assert said == ("highlighted 2 places on page 1, 2 with the note", "1, 2쪽 2곳에 형광펜을 칠했습니다.")
    for pno in (0, 1):
        page = pdf.doc[pno]
        (annot,) = page.annots()
        assert annot.type[1] == "Highlight" and annot.info["content"] == "이름 확인"
        assert annot.colors["stroke"] == pytest.approx(docwork.COLORS["green"][0], abs=.01)
        assert "홍길동" in page.get_text("text", clip=annot.rect)
    assert "홍길동" in texts(pdf)[0]  # the words themselves stay
    cannot(pdf, "highlight_text", {"text": "임꺽정"}, "not found")


def test_highlight_on_a_turned_page(pdf):
    pdf.doc[1].set_rotation(90)
    docwork.change(pdf, "highlight_text", {"text": "Second page"})
    assert docwork.run(pdf, "list_notes", {}).splitlines()[1] == '[2쪽] Highlight on "Second page"'


def test_note(pdf):
    shown, said = does(pdf, "add_note", {"page": 2, "text": "서명 날짜를 확인하세요", "near": "signed"})
    assert shown == docwork.Preview("2쪽에 메모를 붙일까요? · ‘signed’ 옆", None, None, "서명 날짜를 확인하세요", 2)
    assert said == ("added a note on page 2", "2쪽에 메모를 붙였습니다.")
    page = pdf.doc[1]
    (annot,) = page.annots()
    assert annot.type[1] == "Text" and annot.info["content"] == "서명 날짜를 확인하세요"
    assert 72 < annot.rect.x0 < 200 and 70 < annot.rect.y0 < 100  # at the word

    shown, said = does(pdf, "add_note", {"page": 3, "text": "여백 메모", "near": "없는 말"})
    assert shown.title == "3쪽에 메모를 붙일까요? · 오른쪽 위 여백" and "top right margin" in said[0]
    page = pdf.doc[2]
    first = next(page.annots()).rect
    assert first.x0 > 340 and first.y0 < 40  # the page is 400 wide
    docwork.change(pdf, "add_note", {"page": 3, "text": "둘째"})
    page = pdf.doc[2]
    second = list(page.annots())[1].rect
    assert not second.intersects(first)
    pdf.doc[0].set_rotation(90)  # the margin is the one the person sees at the top right
    docwork.change(pdf, "add_note", {"page": 1, "text": "돌린 쪽"})
    page = pdf.doc[0]
    seen = next(page.annots()).rect * page.rotation_matrix
    assert seen.x0 > page.rect.width - 60 and seen.y1 < 60 and page.rect.width == 842
    cannot(pdf, "add_note", {"page": 4, "text": "x"}, "pages 1 to 3")
    cannot(pdf, "add_note", {"page": 1, "text": "  "}, "empty")


def test_redaction_takes_the_words_out_of_the_file(pdf, tmp_path):
    code = f"{pymupdf.Font(fontfile=FONT).has_glyph(ord('홍')):04x}".encode()  # as the page writes the letter
    assert code in pdf.doc[0].read_contents().lower() and code in pdf.doc[1].read_contents().lower()
    shown, said = does(pdf, "redact_text", {"text": "홍길동"})
    assert code not in pdf.doc[0].read_contents().lower() and code not in pdf.doc[1].read_contents().lower()
    assert shown.title == "‘홍길동’ 2곳을 가릴까요? (되살릴 수 없게 지워집니다) · 1, 2쪽" and shown.page == 1
    assert said[0].startswith("removed 2 places on page 1, 2") and said[1] == "1, 2쪽 2곳을 가렸습니다."
    assert all("홍길동" not in t for t in texts(pdf)) and "계약자" in texts(pdf)[0] and "2025" in texts(pdf)[1]
    out = pdf.save(tmp_path / "가림.pdf")
    with pymupdf.open(out) as d:
        assert all("홍길동" not in page.get_text() for page in d)
        assert all("홍길동" not in (d.xref_stream(x) or b"").decode("utf-8", "replace")
                   for x in range(1, d.xref_length()))
        dark = d[0].get_pixmap(clip=pymupdf.Rect(110, 90, 140, 102))  # where the name stood
    assert sum(dark.pixel(x, y) == (0, 0, 0) for x in range(dark.width) for y in range(dark.height)) \
        > dark.width * dark.height * .8
    cannot(pdf, "redact_text", {"text": "홍길동"}, "not found")
    cannot(pdf, "redact_text", {"text": ""}, "empty")


def test_redaction_also_removes_notes_and_fields_with_the_words(form):
    docwork.change(form, "fill_form", {"fields": {"성명": "임꺽정"}})
    docwork.change(form, "add_note", {"page": 2, "text": "임꺽정에게 물어볼 것"})
    shown = docwork.preview(form, "redact_text", {"text": "임꺽정"})
    assert shown.title.startswith("‘임꺽정’ 2곳을 가릴까요?") and shown.text == "메모·입력란 2곳도 함께 지워집니다."
    said, _ = docwork.change(form, "redact_text", {"text": "임꺽정"})
    assert said.startswith("removed 2 places on page 1, 2")
    assert "성명" not in docwork.run(form, "list_form_fields", {})
    assert docwork.run(form, "list_notes", {}) == "no notes or marks"


def test_form_is_filled(form, tmp_path):
    shown, said = does(form, "fill_form", {"fields": {"성명": "홍길동", "동의": True, "지역": "청주"}})
    assert shown.title == "입력란 3곳을 이렇게 채울까요?" and shown.page == 1
    assert shown.text == "성명: (비어 있음) → 홍길동\n동의: 체크 안 함 → 체크\n지역: 서울 → 청주"
    assert said == ("filled 3 form fields: 성명, 동의, 지역", "입력란 3곳을 채웠습니다.")
    out = form.save(tmp_path / "채움.pdf")
    with pymupdf.open(out) as d:
        assert {w.field_name: w.field_value for w in d[0].widgets()} == {"성명": "홍길동", "동의": "Yes", "지역": "청주"}
    assert '"동의" (checkbox, page 1): checked' in docwork.run(form, "list_form_fields", {})
    docwork.change(form, "fill_form", {"fields": {"동의": "no", "성명": ""}})
    listed = docwork.run(form, "list_form_fields", {})
    assert '"동의" (checkbox, page 1): not checked' in listed and '"성명" (text, page 1): (empty)' in listed

    cannot(form, "fill_form", {"fields": {"이름": "x"}}, 'no form field named "이름"', '"성명", "동의", "지역"')
    cannot(form, "fill_form", {"fields": {"지역": "부산"}}, "takes one of: 서울, 청주")
    cannot(form, "fill_form", {"fields": {"동의": "글쎄"}}, "true or false")
    cannot(form, "fill_form", {"fields": {"성명": True}}, "give text")
    cannot(form, "fill_form", {"fields": {}}, "at least one")


def test_a_document_without_a_form_cannot_be_filled(pdf):
    cannot(pdf, "fill_form", {"fields": {"성명": "x"}}, "no form fields")


def test_outline_round_trip(pdf, tmp_path):
    items = [{"title": "1장 총칙", "page": 1}, {"title": "제1조 목적", "page": 1, "level": 2},
             {"title": "깊은 절", "page": 2, "level": 5}, {"title": "2장 끝", "page": 3}]
    shown, said = does(pdf, "set_outline", {"items": items})
    assert shown.title == "책갈피 4개를 넣을까요?" and shown.page == 1
    assert shown.text == "1장 총칙 · 1쪽\n　제1조 목적 · 1쪽\n　　깊은 절 · 2쪽\n2장 끝 · 3쪽"
    assert said == ("the document now has 4 bookmarks", "책갈피 4개를 넣었습니다.")
    assert docwork.run(pdf, "get_outline", {}).splitlines() == [
        "4 bookmarks", "1장 총칙 - page 1", "  제1조 목적 - page 1", "    깊은 절 - page 2", "2장 끝 - page 3"]
    out = pdf.save(tmp_path / "책갈피.pdf")
    with pymupdf.open(out) as d:  # a level goes at most one deeper than the one before
        assert d.get_toc() == [[1, "1장 총칙", 1], [2, "제1조 목적", 1], [3, "깊은 절", 2], [1, "2장 끝", 3]]

    shown, said = does(pdf, "set_outline", {"items": [{"title": "하나만", "page": 2}]})
    assert shown.title == "지금 있는 책갈피 4개를 이 1개로 바꿀까요?" and "in place of the 4 before" in said[0]
    shown, said = does(pdf, "set_outline", {"items": []})
    assert shown.title == "책갈피 1개를 모두 지울까요?" and said[0] == "removed all bookmarks"
    assert pdf.doc.get_toc() == []
    cannot(pdf, "set_outline", {"items": []}, "no bookmarks to remove")
    cannot(pdf, "set_outline", {"items": [{"title": "a", "page": 4}]}, "bookmark 1", "pages 1 to 3")
    cannot(pdf, "set_outline", {"items": [{"title": " ", "page": 1}]}, "no title")


def test_pages_are_deleted(pdf):
    shown, said = does(pdf, "delete_pages", {"pages": "1,3"})
    assert (shown.title, shown.page) == ("1, 3쪽을 지울까요? (2쪽)", 1) and said[1] == "1, 3쪽을 지웠습니다."
    assert said[0].startswith("deleted page 1, 3; the document now has 1 page")
    assert pdf.page_count == 1 and "Second page" in texts(pdf)[0]
    pdf.undo()
    assert docwork.preview(pdf, "delete_pages", {"pages": "2"}).title == "2쪽을 지울까요?"
    cannot(pdf, "delete_pages", {"pages": "1-3"}, "every page")
    cannot(pdf, "delete_pages", {"pages": ""}, "which pages")
    cannot(pdf, "delete_pages", {"pages": "7"}, "pages 1 to 3")
    cannot(pdf, "delete_pages", {"pages": "둘"}, "write them like")


def test_pages_are_turned(pdf):
    shown, said = does(pdf, "rotate_pages", {"pages": "2-3", "degrees": 90})
    assert (shown.title, shown.page) == ("2, 3쪽을 오른쪽으로 90도 돌릴까요?", 2)
    assert said == ("turned page 2, 3 clockwise by 90 degrees", "2, 3쪽을 오른쪽으로 90도 돌렸습니다.")
    assert [page.rotation for page in pdf.doc] == [0, 90, 90]
    shown, said = does(pdf, "rotate_pages", {"degrees": 270})
    assert shown.title == "모든 쪽을 왼쪽으로 90도 돌릴까요?" and len(pdf._undo) == 2  # three pages, one step
    assert [page.rotation for page in pdf.doc] == [270, 0, 0]
    cannot(pdf, "rotate_pages", {"pages": "4", "degrees": 180}, "pages 1 to 3")


def test_a_page_is_moved(pdf):
    shown, said = does(pdf, "move_page", {"page": 3, "to": 1})
    assert (shown.title, shown.page) == ("3쪽을 1쪽 자리로 옮길까요?", 3) and said[1] == "3쪽을 1쪽 자리로 옮겼습니다."
    assert [t.split()[0] for t in texts(pdf)] == ["Third", "계약자", "Second"]
    does(pdf, "move_page", {"page": 1, "to": 3})
    assert [t.split()[0] for t in texts(pdf)] == ["계약자", "Second", "Third"]
    cannot(pdf, "move_page", {"page": 2, "to": 2}, "already")
    cannot(pdf, "move_page", {"page": 2, "to": 4}, "pages 1 to 3")


def test_a_page_of_text_is_added(pdf, tmp_path):
    text = "요약\n\n" + "이 계약은 갑과 을이 맺는다. " * 12 + "\nThe quick brown fox jumps over the lazy dog. " * 6
    shown, said = does(pdf, "add_text_page", {"after": 0, "text": text})
    assert (shown.title, shown.page, shown.text) == ("맨 앞에 이 글이 담긴 새 쪽을 넣을까요?", 1, text)
    assert said == ("added 1 new page with the text: page 1 of 4 now", "글이 담긴 새 쪽을 1쪽에 넣었습니다.")
    page = pdf.doc[0]
    assert pdf.page_count == 4 and tuple(page.rect) == tuple(pdf.doc[1].rect)
    got = page.get_text()
    assert got.startswith("요약") and "".join(got.split()) == "".join(text.split())  # nothing lost in wrapping
    lines = [line for block in page.get_text("dict")["blocks"] for line in block["lines"]]
    assert len(lines) > 6 and all(56 <= line["bbox"][0] and line["bbox"][2] <= page.rect.width - 55 for line in lines)
    for line in got.splitlines():  # a word of Latin letters is never cut in two
        assert not line.endswith(("Th", "qui", "bro", "jum", "ove", "laz"))
    out = pdf.save(tmp_path / "요약.pdf")
    assert out.stat().st_size < 400_000  # only the letters used come along, not the font of 13 MB
    with pymupdf.open(out) as d:
        assert "이 계약은 갑과 을이 맺는다." in d[0].get_text()


def test_long_text_runs_over_more_pages_of_the_size_of_the_neighbour(pdf):
    text = "\n".join(f"{n}번째 줄입니다." for n in range(1, 41))
    shown, said = does(pdf, "add_text_page", {"after": 3, "text": text})
    assert shown.title == "3쪽 뒤에 이 글이 담긴 새 쪽을 넣을까요?" and shown.page == 3
    assert said[0] == "added 4 new pages with the text: page 4-7 of 7 now" and "4-7쪽" in said[1]
    assert all(tuple(pdf.doc[p].rect) == (0, 0, 400, 300) for p in (3, 4, 5, 6))
    assert "".join(texts(pdf)[3:]).split() == text.split()
    assert "Third page" in texts(pdf)[2]
    cannot(pdf, "add_text_page", {"after": 8, "text": "x"}, "from 0", "to 7")
    cannot(pdf, "add_text_page", {"after": 1, "text": " \n "}, "empty")


def test_document_info_is_set(pdf, tmp_path):
    pdf.doc.set_metadata({"title": "옛 제목", "author": "한빛"})
    pdf.modified = False
    shown, said = does(pdf, "set_document_info", {"title": "근로 계약서", "keywords": "계약, 2025", "author": ""})
    assert (shown.title, shown.page) == ("문서 정보를 이렇게 바꿀까요?", None)
    assert shown.text == "제목: 옛 제목 → 근로 계약서\n지은이: 한빛 → (지움)\n키워드: (없음) → 계약, 2025"
    assert said == ("set title, author, keywords of the document", "문서 정보를 바꿨습니다.")
    out = pdf.save(tmp_path / "정보.pdf")
    with pymupdf.open(out) as d:
        assert (d.metadata["title"], d.metadata["author"], d.metadata["keywords"]) == ("근로 계약서", "", "계약, 2025")
    cannot(pdf, "set_document_info", {}, "at least one")


def test_a_change_that_fails_leaves_nothing_behind(pdf, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("no ink")
    monkeypatch.setattr(pymupdf.Page, "add_highlight_annot", broken)
    before = state(pdf)
    with pytest.raises(RuntimeError):
        docwork.change(pdf, "highlight_text", {"text": "2025"})
    assert state(pdf) == before and not pdf.can_undo() and not pdf.can_redo()
    for work in (docwork.preview, docwork.change):
        with pytest.raises(ValueError, match="not a changing tool"):
            work(pdf, "save_tables", {})


# ---------------------------------------------------------------------- saving
def test_tables_are_saved(pdf, tmp_path):
    out = tmp_path / "표.xlsx"
    said = docwork.save(pdf, "save_tables", {"pages": "1"}, out)
    assert said == (f"saved 1 table, one on each sheet, as: {out}", "표 1개를 저장했습니다: 표.xlsx")
    assert [c.value for c in load_workbook(out).worksheets[0][2]] == ["bolt", "12", "300"]
    with pytest.raises(docwork.Nothing, match="no table"):
        docwork.save(pdf, "save_tables", {"pages": "2"}, tmp_path / "none.xlsx")
    assert not (tmp_path / "none.xlsx").exists()
    assert docwork.save_tables(pdf, "", tmp_path / "old way.xlsx") == 1  # as it was called before


def test_pages_are_saved_as_a_new_pdf(pdf, tmp_path):
    out = tmp_path / "발췌.pdf"
    said = docwork.save(pdf, "extract_pages", {"pages": "2-3"}, out)
    assert said == (f"saved page 2, 3 as a new PDF of 2 pages: {out}", "2, 3쪽을 새 PDF로 저장했습니다: 발췌.pdf")
    with pymupdf.open(out) as d:
        assert d.page_count == 2 and "Second page" in d[0].get_text() and "Third page" in d[1].get_text()
    assert pdf.page_count == 3 and not pdf.modified
    for pages, word in (("", "which pages"), ("9", "pages 1 to 3")):
        with pytest.raises(ValueError, match=word):
            docwork.save(pdf, "extract_pages", {"pages": pages}, tmp_path / "no.pdf")
    assert not (tmp_path / "no.pdf").exists()


def test_text_is_saved(pdf, tmp_path):
    out = tmp_path / "글.txt"
    said = docwork.save(pdf, "save_text", {"pages": "1-2"}, out)
    assert said == (f"saved the text of page 1, 2 as: {out}", "1, 2쪽의 글을 저장했습니다: 글.txt")
    text = out.read_text("utf-8")
    assert text.startswith("[1쪽]\n계약자 홍길동은") and "\n\n[2쪽]\nSecond page" in text and "Third" not in text
    docwork.save(pdf, "save_text", {"format": "md"}, tmp_path / "글.md")
    text = (tmp_path / "글.md").read_text("utf-8")
    assert text.startswith("## 1쪽\n\n계약자") and "\n\n## 3쪽\n\nThird page\n" in text

    pdf.doc.new_page()
    with pytest.raises(docwork.Nothing, match="no text"):
        docwork.save(pdf, "save_text", {"pages": "4"}, tmp_path / "empty.txt")
    assert not (tmp_path / "empty.txt").exists()


def test_pages_are_saved_as_pictures(pdf, tmp_path):
    out = tmp_path / "쪽.png"
    (tmp_path / "쪽-3.png").write_bytes(b"mine")
    en, ko = docwork.save(pdf, "save_page_images", {"pages": "1,3"}, out)
    assert en == f"saved 2 pictures of page 1, 3 in {tmp_path}: 쪽-1.png, 쪽-3 (2).png"
    assert ko == "1, 3쪽을 그림 2개로 저장했습니다: 쪽-1.png 등"
    assert (tmp_path / "쪽-3.png").read_bytes() == b"mine" and not out.exists()  # nothing written over
    for name, size in (("쪽-1.png", (595, 842)), ("쪽-3 (2).png", (400, 300))):
        pix = pymupdf.Pixmap(str(tmp_path / name))
        assert (pix.width, pix.height) == pytest.approx((size[0] * 150 / 72, size[1] * 150 / 72), abs=2)
    with pytest.raises(ValueError, match="not a saving tool"):
        docwork.save(pdf, "replace_text", {}, out)
