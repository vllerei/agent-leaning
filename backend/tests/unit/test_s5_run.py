"""S5 真实运行测试（Q6 §6.2 Z2-Z7）。

真 Runner + 真 SQLite + 真 trace 文件，图来自 `instantiate("linear")`，
因此模板 allowlist（D73）与 echo 工具执行（Z3）一起被验证。
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.compiler.document import strip_volatile
from app.core.config import Settings
from app.generators.template import instantiate
from app.main import create_app
from app.parts.registry import Registry
from app.parts.tools_registry import build_builtin_tools
from app.runtime.runner import (
    GraphAlreadyRunningError,
    Runner,
    RunnerError,
    collect_tool_allowlist,
    initial_state,
)
from app.storage.db import connect
from app.storage.migrate import migrate
from app.storage.repositories.graphs import save_graph


def build_runner(tmp_path: Path) -> tuple[Runner, Settings, Registry]:
    """输出：真实装配的 Runner（临时数据目录 + 已加载内置零件）。"""
    settings = Settings(data_dir=tmp_path / "data", db_path=tmp_path / "data" / "index.sqlite")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    connection = connect(settings.db_path)
    migrate(
        connection,
        db_path=settings.db_path,
        blobs_dir=settings.blobs_dir,
        backups_dir=settings.backups_dir,
    )
    registry = Registry()
    registry.load_builtins()
    runner = Runner(
        settings=settings,
        registry=registry,
        tool_registry=build_builtin_tools(),
        connection=connection,
        write_lock=threading.Lock(),
    )
    return runner, settings, registry


def save_linear(runner: Runner, settings: Settings, registry: Registry, graph_id: str) -> None:
    """写一张 linear 图。"""
    doc = instantiate("linear", graph_id=graph_id, label="线性运行")
    save_graph(
        runner.connection,
        runner.write_lock,
        doc=doc,
        graphs_dir=settings.graphs_dir,
        registry=registry,
    )


def read_trace(runner: Runner, run_id: str) -> list[dict[str, Any]]:
    """输出：trace 文件的原始 dict 行。"""
    path = runner.settings.traces_dir / f"{run_id}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def wait_trace(client: TestClient, run_id: str, *, timeout: float = 10.0) -> list[dict[str, Any]]:
    """输出：run 终态后的 trace dict 行（HTTP 面轮询，S6 条件边测试共用）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if client.get(f"/api/runs/{run_id}").json()["status"] != "running":
            break
        time.sleep(0.05)
    text = client.get(f"/api/runs/{run_id}/trace").text
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def run_linear(tmp_path: Path, graph_id: str, *, task: str = "研究一下 X") -> tuple[Runner, str]:
    """输出：跑完一次 linear Mock 运行的 Runner 与 run_id。"""
    runner, settings, registry = build_runner(tmp_path)
    save_linear(runner, settings, registry, graph_id)

    async def scenario() -> str:
        doc = instantiate("linear", graph_id=graph_id, label="线性运行")
        record = await runner.start(doc=doc, mode="mock", input={"task": task})
        final = await runner.wait(record.run_id)
        assert final.status == "completed", read_trace(runner, record.run_id)
        return record.run_id

    return runner, asyncio.run(scenario())


def test_linear_mock_run_produces_full_trace(tmp_path: Path) -> None:
    """Z2/Z3：seq 从 1 单调、事件序列完整、工具步真实执行。"""
    runner, run_id = run_linear(tmp_path, "linear-z2")
    events = read_trace(runner, run_id)
    kinds = [event["event"] for event in events]

    assert kinds[0] == "run_start"
    assert kinds[-1] == "run_end"
    assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
    assert "tool_call" in kinds and "tool_result" in kinds
    assert "mock_generated" in kinds, "Mock 运行必须留 mock_generated 事件（四处标识之一）"
    assert kinds.count("node_start") == kinds.count("node_end") == 3

    tool_call = next(event for event in events if event["event"] == "tool_call")
    assert tool_call["payload"]["tool"] == "echo"
    assert tool_call["mock"] is True
    tool_result = next(event for event in events if event["event"] == "tool_result")
    assert tool_result["payload"]["ok"] is True
    assert tool_result["payload"]["result"]["echoed"]["query"]

    changes = {
        channel
        for event in events
        if event["event"] == "state_delta"
        for channel in event["payload"]["changes"]
    }
    assert {"pending_action", "tool_results", "status"} <= changes

    status_delta = next(
        event
        for event in events
        if event["event"] == "state_delta" and "status" in event["payload"]["changes"]
    )
    assert status_delta["payload"]["changes"]["status"]["after"] == "completed"
    assert status_delta["payload"]["changes"]["status"]["writer"] == "finish"
    runner.connection.close()


