"""最小 MCP stdio server：只用于本地演示 MCP 工具节点。

协议是 JSON-RPC 2.0，一行一条消息；支持 initialize / tools/list / tools/call。
不读环境变量、不访问网络，工具只有 echo 和 add。
"""

from __future__ import annotations

import json
import sys
from typing import Any

TOOLS: list[dict[str, Any]] = [
    {
        "name": "echo",
        "description": "原样回显 text",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    },
    {
        "name": "add",
        "description": "两个数字相加",
        "inputSchema": {
            "type": "object",
            "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
            "required": ["a", "b"],
        },
    },
]


def call_tool(name: str, args: dict[str, Any]) -> str:
    if name == "echo":
        return str(args.get("text") or "")
    if name == "add":
        return str(float(args.get("a") or 0) + float(args.get("b") or 0))
    raise ValueError(f"未知工具：{name}")


def reply(message_id: Any, result: Any) -> None:
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": message_id, "result": result}, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def error(message_id: Any, code: int, message: str) -> None:
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": message}}, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> None:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "id" not in message:
            continue
        method = message.get("method")
        params = message.get("params") or {}
        try:
            if method == "initialize":
                reply(message["id"], {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "agent-builder-demo", "version": "0.1.0"},
                })
            elif method == "tools/list":
                reply(message["id"], {"tools": TOOLS})
            elif method == "tools/call":
                name = str(params.get("name") or "")
                result = call_tool(name, dict(params.get("arguments") or {}))
                reply(message["id"], {"content": [{"type": "text", "text": result}], "isError": False})
            else:
                error(message["id"], -32601, f"Method not found: {method}")
        except Exception as exc:  # noqa: BLE001 - demo server 把错误回给客户端
            error(message["id"], -32000, str(exc))


if __name__ == "__main__":
    main()
