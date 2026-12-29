"""Talks with Claude about the open document, through the Messages API of Anthropic.

A turn runs in a thread of its own; whatever touches the document is asked of the window, which
answers when it is done (or when the person has decided)."""

from __future__ import annotations

import base64
import ctypes
import os
import queue
import sys
from ctypes import wintypes
from pathlib import Path

import anthropic
from PySide6.QtCore import QThread, Signal

from . import docwork

# The person chooses a family, not a version: the newest model of the family is used, so a new release needs
# no change here. family, name, what it is good for, dollars for a million letters-pieces (read, written, read
# again; of the version known when this was written, for the estimate only), and that version, used until the
# list of models has been fetched.
MODELS = [
    ("opus", "Opus", "가장 꼼꼼함", 4.0, 20.0, 0.2, "claude-opus-5-6"),
    ("sonnet", "Sonnet", "빠르고 절반 값", 2.0, 10.0, 0.1, "claude-sonnet-5-6"),
    ("haiku", "Haiku", "가장 빠르고 저렴", 0.1, 0.5, 0.01, "claude-haiku-5-5"),
    ("fable", "Fable", "가장 뛰어남 · 값 두 배", 8.0, 40.0, 0.2, "claude-fable-5-2"),
]
EFFORTS = [("low", "빠르게"), ("medium", "보통"), ("high", "깊게")]
WEB_SEARCH = {"type": "web_search_20260318", "name": "web_search", "max_uses": 5}
DEFAULT_MODEL = MODELS[0][0]
NO_FALLBACK = "haiku"  # a refusal there is not taken over by another model
FALLBACK_BETA = "server-side-fallback-2026-07-01"
KEYS_PAGE = "https://platform.claude.com/settings/keys"

SYSTEM = """You are the assistant inside JunPDF (준PDF), a PDF viewer and editor. The person is looking at a \
document in the window next to this conversation and asks you about it or asks you to change it.

Each message of the person begins with a short <document> note (file, number of pages, the page they are on) \
and, when they have selected text, a <selection>. You do not have the text of the document until you read it \
with the tools, so read the pages a question is about before you answer, and never answer from what such a \
document usually says. For a short document read all of it at once.

Answer in the language the person writes in. Be brief and concrete: the panel is narrow, so prefer short \
paragraphs and short lists over wide tables. When you state something from the document, say where it stands, \
written like (3쪽), so the person can jump there.

Changing the document: every tool that changes it shows the person what is about to happen, and they accept \
or decline, so say in one line what you are about to do before you call the tool and do not ask for permission in \
words. If something is declined, go on without it. Each accepted change can be undone by the person with Ctrl+Z; \
nothing is saved to the file until they save.
- Words: replace_text, once for each change. `find` must be the text exactly as you read it, and only as much of \
it as is needed to be unambiguous, since every place where it stands is changed. Proofreading means proposing the \
corrections one by one this way. Translation is given as text in the conversation unless the person asks for the \
document itself to be changed; a translation "attached to the document" goes on new pages with add_text_page.
- Reviewing: mark what you found with highlight_text (with a short note saying why) or add_note, instead of only \
listing it, when the person asks you to mark, check or review the document itself.
- Personal data: redact_text removes text for good. Read first, then redact each item exactly as it stands; tell \
the person that it cannot be brought back after saving.
- Forms: list_form_fields first, then fill_form with the names exactly as listed. Ask for values you do not have; \
never invent a person's details.
- Bookmarks: get_outline reads them, set_outline replaces them all, so include the ones that should stay.
- Pages: delete_pages, rotate_pages, move_page. Page numbers change after a page is deleted or moved, so work \
from the back or read again.

New files: save_tables (Excel), extract_pages (PDF), save_text, save_page_images. The person chooses where.

Tables and figures: read them with get_tables. A scanned page has no text: look at it with view_page. Notes and \
highlights already in the document are read with list_notes.

If something cannot be done with these tools, say so plainly and name what in JunPDF does it, if you know."""

TOOLS = [{**t, "eager_input_streaming": True} for t in docwork.TOOLS]

# ---------------------------------------------------------------- the key, kept by Windows
_TARGET = "JunPDF/Anthropic API key"


class _Credential(ctypes.Structure):
    _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]


def _vault():
    lib = ctypes.WinDLL("advapi32", use_last_error=True)
    lib.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                              ctypes.POINTER(ctypes.POINTER(_Credential))]
    lib.CredWriteW.argtypes = [ctypes.POINTER(_Credential), wintypes.DWORD]
    lib.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    lib.CredFree.argtypes = [ctypes.c_void_p]
    return lib


