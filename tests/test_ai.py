"""The assistant: what it may do with a document, the turn with Claude, and the panel. Claude itself is played."""

import os
import time
from types import SimpleNamespace as NS

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import anthropic
import httpx2
import pymupdf
import pytest
from openpyxl import load_workbook
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QMessageBox, QPushButton

from pdf_editor import app as appmod
from pdf_editor import assistant, docwork
from pdf_editor.ai_panel import shown
from pdf_editor.document import PdfDocument

FONT = "C:/Windows/Fonts/malgun.ttf"


def make_pdf(path) -> str:
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((72, 100), "계약 기간은 2025년 3월 1일부터입니다.", fontname="mg", fontfile=FONT, fontsize=12)
    p.insert_text((72, 130), "Total amount: 1,200,000 won", fontsize=12)
    for i, x in enumerate((72, 172, 272, 372)):  # a table of 3 x 2
        p.draw_line((x, 200), (x, 240))
    for y in (200, 220, 240):
        p.draw_line((72, y), (372, y))
    for r, row in enumerate((("name", "count", "price"), ("bolt", "12", "300"))):
        for c, text in enumerate(row):
            p.insert_text((78 + c * 100, 214 + r * 20), text, fontsize=10)
    p = d.new_page()
    p.insert_text((72, 100), "Second page, signed in 2025.", fontsize=12)
    d.save(str(path))
    return str(path)


@pytest.fixture
def pdf(tmp_path):
    doc = PdfDocument()
    doc.open(make_pdf(tmp_path / "계약서.pdf"))
    yield doc
    doc.close()


# ---------------------------------------------------------------- the document
def test_reading(pdf):
    assert "pages: 2" in docwork.about(pdf) and "계약서.pdf" in docwork.about(pdf)
    text = docwork.read_pages(pdf)
    assert text.startswith("[1쪽]") and "[2쪽]" in text and "계약 기간" in text
    assert "[1쪽]" not in docwork.read_pages(pdf, "2")
    found = docwork.find_text(pdf, "2025")
    assert found.startswith("2 places") and "[2쪽] Second page" in found
    assert docwork.find_text(pdf, "없는 말") == "not found"
    assert len(docwork.view_page(pdf, 1)) > 1000 and docwork.view_page(pdf, 1)[:4] == b"\x89PNG"
    with pytest.raises(ValueError):
        docwork.view_page(pdf, 3)


def test_long_documents_come_in_parts(pdf, monkeypatch):
    monkeypatch.setattr(docwork, "MAX_TEXT", 40)
    text = docwork.read_pages(pdf)
    assert "[1쪽]" in text and "[2쪽]" not in text and "pages 2-2 were not read yet" in text


def test_tables(pdf, tmp_path):
    assert "bolt | 12 | 300" in docwork.get_tables(pdf, 1)
    assert docwork.get_tables(pdf, 2) == "no table on this page"
    out = tmp_path / "t.xlsx"
    assert docwork.save_tables(pdf, "", out) == 1
    sheet = load_workbook(out).worksheets[0]
    assert sheet.title == "1쪽-1" and [c.value for c in sheet[2]] == ["bolt", "12", "300"]
    assert docwork.save_tables(pdf, "2", tmp_path / "none.xlsx") == 0 and not (tmp_path / "none.xlsx").exists()


def test_replace(pdf):
    assert docwork.count(pdf, "2025") == [1, 2]
    assert docwork.replace(pdf, "2025", "2026") == 2
    assert "2026년 3월" in docwork.read_pages(pdf, "1") and docwork.count(pdf, "2025") == []
    pdf.undo()
    assert docwork.count(pdf, "2025") == [1, 2]


def test_input_is_checked():
    assert docwork.check("find_text", {"text": "a", "file": "x"}) == {"text": "a"}
    for name, args in (("find_text", {}), ("find_text", {"text": 3}), ("view_page", {"page": "1"}),
                       ("view_page", {"page": True}), ("nothing", {}), ("find_text", "text")):
        with pytest.raises(ValueError):
            docwork.check(name, args)


def test_free_name(tmp_path):
    f = tmp_path / "a.pdf"
    assert docwork.free_name(f) == f
    f.write_bytes(b"")
    assert docwork.free_name(f).name == "a (2).pdf"


