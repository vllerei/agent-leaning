"""W1/W2 能力节点：MCP、Skill、子 Agent、记忆、文件、审批闸。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.config import Settings
from app.parts.approval import ApprovalRequiredError, require_approval
from app.parts.nodes.file import FileConfig, make_file
from app.parts.nodes.mcp_tool import McpToolConfig, make_mcp_tool
from app.parts.nodes.memory import (
    MemoryReadConfig,
    MemoryWriteConfig,
    make_memory_read,
    make_memory_write,
)
from app.parts.nodes.skill import SkillConfig, make_skill
from app.parts.nodes.subagent import SubagentConfig, make_subagent
from app.parts.providers.memory import SqliteMemoryProvider


class _Events:
    def __init__(self) -> None:
        self.published: list[tuple[str, dict[str, Any]]] = []

    def publish(self, event: str, **kwargs: Any) -> None:
        self.published.append((event, kwargs))


def fake_runtime(tmp_path, **extra: Any):
    settings = Settings(data_dir=tmp_path, workspace_dir=tmp_path / "workspace")
    values = {
        "settings": settings,
        "memory": SqliteMemoryProvider(tmp_path / "memory.sqlite"),
        "events": _Events(),
        "run_id": "run_test",
        "mode": "mock",
        "subgraph_depth": 0,
    }
    values.update(extra)
    return SimpleNamespace(**values)


def test_approval_gate_blocks_without_approved() -> None:
    with pytest.raises(ApprovalRequiredError):
        require_approval({}, True, "write")
    require_approval({"approval": {"decision": "approved"}}, True, "write")


def test_memory_write_then_read(tmp_path) -> None:
    runtime = fake_runtime(tmp_path)
    async def scenario():
        write = make_memory_write(MemoryWriteConfig(namespace="t", key="k", value="v"), runtime)
        read = make_memory_read(MemoryReadConfig(namespace="t", key="k"), runtime)
        await write({"task": "x"}, None)
        return await read({"task": "x"}, None)
    result = asyncio.run(scenario())
    assert "v" in result["messages"][0]["content"]


def test_file_jail_and_roundtrip(tmp_path) -> None:
    runtime = fake_runtime(tmp_path)
    async def scenario():
        write = make_file(
            FileConfig(
                mode="write", path="a.txt", content="hello", requires_approval=True
            ),
            runtime,
        )
        await write({"task": "x", "approval": {"decision": "approved"}}, None)
        read = make_file(FileConfig(mode="read", path="a.txt"), runtime)
        return await read({"task": "x"}, None)
    result = asyncio.run(scenario())
    assert "hello" in result["messages"][0]["content"]
    with pytest.raises(ValueError):
        make_file(FileConfig(mode="read", path="../escape.txt"), runtime)
        asyncio.run(
            make_file(FileConfig(mode="read", path="../escape.txt"), runtime)(
                {"task": "x"}, None
            )
        )


def test_mcp_demo_tool(tmp_path) -> None:
    runtime = fake_runtime(tmp_path)
    async def scenario():
        node = make_mcp_tool(
            McpToolConfig(server="demo", tool="echo", arguments={"text": "mcp-ok"}),
            runtime,
        )
        return await node({"task": "x"}, None)
    result = asyncio.run(scenario())
    assert "mcp-ok" in result["messages"][0]["content"]


def test_skill_injects_system_message(tmp_path) -> None:
    runtime = fake_runtime(tmp_path)
    async def scenario():
        node = make_skill(SkillConfig(skill_id="citations"), runtime)
        return await node({"task": "x"}, None)
    result = asyncio.run(scenario())
    assert result["messages"][0]["role"] == "system"
    assert "来源" in result["messages"][0]["content"] or "引用" in result["messages"][0]["content"]


def test_subagent_delegates_to_runtime(tmp_path) -> None:
    seen: dict[str, Any] = {}
    async def subagent(graph_id, task, mode, depth):
        seen.update(graph_id=graph_id, task=task, mode=mode, depth=depth)
        return {
            "answer": "child-answer",
            "run_id": "run_child",
            "status": "completed",
            "graph_id": graph_id,
        }
    runtime = fake_runtime(tmp_path, subagent=subagent)
    async def scenario():
        node = make_subagent(SubagentConfig(graph_id="child"), runtime)
        return await node({"task": "parent-task"}, None)
    result = asyncio.run(scenario())
    assert seen == {"graph_id": "child", "task": "parent-task", "mode": "mock", "depth": 1}
    assert "child-answer" in result["messages"][0]["content"]


def test_import_mcp_server(tmp_path, monkeypatch) -> None:
    from app.parts import mcp as mcp_module
    monkeypatch.setattr(mcp_module, "MCP_SERVERS_DIR", tmp_path)
    created = mcp_module.import_server("hello.py", b"print('ok')\n")
    assert created["id"] == "hello"
    assert mcp_module.server_script("hello") == tmp_path / "hello.py"
    with pytest.raises(mcp_module.McpError):
        mcp_module.import_server("hello.py", b"print('again')\n")


def test_import_skill(tmp_path, monkeypatch) -> None:
    from app import skills as skills_module
    monkeypatch.setattr(skills_module, "SKILLS_DIR", tmp_path)
    skill = skills_module.import_skill("x.json", '{"id":"x","label":"X","prompt":"be x"}')
    assert skill.id == "x"
    assert skills_module.load_skills()["x"].prompt == "be x"


def test_subagent_emits_child_run_link(tmp_path) -> None:
    published = []
    class Events:
        def publish(self, event, **kwargs):
            published.append((event, kwargs))
    async def subagent(graph_id, task, mode, depth):
        return {"answer": "ok", "run_id": "run_child", "status": "completed", "graph_id": graph_id}
    runtime = fake_runtime(tmp_path, subagent=subagent, events=Events())
    async def scenario():
        node = make_subagent(SubagentConfig(graph_id="child"), runtime)
        return await node({"task": "x"}, None)
    asyncio.run(scenario())
    payload = published[0][1]["payload"]
    assert payload["child_run_id"] == "run_child"
    assert payload["child_graph_id"] == "child"


def test_tool_executor_merges_skill_tools(tmp_path) -> None:
    from app.parts.nodes.tool_executor import ToolExecutorConfig, make_tool_executor
    seen = {}
    class Tools:
        async def execute(self, **kwargs):
            seen.update(kwargs)
            from app.parts.providers.tools import ToolResult
            return ToolResult(ok=True, result={"ok": True})
    runtime = fake_runtime(tmp_path, tools=Tools())
    async def scenario():
        node = make_tool_executor(ToolExecutorConfig(skill_ids=["toolsmith"]), runtime)
        return await node({"pending_action": {"tool": "calc", "args": {"expression": "1+1"}}}, None)
    result = asyncio.run(scenario())
    assert "calc" in seen["allowlist"]
    assert result["tool_results"][0]["ok"] is True


def test_memory_search_and_ttl(tmp_path) -> None:
    from app.parts.nodes.memory import (
        MemorySearchConfig,
        MemoryWriteConfig,
        make_memory_search,
        make_memory_write,
    )
    runtime = fake_runtime(tmp_path)
    async def scenario():
        write = make_memory_write(
            MemoryWriteConfig(namespace="s", key="k", value="needle", ttl_days=1),
            runtime,
        )
        await write({"task": "x"}, None)
        search = make_memory_search(
            MemorySearchConfig(namespace="s", query="needle", top_k=3), runtime
        )
        return await search({"task": "x"}, None)
    result = asyncio.run(scenario())
    assert "needle" in result["messages"][0]["content"]


def test_memory_expired_is_miss(tmp_path) -> None:
    runtime = fake_runtime(tmp_path)
    async def scenario():
        await runtime.memory.write_ttl("s:x", "old", runtime, ttl_days=1)
        # 手改过期时间，模拟 TTL 到期
        import sqlite3
        with sqlite3.connect(runtime.memory.path) as connection:
            connection.execute(
                "UPDATE memory_entries SET expires_at = '2000-01-01T00:00:00+00:00' WHERE key = 's:x'"
            )
        return await runtime.memory.read("s:x", runtime)
    assert asyncio.run(scenario()) is None


def test_command_workspace_jail_and_allowlist(tmp_path) -> None:
    from app.parts.nodes.command import CommandConfig, make_command
    runtime = fake_runtime(tmp_path)
    async def scenario():
        node = make_command(
            CommandConfig(
                command="echo hi",
                cwd=".",
                workspace_jail=True,
                allowed_commands=["echo"],
            ),
            runtime,
        )
        return await node({"task": "x"}, None)
    result = asyncio.run(scenario())
    assert result["stdout"].strip() == "hi"
    async def escape():
        node = make_command(
            CommandConfig(command="echo hi", cwd="../..", workspace_jail=True), runtime
        )
        await node({"task": "x"}, None)
    with pytest.raises(ValueError):
        asyncio.run(escape())


def test_model_context_trimming() -> None:
    from app.parts.nodes.model import ModelConfig, _model_messages
    config = ModelConfig(prompt="sys", max_context_messages=5, max_context_chars=10000)
    state = {"messages": [{"role": "user", "content": f"m{i}"} for i in range(20)], "task": "task"}
    messages = _model_messages(state, config, None)
    assert len(messages) <= 5
    assert messages[0]["role"] == "system"
    assert messages[-1]["content"] == "task"


def test_agent_team_runs_members(tmp_path) -> None:
    from app.parts.nodes.agent_team import AgentTeamConfig, make_agent_team
    async def subagent(graph_id, task, mode, depth):
        return {
            "answer": f"answer-{graph_id}",
            "run_id": f"run_{graph_id}",
            "status": "completed",
            "graph_id": graph_id,
        }
    runtime = fake_runtime(tmp_path, subagent=subagent)
    async def scenario():
        node = make_agent_team(AgentTeamConfig(graph_ids=["a", "b"]), runtime)
        return await node({"task": "team-task"}, None)
    result = asyncio.run(scenario())
    assert "answer-a" in result["messages"][0]["content"]
    assert "answer-b" in result["messages"][0]["content"]


def test_browser_rejects_host_outside_allowlist(tmp_path, monkeypatch) -> None:
    from app.parts.nodes.browser import BrowserConfig, make_browser
    monkeypatch.setenv("BROWSER_ALLOWED_HOSTS", "example.com")
    runtime = fake_runtime(tmp_path)
    async def scenario():
        node = make_browser(BrowserConfig(url="https://evil.test/x"), runtime)
        await node({"task": "x"}, None)
    with pytest.raises(ValueError):
        asyncio.run(scenario())


def test_goal_loop_persists_and_resumes(tmp_path) -> None:
    from app.parts.nodes.goal_loop import GoalLoopConfig, make_goal_loop
    calls = []
    async def subagent(graph_id, task, mode, depth):
        calls.append(task)
        return {
            "answer": "done" if len(calls) >= 2 else f"step-{len(calls)}",
            "run_id": f"r{len(calls)}",
            "status": "completed",
            "graph_id": graph_id,
        }
    runtime = fake_runtime(tmp_path, subagent=subagent)
    async def scenario():
        node = make_goal_loop(
            GoalLoopConfig(
                graph_id="child",
                objective="finish",
                max_iterations=3,
                stop_when="done",
                resume_key="t",
            ),
            runtime,
        )
        first = await node({"task": "x"}, None)
        second = await node({"task": "x"}, None)
        return first, second
    first, second = asyncio.run(scenario())
    assert "done" in first["messages"][0]["content"]
    assert "2/3" in first["messages"][0]["content"]
    assert "2/3" in second["messages"][0]["content"] or "3/3" in second["messages"][0]["content"]


def _docker_ready() -> bool:
    """CI 里有 docker CLI 但 daemon 不一定可用；只有 daemon 可连才跑沙箱用例。"""
    import shutil
    import subprocess

    if shutil.which("docker") is None:
        return False
    try:
        probe = subprocess.run(
            ["docker", "info"], capture_output=True, timeout=5, check=False
        )
        return probe.returncode == 0
    except Exception:  # noqa: BLE001 - 环境探测失败就跳过
        return False


@pytest.mark.skipif(not _docker_ready(), reason="docker daemon 不可用")
def test_command_docker_sandbox(tmp_path) -> None:
    from app.parts.nodes.command import CommandConfig, make_command
    runtime = fake_runtime(tmp_path)
    async def scenario():
        node = make_command(
            CommandConfig(
                command="echo container-ok",
                sandbox="docker",
                docker_image="python:3.11-slim",
            ),
            runtime,
        )
        return await node({"task": "x"}, None)
    result = asyncio.run(scenario())
    assert "container-ok" in result["stdout"]
