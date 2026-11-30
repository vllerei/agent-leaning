"""Slice 1：Agent 运行时零件的步骤迭代（Mock 端到端）。"""

from __future__ import annotations

import json
import time
from typing import Any

from fastapi.testclient import TestClient

from app.contracts.graph_document import GraphDocument


def _wait_done(client: TestClient, run_id: str, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    body: dict[str, Any] = {}
    while time.time() < deadline:
        body = client.get(f"/api/runs/{run_id}").json()
        if body["status"] not in {"running"}:
            return body
        time.sleep(0.03)
    raise AssertionError(f"run {run_id} 没有结束：{body.get('status')}")


def test_agent_runtime_emits_plan_steps_and_summary(client: TestClient) -> None:
    created = client.post(
        "/api/graphs",
        json={"template": "agent_runtime", "graph_id": "agent-runtime-test"},
    )
    assert created.status_code == 200, created.text
    started = client.post(
        "/api/graphs/agent-runtime-test/run",
        json={"mode": "mock", "input": {"task": "算一下 12*12 并给出计算步骤和结论"}},
    )
    assert started.status_code == 200, started.text
    run_id = started.json()["run_id"]
    detail = _wait_done(client, run_id)
    assert detail["status"] == "completed", detail

    events = [
        json.loads(line)
        for line in client.get(f"/api/runs/{run_id}/trace").text.splitlines()
        if line.strip()
    ]
    phases = [
        item["payload"].get("phase")
        for item in events
        if item["event"] == "log" and item["payload"].get("level") == "info"
    ]
    assert "agent_plan" in phases, phases
    assert "agent_step" in phases, phases
    assert "agent_summary" in phases, phases
    assert not any(item["event"] == "interrupt" for item in events), "默认运行不审批"

    agent_end = next(
        item for item in events if item["event"] == "node_end" and item["node_id"] == "runner"
    )
    outputs = agent_end["payload"]["outputs"]
    assert outputs["plan_steps"], outputs
    assert outputs["step_results"], outputs
    assert outputs["answer"], outputs


def test_guard_checks_are_deterministic() -> None:
    from app.parts.nodes.agent import AgentConfig, _check_answer

    config = AgentConfig(
        guard_min_chars=5,
        guard_required_terms=["计划", "阶段"],
        guard_forbidden_terms=["抱歉"],
        max_revisions=1,
    )
    short = _check_answer("计划", config)
    assert short["ok"] is False
    assert {item["code"] for item in short["issues"]} >= {"TOO_SHORT", "MISSING_TERM"}
    good = _check_answer("基础阶段和冲刺阶段的计划", config)
    assert good["ok"] is True
    forbidden = _check_answer("抱歉，这份计划还没有完成", config)
    assert forbidden["ok"] is False
    assert any(item["code"] == "FORBIDDEN_TERM" for item in forbidden["issues"])


def test_guard_failure_stops_run(client: TestClient) -> None:
    created = client.post(
        "/api/graphs",
        json={"template": "agent_runtime", "graph_id": "agent-runtime-guard"},
    )
    assert created.status_code == 200, created.text
    document = client.get("/api/graphs/agent-runtime-guard").json()["document"]
    runner = next(node for node in document["nodes"] if node["id"] == "runner")
    runner["config"]["guard_min_chars"] = 1000
    runner["config"]["max_revisions"] = 1
    saved = client.put(
        "/api/graphs/agent-runtime-guard",
        json={"document": document, "base_revision": 1},
    )
    assert saved.status_code == 200, saved.text
    # L5 会在第一次运行前冒烟；这条测试要验证 guard 在**真实运行**里的失败，
    # 所以把该 config_hash 标记为已冒烟，避免被 400 拦掉。
    compiler = client.app.state.container.runner.compiler
    current = GraphDocument.model_validate(
        client.get("/api/graphs/agent-runtime-guard").json()["document"]
    )
    compiler.mark_smoked(compiler.blueprint(current).config_hash)
    started = client.post(
        "/api/graphs/agent-runtime-guard/run",
        json={"mode": "mock", "input": {"task": "算一下 12*12"}},
    )
    assert started.status_code == 200, started.text
    run_id = started.json()["run_id"]
    detail = _wait_done(client, run_id)
    assert detail["status"] == "failed", detail
    events = [
        json.loads(line)
        for line in client.get(f"/api/runs/{run_id}/trace").text.splitlines()
        if line.strip()
    ]
    guards = [item for item in events if item["event"] == "guard_result"]
    assert guards and guards[-1]["payload"]["ok"] is False, guards
    assert any(item["event"] == "node_error" for item in events), events


def test_guard_revision_can_repair_before_success() -> None:
    """守卫失败 -> 修订 -> 再守卫通过；返回修订后的答案。"""
    import asyncio
    from types import SimpleNamespace

    from app.parts.nodes.agent import AgentConfig, make_agent
    from app.parts.providers.chat import ModelOutput
    from app.runtime import node_context

    class FakeChat:
        def __init__(self) -> None:
            self.calls = 0

        async def complete(self, *, messages, tools, output_schema, config, ctx):
            self.calls += 1
            if self.calls == 1:
                return ModelOutput(structured={"thought": "拆一步", "steps": [{"goal": "写计划"}]})
            if self.calls == 2:
                return ModelOutput(
                    structured={"thought": "先给短答案", "action": "final", "text": "短答案"}
                )
            if self.calls == 3:
                return ModelOutput(structured={"thought": "汇总", "text": "太短"})
            return ModelOutput(
                structured={"thought": "修订", "text": "这是一个满足长度要求的完整最终答案"}
            )

    class Events:
        def __init__(self) -> None:
            self.items: list[tuple[str, dict]] = []

        def publish(self, event, **payload):
            self.items.append((event, payload))

    chat = FakeChat()
    events = Events()
    runtime = SimpleNamespace(chat=chat, tools=None, events=events)
    node = make_agent(
        AgentConfig(guard_min_chars=10, max_revisions=1, tool_allowlist=[]),
        runtime,  # type: ignore[arg-type]
    )

    async def scenario():
        with node_context.use("runner", "agent", 1):
            return await node({"task": "写计划"}, {})

    result = asyncio.run(scenario())
    assert result["answer"] == "这是一个满足长度要求的完整最终答案"
    assert result["answer_check"]["ok"] is True
    guards = [payload for event, payload in events.items if event == "guard_result"]
    assert [item["payload"]["ok"] for item in guards] == [False, True]


def test_context_limits_trim_messages_and_tools() -> None:
    """上下文策略只带最近 N 条，避免多轮任务无限膨胀。"""
    from app.parts.nodes.agent import _context_messages, _context_tools

    state = {
        "messages": [
            {"role": "user", "content": "最早"},
            {"role": "assistant", "content": "中间"},
            {"role": "user", "content": "最近"},
        ],
        "tool_results": [{"tool": "calc", "result": 1}, {"tool": "calc", "result": 2}],
    }
    assert [item["content"] for item in _context_messages(state, 2)] == ["中间", "最近"]
    assert [item["result"] for item in _context_tools(state, 1)] == [2]
    assert _context_messages(state, 0) == []
    assert _context_tools(state, 0) == []


def test_agent_injects_recent_context_messages() -> None:
    """规划/步骤/汇总三次模型调用都只带最近 N 条消息。"""
    import asyncio
    from types import SimpleNamespace

    from app.parts.nodes.agent import AgentConfig, make_agent
    from app.parts.providers.chat import ModelOutput
    from app.runtime import node_context

    class CaptureChat:
        def __init__(self) -> None:
            self.calls: list[list[dict]] = []

        async def complete(self, *, messages, tools, output_schema, config, ctx):
            self.calls.append(list(messages))
            if len(self.calls) == 1:
                return ModelOutput(structured={"thought": "拆一步", "steps": [{"goal": "执行"}]})
            if len(self.calls) == 2:
                return ModelOutput(
                    structured={"thought": "执行", "action": "final", "text": "结果"}
                )
            return ModelOutput(structured={"thought": "汇总", "text": "最终结果"})

    chat = CaptureChat()
    runtime = SimpleNamespace(
        chat=chat, tools=None, events=SimpleNamespace(publish=lambda *a, **k: None)
    )
    node = make_agent(
        AgentConfig(context_messages=2, tool_allowlist=[]),
        runtime,  # type: ignore[arg-type]
    )

    async def scenario():
        with node_context.use("runner", "agent", 1):
            return await node(
                {
                    "task": "任务",
                    "messages": [
                        {"role": "user", "content": "最早"},
                        {"role": "assistant", "content": "中间"},
                        {"role": "user", "content": "最近"},
                    ],
                },
                {},
            )

    asyncio.run(scenario())
    for call in chat.calls:
        contents = [item.get("content") for item in call]
        assert "中间" in contents and "最近" in contents
        assert "最早" not in contents


def test_per_step_tool_budget_and_duplicate_stop() -> None:
    """工具预算是每步的；同一工具+参数重复时停止，不用全局预算饿死后续步骤。"""
    import asyncio
    from types import SimpleNamespace

    from app.parts.nodes.agent import AgentConfig, make_agent
    from app.parts.providers.chat import ModelOutput
    from app.runtime import node_context

    class FakeChat:
        def __init__(self) -> None:
            self.calls = 0

        async def complete(self, *, messages, tools, output_schema, config, ctx):
            self.calls += 1
            if self.calls == 1:
                return ModelOutput(
                    structured={
                        "thought": "拆两步",
                        "steps": [{"goal": "第一步"}, {"goal": "第二步"}],
                    }
                )
            if self.calls <= 5:
                return ModelOutput(
                    structured={
                        "thought": "调用工具",
                        "action": "tool",
                        "tool": "calc",
                        "args": {"expression": "1+1"},
                    }
                )
            return ModelOutput(structured={"thought": "汇总", "text": "最终答案"})

    class FakeTools:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict]] = []

        async def execute(self, *, tool, args, allowlist, timeout_s, ctx):
            self.calls.append((tool, dict(args)))
            return SimpleNamespace(
                ok=True, result={"value": 2}, error=None, duration_ms=0
            )

    class Events:
        def publish(self, *args, **kwargs):
            return None

    tools = FakeTools()
    runtime = SimpleNamespace(
        chat=FakeChat(), tools=tools, events=Events()
    )
    node = make_agent(
        AgentConfig(
            fast_path_enabled=False,
            max_steps=5,
            max_tool_calls=4,
            tool_allowlist=["calc"],
            guard_min_chars=0,
        ),
        runtime,  # type: ignore[arg-type]
    )

    async def scenario():
        with node_context.use("runner", "agent", 1):
            return await node({"task": "做两步"}, {})

    result = asyncio.run(scenario())
    assert len(tools.calls) == 2, tools.calls
    assert [item["tool_calls"] for item in result["step_results"]] == [1, 1]


