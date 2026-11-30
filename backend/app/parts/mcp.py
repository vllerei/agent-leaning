"""最小 MCP stdio 客户端。

不依赖第三方 MCP SDK：只实现演示节点需要的 initialize / tools/list / tools/call。
server 只允许内置 demo；不接受节点里的任意命令，避免可视化图变成任意命令执行入口。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

SERVER_SCRIPTS: dict[str, Path] = {
    "demo": Path(__file__).resolve().parents[2] / "scripts" / "mcp_demo_server.py",
}
MCP_SERVERS_DIR = Path(__file__).resolve().parents[2] / "mcp_servers"
DEFAULT_TIMEOUT_S = 20
_SERVER_ID = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")


class McpError(RuntimeError):
    """MCP 进程不可达、协议错误或工具调用失败。"""


def spawn_env() -> dict[str, str]:
    """MCP 子进程只拿到最小环境：PATH / 系统目录 / UTF-8，不继承 provider 凭据。"""
    keep = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT"}
    env = {key: value for key, value in os.environ.items() if key in keep}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def server_script(server: str) -> Path | None:
    """输出：server id 对应的脚本；内置优先，其次 mcp_servers/<id>.py；未注册返回 None。"""
    if server in SERVER_SCRIPTS:
        return SERVER_SCRIPTS[server]
    if not _SERVER_ID.fullmatch(server):
        return None
    candidate = MCP_SERVERS_DIR / f"{server}.py"
    return candidate if candidate.is_file() else None


def list_servers() -> list[dict[str, Any]]:
    """输出：内置 + 已导入 MCP server 的摘要。"""
    items = [
        {
            "id": "demo",
            "label": "内置 demo",
            "path": str(SERVER_SCRIPTS["demo"]),
            "builtin": True,
        }
    ]
    if MCP_SERVERS_DIR.exists():
        for path in sorted(MCP_SERVERS_DIR.glob("*.py")):
            server_id = path.stem
            if not _SERVER_ID.fullmatch(server_id):
                continue
            items.append({"id": server_id, "label": server_id, "path": str(path), "builtin": False})
    return items


def import_server(filename: str, content: bytes) -> dict[str, Any]:
    """把上传的 .py 保存到 mcp_servers/；异常：名称非法/重复/非 UTF-8。"""
    stem = Path(filename or "server").stem.lower().replace(" ", "-")
    if not _SERVER_ID.fullmatch(stem):
        raise McpError("server 文件名只能是小写字母、数字、下划线或短横线，且以字母开头")
    if not content:
        raise McpError("文件为空")
    if len(content) > 1_000_000:
        raise McpError("文件超过 1MB")
    try:
        content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise McpError("只支持 UTF-8 的 .py 文件") from exc
    MCP_SERVERS_DIR.mkdir(parents=True, exist_ok=True)
    target = MCP_SERVERS_DIR / f"{stem}.py"
    if target.exists():
        raise McpError(f"server 已存在：{stem}")
    target.write_bytes(content)
    return {"id": stem, "label": stem, "path": str(target), "builtin": False}


async def _read_response(
    process: asyncio.subprocess.Process, message_id: int, timeout_s: float
) -> dict[str, Any]:
    assert process.stdout is not None
    deadline = asyncio.get_running_loop().time() + timeout_s
    while True:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise McpError(f"MCP 响应超时（{timeout_s}s）")
        line = await asyncio.wait_for(process.stdout.readline(), timeout=remaining)
        if not line:
            raise McpError("MCP server 提前退出")
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if payload.get("id") != message_id:
            continue
        if "error" in payload:
            error = payload.get("error") or {}
            raise McpError(f"MCP error {error.get('code')}: {error.get('message')}")
        return dict(payload.get("result") or {})


async def _request(
    process: asyncio.subprocess.Process,
    message_id: int,
    method: str,
    params: dict[str, Any],
    timeout_s: float,
) -> dict[str, Any]:
    assert process.stdin is not None
    process.stdin.write(
        (
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": message_id,
                    "method": method,
                    "params": params,
                },
                ensure_ascii=False,
            )
            + "\n"
        ).encode("utf-8")
    )
    await process.stdin.drain()
    return await _read_response(process, message_id, timeout_s)


async def list_tools(
    server: str = "demo", timeout_s: int = DEFAULT_TIMEOUT_S
) -> list[dict[str, Any]]:
    """输出：MCP server 的 tools/list；异常：McpError。"""
    script = server_script(server)
    if script is None:
        raise McpError(f"未知 MCP server：{server}")
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        str(script),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        cwd=str(script.parent),
        env=spawn_env(),
    )
    try:
        await _request(process, 1, "initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "agent-builder", "version": "0.1.0"},
        }, timeout_s)
        assert process.stdin is not None
        process.stdin.write(
            (
                json.dumps(
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    ensure_ascii=False,
                )
                + "\n"
            ).encode("utf-8")
        )
        await process.stdin.drain()
        result = await _request(process, 2, "tools/list", {}, timeout_s)
        return [item for item in result.get("tools") or [] if isinstance(item, dict)]
    finally:
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=2)
        except TimeoutError:
            process.kill()


async def call_tool(
    server: str,
    tool: str,
    arguments: dict[str, Any],
    *,
    timeout_s: int = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    """调用一个 MCP 工具；输出：`{text, content, raw}`；异常：McpError。"""
    script = server_script(server)
    if script is None:
        raise McpError(f"未知 MCP server：{server}")
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        str(script),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        cwd=str(script.parent),
        env=spawn_env(),
    )
    try:
        await _request(process, 1, "initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "agent-builder", "version": "0.1.0"},
        }, timeout_s)
        assert process.stdin is not None
        process.stdin.write(
            (
                json.dumps(
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    ensure_ascii=False,
                )
                + "\n"
            ).encode("utf-8")
        )
        await process.stdin.drain()
        result = await _request(
            process, 3, "tools/call", {"name": tool, "arguments": arguments}, timeout_s
        )
        content = result.get("content") or []
        text = "\n".join(
            str(item.get("text") or "")
            for item in content
            if isinstance(item, dict) and item.get("type") == "text"
        )
        return {"text": text, "content": content, "raw": result, "tool": tool, "server": server}
    finally:
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=2)
        except TimeoutError:
            process.kill()


__all__ = [
    "McpError",
    "call_tool",
    "import_server",
    "list_servers",
    "list_tools",
    "server_script",
    "SERVER_SCRIPTS",
]
