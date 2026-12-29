"""The panel with a Claude account: Claude Code is played by tests/helpers/fake_claude.py, the rest is real
(the bridge process, the pipe to the window, the cards)."""

import json
import sys
import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QLabel

from pdf_editor import claude_code
from test_ai import button, qapp, texts, w, wait_for  # noqa: F401 - fixtures

FAKE = str(Path(__file__).parent / "helpers" / "fake_claude.py")


@pytest.fixture
def play(w, tmp_path, monkeypatch):  # noqa: F811
    file = tmp_path / "play.json"
    monkeypatch.setenv("JUNPDF_FAKE_PLAY", str(file))
    monkeypatch.setattr(claude_code, "find", lambda: "claude")
    monkeypatch.setattr(claude_code, "launch", lambda exe: [sys.executable, FAKE])
    monkeypatch.setattr(claude_code, "signed_in", lambda exe=None: True)
    monkeypatch.setattr(claude_code, "work_folder", lambda: tmp_path)
    w.settings.setValue("ai/way", "claude")

    def set_play(*steps):
        file.write_text(json.dumps(list(steps), ensure_ascii=False), encoding="utf-8")
    set_play.seen = lambda: [json.loads(line) for line in Path(str(file) + ".seen").read_text("utf-8").splitlines()]
    return set_play


def ask(qapp, w, text, seconds=30.0):  # noqa: F811
    w.ai.send(text)
    wait_for(qapp, lambda: w.ai.chat.turn is None, seconds)


def test_question_goes_through_claude_code_and_reads_the_open_document(qapp, w, play):  # noqa: F811
    play({"tool": "read_pages", "args": {}}, {"say": "계약 기간은 2025년부터입니다 (1쪽)."})
    ask(qapp, w, "언제부터야?")
    answer = " ".join(texts(w, "aiText"))
    assert "[False]" in answer and "[1쪽]" in answer and "계약 기간" in answer  # the tool read the open document
    assert "[1쪽](page:1)" in w.ai.chat.box.findChildren(QLabel, "aiText")[-1].text() or "1쪽" in answer
    first = play.seen()[0]
    assert "<document>" in first["prompt"] and "언제부터야?" in first["prompt"]
    args = first["args"]
    assert args[args.index("--tools") + 1] == "" and "--session-id" in args and "--strict-mcp-config" in args
    session = args[args.index("--session-id") + 1]
    assert w.ai.chat.session == session and w.ai.foot.text().startswith("클로드 아이디")
    play({"say": "네."})
    ask(qapp, w, "고마워")
    again = play.seen()[1]["args"]
    assert again[again.index("--resume") + 1] == session


def test_a_change_waits_for_the_person(qapp, w, play):  # noqa: F811
    play({"say": "연도를 고칩니다."}, {"tool": "replace_text", "args": {"find": "2025", "replace": "2026"}},
         {"say": "고쳤습니다."})
    w.ai.send("연도를 2026으로")
    wait_for(qapp, lambda: texts(w, "aiNew") == ["2026"], 30)
    assert "2025" in w.pdf.doc[0].get_text() and w.ai.chat.turn is not None
    button(w, "바꾸기").click()
    wait_for(qapp, lambda: w.ai.chat.turn is None, 30)
    assert "2026" in w.pdf.doc[0].get_text() and "2025" not in w.pdf.doc[0].get_text()
    assert any("[False] changed" in t for t in texts(w, "aiText"))


def test_wrong_input_never_reaches_the_document(qapp, w, play):  # noqa: F811
    play({"tool": "view_page", "args": {"page": "one"}}, {"tool": "view_page", "args": {"page": 1}}, {"say": "봤습니다."})
    ask(qapp, w, "1쪽 봐줘")
    shown = texts(w, "aiText")
    assert any(t.startswith("[True]") and "page" in t for t in shown) and any("picture image/" in t for t in shown)