def saved_key(target: str = _TARGET) -> str | None:
    """The API key the person gave, from the Credential Manager of Windows."""
    if sys.platform != "win32":
        return None
    lib, found = _vault(), ctypes.POINTER(_Credential)()
    if not lib.CredReadW(target, 1, 0, ctypes.byref(found)):
        return None
    try:
        c = found.contents
        return ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize).decode("utf-8") or None
    finally:
        lib.CredFree(found)


def save_key(key: str, target: str = _TARGET) -> None:
    data = key.strip().encode("utf-8")
    blob = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    c = _Credential(Type=1, TargetName=target, CredentialBlobSize=len(data), CredentialBlob=blob,
                    Persist=2, UserName="JunPDF")
    if not _vault().CredWriteW(ctypes.byref(c), 0):
        raise ctypes.WinError(ctypes.get_last_error())


def forget_key(target: str = _TARGET) -> None:
    if sys.platform == "win32":
        _vault().CredDeleteW(target, 1, 0)


def has_credentials() -> bool:
    """A key given here, or what the tools of Anthropic have set up on this computer."""
    if saved_key() or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    home = os.environ.get("ANTHROPIC_CONFIG_DIR") or os.path.join(
        os.environ.get("APPDATA") or str(Path.home() / ".config"), "Anthropic" if os.name == "nt" else "anthropic")
    return any(Path(home, "credentials").glob("*.json"))  # of `ant auth login`; only looked for, never read


def client() -> anthropic.Anthropic:
    key = saved_key()
    return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()


# ---------------------------------------------------------------- what it costs
def model_info(model: str) -> tuple:
    """The family a setting or a model id belongs to; the first one if it is none we know."""
    return next((m for m in MODELS if m[0] == model or f"-{m[0]}-" in str(model)), MODELS[0])


def newest(models) -> dict:
    """From the list of models of the API: for each family the id and the name of its newest model."""
    found: dict = {}
    for m in models:
        family = next((f for f, *_ in MODELS if str(m.id).startswith(f"claude-{f}-")), None)
        if family and (family not in found or m.created_at > found[family][2]):
            found[family] = (m.id, getattr(m, "display_name", None) or m.id, m.created_at)
    return {family: {"id": i, "name": name} for family, (i, name, _) in found.items()}


def model_id(family: str, found: dict | None = None) -> str:
    """The model to ask for: the newest of the family as last fetched, else the one known here."""
    family = model_info(family)[0]
    return ((found or {}).get(family) or {}).get("id") or model_info(family)[6]


class Models(QThread):
    """Fetches which models there are now. Costs nothing; says nothing when it cannot."""

    found = Signal(dict)

    def run(self) -> None:
        try:
            got = newest(client().models.list(limit=100))
        except Exception:  # noqa: BLE001 - the versions known here are used
            return
        if got:
            self.found.emit(got)


def cost(model: str, used: dict) -> float:
    """Dollars for what a conversation used; an estimate from the list prices."""
    _, _, _, read, written, again, _ = model_info(model)
    return (used.get("input", 0) * read + used.get("cached", 0) * read * 1.25 + used.get("again", 0) * again
            + used.get("output", 0) * written) / 1_000_000


def problem(ex: BaseException) -> tuple[str, bool]:
    """What to tell the person, and whether the key should be asked for again."""
    text = str(getattr(ex, "message", "") or ex)
    if isinstance(ex, anthropic.AuthenticationError):
        return "API 키가 맞지 않거나 더는 쓸 수 없습니다. 키를 다시 넣어 주세요.", True
    if isinstance(ex, anthropic.PermissionDeniedError):
        return "이 키로는 이 모델을 쓸 수 없습니다. 설정에서 다른 모델을 골라 보세요.", False
    if isinstance(ex, anthropic.NotFoundError):
        return "고른 모델을 찾을 수 없습니다. 설정에서 다른 모델을 골라 보세요.", False
    if isinstance(ex, anthropic.RateLimitError):
        return "지금은 요청이 많아 받아 주지 않습니다. 잠시 뒤에 다시 해 주세요.", False
    if isinstance(ex, anthropic.APIStatusError):
        if "credit balance" in text:
            return ("Anthropic Console 계정에 남은 금액이 없습니다. Console의 Billing에서 충전한 뒤 다시 해 주세요. "
                    "(클로드 구독 요금제와는 별개입니다.)"), False
        if ex.status_code >= 500:
            return "Anthropic 서버에 문제가 있습니다. 잠시 뒤에 다시 해 주세요.", False
        return f"요청을 받아 주지 않았습니다: {text}", False
    if isinstance(ex, anthropic.APIConnectionError):
        return "인터넷에 연결할 수 없습니다. 연결을 확인하고 다시 해 주세요.", False
    if "authentication" in text.lower() or "api_key" in text.lower():
        return "API 키가 없습니다. 키를 넣어 주세요.", True
    return f"문제가 생겼습니다: {text or ex.__class__.__name__}", False


