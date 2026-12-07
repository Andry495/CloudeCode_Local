from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from cloudecode.paths import apply_portable_env, root
from cloudecode.tools import TOOLS


def read_message(stream) -> dict | None:
    header = b""
    while b"\r\n\r\n" not in header:
        chunk = stream.read(1)
        if not chunk:
            return None
        header += chunk
        if len(header) > 65536:
            raise RuntimeError("слишком длинный заголовок MCP")
    length = 0
    for line in header.split(b"\r\n\r\n", 1)[0].decode("ascii", "replace").split("\r\n"):
        if line.lower().startswith("content-length:"):
            length = int(line.split(":", 1)[1].strip())
    body = b""
    while len(body) < length:
        chunk = stream.read(length - len(body))
        if not chunk:
            return None
        body += chunk
    return json.loads(body.decode("utf-8"))


def write_message(stream, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    stream.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
    stream.flush()


def handle(message: dict, server: str, workspace: Path) -> dict | None:
    method = message.get("method", "")
    msg_id = message.get("id")
    if msg_id is None:
        return None
    if method == "initialize":
        result = {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": f"cloudecode-{server}", "version": "1.0.0"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {
            "tools": [
                {"name": tool["name"], "description": tool["description"], "inputSchema": tool["schema"]}
                for tool in TOOLS.get(server, [])
            ]
        }
    elif method == "tools/call":
        params = message.get("params") or {}
        name = params.get("name", "")
        arguments = params.get("arguments") or {}
        matched = next((tool for tool in TOOLS.get(server, []) if tool["name"] == name), None)
        if matched is None:
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32602, "message": f"нет инструмента {name}"}}
        try:
            outcome = matched["fn"](workspace, arguments)
            text = outcome.get("text") or json.dumps(outcome, ensure_ascii=False)
            result = {"content": [{"type": "text", "text": text}], "isError": not outcome.get("ok", False)}
        except Exception as exc:
            result = {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    else:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"неизвестный метод {method}"}}
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def serve(server: str, workspace: Path) -> int:
    if server not in TOOLS:
        print(f"неизвестный MCP-сервер: {server}", file=sys.stderr)
        return 2
    workspace.mkdir(parents=True, exist_ok=True)
    incoming = sys.stdin.buffer
    outgoing = sys.stdout.buffer
    while True:
        message = read_message(incoming)
        if message is None:
            return 0
        response = handle(message, server, workspace)
        if response is not None:
            write_message(outgoing, response)


def main(argv: list[str] | None = None) -> int:
    apply_portable_env()
    parser = argparse.ArgumentParser(prog="cloudecode-mcp")
    parser.add_argument("server")
    parser.add_argument("--workspace", default="")
    args = parser.parse_args(argv)
    workspace = Path(args.workspace).resolve() if args.workspace else root() / "work"
    return serve(args.server, workspace)


if __name__ == "__main__":
    raise SystemExit(main())