def test_react_mode_uses_native_tool_calls_without_plan_phase() -> None:
    """react 模式：一轮工具、一轮回答；不出现独立 plan/summary 模型调用。"""
    import asyncio
    from types import SimpleNamespace

    from app.parts.nodes.agent import AgentConfig, make_agent
    from app.parts.providers.chat import ModelOutput
    from app.runtime import node_context

    class FakeChat:
        def __init__(self) -> None:
            self.calls = 0
            self.schemas: list[str] = []

        async def complete(self, *, messages, tools, output_schema, config, ctx):
            self.calls += 1
            self.schemas.append(messages[0]["content"])
            if self.calls == 1:
                return ModelOutput(
                    structured={"thought": "先建目录"},
                    tool_calls=[
                        {
                            "id": "call_1",
                            "function": {
                                "name": "create_dir",
                                "arguments": '{"path": "demo/a"}',
                            },
                        }
                    ],
                )
            return ModelOutput(structured={"thought": "完成"}, text="已创建 demo/a")

    class FakeTools:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict]] = []

        async def execute(self, *, tool, args, allowlist, timeout_s, ctx):
            self.calls.append((tool, dict(args)))
            return SimpleNamespace(
                ok=True,
                result={"path": "demo/a", "workspace_path": "runs/r1/demo/a"},
                error=None,
                duration_ms=0,
            )

    class Events:
        def publish(self, *args, **kwargs):
            return None

    chat = FakeChat()
    tools = FakeTools()
    runtime = SimpleNamespace(chat=chat, tools=tools, events=Events())
    node = make_agent(
        AgentConfig(
            mode="react",
            fast_path_enabled=False,
            max_steps=4,
            max_tool_calls=4,
            tool_allowlist=["create_dir"],
            guard_min_chars=0,
        ),
        runtime,  # type: ignore[arg-type]
    )

    async def scenario():
        with node_context.use("runner", "agent", 1):
            return await node({"task": "建一个目录"}, {})

    result = asyncio.run(scenario())
    assert chat.calls == 2, chat.calls
    assert tools.calls == [("create_dir", {"path": "demo/a"})]
    assert result["answer"] == "已创建 demo/a"
    assert result["step_results"][0]["tool_calls"] == 1
    assert "规划" not in chat.schemas[0]


