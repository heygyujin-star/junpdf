"""Edits have to give what the program that made the page would have given: every page is set
twice by ``Page``, with the old and the new text, and the edited one is compared with the other."""

import os

import pymupdf
import pytest

from pdf_editor.document import Look, PdfDocument

FONT = r"C:\Windows\Fonts\malgun.ttf"
pytestmark = pytest.mark.skipif(not os.path.exists(FONT), reason="needs Malgun Gothic")
LONG = ("본 계약은 발주자와 수급인이 상호 신의와 성실의 원칙에 따라 체결하며, 계약의 이행에 필요한 모든 사항은 "
        "관계 법령과 이 계약서에서 정하는 바에 따른다. 수급인은 착공 전에 공정표를 제출하여야 한다.")


class Page:
    """A small typesetter."""

    def __init__(self, rotation=0):
        self.doc = pymupdf.open()
        self.page = self.doc.new_page(width=420, height=500)
        self.font, self.rotation = pymupdf.Font(fontfile=FONT), rotation

    def line(self, x, y, text, size=10, align="left", color=(0, 0, 0), stretch=0.0):
        w = self.font.text_length(text, fontsize=size)
        x -= {"left": 0, "center": w / 2, "right": w}[align]
        tw = pymupdf.TextWriter(self.page.rect)
        for part in text.split(" ") if stretch else [text]:
            part += " " if stretch else ""
            tw.append((x, y), part, font=self.font, fontsize=size)
            x += self.font.text_length(part, fontsize=size) + stretch
        tw.write_text(self.page, color=color)
        return x

    def para(self, x, y, text, width, size=10, leading=16, justify=False, indent=0):
        lines, now = [], ""
        for word in text.split(" "):
            room = width - (indent if not lines else 0)
            if now and self.font.text_length(f"{now} {word}", fontsize=size) > room:
                lines.append(now)
                now = word
            else:
                now = f"{now} {word}".strip()
        lines.append(now)
        for k, s in enumerate(lines):
            at, more = x + (indent if k == 0 else 0), 0.0
            if justify and k < len(lines) - 1:
                more = (width - (at - x) - self.font.text_length(s, fontsize=size)) / s.count(" ")
            self.line(at, y + k * leading, s + ("" if more or k == len(lines) - 1 else " "), size, stretch=more)
        return y + (len(lines) - 1) * leading

    def done(self) -> PdfDocument:
        if self.rotation:
            self.page.set_rotation(self.rotation)
        out = PdfDocument()
        out.doc = pymupdf.open(stream=self.doc.tobytes(), filetype="pdf")
        return out


def spots(d, pno=0):
    return sorted((round(c["origin"][1]), c["origin"][0], c["c"]) for s in d.spans(pno) for c in s.chars
                  if not c["c"].isspace())


def same(a, b, room=0.35):
    x, y = spots(a), spots(b)
    assert [(p[0], p[2]) for p in x] == [(p[0], p[2]) for p in y]
    assert max(abs(p[1] - q[1]) for p, q in zip(x, y)) < room


def span(d, text):
    return next(s for s in d.spans(0) if text in s.text)


def edit(d, old, new, **style):
    p = d.paragraph_at(0, span(d, old))
    assert p is not None
    return d.replace_paragraph(0, p, p.text.replace(old, new), **style)


# ---------------------------------------------------------------------- alignment
def aligned(title, date, amount, count):
    p = Page()
    p.line(210, 50, title, 18, "center")
    p.para(50, 90, LONG, 320, justify=True)
    p.line(370, 200, date, align="right")
    for x in (50, 160, 270, 370):
        p.page.draw_line((x, 250), (x, 310))
    for y in (250, 270, 290, 310):
        p.page.draw_line((50, y), (370, y))
    for y, row in ((264, ("품명", "수량", "금액")), (284, ("철근", count, amount)), (304, ("합판", "20", "480,000"))):
        p.line(55, y, row[0])
        p.line(215, y, row[1], align="center")
        p.line(365, y, row[2], align="right")
    return p.done()


def test_centered_and_right_aligned_text_stays_so():
    d = aligned("공사 계약서", "2026년 3월 5일", "1,250,000", "5")
    for old, new in (("공사 계약서", "공사 변경 계약서"), ("3월 5일", "12월 15일"), ("1,250,000", "112,350,000")):
        s = span(d, old)
        d.replace_span(0, s, s.text.replace(old, new))
    s = next(s for s in d.spans(0) if s.text == "5")
    assert d.alignment(0, s) == "center"
    d.replace_span(0, s, "125")
    same(d, aligned("공사 변경 계약서", "2026년 12월 15일", "112,350,000", "125"))
    assert [d.alignment(0, span(d, t)) for t in ("품명", "합판", "480,000", "본 계약은")] == ["left", "left", "right", "left"]


