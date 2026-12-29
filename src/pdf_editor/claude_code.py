"""Talks with Claude through Claude Code, signed in with the person's own Claude account.

Claude Code (the `claude` command) is run once for each question, without its own tools: all it can
do is what the panel offers through `panel_bridge`. What is used counts against the person's Claude
plan, not against an API account."""

from __future__ import annotations

import base64
import json
import os
import secrets
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtNetwork import QLocalServer

from . import claude_link, panel_bridge

SETUP_PAGE = "https://code.claude.com/docs/en/setup"
INSTALL = "winget install Anthropic.ClaudeCode"
MAX_PICTURE = 900_000  # bytes; larger pictures go as JPEG, as answers of tools have a size limit
_QUIET = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find() -> str | None:
    """The `claude` command on this computer."""
    found = shutil.which("claude")
    if found:
        return found
    home, local = Path.home(), Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    for path in (home / ".local/bin/claude.exe", local / "Microsoft/WinGet/Links/claude.exe",
                 Path(os.environ.get("APPDATA") or home / "AppData/Roaming") / "npm/claude.cmd"):
        if path.exists():
            return str(path)
    return None


def launch(exe: str) -> list[str]:
    """What starts Claude Code."""
    return [exe]


def signed_in(exe: str | None = None) -> bool:
    """Whether Claude Code holds a sign-in. Asks Claude Code itself; nothing of the sign-in is read."""
    exe = exe or find()
    if not exe:
        return False
    try:
        done = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=20, creationflags=_QUIET, stdin=subprocess.DEVNULL)
        return bool(json.loads(done.stdout).get("loggedIn"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def sign_in(exe: str | None = None) -> bool:
    """Open the sign-in of Claude Code: a browser page for the Claude account, and a small console beside it."""
    exe = exe or find()
    if not exe:
        return False
    subprocess.Popen([exe, "auth", "login", "--claudeai"], creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    return True


def sign_out(exe: str | None = None) -> None:
    exe = exe or find()
    if exe:
        subprocess.run([exe, "auth", "logout"], capture_output=True, timeout=20, creationflags=_QUIET,
                       stdin=subprocess.DEVNULL)


def work_folder() -> Path:
    """Where Claude Code is run from: a folder of ours with nothing in it."""
    base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "JunPDF" / "claude"
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError:
        base = Path(tempfile.gettempdir())
    return base


def bridge_command() -> list[str]:
    exe, args = claude_link.command()
    return [exe, *args[:-1], "pdf_editor.panel_bridge"]


class Desk(QObject):
    """Where the questions of the bridges arrive: a pipe of this window alone."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.name = f"junpdf-ai-{os.getpid()}-{secrets.token_hex(8)}"
        self.turns: dict[str, CodeTurn] = {}
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._connected)
        self.server.listen(self.name)

    def _connected(self) -> None:
        while (sock := self.server.nextPendingConnection()) is not None:
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(sock.deleteLater)

    def _read(self, sock) -> None:
        if not sock.canReadLine():
            return
        try:
            asked = json.loads(bytes(sock.readLine()).decode("utf-8"))
            turn = self.turns[asked["token"]]
            name, args = asked["name"], asked["args"]
        except (ValueError, KeyError, TypeError):
            sock.disconnectFromServer()
            return
        turn.take(sock, name, args)


class CodeTurn(QThread):
    """One question, answered by Claude Code. The same signals as `assistant.Turn`."""

    text = Signal(str)
    wanted = Signal(str, str, dict)
    done = Signal(list, dict, str)      # [{"session": id}] to keep, what was used, a note for the person
    failed = Signal(str, bool)          # what to tell, and whether to ask for the sign-in

    def __init__(self, desk: Desk, model: str, prompt: str, system: str, session: str | None = None,
                 effort: str = "medium", web: bool = False, parent=None):
        super().__init__(parent)
        self.desk, self.model, self.prompt, self.system = desk, model, prompt, system
        self.session, self.resumed = session or str(uuid.uuid4()), session is not None
        self.effort, self.web = effort, web
        self.used = {"input": 0, "output": 0, "cached": 0, "again": 0}
        self.token = secrets.token_hex(16)
        self._calls: dict = {}
        self._proc: subprocess.Popen | None = None
        self._stop = False
        desk.turns[self.token] = self
        self.finished.connect(lambda: desk.turns.pop(self.token, None))

    # ------------------------------------------------------------ in the window's thread
    def take(self, sock, name: str, args: dict) -> None:
        call = secrets.token_hex(6)
        self._calls[call] = sock
        sock.disconnected.connect(lambda: self._calls.pop(call, None))
        self.wanted.emit(call, name, args)

    def answer(self, call: str, content, failed: bool = False) -> None:
        sock = self._calls.pop(call, None)
        if sock is None:
            return
        if isinstance(content, bytes):
            reply = _picture(content)
        else:
            reply = {"text": content, "failed": failed}
        sock.write(json.dumps(reply, ensure_ascii=False).encode("utf-8") + b"\n")
        sock.flush()
        sock.disconnectFromServer()

    def stop(self) -> None:
        self._stop = True
        proc = self._proc
        if proc and proc.poll() is None:
            proc.kill()
        for sock in list(self._calls.values()):
            sock.disconnectFromServer()

    # ------------------------------------------------------------ in the thread
    def command(self, exe: str, config: str) -> list[str]:
        own = ["WebSearch", "WebFetch"] if self.web else []
        return [*launch(exe), "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
                "--model", self.model, "--effort", self.effort, "--system-prompt", self.system,
                "--setting-sources", "", "--disable-slash-commands", "--strict-mcp-config", "--mcp-config", config,
                "--tools", ",".join(own), "--allowedTools", ",".join([f"mcp__{panel_bridge.NAME}", *own]),
                "--permission-prompts", "none", *(["--resume", self.session] if self.resumed
                                                  else ["--session-id", self.session])]

    def _run(self, exe: str, config: str) -> tuple[dict | None, str, str]:
        """The closing line of Claude Code, the kind of error it named, and what it wrote aside."""
        self._proc = proc = subprocess.Popen(
            self.command(exe, config), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=work_folder(), creationflags=_QUIET)
        proc.stdin.write(self.prompt.encode("utf-8"))
        proc.stdin.close()
        closing, error, streamed, wrote = None, "", False, False
        for line in proc.stdout:
            try:
                event = json.loads(line.decode("utf-8"))
            except ValueError:
                continue
            kind = event.get("type")
            if kind == "stream_event":
                inner = event.get("event") or {}
                delta = inner.get("delta") or {}
                if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                    if not streamed and wrote:
                        self.text.emit("\n\n")
                    streamed = wrote = True
                    self.text.emit(delta.get("text", ""))
            elif kind == "assistant":
                error = event.get("error") or error
                if not streamed and not error:  # no pieces came: the whole text at once
                    for block in (event.get("message") or {}).get("content") or []:
                        if block.get("type") == "text" and block.get("text"):
                            self.text.emit(("\n\n" if wrote else "") + block["text"])
                            wrote = True
                streamed = False
            elif kind == "result":
                closing = event
        aside = proc.stderr.read().decode("utf-8", "replace").strip()
        proc.wait()
        return closing, error, aside

    def run(self) -> None:
        exe = find()
        if not exe:
            self.failed.emit("클로드 코드를 찾지 못했습니다.", True)
            return
        config = Path(tempfile.gettempdir()) / f"junpdf-mcp-{self.token}.json"
        cmd = bridge_command()
        config.write_text(json.dumps({"mcpServers": {panel_bridge.NAME: {
            "type": "stdio", "command": cmd[0], "args": [*cmd[1:], self.desk.name, self.token]}}}), encoding="utf-8")
        try:
            closing, error, aside = self._run(exe, str(config))
            told = str((closing or {}).get("result") or "")
            if self.resumed and not self._stop and "No conversation found" in told + aside:
                self.session, self.resumed = str(uuid.uuid4()), False  # the earlier talk is gone: start anew
                closing, error, aside = self._run(exe, str(config))
                told = str((closing or {}).get("result") or "")
        except OSError as ex:
            self.failed.emit(f"클로드 코드를 실행하지 못했습니다: {ex}", False)
            return
        finally:
            config.unlink(missing_ok=True)
        if self._stop:
            self.failed.emit("", False)
            return
        usage = (closing or {}).get("usage") or {}
        for key, name in (("input", "input_tokens"), ("output", "output_tokens"),
                          ("cached", "cache_creation_input_tokens"), ("again", "cache_read_input_tokens")):
            self.used[key] += usage.get(name) or 0
        if closing is None or closing.get("is_error"):
            self.failed.emit(*problem(told or aside, error))
            return
        note = "답이 길어 여기서 끊겼습니다. ‘이어서’라고 하면 계속합니다." if closing.get("stop_reason") == "max_tokens" else ""
        self.done.emit([{"session": closing.get("session_id") or self.session}], self.used, note)


def _picture(png: bytes) -> dict:
    data, kind = png, "image/png"
    if len(png) > MAX_PICTURE:
        import pymupdf
        pix = pymupdf.Pixmap(png)
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)
        data, kind = pix.tobytes("jpeg", jpg_quality=80), "image/jpeg"
    return {"picture": base64.b64encode(data).decode("ascii"), "kind": kind}


def problem(told: str, error: str = "") -> tuple[str, bool]:
    """What to tell the person, and whether the sign-in should be offered."""
    low = told.lower()
    if error == "authentication_failed" or "not logged in" in low or "/login" in low or "oauth" in low:
        return "클로드 아이디로 로그인해야 합니다.", True
    if "limit" in low:
        return f"클로드 요금제의 사용 한도에 닿았습니다. 한도가 풀린 뒤 다시 해 주세요.\n({told})", False
    if not told:
        return "클로드 코드가 답 없이 끝났습니다. 다시 해 주세요.", False
    return f"클로드 코드가 알려 온 문제: {told}", False
