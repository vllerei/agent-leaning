"""命令节点 / command_result 路由的最小闭环。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.parts.nodes.command import CommandConfig, make_command
from app.parts.routers.command_result import command_result


def test_command_node_runs_echo() -> None:
    events: list[tuple[str, dict]] = []

    class Events:
        def publish(self, event, **payload):
            events.append((event, payload))

    runtime = SimpleNamespace(events=Events())
    node = make_command(
        CommandConfig(command="echo {prompt}", cwd=".", timeout_s=5),
        runtime,  # type: ignore[arg-type]
    )

    async def scenario():
        return await node({"task": "hello"}, {})

    result = asyncio.run(scenario())
    assert result["ok"] is True
    assert result["exit_code"] == 0
    assert "hello" in result["stdout"]
    assert events


def test_command_result_routes_ok_and_fail() -> None:
    assert command_result({"ok": True}, None) == "pass"
    assert command_result({"ok": False}, None) == "fail"
    assert command_result({"exit_code": 0}, None) == "pass"
    assert command_result({"exit_code": 2}, None) == "fail"
