"""Mock provider / schema 生成器 / 工具策略测试（Q6 §3.2-§3.4、Z3 反例面）。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from app.contracts.graph_document import RunLimits
from app.contracts.mocks import MockScript
from app.core.clock import FrozenClock, utc_now
from app.core.config import Settings
from app.mock.generate import MockMissingError, generate, rng_for
from app.mock.provider import FixtureToolProvider, MockBudget, MockChatProvider
from app.packs.registry import PackRegistry
from app.parts.registry import Registry
from app.parts.runtime import Runtime
from app.parts.tools_registry import build_builtin_tools
from app.runtime import node_context
from app.runtime.event_bus import EventBus

SEED_SCENARIO = "a" * 64
SEED_INPUT = "b" * 64


def make_runtime(tmp_path: Path, *, run_id: str = "run_mock") -> Runtime:
    settings = Settings(data_dir=tmp_path / "data", db_path=tmp_path / "data" / "index.sqlite")
    registry = Registry()
    registry.load_builtins()
    bus = EventBus(
        run_id=run_id,
        mode="mock",
        clock=FrozenClock(utc_now()),
        traces_dir=settings.traces_dir,
    )
    return Runtime(
        settings=settings,
        clock=FrozenClock(utc_now()),
        chat=None,  # type: ignore[arg-type]
        tools=None,  # type: ignore[arg-type]
        memory=None,  # type: ignore[arg-type]
        packs=PackRegistry(),
        events=bus,
        mode="mock",
        run_id=run_id,
        limits=RunLimits(),
        config_hash="c" * 64,
    )


# ---------------------------------------------------------------- generate
def test_generate_is_deterministic_per_seed() -> None:
    schema = {
        "type": "object",
        "required": ["action"],
        "properties": {
            "action": {"enum": ["tool", "final"]},
            "tool": {"type": ["string", "null"]},
            "args": {"type": "object"},
        },
    }
    rng_a = rng_for(scenario_hash=SEED_SCENARIO, node_id="agent", input_hash=SEED_INPUT, attempt=1)
    rng_b = rng_for(scenario_hash=SEED_SCENARIO, node_id="agent", input_hash=SEED_INPUT, attempt=1)
    first = generate(schema, rng_a)
    second = generate(schema, rng_b)
    assert first == second
    rng_c = rng_for(scenario_hash=SEED_SCENARIO, node_id="tools", input_hash=SEED_INPUT, attempt=1)
    other = generate(schema, rng_c)
    assert other != first, "node_id 必须进 seed（Q1 §10.1）"


def test_generate_supports_refs_and_combinators() -> None:
    schema = {
        "$defs": {
            "leaf": {
                "type": "object",
                "properties": {"code": {"type": "string"}},
                "required": ["code"],
            }
        },
        "type": "object",
        "properties": {
            "one": {"$ref": "#/$defs/leaf"},
            "two": {"anyOf": [{"type": "integer", "minimum": 3, "maximum": 3}, {"type": "null"}]},
        },
        "required": ["one", "two"],
    }
    rng_d = rng_for(scenario_hash=SEED_SCENARIO, node_id="agent", input_hash=SEED_INPUT, attempt=1)
    value = generate(schema, rng_d)
    assert isinstance(value["one"]["code"], str)
    assert value["two"] in (3, None)


def test_generate_reports_missing() -> None:
    rng = rng_for(scenario_hash=SEED_SCENARIO, node_id="agent", input_hash=SEED_INPUT, attempt=1)
    assert generate({"type": "object"}, rng) == {}
    assert generate({"type": "array"}, rng) == []
    with pytest.raises(MockMissingError):
        generate(False, rng)
    with pytest.raises(MockMissingError):
        generate({"$ref": "#/$defs/absent"}, rng)
    deep: Any = {"type": "string"}
    for _ in range(10):
        deep = {"type": "array", "items": deep}
    with pytest.raises(MockMissingError):
        generate(deep, rng)


# ---------------------------------------------------------------- chat provider
def test_mock_chat_script_wins_over_default_policy(tmp_path: Path) -> None:
    runtime = make_runtime(tmp_path)
    provider = MockChatProvider(
        scenario_hash=SEED_SCENARIO,
        input_hash=SEED_INPUT,
        tools=build_builtin_tools(),
        budget=MockBudget(max_tool_calls=8),
        tool_allowlist=["echo"],
        mock_script=MockScript.model_validate(
            {"nodes": {"agent": {"action": "final", "text": "脚本收口"}}}
        ),
    )

    async def scenario() -> dict[str, Any]:
        with node_context.use("agent", "model", 1):
            return await provider.complete(
                messages=[], tools=[], output_schema=None, ctx=runtime
            )

    output = asyncio.run(scenario())
    assert output.structured["action"] == "final"
    assert output.structured["text"] == "脚本收口"
    events = runtime.events.trace_events()  # type: ignore[attr-defined]
    generated = [event.payload["source"] for event in events if event.event == "mock_generated"]
    assert generated == ["scripted"]
    assert all(event.mock is True for event in events)


def test_mock_chat_react_step_prefers_tool(tmp_path: Path) -> None:
    runtime = make_runtime(tmp_path, run_id="run_step")
    provider = MockChatProvider(
        scenario_hash=SEED_SCENARIO,
        input_hash=SEED_INPUT,
        tools=build_builtin_tools(),
        budget=MockBudget(max_tool_calls=8),
        tool_allowlist=["echo"],
    )

    async def scenario() -> Any:
        with node_context.use("agent", "model", 1):
            return await provider.complete(messages=[], tools=[], output_schema=None, ctx=runtime)

    output = asyncio.run(scenario())
    assert output.structured["action"] == "tool"
    assert output.structured["tool"] == "echo"
    assert output.tool_calls[0]["args"]["query"]


def test_mock_chat_react_step_gives_calc_expression(tmp_path: Path) -> None:
    runtime = make_runtime(tmp_path, run_id="run_calc")
    provider = MockChatProvider(
        scenario_hash=SEED_SCENARIO,
        input_hash=SEED_INPUT,
        tools=build_builtin_tools(),
        budget=MockBudget(max_tool_calls=8),
        tool_allowlist=["calc"],
    )

    async def scenario() -> Any:
        with node_context.use("agent", "model", 1):
            return await provider.complete(messages=[], tools=[], output_schema=None, ctx=runtime)

    output = asyncio.run(scenario())
    assert output.structured["tool"] == "calc"
    assert "expression" in output.tool_calls[0]["args"]


def test_mock_chat_falls_back_to_final_at_budget(tmp_path: Path) -> None:
    runtime = make_runtime(tmp_path, run_id="run_budget")
    budget = MockBudget(max_tool_calls=2)
    budget.record_tool_call()
    budget.record_tool_call()
    provider = MockChatProvider(
        scenario_hash=SEED_SCENARIO,
        input_hash=SEED_INPUT,
        tools=build_builtin_tools(),
        budget=budget,
        tool_allowlist=["echo"],
    )

    async def scenario() -> Any:
        with node_context.use("agent", "model", 1):
            return await provider.complete(messages=[], tools=[], output_schema=None, ctx=runtime)

    assert asyncio.run(scenario()).structured["action"] == "final"


def test_mock_chat_without_allowlist_denies_everything(tmp_path: Path) -> None:
    """D75 + 空 allowlist：可用工具为空 → 不选任何工具（而不是选了再被拒）。"""
    provider = MockChatProvider(
        scenario_hash=SEED_SCENARIO,
        input_hash=SEED_INPUT,
        tools=build_builtin_tools(),
        budget=MockBudget(max_tool_calls=8),
        tool_allowlist=[],
    )
    assert provider.available_tools([]) == [
        "calc",
        "check_project",
        "create_dir",
        "docs_search",
        "echo",
        "list_files",
        "read_file",
        "run_command",
        "write_file",
    ]

    restricted = MockChatProvider(
        scenario_hash=SEED_SCENARIO,
        input_hash=SEED_INPUT,
        tools=build_builtin_tools(),
        budget=MockBudget(max_tool_calls=8),
        tool_allowlist=["missing_tool"],
    )
    assert restricted.available_tools([]) == []


# ---------------------------------------------------------------- tool provider
def test_fixture_tool_provider_echo_and_call_ids(tmp_path: Path) -> None:
    runtime = make_runtime(tmp_path, run_id="run_tools")
    provider = FixtureToolProvider(tools=build_builtin_tools(), budget=MockBudget(), mode="mock")

    async def scenario() -> list[Any]:
        results = []
        with node_context.use("tools", "tool_executor", 1):
            for index in range(2):
                results.append(
                    await provider.execute(
                        tool="echo",
                        args={"query": f"q{index}"},
                        allowlist={"echo"},
                        timeout_s=5,
                        ctx=runtime,
                    )
                )
        return results

    results = asyncio.run(scenario())
    assert [item.ok for item in results] == [True, True]
    assert results[0].duration_ms is None, "Mock 的耗时在 provider 源就是 None（Q7 D84）"
    assert results[0].result == {"echoed": {"query": "q0"}}
    calls = [
        event.payload["call_id"]
        for event in runtime.events.trace_events()  # type: ignore[attr-defined]
        if event.event == "tool_call"
    ]
    assert calls == ["call_00000001", "call_00000002"], "call_id 必须确定性递增"


def test_fixture_tool_provider_denies_by_policy(tmp_path: Path) -> None:
    runtime = make_runtime(tmp_path, run_id="run_deny")
    provider = FixtureToolProvider(tools=build_builtin_tools(), budget=MockBudget(), mode="mock")

    async def scenario() -> tuple[Any, Any]:
        with node_context.use("tools", "tool_executor", 1):
            empty = await provider.execute(
                tool="echo", args={}, allowlist=set(), timeout_s=5, ctx=runtime
            )
            unknown = await provider.execute(
                tool="absent", args={}, allowlist={"absent"}, timeout_s=5, ctx=runtime
            )
            return empty, unknown

    empty, unknown = asyncio.run(scenario())
    assert "TOOL_DENIED" in str(empty.error)
    assert "TOOL_NOT_IMPLEMENTED" in str(unknown.error)
    assert runtime.events.trace_events()[-1].status == "error"  # type: ignore[attr-defined]
    assert runtime.events.trace_events()[-1].payload["duration_ms"] is None  # type: ignore[attr-defined]


def test_node_context_requires_wrapping() -> None:
    with pytest.raises(RuntimeError):
        node_context.current()