def test_react_mode_executes_multiple_native_calls_in_one_turn() -> None:
    """同一轮多个 native tool_calls 都要执行，不能只取第一个。"""
    import asyncio
    from types import SimpleNamespace

    from app.parts.nodes.agent import AgentConfig, make_agent
    from app.parts.providers.chat import ModelOutput
    from app.runtime import node_context

    class FakeChat:
        def __init__(self) -> None:
            self.calls = 0

        async def complete(self, *, messages, tools, output_schema, config, ctx):
            self.calls += 1
            if self.calls == 1:
                return ModelOutput(
                    structured={"thought": "并行建两个目录"},
                    tool_calls=[
                        {"function": {"name": "create_dir", "arguments": '{"path":"a"}'}},
                        {"function": {"name": "create_dir", "arguments": '{"path":"b"}'}},
                    ],
                )
            return ModelOutput(structured={"thought": "完成"}, text="两个目录已创建")

    class FakeTools:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict]] = []

        async def execute(self, *, tool, args, allowlist, timeout_s, ctx):
            self.calls.append((tool, dict(args)))
            return SimpleNamespace(
                ok=True, result={"path": args["path"]}, error=None, duration_ms=0
            )

    class Events:
        def publish(self, *args, **kwargs):
            return None

    tools = FakeTools()
    runtime = SimpleNamespace(chat=FakeChat(), tools=tools, events=Events())
    node = make_agent(
        AgentConfig(
            mode="react",
            fast_path_enabled=False,
            max_steps=3,
            max_tool_calls=4,
            tool_allowlist=["create_dir"],
        ),
        runtime,  # type: ignore[arg-type]
    )

    async def scenario():
        with node_context.use("runner", "agent", 1):
            return await node({"task": "建 a 和 b"}, {})

    result = asyncio.run(scenario())
    assert tools.calls == [("create_dir", {"path": "a"}), ("create_dir", {"path": "b"})]
    assert result["answer"] == "两个目录已创建"