def test_duration_ms_key_present_and_null(tmp_path: Path) -> None:
    """Z5/D78：Mock 的 duration_ms 键存在且为 null，不省略。"""
    runner, run_id = run_linear(tmp_path, "linear-z5")
    events = read_trace(runner, run_id)
    node_ends = [event for event in events if event["event"] == "node_end"]
    assert node_ends
    for event in node_ends:
        assert "duration_ms" in event["payload"]
        assert event["payload"]["duration_ms"] is None
    assert events[-1]["payload"]["status"] == "completed"
    assert events[-1]["payload"]["duration_ms"] is None
    assert events[-1]["payload"]["warning_count"] == 0
    runner.connection.close()


def test_span_ids_are_deterministic(tmp_path: Path) -> None:
    """Z5：span_id 形如 `sp_<12hex>`、按 run 内顺序分配、同节点继承、run 级事件无 span。"""
    runner, run_id = run_linear(tmp_path, "linear-span")
    events = read_trace(runner, run_id)
    spans = {event["span_id"] for event in events if event["span_id"]}
    assert all(span.startswith("sp_") and len(span) == 15 for span in spans)
    assert "sp_000000000001" in spans
    by_node: dict[str, set[str]] = {}
    for event in events:
        if event["node_id"] and event["span_id"]:
            by_node.setdefault(event["node_id"], set()).add(event["span_id"])
    assert all(len(values) == 1 for values in by_node.values()), by_node
    assert all(event["span_id"] is None for event in events if event["event"].startswith("run_"))
    runner.connection.close()


def test_same_scenario_twice_is_reproducible(tmp_path: Path) -> None:
    """Z4：同 scenario 两次运行，剔除 {ts,duration_ms,run_id,span_id} 后一致、trace_hash 相同。"""
    runner, settings, registry = build_runner(tmp_path)
    save_linear(runner, settings, registry, "linear-twice")

    async def scenario() -> tuple[str, str]:
        doc = instantiate("linear", graph_id="linear-twice", label="线性运行")
        first = await runner.start(doc=doc, mode="mock", input={"task": "同一场景"})
        await runner.wait(first.run_id)
        second = await runner.start(doc=doc, mode="mock", input={"task": "同一场景"})
        await runner.wait(second.run_id)
        return first.run_id, second.run_id

    first_id, second_id = asyncio.run(scenario())
    first = [strip_volatile(event) for event in read_trace(runner, first_id)]
    second = [strip_volatile(event) for event in read_trace(runner, second_id)]
    assert first and first == second

    hash_a = runner.handle(first_id).record.trace_hash
    hash_b = runner.handle(second_id).record.trace_hash
    assert hash_a == hash_b and len(str(hash_a)) == 64
    runner.connection.close()


def test_different_task_changes_scenario_hash(tmp_path: Path) -> None:
    """D17：input 参与 scenario_hash，改任务必须得到不同 hash。"""
    runner, settings, registry = build_runner(tmp_path)
    save_linear(runner, settings, registry, "linear-diff")

    async def scenario() -> tuple[str, str]:
        doc = instantiate("linear", graph_id="linear-diff", label="线性运行")
        a = await runner.start(doc=doc, mode="mock", input={"task": "任务甲"})
        await runner.wait(a.run_id)
        b = await runner.start(doc=doc, mode="mock", input={"task": "任务乙"})
        await runner.wait(b.run_id)
        return str(a.scenario_hash), str(b.scenario_hash)

    hash_a, hash_b = asyncio.run(scenario())
    assert hash_a != hash_b
    runner.connection.close()


def test_meta_and_snapshot_identity_are_written(tmp_path: Path) -> None:
    """Z2 后半：`runs/<run_id>/meta.json` 含快照身份四元组。"""
    runner, run_id = run_linear(tmp_path, "linear-meta")
    meta = json.loads((runner.settings.runs_dir / run_id / "meta.json").read_text("utf-8"))
    assert set(meta) == {
        "run_id",
        "config_hash",
        "state_schema_hash",
        "parts_versions",
        "mode",
        "scenario_hash",
        "trace_hash",
        "pinned",
        "created_at",
        "snapshot_identity",
    }
    assert meta["parts_versions"]["agent"] == "model@1"
    assert meta["pinned"] is False
    assert len(meta["snapshot_identity"]) == 64
    runner.connection.close()