def test_sign_in_comes_first(qapp, w, play, monkeypatch):  # noqa: F811
    state = {"in": False, "opened": 0}
    monkeypatch.setattr(claude_code, "signed_in", lambda exe=None: state["in"])
    monkeypatch.setattr(claude_code, "sign_in", lambda exe=None: state.update(opened=state["opened"] + 1))
    play({"say": "안녕하세요."})
    w.ai._poll.setInterval(20)
    w.ai.send("안녕")
    assert "클로드 아이디로 로그인" in texts(w, "cardTitle") and w.ai.chat.turn is None
    button(w, "로그인").click()
    assert state["opened"] == 1
    state["in"] = True  # the person finished in the browser
    wait_for(qapp, lambda: any("안녕하세요" in t for t in texts(w, "aiText")), 30)
    assert "클로드 아이디로 로그인" not in texts(w, "cardTitle")


def test_without_claude_code_the_way_to_get_it_is_shown(qapp, w, play, monkeypatch):  # noqa: F811
    monkeypatch.setattr(claude_code, "find", lambda: None)
    w.ai.send("안녕")
    assert "클로드 코드가 필요합니다" in texts(w, "cardTitle")
    button(w, "API 키로 쓰기").click()
    assert w.ai.way == "api"


def test_a_sign_in_that_ran_out_is_asked_for_again(qapp, w, play):  # noqa: F811
    play({"fail": "Not logged in · Please run /login", "error": "authentication_failed"})
    ask(qapp, w, "안녕")
    assert "클로드 아이디로 로그인" in texts(w, "cardTitle") and "로그인해야" in " ".join(texts(w, "aiError"))


def test_a_lost_talk_starts_anew(qapp, w, play):  # noqa: F811
    w.ai.chat.session = "11111111-1111-1111-1111-111111111111"
    play({"lost": True}, {"say": "다시 시작합니다."})
    ask(qapp, w, "이어서")
    assert any("다시 시작" in t for t in texts(w, "aiText"))
    assert w.ai.chat.session not in (None, "11111111-1111-1111-1111-111111111111")


def test_stopping_ends_claude_code(qapp, w, play):  # noqa: F811
    play({"wait": 60}, {"say": "늦은 답"})
    w.ai.send("오래 걸리는 일")
    turn = w.ai.chat.turn
    wait_for(qapp, lambda: turn._proc is not None, 10)
    began = time.monotonic()
    w.ai._go_clicked()
    assert w.ai.chat.turn is None and time.monotonic() - began < 5 and turn._proc.poll() is not None


def test_marking_filling_and_saving_through_the_cards(qapp, w, play, tmp_path, monkeypatch):  # noqa: F811
    from PySide6.QtWidgets import QFileDialog
    out = tmp_path / "글.txt"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    play({"tool": "highlight_text", "args": {"text": "1,200,000", "note": "금액 확인"}},
         {"tool": "delete_pages", "args": {"pages": "2"}},
         {"tool": "save_text", "args": {}}, {"tool": "list_notes", "args": {}}, {"say": "끝."})
    pages = w.pdf.page_count
    w.ai.send("검토해 줘")
    wait_for(qapp, lambda: any("1,200,000" in t for t in texts(w, "cardTitle") + texts(w, "small")), 30)
    assert not list(w.pdf.doc[0].annots())  # nothing yet
    button(w, "하기").click()
    wait_for(qapp, lambda: any("지울까요" in t for t in texts(w, "cardTitle")), 30)
    assert len(list(w.pdf.doc[0].annots())) == 1
    button(w, "건너뛰기").click()
    wait_for(qapp, lambda: w.ai.chat.turn is None, 30)
    assert w.pdf.page_count == pages and "계약 기간" in out.read_text(encoding="utf-8")
    said = " ".join(texts(w, "aiText"))
    assert "declined" in said and "금액 확인" in said  # the note is read back by list_notes
    w.undo()
    assert not list(w.pdf.doc[0].annots())
