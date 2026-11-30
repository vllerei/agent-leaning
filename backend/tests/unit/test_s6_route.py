"""S6 条件边 + 有界循环测试（Q7 §3.1/§3.2、§6.2 W2/W3/W5、§1 Z12）。

覆盖：
- react 真实走出 tool/final 两支，`route_decision` 带 router/label/reason/alternatives；
- 循环递增写进 `budget` 且 writer=`compiler:loop`（D87），`iteration` 信封随之递增；
- 达到 `max_iterations` 改走非循环出边；无出边则 `node_error` + 运行失败，不静默死循环；
- `pacing_ms` 让并发 run 稳定撞 409（D85）与真实取消（Z12）。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from app.compiler.assembler import (
    RouterEdge,
    graph_shape,
    resolve_specs,
    router_specs_for,
    wrap_router,
)
from app.contracts.graph_document import GraphDocument
from app.generators.template import instantiate
from app.parts.registry import Registry
from app.parts.routers.next_action import RouterInputError
from app.runtime.runner import GraphAlreadyRunningError, Runner
from app.storage.repositories.graphs import save_graph
from tests.unit.test_mock_provider import make_runtime
from tests.unit.test_s5_run import build_runner, read_trace

ECHO_SCRIPT: dict[str, Any] = {"nodes": {"agent": {"action": "tool", "tool": "echo"}}}


def react_doc(
    graph_id: str,
    *,
    max_iterations: int | None = None,
    drop_edges: list[str] | None = None,
    extra_nodes: list[dict[str, Any]] | None = None,
    extra_edges: list[dict[str, Any]] | None = None,
) -> GraphDocument:
    """输出：按 react 模板改形的文档（循环上限、删/加边、加节点）。"""
    payload = instantiate("react", graph_id=graph_id, label="分支与循环").model_dump(mode="json")
    if max_iterations is not None:
        for edge in payload["edges"]:
            if edge.get("loop"):
                edge["loop"]["max_iterations"] = max_iterations
    if drop_edges:
        payload["edges"] = [item for item in payload["edges"] if item["id"] not in set(drop_edges)]
    payload["nodes"].extend(extra_nodes or [])
    payload["edges"].extend(extra_edges or [])
    return GraphDocument.model_validate(payload)


def run_doc(
    tmp_path: Path,
    doc: GraphDocument,
    *,
    mock_script: dict[str, Any] | None = None,
    scenario: Any = None,
) -> tuple[Runner, str, list[dict[str, Any]], str]:
    """输出：`(runner, run_id, trace 行, 终态)`；scenario 可接管 start 之后的编排。"""
    runner, settings, registry = build_runner(tmp_path)
    save_graph(
        runner.connection,
        runner.write_lock,
        doc=doc,
        graphs_dir=settings.graphs_dir,
        registry=registry,
    )

    async def main() -> tuple[str, str]:
        if scenario is not None:
            return await scenario(runner, doc)
        record = await runner.start(
            doc=doc, mode="mock", input={"task": "分支验证"}, mock_script=mock_script
        )
        final = await runner.wait(record.run_id)
        return record.run_id, str(final.status)

    run_id, status = asyncio.run(main())
    return runner, run_id, read_trace(runner, run_id), status


def events_of(trace: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    return [item for item in trace if item["event"] == name]


def budget_writers(trace: list[dict[str, Any]]) -> list[str]:
    return [
        str((item["payload"]["changes"].get("budget") or {}).get("writer"))
        for item in events_of(trace, "state_delta")
        if "budget" in (item["payload"]["changes"] or {})
    ]


# ------------------------------------------------------------------ W2 分支
def test_react_walks_both_branches(tmp_path: Path) -> None:
    runner, run_id, trace, status = run_doc(tmp_path, react_doc("s6-branch"))
    assert status == "completed", trace
    assert runner.handle(run_id) is not None

    labels = [item["payload"]["label"] for item in events_of(trace, "route_decision")]
    assert "tool" in labels and "final" in labels, labels
    assert labels[-1] == "final", "收口必须走 final 分支"

    last = events_of(trace, "route_decision")[-1]
    assert last["payload"]["router"] == "next_action@1"
    assert last["payload"]["reason"] == "pending_action.action=final"
    assert last["payload"]["alternatives"] == [{"label": "tool", "score": None}]
    # D96：payload 自带文档里的边 id，前端不再靠 节点|label 推导
    assert {item["payload"]["edge_id"] for item in events_of(trace, "route_decision")} == {
        "e_00000002"
    }
    assert all(item["mock"] is True for item in events_of(trace, "route_decision"))


def test_loop_bumps_budget_with_compiler_writer(tmp_path: Path) -> None:
    """D87：每次 travers 递增 `budget.tool_calls`，writer 固定 compiler:loop。"""
    _, _, trace, status = run_doc(tmp_path, react_doc("s6-budget"))
    assert status == "completed", trace

    writers = budget_writers(trace)
    tool_calls = [item for item in events_of(trace, "route_decision")
                  if item["payload"]["label"] == "tool"]
    assert writers == ["compiler:loop"] * len(tool_calls), writers

    deltas = [
        item["payload"]["changes"]["budget"]
        for item in events_of(trace, "state_delta")
        if "budget" in (item["payload"]["changes"] or {})
    ]
    assert [dict(item["after"]).get("tool_calls") for item in deltas] == list(
        range(1, len(deltas) + 1)
    )
    assert deltas[0]["before"] == {}


def test_iteration_envelope_follows_loop(tmp_path: Path) -> None:
    """回环节点的 `iteration` 随循环递增（S7 时间线要用，S6 先把数发对）。"""
    _, _, trace, _ = run_doc(tmp_path, react_doc("s6-iter", max_iterations=2))
    agent_iterations = [
        item["iteration"] for item in events_of(trace, "node_start") if item["node_id"] == "agent"
    ]
    assert agent_iterations == [1, 2, 3], agent_iterations


# ------------------------------------------------------- W3 循环停在 max_iterations
def test_loop_stops_at_boundary_and_takes_fallback(tmp_path: Path) -> None:
    """有收口边时：达 max_iterations 改走收口边，运行优雅收口（Q7 §3.2 / Q8 D91+D93）。"""
    doc = react_doc("s6-boundary", max_iterations=2)
    _, _, trace, status = run_doc(tmp_path, doc, mock_script=ECHO_SCRIPT)

    # 第 3 次执行 tools 时 counter 已到上限，这一趟走收口边
    assert sum(1 for item in events_of(trace, "node_start") if item["node_id"] == "tools") == 3
    boundary = [
        item for item in events_of(trace, "log") if "max_iterations" in str(item["payload"])
    ]
    assert boundary, "边界必须留一条可读日志"
    # D91：被边界拦下的那次不算走环，budget 绝不超过 max_iterations
    assert budget_writers(trace) == ["compiler:loop", "compiler:loop"]
    assert [
        (e["payload"]["changes"]["budget"] or {}).get("after", {}).get("tool_calls")
        for e in events_of(trace, "state_delta")
        if "budget" in (e["payload"]["changes"] or {})
    ] == [1, 2]
    assert status == "completed", trace
    assert events_of(trace, "node_end")[-1]["node_id"] == "finish"


def test_loop_without_fallback_fails_instead_of_running_forever(tmp_path: Path) -> None:
    """没有收口边时：node_error + 运行失败，绝不静默死循环（Q7 §3.2，Q8 D93 保留面）。"""
    doc = react_doc("s6-noway", max_iterations=2, drop_edges=["e_00000005"])
    _, _, trace, status = run_doc(tmp_path, doc, mock_script=ECHO_SCRIPT)
    assert status == "failed", trace
    errors = events_of(trace, "node_error")
    assert errors, trace
    assert errors[-1]["payload"]["error_code"] == "BUDGET_EXCEEDED"
    assert sum(1 for item in events_of(trace, "node_start") if item["node_id"] == "tools") == 3


# --------------------------------------------------------------- D85 pacing / Z12
def test_pacing_ms_blocks_second_run_and_allows_cancel(tmp_path: Path) -> None:
    """pacing_ms=200 时同 graph 第二个 run 稳定 409；运行中可取消（W5 / Z12）。"""

    async def scenario(runner: Runner, doc: GraphDocument) -> tuple[str, str]:
        first = await runner.start(
            doc=doc, mode="mock", input={"task": "节奏"}, mock_script={"pacing_ms": 400}
        )
        with pytest.raises(GraphAlreadyRunningError):
            await runner.start(doc=doc, mode="mock", input={"task": "抢跑"})
        await runner.cancel(first.run_id)
        final = await runner.wait(first.run_id)
        return first.run_id, str(final.status)

    _, _, trace, status = run_doc(tmp_path, react_doc("s6-cancel"), scenario=scenario)
    assert status == "cancelled", trace
    assert trace[-1]["event"] == "run_end"
    assert trace[-1]["payload"]["status"] == "cancelled"


# ------------------------------------------------------------------ 路由包装器
def test_router_wrapper_emits_route_decision_for_explicit_state(tmp_path: Path) -> None:
    """包装器是 route_decision 的唯一生产者：理由可读、未走分支可见、非法输入不静默兜底。"""
    doc = react_doc("s6-wrapper")
    registry = _registry()
    specs = resolve_specs(doc, registry)
    plan = RouterEdge(
        edge_id="e_00000002",
        source="agent",
        router_id="next_action",
        routes={"tool": "tools", "final": "finish"},
    )
    router_spec = router_specs_for(graph_shape(doc, registry), registry)["agent"]
    runtime = make_runtime(tmp_path, run_id="run_wrapper")

    path_fn = wrap_router(plan, router_spec, specs["agent"], runtime)
    assert path_fn({"pending_action": {"action": "tool"}}) == "tool"
    with pytest.raises(RouterInputError):
        path_fn({"pending_action": None})

    trace = runtime.events.trace_events()
    decisions = [item for item in trace if item.event == "route_decision"]
    assert len(decisions) == 1
    assert decisions[0].payload["reason"] == "pending_action.action=tool"
    assert decisions[0].payload["alternatives"] == [{"label": "final", "score": None}]
    errors = [item for item in trace if item.event == "node_error"]
    assert errors and "条件边" in errors[0].payload["message"]


def _registry() -> Registry:
    registry = Registry()
    registry.load_builtins()
    return registry