# ---------------------------------------------------------------- the key
def test_key_is_kept_by_windows():
    target = "JunPDF/test key"
    assistant.forget_key(target)
    assert assistant.saved_key(target) is None
    assistant.save_key("  sk-ant-시험 \n", target)
    try:
        assert assistant.saved_key(target) == "sk-ant-시험"
    finally:
        assistant.forget_key(target)
    assert assistant.saved_key(target) is None


def test_cost():
    used = {"input": 1_000_000, "output": 100_000, "cached": 0, "again": 1_000_000}
    assert assistant.cost("claude-opus-5-6", used) == pytest.approx(4 + 2 + 0.2)
    assert assistant.cost("claude-haiku-5-5", used) < 0.2


def test_page_links():
    assert shown("기간은 3쪽, 금액은 (12쪽)") == "기간은 [3쪽](page:3), 금액은 ([12쪽](page:12))"
    assert shown("[3쪽](page:3)") == "[3쪽](page:3)"


# ---------------------------------------------------------------- Claude, played
def said(*blocks, stop="end_turn", read=100, written=20):
    return NS(content=list(blocks), stop_reason=stop,
              usage=NS(input_tokens=read, output_tokens=written, cache_creation_input_tokens=0,
                       cache_read_input_tokens=0))


def words(text):
    return NS(type="text", text=text)


def call(name, **args):
    return NS(type="tool_use", id=f"id-{name}-{len(args)}-{time.monotonic_ns()}", name=name, input=args)


class Played:
    """Answers as scripted and keeps what it was asked."""

    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []
        self.beta = NS(messages=NS(stream=self._stream))

    def _stream(self, **kw):
        self.asked.append({**kw, "messages": list(kw["messages"])})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        events = [NS(type="text", text=b.text) for b in reply.content if b.type == "text"]

        class Stream:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def __iter__(self):
                return iter(events)

            def get_final_message(self):
                return reply
        return Stream()


def refused(status, text):
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    kind = {400: anthropic.BadRequestError, 401: anthropic.AuthenticationError}[status]
    return kind(text, response=httpx2.Response(status, request=req), body=None)


def run_turn(monkeypatch, api, answers=None, model=assistant.DEFAULT_MODEL):
    monkeypatch.setattr(assistant, "client", lambda: api)
    turn, out = assistant.Turn(assistant.model_id(model), [{"role": "user", "content": "질문"}]), {"text": ""}
    direct = Qt.ConnectionType.DirectConnection
    turn.text.connect(lambda t: out.__setitem__("text", out["text"] + t), direct)
    turn.wanted.connect(lambda c, name, args: turn.answer(c, *(answers or {}).get(name, ("ok",))), direct)
    turn.done.connect(lambda kept, used, note: out.update(kept=kept, used=used, note=note), direct)
    turn.failed.connect(lambda told, key: out.update(told=told, key=key), direct)
    turn.start()
    assert turn.wait(5000)
    return out


def test_turn_with_tools(monkeypatch):
    api = Played(said(words("읽어 볼게요."), call("read_pages", pages="1"), call("view_page", page=1), stop="tool_use"),
                 said(words("요약입니다."), read=300))
    out = run_turn(monkeypatch, api, {"view_page": (b"PNG",)})
    assert out["text"] == "읽어 볼게요.요약입니다." and out["used"]["input"] == 400 and out["note"] == ""
    roles = [m["role"] for m in out["kept"]]
    assert roles == ["user", "assistant", "user", "assistant"]
    results = out["kept"][2]["content"]
    assert [r["type"] for r in results] == ["tool_result", "tool_result"] and results[0]["content"] == "ok"
    assert results[1]["content"][0]["source"]["media_type"] == "image/png"
    first = api.asked[0]
    assert first["model"] == "claude-opus-5-6" and first["fallbacks"] == "default"
    assert first["thinking"] == {"type": "adaptive"} and first["tools"][0]["eager_input_streaming"] is True
    assert len(api.asked[1]["messages"]) == 3


def test_wrong_input_is_told_to_claude_and_not_run(monkeypatch):
    api = Played(said(call("view_page", page="one"), stop="tool_use"), said(words("끝")))
    out = run_turn(monkeypatch, api, {"view_page": (b"never",)})
    result = out["kept"][2]["content"][0]
    assert result["is_error"] is True and "page must be integer" in result["content"]