def test_react_messages_compress_large_observations() -> None:
    """P3：大工具结果不能无限塞进上下文。"""
    from app.parts.nodes.agent import _react_messages

    messages = _react_messages(
        "任务",
        [],
        [{"tool": "read_file", "ok": True, "result": "x" * 10000}],
        "prompt",
        limit=6,
        max_chars=2000,
    )
    content = messages[-1]["content"]
    assert "已压缩" in content
    assert len(content) < 2500


def test_triage_routes_greeting_tool_direct_complex() -> None:
    from app.parts.nodes.agent import AgentConfig, _triage

    config = AgentConfig(tool_allowlist=["calc"], fast_path_enabled=True)
    assert _triage("hi", config)["route"] == "greeting"
    assert _triage("你好！", config)["route"] == "greeting"
    assert _triage("1+1", config)["route"] == "tool"
    assert _triage("今天天气怎么样", config)["route"] == "direct"
    assert _triage("写个考研计划", config)["route"] == "agent"
    assert _triage("创建 demo 文件夹和三个空子目录", config)["route"] == "agent"
    assert _triage("算一下 12*12 并写出步骤", config)["route"] == "agent"
    disabled = AgentConfig(tool_allowlist=["calc"], fast_path_enabled=False)
    assert _triage("hi", disabled)["route"] == "agent"


def test_greeting_fast_path_does_not_call_model() -> None:
    import asyncio
    from types import SimpleNamespace

    from app.parts.nodes.agent import AgentConfig, make_agent
    from app.runtime import node_context

    class FakeChat:
        calls = 0

        async def complete(self, **kwargs):
            type(self).calls += 1
            raise AssertionError("greeting must not call model")

    class Events:
        def publish(self, *args, **kwargs):
            return None

    runtime = SimpleNamespace(chat=FakeChat(), tools=None, events=Events())
    node = make_agent(AgentConfig(fast_path_enabled=True), runtime)  # type: ignore[arg-type]

    async def scenario():
        with node_context.use("runner", "agent", 1):
            return await node({"task": "hi"}, {})

    result = asyncio.run(scenario())
    assert result["answer"]
    assert result["plan_steps"] == []
    assert result["step_results"] == []
    assert FakeChat.calls == 0