def test_graph_can_only_run_once_at_a_time(tmp_path: Path) -> None:
    """Z6 的编排层证据：同一 graph 第二个 start 抛 GraphAlreadyRunningError。"""
    runner, settings, registry = build_runner(tmp_path)
    save_linear(runner, settings, registry, "linear-409")
    doc = instantiate("linear", graph_id="linear-409", label="线性运行")

    async def scenario() -> None:
        record = await runner.start(doc=doc, mode="mock", input={"task": "甲"})
        with pytest.raises(GraphAlreadyRunningError):
            await runner.start(doc=doc, mode="mock", input={"task": "乙"})
        await runner.wait(record.run_id)

    asyncio.run(scenario())
    runner.connection.close()


def test_cancelling_a_finished_run_is_refused(tmp_path: Path) -> None:
    """已终态的 run 再取消必须被拒；真正的取消路径要等 S7 的长运行才有可观测意义。"""
    runner, run_id = run_linear(tmp_path, "linear-cancel")
    with pytest.raises(RunnerError):
        asyncio.run(runner.cancel(run_id))
    runner.connection.close()


def test_initial_state_and_allowlist_helpers() -> None:
    """D36 / D75 的纯函数口径。"""
    doc = instantiate("linear", graph_id="linear-pure", label="纯函数")
    state = initial_state(doc, {"task": "研究"})
    assert state["task"] == "研究"
    assert state["status"] == "pending", "scope=run 通道在 start 时重置为 default"
    assert collect_tool_allowlist(doc) == ["echo"]


def test_api_run_trace_and_rejections(tmp_path: Path) -> None:
    """Z2/Z3 的 HTTP 面 + real 拒绝 + 条件边属 S6。"""
    settings = Settings(data_dir=tmp_path / "data", db_path=tmp_path / "data" / "index.sqlite")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    registry = Registry()
    registry.load_builtins()
    app = create_app(settings, registry=registry)

    with TestClient(app) as client:
        assert (
            client.post(
                "/api/graphs", json={"template": "linear", "graph_id": "api-linear"}
            ).status_code
            == 200
        )

        started = client.post(
            "/api/graphs/api-linear/run",
            json={"mode": "mock", "input": {"task": "接口层跑一次"}},
        )
        assert started.status_code == 200, started.text
        record = started.json()
        assert record["status"] == "running" and record["mode"] == "mock"
        assert len(record["config_hash"]) == 64
        assert len(record["scenario_hash"]) == 64

        deadline = time.time() + 10
        status = record["status"]
        while time.time() < deadline:
            polled = client.get(f"/api/runs/{record['run_id']}")
            assert polled.status_code == 200
            status = polled.json()["status"]
            if status != "running":
                break
            time.sleep(0.05)
        assert status == "completed", status

        trace = client.get(f"/api/runs/{record['run_id']}/trace")
        assert trace.status_code == 200
        lines = [line for line in trace.text.splitlines() if line.strip()]
        assert len(lines) >= 8
        assert json.loads(lines[0])["event"] == "run_start"
        assert json.loads(lines[-1])["payload"]["status"] == "completed"

        assert (
            client.post(
                "/api/graphs/never-created/run", json={"mode": "mock", "input": {"task": "x"}}
            ).status_code
            == 404
        )

        real = client.post(
            "/api/graphs/api-linear/run", json={"mode": "real", "input": {"task": "x"}}
        )
        # S15/D164：real 已实现，缺配置因此从"模式未实现"变成"缺哪几项"——逐项点名，不降级
        assert real.status_code == 422
        error = real.json()["error"]
        assert sorted(error["details"]["missing"]) == [
            "LLM_API_KEY",
            "LLM_BASE_URL",
            "LLM_MODEL",
        ], error
        assert "不会静默退回 Mock" in error["message"], error

        client.post("/api/graphs", json={"template": "react", "graph_id": "api-react"})
        react = client.post(
            "/api/graphs/api-react/run", json={"mode": "mock", "input": {"task": "分支"}}
        )
        assert react.status_code == 200, react.text  # S6：条件边不再被当作不支持形状拒绝
        react_events = wait_trace(client, react.json()["run_id"])
        decisions = [item for item in react_events if item["event"] == "route_decision"]
        labels = [item["payload"]["label"] for item in decisions]
        assert "tool" in labels and "final" in labels, labels
        assert decisions[-1]["payload"]["router"] == "next_action@1"
        assert decisions[-1]["payload"]["reason"] == "pending_action.action=final"
        assert decisions[-1]["payload"]["alternatives"] == [{"label": "tool", "score": None}]
        # D87：循环递增必须写进 budget 且 writer 是 compiler:loop
        writers = [
            (item["payload"]["changes"].get("budget") or {}).get("writer")
            for item in react_events
            if item["event"] == "state_delta"
        ]
        assert writers.count("compiler:loop") == labels.count("tool"), writers
        assert client.get("/api/runs/run_does_not_exist").status_code == 404