def test_extras_are_left_out_when_refused(monkeypatch):
    api = Played(refused(400, "fallbacks: Extra inputs are not permitted"), said(words("답")))
    out = run_turn(monkeypatch, api)
    assert out["text"] == "답" and "fallbacks" not in api.asked[1] and "eager_input_streaming" not in api.asked[1]["tools"][0]
    assert "fallbacks" not in Played().asked and "fallbacks" not in assistant.Turn("claude-haiku-5-5", [])._request()


def test_failures_are_told(monkeypatch):
    out = run_turn(monkeypatch, Played(refused(401, "invalid x-api-key")))
    assert "API 키" in out["told"] and out["key"] is True
    out = run_turn(monkeypatch, Played(said(stop="refusal")))
    assert "답하지 않았습니다" in out["told"] and "kept" not in out
    out = run_turn(monkeypatch, Played(said(words("길다"), stop="max_tokens")))
    assert "끊겼습니다" in out["note"]


# ---------------------------------------------------------------- the panel
@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def w(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(appmod, "QSettings",
                        lambda *a: QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(assistant, "has_credentials", lambda: True)
    win = appmod.MainWindow()

    def fail(ex):
        raise ex
    win.error = fail
    win.settings.setValue("ai/agreed", True)
    win.settings.setValue("ai/way", "api")
    win.show()
    win.open_file(make_pdf(tmp_path / "계약서.pdf"))
    win.open_side("ai")
    yield win
    win.ai.stop()
    for t in win.tabs:
        t.pdf.modified = False
    win.close()


def wait_for(qapp, ready, seconds=5.0):
    end = time.monotonic() + seconds
    while not ready() and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.005)
    qapp.processEvents()
    assert ready()


def texts(win, name=None):
    return [x.text() for x in win.ai.chat.box.findChildren(QLabel) if name in (None, x.objectName())]


def button(win, text):
    return next(b for b in win.ai.chat.box.findChildren(QPushButton) if b.text() == text)


def test_panel_answers(qapp, w, monkeypatch):
    api = Played(said(call("read_pages", pages=""), stop="tool_use"), said(words("기간은 1쪽에 있습니다.")))
    monkeypatch.setattr(assistant, "client", lambda: api)
    assert w.side.width() == 384 and w.rail_buttons["ai"].isChecked()
    w.ai.input.setPlainText("계약 기간이 언제부터야?")
    w.ai.send()
    assert w.ai.go.text() == "중지"
    wait_for(qapp, lambda: w.ai.chat.turn is None)
    assert texts(w, "aiUser") == ["계약 기간이 언제부터야?"] and w.ai.input.toPlainText() == ""
    assert texts(w, "aiText") == ["기간은 [1쪽](page:1)에 있습니다."]
    assert "모든 쪽을 읽었습니다." in texts(w, "small")
    sent = api.asked[0]["messages"][0]["content"]
    assert "<document>" in sent and "pages: 2" in sent and "current page: 1" in sent and sent.endswith("계약 기간이 언제부터야?")
    assert "계약 기간은 2025년" in api.asked[1]["messages"][2]["content"][0]["content"]
    assert len(w.ai.chat.messages) == 4 and w.ai.go.text() == "보내기" and "$" in w.ai.foot.text()
    w.ai._follow("page:2")
    assert w.viewer.current_page() == 1


def test_change_is_made_only_when_accepted(qapp, w, monkeypatch):
    api = Played(said(words("연도를 고칩니다."), call("replace_text", find="2025", replace="2026"), stop="tool_use"),
                 said(call("replace_text", find="won", replace="원"), stop="tool_use"),
                 said(call("replace_text", find="없는 글", replace="x"), stop="tool_use"), said(words("끝났습니다.")))
    monkeypatch.setattr(assistant, "client", lambda: api)
    w.ai.send("연도를 2026으로 고쳐 줘")
    wait_for(qapp, lambda: any("이렇게 바꿀까요" in t for t in texts(w)))
    assert texts(w, "aiOld") == ["2025"] and texts(w, "aiNew") == ["2026"]
    assert texts(w, "aiText") == ["연도를 고칩니다."]  # said before the card, shown before it
    assert docwork.count(w.pdf, "2025") == [1, 2] and not w.pdf.modified
    button(w, "바꾸기").click()
    wait_for(qapp, lambda: texts(w, "aiOld") == ["won"])
    assert docwork.count(w.pdf, "2025") == [] and docwork.count(w.pdf, "2026") == [1, 2] and w.pdf.modified
    button(w, "건너뛰기").click()
    wait_for(qapp, lambda: w.ai.chat.turn is None)
    assert docwork.count(w.pdf, "won") == [1]
    results = [m["content"][0] for m in w.ai.chat.messages if m["role"] == "user" and isinstance(m["content"], list)]
    assert "changed 2 places" in results[0]["content"] and "declined" in results[1]["content"]
    assert results[2]["is_error"] is True and "not found" in results[2]["content"]
    w.undo()
    assert docwork.count(w.pdf, "2025") == [1, 2]


def test_accepting_all_changes_of_a_turn(qapp, w, monkeypatch):
    api = Played(said(call("replace_text", find="2025", replace="2026"), stop="tool_use"),
                 said(call("replace_text", find="won", replace="KRW"), stop="tool_use"), said(words("끝")))
    monkeypatch.setattr(assistant, "client", lambda: api)
    w.ai.send("다 고쳐 줘")
    wait_for(qapp, lambda: any("이렇게 바꿀까요" in t for t in texts(w)))
    button(w, "이번엔 모두").click()
    wait_for(qapp, lambda: w.ai.chat.turn is None)
    assert docwork.count(w.pdf, "KRW") == [1] and docwork.count(w.pdf, "2026") == [1, 2]


def test_tables_go_to_excel(qapp, w, monkeypatch, tmp_path):
    out = tmp_path / "표.xlsx"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    api = Played(said(call("save_tables", pages="1"), stop="tool_use"), said(words("저장했습니다.")))
    monkeypatch.setattr(assistant, "client", lambda: api)
    w.ai.send("표를 엑셀로")
    wait_for(qapp, lambda: w.ai.chat.turn is None)
    assert out.exists() and "saved 1 table" in w.ai.chat.messages[2]["content"][0]["content"]


def test_notice_and_key_come_first(qapp, w, monkeypatch):
    api = Played(said(words("답")))
    monkeypatch.setattr(assistant, "client", lambda: api)
    monkeypatch.setattr(assistant, "has_credentials", lambda: False)
    kept = []
    monkeypatch.setattr(assistant, "save_key", lambda key: (kept.append(key),
                                                            monkeypatch.setattr(assistant, "has_credentials", lambda: True)))
    w.settings.setValue("ai/agreed", False)
    w.ai.send("요약해 줘")
    assert w.ai.chat.turn is None and not api.asked and any("Anthropic" in t for t in texts(w))
    button(w, "알겠습니다, 시작").click()
    assert not api.asked and w.settings.value("ai/agreed", False, bool)
    from PySide6.QtWidgets import QLineEdit
    field = w.ai.chat.box.findChild(QLineEdit)
    assert field.echoMode() == QLineEdit.EchoMode.Password
    field.setText("sk-ant-test")
    button(w, "저장").click()
    wait_for(qapp, lambda: api.asked and w.ai.chat.turn is None)
    assert kept == ["sk-ant-test"] and texts(w, "aiUser") == ["요약해 줘"]
    assert "sk-ant-test" not in "".join(texts(w))


def test_each_document_has_its_conversation(qapp, w, monkeypatch, tmp_path):
    api = Played(said(words("첫 문서 답")))
    monkeypatch.setattr(assistant, "client", lambda: api)
    w.ai.send("질문")
    wait_for(qapp, lambda: w.ai.chat.turn is None)
    first = w.ai.chat
    w.open_file(make_pdf(tmp_path / "둘째.pdf"))
    assert w.ai.chat is not first and texts(w, "aiUser") == []
    w.tab_bar.setCurrentIndex(1)
    assert w.ai.chat is first and texts(w, "aiUser") == ["질문"]
    w.ai.new_chat()
    assert w.ai.chat is not first and w.ai.chat.messages == []
    docs = w.open_documents()
    assert [d["name"] for d in docs] == ["계약서.pdf", "둘째.pdf"] and docs[0]["current"] and docs[0]["pages"] == 2


def test_stopping_drops_the_question(qapp, w, monkeypatch):
    api = Played(said(call("replace_text", find="2025", replace="2026"), stop="tool_use"))
    monkeypatch.setattr(assistant, "client", lambda: api)
    w.ai.send("고쳐 줘")
    wait_for(qapp, lambda: any("이렇게 바꿀까요" in t for t in texts(w)))
    w.ai._go_clicked()
    assert w.ai.chat.turn is None and w.ai.chat.messages == [] and w.ai.go.text() == "보내기"
    button(w, "바꾸기").click()  # the card of the stopped turn does nothing any more
    assert docwork.count(w.pdf, "2025") == [1, 2]


def test_connecting_the_claude_apps(qapp, tmp_path, monkeypatch):
    from pdf_editor import claude_link, link_dialog
    file, ran, state = tmp_path / "claude_desktop_config.json", [], {"code": False}
    file.write_text('{"preferences": {"a": 1}}', encoding="utf-8")

    def targets():
        return [claude_link.Target(claude_link.DESKTOP, "클로드 앱", file, True, claude_link.is_connected(file)),
                claude_link.Target(claude_link.CODE, "클로드 코드", tmp_path / "c.json", True, state["code"])]
    monkeypatch.setattr(claude_link, "targets", targets)
    monkeypatch.setattr(link_dialog, "_claude", lambda *a: (ran.append(a), state.update(code=a[0] == "add-json")))
    d = link_dialog.LinkDialog()
    buttons = lambda: [b for b in d.findChildren(QPushButton) if b.isVisibleTo(d) and b.text().startswith("연결")]  # noqa: E731
    assert [b.text() for b in buttons()] == ["연결", "연결"]
    buttons()[0].click()
    import json
    saved = json.loads(file.read_text(encoding="utf-8"))
    assert saved["preferences"] == {"a": 1} and saved["mcpServers"]["junpdf"]["args"][-1] == "pdf_editor.mcp_server"
    assert "다시 켜면" in d.told.text() and (tmp_path / "claude_desktop_config.json.bak").exists()
    d.change(targets()[1])
    assert ran[0][:4] == ("add-json", "-s", "user", "junpdf") and json.loads(ran[0][4])["type"] == "stdio"
    d.change(targets()[0])
    d.change(targets()[1])
    assert "junpdf" not in json.loads(file.read_text(encoding="utf-8")).get("mcpServers", {}) and ran[1][0] == "remove"


def test_the_newest_model_of_a_family_is_used():
    from datetime import datetime
    from types import SimpleNamespace as M
    listed = [M(id="claude-opus-5-6", display_name="Claude Opus 5.6", created_at=datetime(2026, 9, 1)),
              M(id="claude-opus-6", display_name="Claude Opus 6", created_at=datetime(2027, 2, 1)),
              M(id="claude-opus-5-5", display_name="Claude Opus 5.5", created_at=datetime(2026, 6, 1)),
              M(id="claude-haiku-5-5", display_name="Claude Haiku 5.5", created_at=datetime(2026, 7, 1)),
              M(id="claude-mythos-5-2", display_name="Claude Mythos 5.2", created_at=datetime(2027, 3, 1))]
    found = assistant.newest(listed)
    assert found["opus"] == {"id": "claude-opus-6", "name": "Claude Opus 6"} and set(found) == {"opus", "haiku"}
    assert assistant.model_id("opus", found) == "claude-opus-6"       # a release newer than this program
    assert assistant.model_id("sonnet", found) == "claude-sonnet-5-6"  # not listed: the one known here
    assert assistant.model_id("claude-opus-5-6") == "claude-opus-5-6"  # a setting of an older version of ours
    assert assistant.model_info("claude-sonnet-7")[0] == "sonnet" and assistant.cost("claude-opus-6", {"input": 1e6}) == 4


def test_the_panel_asks_which_models_there_are(qapp, w, monkeypatch):
    from datetime import datetime
    from types import SimpleNamespace as M
    api = Played(said(words("네.")), said(words("네.")))
    api.models = M(list=lambda limit: [M(id="claude-opus-6", display_name="Claude Opus 6", created_at=datetime(2027, 2, 1))])
    monkeypatch.setattr(assistant, "client", lambda: api)
    w.ai.send("안녕")
    wait_for(qapp, lambda: w.ai.chat.turn is None and w.ai._models is None)
    assert api.asked[0]["model"] == "claude-opus-5-6" and "Claude Opus 6" in w.ai.foot.text()
    w.ai.send("또 안녕")
    wait_for(qapp, lambda: w.ai.chat.turn is None)
    assert api.asked[1]["model"] == "claude-opus-6"
