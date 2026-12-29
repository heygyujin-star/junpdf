"""Text changed on a page is found, copied, replaced and redacted where it stands."""

import os

import pymupdf
import pytest

from pdf_editor import marks, pagetools, reading
from pdf_editor.document import PdfDocument

FONT, BOLD = r"C:\Windows\Fonts\malgun.ttf", r"C:\Windows\Fonts\malgunbd.ttf"
pytestmark = pytest.mark.skipif(not os.path.exists(FONT), reason="needs Malgun Gothic")


def make(rows, rotation=0):
    """rows: (x, y, [(text, bold), ...])"""
    doc = pymupdf.open()
    page = doc.new_page()
    for x, y, parts in rows:
        tw = pymupdf.TextWriter(page.rect)
        for text, bold in parts:
            f = pymupdf.Font(fontfile=BOLD if bold else FONT)
            tw.append((x, y), text, font=f, fontsize=11)
            x += f.text_length(text, 11)
        tw.write_text(page)
    page.set_rotation(rotation)
    d = PdfDocument()
    d.doc = pymupdf.open(stream=doc.tobytes(), filetype="pdf")
    return d


def copied(d):
    t = marks.PageText(d.doc[0])
    return t.text(0, len(t.chars))


def edit(d, old, new):
    s = next(s for s in d.spans(0) if old in s.text)
    d.replace_span(0, s, s.text.replace(old, new))


MIXED = [(72, 100, [("계약금액(", 0), ("일금백만원", 1), (")으로 한다", 0)]), (72, 120, [("다음 줄의 글이다", 0)])]


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_a_changed_word_stays_in_its_line(rotation):
    d = make(MIXED, rotation)
    edit(d, "백만", "천이백만")
    assert copied(d) == "계약금액(일금천이백만원)으로 한다\n다음 줄의 글이다"
    assert len(d.search("(일금천이백만원)으로")) == 1 and not d.search("백만원으로")
    assert d.replace_all("천이백만원)으로", "이억원)으로") == 1
    assert copied(d).startswith("계약금액(일금이억원)으로 한다")
    assert pagetools.redact_text(d.doc, "금액(일금이억원)으로") == 1
    assert "이억" not in copied(d) and "한다" in copied(d)


@pytest.mark.parametrize("old,new", [("첫째", "맨 처음"), ("둘째", "두 번째"), ("셋째", "마지막")])
def test_a_changed_line_keeps_its_place(old, new):
    rows = ["첫째 줄에 있는 글이다", "둘째 줄에 있는 글이다", "셋째 줄에 있는 글이다"]
    d = make([(72, 100 + 18 * k, [(t, 0)]) for k, t in enumerate(rows)])
    edit(d, old, new)
    assert copied(d) == "\n".join(rows).replace(old, new)


def test_columns_and_table_cells_are_not_mixed():
    left, right = [f"왼쪽 단의 {k}번째 줄" for k in range(5)], [f"오른쪽 단의 {k}번째 줄" for k in range(5)]
    d = make([(72, 100 + 18 * k, [(t, 0)]) for k, t in enumerate(left)]
             + [(300, 91 + 18 * k, [(t, 0)]) for k, t in enumerate(right)])
    assert copied(d) == "\n".join(left + right)
    d = make([(72, 100, [("품명", 0)]), (120, 100, [("수량", 0)]), (72, 120, [("철근", 0)]), (120, 120, [("5", 0)])])
    assert copied(d) == "품명\n수량\n철근\n5"


def test_words_drawn_twice_stay_two():
    d = make([(72, 100, [("두 번 쓴 글", 0)]), (72.3, 100, [("두 번 쓴 글", 0)])])
    assert copied(d) == "두 번 쓴 글\n두 번 쓴 글"


def test_ordinary_pages_read_as_before():
    d = make([(72, 100 + 18 * k, [(f"제{k}조 ", 1), ("계약의 내용은 다음과 같다", 0)]) for k in range(20)])
    assert not reading._out_of_order(d.doc[0])
    raw = [line for b in d.doc[0].get_text("rawdict")["blocks"] for line in b["lines"]]
    assert ["".join(c["c"] for s in x["spans"] for c in s["chars"]) for x in reading.lines(d.doc[0])] == \
           ["".join(c["c"] for s in x["spans"] for c in s["chars"]) for x in raw]


def test_comparing_an_edited_file_shows_only_the_edit():
    a, b = make(MIXED), make(MIXED)
    edit(b, "백만", "천만")
    changes = pagetools.compare(a.doc, b.doc)[1]
    assert len(changes) == 1 and "계약금액(일금천만원)으로" in str(changes[0])


def test_search_forgives_case_quotes_and_line_ends():
    d = make([(72, 100, [("The \u201cOwner\u201d pays a well-", 0)]), (72, 116, [("known sum", 0)]), (72, 80, [("Head", 0)])])
    assert reading._out_of_order(d.doc[0])
    assert len(d.search('the "owner"')) == 1 and len(d.search("wellknown")) == 2 and d.search(" ") == []


@pytest.mark.parametrize("old,new,want", [
    ("백만원)으로", "천이백만원)으로", "계약금액(일금천이백만원)으로 한다"), ("백만원)으로", "", "계약금액(일금 한다"),
    ("금액(일금백만원)으로", "", "계약 한다"), ("(일금백만원)", "이억원", "계약금액이억원으로 한다")])
def test_replacing_across_looks_closes_the_line(old, new, want):
    d = make(MIXED)
    assert d.replace_all(old, new) == 1 and copied(d).split("\n")[0] == want
    ends = sorted((c["bbox"][0], c["bbox"][2]) for s in d.spans(0) for c in s.chars if abs(s.origin.y - 100) < 1)
    assert all(-1 < b[0] - a[1] < 1 for a, b in zip(ends, ends[1:]))
    assert d.undo() and not d.can_undo()
