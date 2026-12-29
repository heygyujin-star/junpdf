"""Tell the Claude apps on this PC where the JunPDF server is, so they can use its document tools.

Each app keeps its local MCP servers in a JSON file, under "mcpServers". Only our own entry there is
written or taken away; the rest of the file stays as it is, and a copy of it is kept before the first
change. The app reads the file when it starts, so it has to be started anew afterwards."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

KEY = "junpdf"
MODULE = "pdf_editor.mcp_server"
PACKAGE = "Claude_pzs8sxrjxfjjc"  # the Claude app from the Store
CONFIG = "claude_desktop_config.json"
DESKTOP, CODE = "desktop", "code"
NAMES = {DESKTOP: "클로드 앱", CODE: "클로드 코드"}


class LinkError(Exception):
    """Why the connection could not be made, in words for the user."""


@dataclass(frozen=True)
class Target:
    kind: str  # DESKTOP or CODE
    name: str  # shown to the user
    path: Path  # the file of the app that lists its servers
    installed: bool  # whether the app seems to be on this PC
    connected: bool  # whether JunPDF stands in the file, with the command of this program


def command() -> tuple[str, list[str]]:
    """How the apps start the server: the program that runs now, without a console window."""
    exe = Path(sys.executable)
    quiet = exe.with_name("pythonw.exe")
    if exe.name.lower() == "python.exe" and quiet.exists():  # run from the source
        exe = quiet
    return str(exe), ["-P", "-m", MODULE]


def entry(kind: str, cmd: tuple[str, list[str]] | None = None) -> dict:
    """Our server as the file of the app wants it."""
    exe, args = cmd or command()
    found = {"command": exe, "args": list(args)}
    return {"type": "stdio", **found} if kind == CODE else found


# ---------------------------------------------------------------------- where the files are
def _moved_away(folder: Path) -> bool:
    """The app leaves a note in a folder whose data it took elsewhere."""
    try:
        return any(folder.glob(".user-data-left.*"))
    except OSError:
        return False


def desktop_config(env=None) -> tuple[Path, bool]:
    """The settings file of the Claude desktop app, and whether the app seems installed.

    Newer versions keep their data in %LOCALAPPDATA%\\Claude-Data\\<id>, outside the package. Before
    that the Store version had it in its package folder, to which Windows redirects %APPDATA%\\Claude
    for the app alone, and the version with the classic installer in the real %APPDATA%\\Claude."""
    env = os.environ if env is None else env
    local, roaming = Path(env.get("LOCALAPPDATA") or "."), Path(env.get("APPDATA") or ".")
    package = local / "Packages" / PACKAGE
    try:
        homes = [d for d in (local / "Claude-Data").iterdir() if d.is_dir()]
    except OSError:
        homes = []
    with_file = [d for d in homes if (d / CONFIG).is_file()]
    if with_file:
        return max(with_file, key=lambda d: (d / CONFIG).stat().st_mtime) / CONFIG, True
    if homes:
        named = [d for d in homes if d.name.lower() == PACKAGE.lower()]
        return (named or sorted(homes))[0] / CONFIG, True
    in_package = package / "LocalCache" / "Roaming" / "Claude"
    if package.is_dir() and not _moved_away(in_package):
        return in_package / CONFIG, True
    classic = roaming / "Claude"
    return classic / CONFIG, classic.is_dir() and not _moved_away(classic)


def code_config(env=None, home: Path | None = None) -> tuple[Path, bool]:
    """The file where Claude Code keeps the servers of the user, and whether it seems installed."""
    env = os.environ if env is None else env
    home = Path(home) if home else Path.home()
    folder = env.get("CLAUDE_CONFIG_DIR")
    path = (Path(folder) if folder else home) / ".claude.json"
    return path, path.is_file() or (home / ".claude").is_dir() or shutil.which("claude") is not None


# ---------------------------------------------------------------------- reading and writing
def _read(path: Path) -> tuple[dict, bytes | None]:
    """The settings and the bytes they were read from; an empty start when there is no file."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}, None
    except OSError as ex:
        raise LinkError(f"설정 파일을 읽을 수 없습니다.\n{path}\n{ex}") from None
    if not raw.strip():
        return {}, raw
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except ValueError:
        raise LinkError(f"설정 파일의 내용이 올바른 JSON이 아니어서 건드리지 않았습니다.\n{path}\n"
                        "파일을 직접 고친 뒤 다시 시도하세요.") from None
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
        raise LinkError(f"설정 파일의 구조가 예상과 달라서 건드리지 않았습니다.\n{path}")
    return data, raw


