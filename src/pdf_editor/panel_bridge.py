"""Hands what Claude Code asks of the document to the window that is showing it.

Claude Code starts this as an MCP server (`-m pdf_editor.panel_bridge <pipe> <token>`). It holds no
document itself: every tool call goes through a named pipe to the panel of the running program,
which works on the open document and asks the person before a change. Run by the panel only."""

from __future__ import annotations

import json
import sys
import time

from . import docwork

NAME = "junpdf"
VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18")


def ask(pipe: str, message: dict, wait: float = 15.0) -> dict:
    """Send one question to the window and wait for its answer, however long the person takes."""
    end = time.monotonic() + wait
    while True:
        try:
            with open(rf"\\.\pipe\{pipe}", "r+b", buffering=0) as f:
                f.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
                data = b""
                while not data.endswith(b"\n"):
                    piece = f.read(65536)
                    if not piece:
                        break
                    data += piece
            return json.loads(data.decode("utf-8"))
        except FileNotFoundError:
            raise ConnectionError("the JunPDF window is gone") from None
        except OSError:  # all ends of the pipe are busy for a moment
            if time.monotonic() > end:
                raise
            time.sleep(0.05)


def _call(pipe: str, token: str, name: str, args) -> dict:
    try:
        args = docwork.check(name, args)
        got = ask(pipe, {"token": token, "name": name, "args": args})
    except (ValueError, OSError) as ex:
        return {"content": [{"type": "text", "text": str(ex) or type(ex).__name__}], "isError": True}
    if got.get("picture"):
        content = [{"type": "image", "data": got["picture"], "mimeType": got.get("kind", "image/png")}]
    else:
        content = [{"type": "text", "text": str(got.get("text", ""))}]
    return {"content": content, "isError": bool(got.get("failed"))}


def answer(pipe: str, token: str, message: dict) -> dict | None:
    method, params = message.get("method"), message.get("params") or {}
    if "id" not in message or not isinstance(method, str):
        return None
    if method == "initialize":
        asked = params.get("protocolVersion")
        result = {"protocolVersion": asked if asked in VERSIONS else VERSIONS[-1], "capabilities": {"tools": {}},
                  "serverInfo": {"name": NAME, "version": "1"}}
    elif method == "tools/list":
        result = {"tools": [{"name": t["name"], "description": t["description"], "inputSchema": t["input_schema"]}
                            for t in docwork.TOOLS]}
    elif method == "tools/call":
        result = _call(pipe, token, params.get("name"), params.get("arguments") or {})
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601, "message": f"unknown: {method}"}}
    return {"jsonrpc": "2.0", "id": message["id"], "result": result}


def main(argv: list[str]) -> int:
    from .mcp_server import _pipes  # stdout kept for the protocol alone
    if len(argv) != 2 or (pipes := _pipes()) is None:
        return 1
    lines, out = pipes
    for line in lines:
        try:
            message = json.loads(line.decode("utf-8"))
        except ValueError:
            continue
        reply = answer(argv[0], argv[1], message) if isinstance(message, dict) else None
        if reply is not None:
            out.write(json.dumps(reply, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")
            out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
