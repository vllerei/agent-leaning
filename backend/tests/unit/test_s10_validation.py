"""Q10 校验层与冒烟闸门测试（T9 / T10、D112 / D114 / D117 / D118）。

菱形夹具用 conftest 的假零件搭真图：内置三零件的必需输入都由核心通道覆盖，
搭不出"某条分支缺生产者"的形状。
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import app.api.routes.runs as runs_route
from app.compiler.smoke import SmokeOutcome
from app.compiler.validate.l2_edges import edge_shape_issues
from app.compiler.validate.l3_l4 import _uncovered_path
from app.contracts.diagnostics import DiagnosticCode
from app.contracts.graph_document import GraphDocument
from app.contracts.mocks import MockScript
from app.contracts.runs import RunRecord
from app.core.config import Settings
from app.generators.template import instantiate
from app.parts.registry import Registry
from app.runtime.ownership import pid_alive
from app.storage.db import connect
from app.storage.migrate import migrate
from tests.conftest import fake_router_spec, fake_spec

END = "__end__"
START = "__start__"


def _diamond_registry() -> Registry:
    registry = Registry()
    registry.load_builtins()
    registry.register_node(fake_spec("noop_part"))
    registry.register_node(fake_spec("flag_maker", outputs={"pending_action": "object"}))
    registry.register_node(fake_spec("flag_user", inputs={"pending_action": "object"}))
    registry.register_router(fake_router_spec("temp_router"))
    return registry


def _diamond_document() -> GraphDocument:
    """菱形：`gate →(tool→maker | final→sink)`，`maker → sink`；只有 maker 生产 pending_action。"""
    payload: dict[str, Any] = instantiate("linear", graph_id="diamond", label="菱形").model_dump(
        mode="json"
    )
    payload["nodes"] = [
        {"id": "gate", "part": "noop_part", "version": 1, "config": {}},
        {"id": "maker", "part": "flag_maker", "version": 1, "config": {}},
        {"id": "sink", "part": "flag_user", "version": 1, "config": {}},
        {"id": "stop", "part": "terminal", "version": 1, "config": {}},
    ]
    payload["edges"] = [
        {"id": "e_00000001", "source": START, "target": "gate"},
        {
            "id": "e_00000002",
            "source": "gate",
            "router": "temp_router",
            "routes": {"tool": "maker", "final": "sink"},
        },
        {"id": "e_00000003", "source": "maker", "target": "sink"},
        {"id": "e_00000004", "source": "sink", "target": "stop"},
        {"id": "e_00000005", "source": "stop", "target": END},
    ]
    payload["ui"] = {"layout": {}}
    return GraphDocument.model_validate(payload)


def test_path_enumeration_names_the_uncovered_branch() -> None:
    """D117：诊断要说清是哪条路径缺生产者，而不是"某个路径"。"""
    successors = {START: ["gate"], "gate": ["maker", "sink"], "maker": ["sink"], "sink": ["stop"]}
    producers = {"maker": {"pending_action"}}
    path = _uncovered_path("sink", "pending_action", producers, successors, "gate")
    assert path == ["gate", "sink"], path
    assert _uncovered_path("sink", "other", {"gate": {"other"}}, successors, "gate") is None


def test_diamond_fixture_reports_missing_producer() -> None:
    registry = _diamond_registry()
    doc = _diamond_document()
    from app.compiler.validate.l3_l4 import validate_dataflow

    issues = [
        item
        for item in validate_dataflow(doc, registry)
        if item.code == DiagnosticCode.MISSING_INPUT_PRODUCER
    ]
    assert issues, "菱形中只有一条分支生产 pending_action，必须报缺口"
    assert issues[0].node == "sink"
    assert "→ sink" in issues[0].message
    assert "gate → sink" in issues[0].message, issues[0].message


def test_converging_branches_with_producer_everywhere_are_clean() -> None:
    """两条分支都有生产者时不得误报（并行汇聚正面夹具）。"""
    registry = _diamond_registry()
    doc = _diamond_document()
    payload = doc.model_dump(mode="json")
    # gate 自己变成生产者：两条入口路径都覆盖
    for node in payload["nodes"]:
        if node["id"] == "gate":
            node["part"] = "flag_maker"
    from app.compiler.validate.l3_l4 import validate_dataflow

    gaps = [
        item
        for item in validate_dataflow(GraphDocument.model_validate(payload), registry)
        if item.code == DiagnosticCode.MISSING_INPUT_PRODUCER
        and item.level == "error"
        and item.node == "sink"
    ]
    assert gaps == [], gaps  # gate 也生产 pending_action 后，两条分支都被覆盖


def test_multiple_loop_edges_get_their_own_code() -> None:
    """D112：同节点两条循环边是结构冲突，报 EDGE_MULTIPLE_LOOP（不再只有装配期 400）。"""
    registry = _diamond_registry()
    payload = instantiate("react", graph_id="multi-loop", label="多环").model_dump(mode="json")
    payload["edges"].append(
        {
            "id": "e_00000009",
            "source": "tools",
            "target": "agent",
            "loop": {"max_iterations": 3, "counter": "budget.iterations"},
        }
    )
    doc = GraphDocument.model_validate(payload)
    codes = {item.code.value for item in edge_shape_issues(doc, registry)}
    assert "EDGE_MULTIPLE_LOOP" in codes, codes
    assert codes & {"MISSING_INPUT_PRODUCER"} == set()


def test_interrupts_entity_checked_as_error_since_s12() -> None:
    """D118 的"只验格式非空、记 warning"到 S12 结束：schema 实体解析落地后一律 error。"""
    from app.compiler.validate.l1_l2 import validate_refs

    registry = _diamond_registry()
    payload = instantiate("linear", graph_id="ints", label="中断").model_dump(mode="json")
    payload["interrupts"] = {
        "agent": {"payload_schema": "", "resume_schema": "not_a_schema"},
        "ghost": {"payload_schema": "approval_request", "resume_schema": "approval_decision"},
    }
    issues = validate_refs(GraphDocument.model_validate(payload), registry)
    by_field = {item.field: (item.code.value, item.level) for item in issues}
    assert by_field["interrupts.agent.payload_schema"] == ("REF_NOT_FOUND", "error"), by_field
    assert by_field["interrupts.agent.resume_schema"] == ("REF_NOT_FOUND", "error"), by_field
    assert any("不是图内节点" in item.message for item in issues), issues
    assert not [item for item in issues if item.level == "warning"], "S12 后中断没有 warning 口径"


def _wait_done(client: TestClient, run_id: str, *, limit: float = 5.0) -> str:
    """等这条 run 出终态。

    S12 起运行要写持久 checkpoint，比纯内存慢一拍；紧接着再 POST 会撞 RUN_IN_PROGRESS。
    """
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        status = str(client.get(f"/api/runs/{run_id}").json()["status"])
        if status not in {"running", "awaiting_input"}:
            return status
        time.sleep(0.02)
    raise AssertionError(f"运行 {run_id} 未在 {limit}s 内收口")


def test_auto_smoke_runs_once_per_config_hash(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D114：L5 在每个 config_hash 首次运行时自动跑一次；同配置再运行不重复。"""
    calls: list[str] = []

    async def fake_smoke(doc: Any, **kwargs: Any) -> SmokeOutcome:
        calls.append(doc.graph_id)
        return SmokeOutcome(ok=True, diagnostics=(), event_count=1)

    monkeypatch.setattr(runs_route, "smoke_async", fake_smoke)
    created = client.post("/api/graphs", json={"template": "linear", "graph_id": "auto-smoke"})
    assert created.status_code == 200

    def start() -> RunRecord:
        response = client.post(
            "/api/graphs/auto-smoke/run", json={"mode": "mock", "input": {"task": "甲"}}
        )
        assert response.status_code == 200, response.text
        return RunRecord.model_validate(response.json())

    first = start()
    _wait_done(client, first.run_id)
    second = start()
    assert len(calls) == 1, calls  # 第二个 run 复用同 config_hash，不再冒烟
    assert first.run_id != second.run_id