class Stopped(Exception):
    pass


class Turn(QThread):
    """One question and everything Claude does until its answer is complete."""

    text = Signal(str)                  # the next piece of the answer
    wanted = Signal(str, str, dict)     # a tool call: id, name, input. Answer with answer().
    done = Signal(list, dict, str)      # messages to keep, what was used, a note for the person
    failed = Signal(str, bool)          # what to tell, and whether to ask for the key

    def __init__(self, model: str, messages: list, parent=None, effort: str = "medium", web: bool = False):
        super().__init__(parent)
        self.model, self.effort, self.web = model, effort, web
        self.messages = list(messages)
        self.used = {"input": 0, "output": 0, "cached": 0, "again": 0}
        self._answers: queue.Queue = queue.Queue()
        self._stop = False
        self._plain = False  # after a refused request: without the extras

    def answer(self, call: str, content, failed: bool = False) -> None:
        """The result of a tool call: text, or the bytes of a PNG picture."""
        self._answers.put((call, content, failed))

    def stop(self) -> None:
        self._stop = True
        self._answers.put(None)

    # ------------------------------------------------------------ in the thread
    def _request(self) -> dict:
        tools = list(docwork.TOOLS) if self._plain else TOOLS + ([WEB_SEARCH] if self.web else [])
        kw = dict(model=self.model, max_tokens=32000, system=SYSTEM, messages=self.messages,
                  tools=tools, thinking={"type": "adaptive"},
                  output_config={"effort": self.effort}, cache_control={"type": "ephemeral"})
        if not self._plain and NO_FALLBACK not in self.model:
            kw.update(betas=[FALLBACK_BETA], fallbacks="default")
        return kw

    def _ask(self, api):
        with api.beta.messages.stream(**self._request()) as stream:
            for event in stream:
                if self._stop:
                    raise Stopped
                if event.type == "text":
                    self.text.emit(event.text)
            return stream.get_final_message()

    def _count(self, usage) -> None:
        for key, name in (("input", "input_tokens"), ("output", "output_tokens"),
                          ("cached", "cache_creation_input_tokens"), ("again", "cache_read_input_tokens")):
            self.used[key] += getattr(usage, name, 0) or 0

    def _result(self, block) -> dict:
        try:
            args = docwork.check(block.name, block.input)
        except ValueError as ex:
            return {"type": "tool_result", "tool_use_id": block.id, "is_error": True, "content": str(ex)}
        self.wanted.emit(block.id, block.name, args)
        got = self._answers.get()
        if got is None or self._stop:
            raise Stopped
        _, content, failed = got
        if isinstance(content, bytes):
            content = [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                    "data": base64.standard_b64encode(content).decode()}}]
        return {"type": "tool_result", "tool_use_id": block.id, "content": content, **({"is_error": True} if failed else {})}

    def run(self) -> None:
        note = ""
        try:
            api = client()
            while True:
                try:
                    msg = self._ask(api)
                except anthropic.BadRequestError:
                    if self._plain:
                        raise
                    self._plain = True  # an extra this account or model does not take
                    continue
                self._count(msg.usage)
                if msg.stop_reason == "refusal":
                    self.failed.emit("클로드가 이 요청에는 답하지 않았습니다. 다르게 물어봐 주세요.", False)
                    return
                self.messages.append({"role": "assistant", "content": msg.content})
                if msg.stop_reason == "pause_turn":
                    continue
                if msg.stop_reason != "tool_use":
                    if msg.stop_reason == "max_tokens":
                        note = "답이 길어 여기서 끊겼습니다. ‘이어서’라고 하면 계속합니다."
                    break
                calls = [b for b in msg.content if b.type == "tool_use"]
                self.messages.append({"role": "user", "content": [self._result(b) for b in calls]})
            self.done.emit(self.messages, self.used, note)
        except Stopped:
            self.failed.emit("", False)
        except Exception as ex:  # noqa: BLE001 - told to the person
            self.failed.emit(*problem(ex))