def test_side_can_be_chosen():
    d = aligned("공사 계약서", "2026년 3월 5일", "1,250,000", "5")
    s = span(d, "공사 계약서")
    d.replace_span(0, s, "공사 변경 계약서", align="left")
    assert abs(span(d, "공사 변경").origin.x - s.origin.x) < 0.1


def test_underline_of_centered_text_follows():
    p = Page()
    p.line(210, 50, "공사 계약서", 18, "center")
    p.para(50, 90, LONG, 320)
    d = p.done()
    s = span(d, "공사")
    d.doc[0].draw_line((s.bbox.x0, 54), (s.bbox.x1, 54), width=0.8)
    d.replace_span(0, s, "공사 변경 계약서")
    s = span(d, "공사")
    line = next(q["rect"] for q in d.doc[0].get_drawings())
    assert abs(line.x0 - s.bbox.x0) < 1.5 and abs(line.x1 - s.bbox.x1) < 1.5


# ---------------------------------------------------------------------- paragraphs
@pytest.mark.parametrize("old,new", [("신의와 성실의", "신의의"), ("공정표를", "상세 공정표와 안전관리 계획서를"),
                                     ("상호 신의와", "상호 존중하고 협력하며 신의와"), ("본 계약은", "이 변경 계약은 새로")])
@pytest.mark.parametrize("justify,indent", [(False, 0), (True, 0), (True, 12), (False, 12)])
def test_paragraph_is_set_anew(old, new, justify, indent):
    def page(text):
        p = Page()
        p.para(50, 60, LONG, 320, justify=justify)
        end = p.para(50, 160, text, 320, justify=justify, indent=indent)
        p.line(50, end + 24, "다음 문단입니다.")
        return p.done()
    d = page(LONG)
    p = [q for q in (d.paragraph_at(0, s) for s in d.spans(0) if s.origin.y > 150) if q][0]
    assert p.text == LONG and p.justified == justify
    d.replace_paragraph(0, p, LONG.replace(old, new))
    same(d, page(LONG.replace(old, new)), 0.6)
    assert d.undo() and not d.can_undo()
    same(d, page(LONG), 0.01)


def test_lines_before_the_change_are_not_touched():
    p = Page()
    p.para(50, 60, LONG, 320, justify=True)
    d = p.done()
    removed = []
    keep = d._remove_text
    d._remove_text = lambda page, spans: (removed.extend(s.text for s in spans), keep(page, spans))
    edit(d, "공정표를", "일정표를")
    assert removed and not any("본 계약은" in t for t in removed)


def test_repeated_edits_do_not_drift():
    p = Page()
    p.para(50, 60, LONG, 320, justify=True)
    d = p.done()
    first = spots(d)
    for _ in range(4):
        edit(d, "신의와 성실의", "신의의")
        edit(d, "신의의", "신의와 성실의")
    now = spots(d)
    assert [c[2] for c in now] == [c[2] for c in first]
    assert max(abs(a[1] - b[1]) for a, b in zip(now, first)) < 0.4
    assert "\xa0" not in d.doc[0].get_text() and "  " not in d.doc[0].get_text()


def test_clauses_and_lists_are_not_one_paragraph():
    p = Page()
    for k in range(6):
        p.line(50, 60 + 16 * k, f"제{k + 1}조 이 조항은 서로 다른 내용을 담은 한 줄짜리 조항입니다.")
    for k, t in enumerate(("공사명: 물류센터 신축 공사 중 철근 콘크리트 공사입니다.", "공사 기간: 착공일부터 준공일까지로 하는 것입니다.",
                           "계약 금액: 별지 내역서에서 정한 금액으로 합니다.")):
        p.line(50, 200 + 16 * k, t)
    d = p.done()
    assert not any(d.paragraph_at(0, s) for s in d.spans(0))


def test_paragraph_in_a_cell_stays_in_its_width():
    def page(text):
        p = Page()
        for x in (50, 200, 370):
            p.page.draw_line((x, 60), (x, 200))
        for y in (60, 200):
            p.page.draw_line((50, y), (370, y))
        p.para(55, 80, text, 140)
        p.line(205, 80, "옆 칸의 글")
        return p.done()
    text = "수급인은 착공 전에 공정표를 제출하고 발주자의 승인을 받아야 한다."
    d = page(text)
    edit(d, "공정표를", "상세 공정표와 안전 계획서를")
    same(d, page(text.replace("공정표를", "상세 공정표와 안전 계획서를")))


def test_table_below_moves_along():
    def page(text):
        p = Page()
        end = p.para(50, 60, text, 320)
        for x in (50, 200, 370):
            p.page.draw_line((x, end + 20), (x, end + 40))
        for y in (end + 20, end + 40):
            p.page.draw_line((50, y), (370, y))
        p.line(55, end + 34, "표 안의 글")
        return p.done()
    new = LONG.replace("공정표를", "상세 공정표와 안전관리 계획서 및 품질관리 계획서를 모두 작성하여 감독관에게")
    d = page(LONG)
    d.replace_paragraph(0, d.paragraph_at(0, d.spans(0)[0]), new)
    want = page(new)
    same(d, want)
    boxes = [sorted(round(q["rect"].y0) for q in x.doc[0].get_drawings()) for x in (d, want)]
    assert boxes[0] == boxes[1]


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_paragraph_on_a_rotated_page(rotation):
    def page(text):
        p = Page(rotation)
        p.para(50, 60, text, 320, justify=True)
        return p.done()
    d = page(LONG)
    edit(d, "신의와 성실의", "신의의")
    same(d, page(LONG.replace("신의와 성실의", "신의의")), 0.6)