def _same(found, wanted: dict) -> bool:
    return isinstance(found, dict) and found.get("command") == wanted["command"] and found.get("args") == wanted["args"]


def is_connected(path: Path, kind: str = DESKTOP, cmd: tuple[str, list[str]] | None = None) -> bool:
    try:
        data, _ = _read(Path(path))
    except LinkError:
        return False
    return _same(data.get("mcpServers", {}).get(KEY), entry(kind, cmd))


def _indent(raw: bytes | None):
    """The indentation the file is written with, to write it the same way."""
    for line in (raw or b"").splitlines()[1:]:
        if line.strip():
            lead = line[:len(line) - len(line.lstrip())]
            return "\t" if lead.startswith(b"\t") else (len(lead) or None)
    return 2 if not (raw or b"").strip() else None


def _write(path: Path, data: dict, raw: bytes | None) -> None:
    indent = _indent(raw)
    text = json.dumps(data, indent=indent, ensure_ascii=False, separators=None if indent else (",", ":"))
    if raw is None or raw.endswith(b"\n"):
        text += "\n"
    new = text.encode("utf-8")
    if raw is not None and b"\r\n" in raw:
        new = new.replace(b"\n", b"\r\n")
    if raw is not None and raw.startswith(b"\xef\xbb\xbf"):
        new = b"\xef\xbb\xbf" + new
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        backup = path.with_name(path.name + ".bak")
        if raw is not None and not backup.exists():  # as it was before we ever touched it
            backup.write_bytes(raw)
        fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(new)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    except OSError as ex:
        raise LinkError(f"설정 파일에 쓸 수 없습니다.\n{path}\n{ex}") from None


def _change(path: Path, change) -> bool:
    """Read the file, let ``change(servers)`` say whether it altered them, and write it back if so."""
    for _ in range(3):
        data, raw = _read(path)
        servers = dict(data.get("mcpServers", {}))
        if not change(servers):
            return False
        data["mcpServers"] = servers
        try:
            now = path.read_bytes()
        except OSError:
            now = None
        if now == raw:  # the app did not write it meanwhile
            _write(path, data, raw)
            return True
    raise LinkError(f"다른 프로그램이 설정 파일을 계속 바꾸고 있습니다. 잠시 뒤 다시 시도하세요.\n{path}")


# ---------------------------------------------------------------------- for the program
def targets() -> list[Target]:
    """The Claude apps that can be connected, as they stand now."""
    out = []
    for kind, (path, installed) in ((DESKTOP, desktop_config()), (CODE, code_config())):
        out.append(Target(kind, NAMES[kind], path, installed, is_connected(path, kind)))
    return out


def connect(target: Target, cmd: tuple[str, list[str]] | None = None) -> bool:
    """Put JunPDF into the file of the app. False if it stood there already; LinkError if it cannot be done."""
    wanted = entry(target.kind, cmd)

    def put(servers: dict) -> bool:
        if _same(servers.get(KEY), wanted):
            return False
        servers[KEY] = wanted
        return True
    return _change(Path(target.path), put)


def disconnect(target: Target) -> bool:
    """Take JunPDF out of the file of the app. False if it was not there."""
    return _change(Path(target.path), lambda servers: servers.pop(KEY, None) is not None)