def test_auto_smoke_failure_blocks_the_run(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """冒烟不过 → 400 带 SMOKE_FAILED 诊断，运行不启动。"""
    from app.contracts.diagnostics import Diagnostic

    async def failing(doc: Any, **kwargs: Any) -> SmokeOutcome:
        return SmokeOutcome(
            ok=False,
            diagnostics=(
                Diagnostic(
                    code=DiagnosticCode.SMOKE_FAILED,
                    level="error",
                    message="冒烟失败：样例输入跑不通",
                ),
            ),
            event_count=0,
        )

    monkeypatch.setattr(runs_route, "smoke_async", AsyncMock(side_effect=failing))
    client.post("/api/graphs", json={"template": "linear", "graph_id": "smoke-block"})
    response = client.post(
        "/api/graphs/smoke-block/run", json={"mode": "mock", "input": {"task": "甲"}}
    )
    assert response.status_code == 400, response.text
    body = response.json()["error"]
    assert body["code"] == "COMPILE_FAILED"
    assert "冒烟" in body["message"]
    assert body["details"]["diagnostics"][0]["code"] == "SMOKE_FAILED"


def test_run_endpoint_maps_invalid_graph_to_400_not_500(client: TestClient) -> None:
    """Q10 D114 的副作用检查：冒烟闸门在 try 之外抛 CompileError 会变成 500（真实缺陷，已修）。"""
    created = client.post("/api/graphs", json={"template": "blank", "graph_id": "gate-400"})
    assert created.status_code == 200
    response = client.post(
        "/api/graphs/gate-400/run", json={"mode": "mock", "input": {"task": "闸门"}}
    )
    assert response.status_code == 400, response.text
    body = response.json()["error"]
    assert body["code"] == "COMPILE_FAILED"
    codes = {item["code"] for item in body["details"]["diagnostics"]}
    assert "MISSING_INPUT_PRODUCER" in codes, codes


def test_mock_script_pacing_and_faults_shape_still_validates() -> None:
    """D115：target/at_call 口径未变——脚本、故障、节奏可以共存。"""
    script = MockScript.model_validate(
        {
            "pacing_ms": 120,
            "nodes": {"agent": {"action": "final", "text": "好"}},
            "faults": [{"target": "echo", "mode": "raise", "at_call": 2, "error": "工具炸"}],
        }
    )
    assert script.pacing_ms == 120
    assert script.faults[0].target == "echo"
    assert script.faults[0].at_call == 2


def test_l5_failure_is_not_cached_and_retries_next_run(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S9（D124）：冒烟失败不记账，下一次运行会重试；成功后才不再重复跑。"""
    from app.contracts.diagnostics import Diagnostic

    calls: list[str] = []
    state = {"fail": True}

    async def flaky_smoke(doc: Any, **kwargs: Any) -> SmokeOutcome:
        calls.append(doc.graph_id)
        if state["fail"]:
            return SmokeOutcome(
                ok=False,
                diagnostics=(
                    Diagnostic(
                        code=DiagnosticCode.SMOKE_FAILED,
                        level="error",
                        message="环境性失败（模拟）",
                    ),
                ),
                event_count=0,
            )
        return SmokeOutcome(ok=True, diagnostics=(), event_count=3)

    monkeypatch.setattr(runs_route, "smoke_async", flaky_smoke)
    client.post("/api/graphs", json={"template": "linear", "graph_id": "retry-l5"})

    first = client.post("/api/graphs/retry-l5/run", json={"mode": "mock", "input": {"task": "甲"}})
    assert first.status_code == 400, first.text
    assert len(calls) == 1, calls

    # 失败没被缓存：修好环境后同 config_hash 会再冒烟一次并放行
    state["fail"] = False
    second = client.post("/api/graphs/retry-l5/run", json={"mode": "mock", "input": {"task": "甲"}})
    assert second.status_code == 200, second.text
    assert len(calls) == 2, calls
    _wait_done(client, str(second.json()["run_id"]))

    third = client.post("/api/graphs/retry-l5/run", json={"mode": "mock", "input": {"task": "甲"}})
    assert third.status_code == 200
    assert len(calls) == 2, "成功后才记账：同 config_hash 不再重复冒烟"


def test_ownership_skips_crash_recovery_for_live_process(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S8（D122）：上一个持有者还活着时，不能把它在跑的 run 判成 interrupted。"""
    import os

    from app.main import create_app as _create
    from app.storage.repositories.runs import insert_run

    connection = connect(settings.db_path)
    migrate(
        connection,
        db_path=settings.db_path,
        blobs_dir=settings.blobs_dir,
        backups_dir=settings.backups_dir,
    )
    write_lock = __import__("threading").Lock()
    now = datetime.now(UTC)
    insert_run(
        connection,
        write_lock,
        RunRecord(
            run_id="run_live_owner",
            graph_id="live-owner",
            revision=1,
            config_hash="c" * 64,
            state_schema_hash="s" * 64,
            parts_versions={},
            mode="mock",
            scenario_hash="e" * 64,
            status="running",
            created_at=now,
            updated_at=now,
        ),
    )

    # 把"上一个持有者"写成当前这个活进程的 pid：恢复必须跳过它
    owner = Path(settings.data_dir) / "owner.pid"
    owner.parent.mkdir(parents=True, exist_ok=True)
    owner.write_text(str(os.getpid()), encoding="utf-8")
    assert pid_alive(os.getpid()) is True

    with TestClient(_create(settings, registry=Registry())) as boot:
        assert boot.get("/api/health").status_code == 200
    row = connection.execute(
        "SELECT status FROM runs WHERE run_id = 'run_live_owner'"
    ).fetchone()
    assert row["status"] == "running", "活进程的 run 不能被后来的启动误伤"

    # 换成一个不可能存在的 pid：恢复照常生效
    owner.write_text("999999", encoding="utf-8")
    assert pid_alive(999999) is False
    with TestClient(_create(settings, registry=Registry())):
        pass
    row = connection.execute(
        "SELECT status FROM runs WHERE run_id = 'run_live_owner'"
    ).fetchone()
    assert row["status"] == "interrupted"
    del monkeypatch