def test_underlined_words_keep_their_line():
    p = Page()
    p.para(50, 60, LONG, 320)
    d = p.done()
    s = span(d, "공정표를")
    at = [c for c in s.chars][s.text.index("공정표를"):][:4]
    d.doc[0].draw_line((at[0]["bbox"][0], s.origin.y + 1.5), (at[-1]["bbox"][2], s.origin.y + 1.5), width=0.6)
    edit(d, "상호 ", "")
    s = span(d, "공정표를")
    at = [c for c in s.chars][s.text.index("공정표를"):][:4]
    rects = [q["rect"] for q in d.doc[0].get_drawings()]
    assert len(rects) == 1
    assert abs(rects[0].x0 - at[0]["bbox"][0]) < 1 and abs(rects[0].x1 - at[-1]["bbox"][2]) < 1
    assert abs(rects[0].y0 - s.origin.y - 1.5) < 0.5


def test_look_and_line_breaks_of_a_paragraph():
    p = Page()
    p.para(50, 60, LONG, 320)
    d = p.done()
    q = d.paragraph_at(0, d.spans(0)[0])
    d.replace_paragraph(0, q, "첫 줄\n" + LONG, size=9, color=(1, 0, 0), look=Look(underline=True))
    spans = d.spans(0)
    assert all(abs(s.size - 9) < 0.05 and s.color == (1, 0, 0) for s in spans)
    assert min(spans, key=lambda s: s.origin.y).text.strip() == "첫 줄"
    assert max(s.bbox.x1 for s in spans) < 376 and d.doc[0].get_drawings()
    q = d.paragraph_at(0, spans[2])
    d.replace_paragraph(0, q, "")
    assert "수급인" not in d.doc[0].get_text()


# ---------------------------------------------------------------------- the rest
def test_replace_all_sets_paragraphs_anew():
    def page(name):
        p = Page()
        p.line(210, 40, f"{name}의 의무", 16, "center")
        p.para(50, 80, LONG.replace("수급인", name), 320, justify=True)
        return p.done()
    d = page("수급인")
    assert d.replace_all("수급인", "하도급 업체") == 3
    same(d, page("하도급 업체"), 0.6)
    assert d.undo() and not d.can_undo()


def test_needle_over_a_line_end_is_replaced():
    p = Page()
    p.para(50, 60, LONG, 320)
    d = p.done()
    q = d.paragraph_at(0, d.spans(0)[0])
    end = q.lines[0].text.split()[-1]
    start = q.lines[1].text.split()[0]
    d.replace_all(f"{end} {start}", "가나다")
    assert "가나다" in d.doc[0].get_text() and f"{end} {start}" not in d.paragraph_at(0, d.spans(0)[0]).text


@pytest.mark.parametrize("ink,operator", [((0.1, 0.9, 0.8, 0.05), b" k\n"), ((0.4,), b" g\n")])
def test_ink_for_printing_is_kept(ink, operator):
    p = Page()
    p.line(50, 60, "인쇄용 색으로 쓴 글자", color=ink)
    d = p.done()
    s = d.spans(0)[0]
    assert s.ink == pytest.approx(ink)
    d.replace_span(0, s, "인쇄용 색으로 고친 글자")
    code = d.doc[0].read_contents()
    assert operator in code and b" rg\n" not in code
    s = d.spans(0)[0]
    d.replace_span(0, s, s.text, color=(1, 0, 0))
    assert d.spans(0)[0].color == (1, 0, 0)


def test_letters_placed_one_by_one_are_one_text():
    d = PdfDocument()
    d.doc = pymupdf.open()
    page, font = d.doc.new_page(), pymupdf.Font(fontfile=FONT)
    x = 50
    for c in "금액 1,250,000원":
        tw = pymupdf.TextWriter(page.rect)
        tw.append((x, 60), c, font=font, fontsize=11 if c.isdigit() else 11.02)
        tw.write_text(page)
        x += font.text_length(c, fontsize=11)
    assert [s.text for s in d.spans(0)] == ["금액 1,250,000원"]


def test_written_spaces_and_hyphens_are_plain():
    d = PdfDocument()
    d.doc = pymupdf.open()
    d.doc.new_page()
    d._write(d.doc[0], pymupdf.Point(50, 60), "a well-known word", pymupdf.Font(fontfile=r"C:\Windows\Fonts\times.ttf"),
             11, (0, 0, 0))
    assert d.doc[0].get_text().strip() == "a well-known word"
