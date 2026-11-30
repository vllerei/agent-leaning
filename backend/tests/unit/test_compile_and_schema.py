"""state schema / 编译缓存 / 图形状 / 错误策略 / 步数上限测试（Q6 §4.2/§4.7）。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from app.compiler.assembler import AssembleError, graph_shape, router_specs_for
from app.compiler.cache import CompileCache
from app.compiler.compiler import CompileError, Compiler
from app.compiler.state_schema import (
    StateSchemaBuild,
    StateSchemaUnsupported,
    build_state_schema,
    cached_count,
    clear_cache,
    resolve_type,
)
from app.contracts.graph_document import GraphDocument
from app.core.config import Settings
from app.generators.template import instantiate
from app.parts.registry import Registry
from app.runtime.runner import Runner
from app.storage.repositories.graphs import save_graph
from tests.unit.test_s5_run import build_runner, read_trace


@pytest.fixture(autouse=True)
def _clean_state_cache() -> None:
    clear_cache()


def test_resolve_type_whitelist() -> None:
    assert resolve_type("string") is str
    assert resolve_type("messages") == list[Any]
    with pytest.raises(StateSchemaUnsupported):
        resolve_type("float8")  # type: ignore[arg-type]


def test_build_state_schema_caches_by_hash(tmp_path: Path) -> None:
    registry = Registry()
    registry.load_builtins()
    doc = instantiate("linear", graph_id="schema-cache", label="缓存")

    first = build_state_schema(doc, registry)
    assert cached_count() == 1
    again = build_state_schema(doc, registry)
    assert again is first
    assert first.state_fallback is False
    assert set(first.channels) >= {"messages", "task", "status"}

    other = instantiate("react", graph_id="schema-other", label="另一张")
    second = build_state_schema(other, registry)
    assert cached_count() == 2
    assert second.channels != first.channels or second.schema is not first.schema


def test_graph_document_rejects_channel_node_name_collision() -> None:
    base = instantiate("linear", graph_id="schema-collision", label="冲突")
    payload = base.model_dump(mode="json")
    node_id = payload["nodes"][0]["id"]
    payload["state"]["channels"][node_id] = {
        "type": "list",
        "reducer": "append",
        "scope": "run",
        "public": True,
        "default": [],
    }
    with pytest.raises(ValueError, match=f"状态键与节点 id 重名：{node_id}"):
        GraphDocument.model_validate(payload)


def test_state_schema_falls_back_for_illegal_channel_name() -> None:
    registry = Registry()
    registry.load_builtins()
    base = instantiate("linear", graph_id="schema-fallback", label="回退")
    payload = base.model_dump(mode="json")
    payload["state"]["channels"]["bad-name"] = {
        "type": "string",
        "reducer": "replace",
        "scope": "run",
        "public": True,
    }
    doc = GraphDocument.model_validate(payload)

    build = build_state_schema(doc, registry)
    assert isinstance(build, StateSchemaBuild)
    assert build.state_fallback is True, "非法通道名必须走超集回退并记 state_fallback=true"
    assert "bad-name" not in build.channels
    assert "messages" in build.channels


def test_compile_cache_lru_and_single_flight() -> None:
    cache = CompileCache(size=2)
    for index in range(3):
        cache.put(f"hash{index}", index)
    assert len(cache) == 2
    assert cache.get("hash0") is None

    lock = cache.acquire_build_lock("hash9")
    assert lock.locked(), "acquire 必须真的锁住（compiler 的 finally 才能配对释放）"
    assert cache.get("hash9") is None
    cache.release_build_lock("hash9", lock)
    assert not lock.locked()
    again = cache.acquire_build_lock("hash9")
    assert again.locked()
    cache.release_build_lock("hash9", again)


def test_graph_shape_reads_conditional_and_loop_edges() -> None:
    """S6：条件边与循环边进入形状，不再被拒绝（Q7 §3.1/§3.2）。"""
    registry = _registry()
    shape = graph_shape(instantiate("react", graph_id="shape-react", label="条件边"), registry)
    assert shape.entry == "agent"
    assert shape.routers["agent"].routes == {"tool": "tools", "final": "finish"}
    assert shape.loops["tools"].counter == "budget.tool_calls"
    assert shape.loops["tools"].max_iterations == 8
    assert shape.fallbacks["tools"] == ["finish"]  # Q8 D93：越界走收口边
    assert ("agent", "tools") not in shape.static

    flat = graph_shape(instantiate("linear", graph_id="shape-linear", label="线性"), registry)
    assert flat.entry == "agent"
    assert ("agent", "tools") in flat.static
    assert flat.terminals == ["finish"]
    assert flat.routers == {} and flat.loops == {}
    assert router_specs_for(shape, registry)["agent"].labels == frozenset({"tool", "final"})


def test_routing_shape_rejects_ambiguity() -> None:
    """装配期拒绝（Q8 D95 的诊断码）：routes 缺 label、同节点两条条件边、循环多收口。"""
    registry = _registry()

    partial = instantiate("react", graph_id="shape-partial", label="缺分支").model_dump(mode="json")
    partial["edges"][1]["routes"] = {"tool": "tools"}
    with pytest.raises(AssembleError, match="ROUTE_INCOMPLETE"):
        graph_shape(GraphDocument.model_validate(partial), registry)

    doubled = instantiate("react", graph_id="shape-doubled", label="两条条件边").model_dump(
        mode="json"
    )
    doubled["edges"].append(
        {
            "id": "e_00000006",
            "source": "agent",
            "router": "next_action",
            "routes": {"final": "tools"},
        }
    )
    with pytest.raises(AssembleError, match="EDGE_MULTIPLE_ROUTER"):
        graph_shape(GraphDocument.model_validate(doubled), registry)

    conflict = instantiate("react", graph_id="shape-conflict", label="循环加路由").model_dump(
        mode="json"
    )
    conflict["edges"].append(
        {
            "id": "e_00000006",
            "source": "tools",
            "router": "next_action",
            "routes": {"tool": "agent", "final": "finish"},
        }
    )
    with pytest.raises(AssembleError, match="EDGE_LOOP_ROUTER_CONFLICT"):
        graph_shape(GraphDocument.model_validate(conflict), registry)

    wide = instantiate("react", graph_id="shape-wide", label="多收口").model_dump(mode="json")
    wide["nodes"].append({"id": "guard", "part": "terminal", "version": 1, "config": {}})
    wide["edges"].append({"id": "e_00000006", "source": "tools", "target": "guard"})
    with pytest.raises(AssembleError, match="LOOP_MULTIPLE_FALLBACK"):
        graph_shape(GraphDocument.model_validate(wide), registry)


def _registry() -> Registry:
    registry = Registry()
    registry.load_builtins()
    return registry


def test_validate_full_reports_edge_shape_codes() -> None:
    """V4（Q8 D95）：三条新码在 `validate(level=full)` 的诊断里可见并带坐标；`fast` 不报。"""
    compiler = Compiler(_registry())

    def doc_with(template_id: str, graph_id: str, extra: dict[str, Any]) -> GraphDocument:
        base = instantiate(template_id, graph_id=graph_id, label=graph_id)
        payload = base.model_dump(mode="json")
        payload["nodes"].extend(extra.get("nodes", []))
        payload["edges"].extend(extra["edges"])
        return GraphDocument.model_validate(payload)

    cases = {
        "EDGE_MULTIPLE_ROUTER": doc_with(
            "react",
            "v4-router",
            {"edges": [{"id": "e_00000006", "source": "agent", "router": "next_action",
                        "routes": {"tool": "agent", "final": "finish"}}]},
        ),
        "EDGE_LOOP_ROUTER_CONFLICT": doc_with(
            "linear",
            "v4-conflict",
            {"edges": [{"id": "e_00000006", "source": "tools", "router": "next_action",
                        "routes": {"tool": "agent", "final": "finish"},
                        "loop": {"max_iterations": 4, "counter": "budget.tool_calls"}}]},
        ),
        "LOOP_MULTIPLE_FALLBACK": doc_with(
            "react",
            "v4-wide",
            {"nodes": [{"id": "guard", "part": "terminal", "version": 1, "config": {}}],
             "edges": [{"id": "e_00000006", "source": "tools", "target": "guard"}]},
        ),
    }

    for code, doc in cases.items():
        full = compiler.validate(doc, level="full")
        found = [item for item in full if item.code.value == code]
        assert found, (code, sorted(item.code.value for item in full))
        assert found[0].level == "error"
        # 诊断必须带边/节点坐标，问题面板才能定位
        assert found[0].edge and found[0].node
        assert code not in {item.code.value for item in compiler.validate(doc, level="fast")}


def test_validate_full_is_clean_for_runnable_templates() -> None:
    """linear/react/agent_full 必须零诊断（一进编辑器就满屏红等于校验层在骗人）。"""
    compiler = Compiler(_registry())
    for template in (
        "linear",
        "react",
        "agent_full",
        "agent_runtime",
        "command_workflow",
        "support_agent",
        "docs_agent",
        "ops_agent",
        "default_agent",
    ):
        graph_id = f"clean-{template.replace('_', '-')}"
        doc = instantiate(template, graph_id=graph_id, label=template)
        assert compiler.validate(doc, level="full") == [], template


def test_blank_template_is_blocked_by_l3_before_running() -> None:
    """Q9 §2 L3：blank 有 terminal 却没声明 answer → 运行前就该拦，而不是运行期 warn。"""
    compiler = Compiler(_registry())
    doc = instantiate("blank", graph_id="clean-blank", label="blank")
    codes = {item.code.value: item for item in compiler.validate(doc, level="full")}
    assert "MISSING_INPUT_PRODUCER" in codes, sorted(codes)
    producer_gap = codes["MISSING_INPUT_PRODUCER"]
    assert producer_gap.node == "finish" and producer_gap.level == "error"


def test_graph_shape_requires_entry_and_end() -> None:
    registry = _registry()
    base = instantiate("linear", graph_id="shape-bad", label="坏图")
    payload = base.model_dump(mode="json")
    payload["edges"] = [{"id": "e_00000002", "source": "agent", "target": "tools"}]
    with pytest.raises(AssembleError):
        graph_shape(GraphDocument.model_validate(payload), registry)

    payload["edges"] = [
        {"id": "e_00000001", "source": "__start__", "target": "agent"},
        {"id": "e_00000002", "source": "agent", "target": "tools"},
    ]
    with pytest.raises(AssembleError, match="__end__"):
        graph_shape(GraphDocument.model_validate(payload), registry)


def test_compile_rejects_l0_errors(tmp_path: Path) -> None:
    """D77：compile 前必须过 L0，缺核心通道直接 400 级拒绝。"""
    runner, settings, registry = build_runner(tmp_path)
    doc = instantiate("linear", graph_id="gate-l0", label="闸门")
    payload = doc.model_dump(mode="json")
    del payload["state"]["channels"]["warnings"]
    broken = GraphDocument.model_validate(payload)

    compiler = Compiler(registry)
    with pytest.raises(CompileError) as caught:
        compiler.blueprint(broken)
    codes = {item.code.value for item in caught.value.diagnostics}
    assert "STATE_CORE_CHANNEL_MISSING" in codes
    runner.connection.close()


def test_max_steps_stops_the_run(tmp_path: Path) -> None:
    """Q1 §8.8：整次运行步数超限 → failed，trace 带 BUDGET_EXCEEDED。"""
    runner, settings, registry = build_runner(tmp_path)
    doc = instantiate("linear", graph_id="steps-cap", label="步数上限")
    save_graph_like(runner, settings, registry, doc)

    async def scenario() -> str:
        capped = doc.model_copy(update={"limits": doc.limits.model_copy(update={"max_steps": 1})})
        record = await runner.start(doc=capped, mode="mock", input={"task": "超步数"})
        final = await runner.wait(record.run_id)
        return final.run_id

    run_id = asyncio.run(scenario())
    events = read_trace(runner, run_id)
    assert events[-1]["payload"]["status"] == "failed"
    log = [event for event in events if event["event"] == "log"]
    assert log and log[-1]["payload"]["error_code"] == "BUDGET_EXCEEDED"
    runner.connection.close()


def save_graph_like(
    runner: Runner, settings: Settings, registry: Registry, doc: GraphDocument
) -> None:
    """用 Runner 自己的连接与写锁保存图（D44 的单一写入口径）。"""
    save_graph(
        runner.connection,
        runner.write_lock,
        doc=doc,
        graphs_dir=settings.graphs_dir,
        registry=registry,
    )


def test_error_policy_degrade_and_skip(tmp_path: Path) -> None:
    """Q1 §6.5：degrade/skip 不失败，写 warning 并继续。"""
    from app.contracts.parts import ErrorPolicy
    from app.parts.policies.errors import apply_error_policy

    degraded = apply_error_policy(
        ErrorPolicy(policy="degrade"), node_id="agent", exc=ValueError("坏输入")
    )
    assert degraded.run_failed is False
    assert "agent 降级继续" in str(degraded.warning)

    skipped = apply_error_policy(
        ErrorPolicy(policy="skip"), node_id="tools", exc=TimeoutError("超时")
    )
    assert skipped.status == "skipped"
    assert skipped.payload == {}

    raised = apply_error_policy(ErrorPolicy(), node_id="agent", exc=ValueError("x"))
    assert raised.run_failed is True

    fallback = apply_error_policy(
        ErrorPolicy(policy="fallback", fallback_value="兜底答案"),
        node_id="agent",
        exc=ValueError("x"),
    )
    assert fallback.payload == {"answer": "兜底答案"}


def test_missing_part_is_reported_not_500(tmp_path: Path) -> None:
    """坏引用：S5 没有 L1，装配期必须给可读错误。"""
    runner, settings, registry = build_runner(tmp_path)
    doc = instantiate("linear", graph_id="bad-part", label="坏零件")
    payload = doc.model_dump(mode="json")
    payload["nodes"][0]["part"] = "absent_part"
    broken = GraphDocument.model_validate(payload)
    save_graph_like(runner, settings, registry, broken)

    from app.compiler.assembler import resolve_specs

    with pytest.raises(AssembleError, match="零件未注册"):
        resolve_specs(broken, registry)
    runner.connection.close()
