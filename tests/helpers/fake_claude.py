"""Stands in for Claude Code in tests: prints what it would print, and uses the tools it was given.

What to play comes from the file named in JUNPDF_FAKE_PLAY: a list of steps,
{"say": text} | {"tool": name, "args": {...}} | {"fail": text, "error": kind} | {"wait": seconds}."""

import json
import os
import subprocess
import sys
import time


def out(**event):
    sys.stdout.write(json.dumps(event, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    value = lambda name: args[args.index(name) + 1] if name in args else None  # noqa: E731
    session = value("--session-id") or value("--resume")
    prompt = sys.stdin.buffer.read().decode("utf-8")
    with open(os.environ["JUNPDF_FAKE_PLAY"], encoding="utf-8") as f:
        play = json.load(f)
    with open(os.environ["JUNPDF_FAKE_PLAY"] + ".seen", "a", encoding="utf-8") as f:
        f.write(json.dumps({"args": args, "prompt": prompt}, ensure_ascii=False) + "\n")
    if value("--resume") and play and play[0].get("lost"):
        sys.stderr.write(f"No conversation found with session ID: {session}\n")
        return 1
    play = [step for step in play if "lost" not in step]
    with open(value("--mcp-config"), encoding="utf-8") as f:
        server = next(iter(json.load(f)["mcpServers"].values()))
    tools, n = None, 0

    def rpc(method, params):
        nonlocal tools, n
        if tools is None:
            tools = subprocess.Popen([server["command"], *server["args"]], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE)
        n += 1
        tools.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params}).encode() + b"\n")
        tools.stdin.flush()
        return json.loads(tools.stdout.readline().decode("utf-8"))["result"]

    out(type="system", subtype="init", session_id=session)
    said = ""
    for step in play:
        if "wait" in step:
            time.sleep(step["wait"])
        elif "fail" in step:
            out(type="assistant", error=step.get("error"), message={"content": [{"type": "text", "text": step["fail"]}]})
            out(type="result", subtype="success", is_error=True, result=step["fail"], session_id=session)
            return 1
        elif "say" in step:
            for piece in step["say"].split(" "):
                out(type="stream_event", event={"type": "content_block_delta",
                                                "delta": {"type": "text_delta", "text": piece + " "}})
            out(type="assistant", message={"content": [{"type": "text", "text": step["say"]}]})
            said = step["say"]
        else:
            if tools is None:
                rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
                assert step["tool"] in [t["name"] for t in rpc("tools/list", {})["tools"]]
            got = rpc("tools/call", {"name": step["tool"], "arguments": step.get("args", {})})
            first = got["content"][0]
            shown = first.get("text") or f"picture {first.get('mimeType')}"
            out(type="assistant", message={"content": [{"type": "text", "text": f"[{got['isError']}] {shown}"}]})
    if tools is not None:
        tools.stdin.close()
        tools.wait(10)
    out(type="result", subtype="success", is_error=False, result=said, session_id=session, stop_reason="end_turn",
        usage={"input_tokens": 100, "output_tokens": 20})
    return 0


if __name__ == "__main__":
    sys.exit(main())
