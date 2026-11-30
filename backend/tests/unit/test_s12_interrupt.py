"""S12 interrupt / 审批测试（Q11 §4.2 的 S2–S6 后端一半）。

真 Runner + 真 SQLite checkpoint + 真 HTTP：暂停、审批、继续、拒绝、非法回执、不兼容快照、
取消，全按 API 契约走一遍。interrupt 的价值就在"能醒"，夹具化测不出来。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.compiler.compiler import Compiler
from app.contracts.graph_document import GraphDocument
from app.core.config import Settings
from app.generators.template import instantiate
from app.parts.registry import Registry
from app.runtime.checkpoints import has_thread
from app.runtime.runner import RunNotResumableError
from tests.unit.test_s5_run import build_runner


def create_graph(client: TestClient, graph_id: str) -> dict[str, Any]:
    response = client.post("/api/graphs", json={"template": "approval", "graph_id": graph_id})
    assert response.status_code == 200, response.text
    return response.json()


def _until(client: TestClient, run_id: str, wanted: set[str], *, timeout: float = 10.0) -> dict:
    """等运行进入期望状态；输出：GET /runs/{id} 的详情体。"""
    deadline = time.time() + timeout
    body: dict = {}
    while time.time() < deadline:
        body = client.get(f"/api/runs/{run_id}").json()
        if str(body["status"]) in wanted:
            return body
        time.sleep(0.02)
    raise AssertionError(f"运行 {run_id} 没进入 {wanted}，当前 {body.get('status')}")


def start_and_wait(client: TestClient, graph_id: str) -> tuple[str, dict[str, Any]]:
    """跑起来并停在 human 节点；输出：(run_id, 运行详情)。"""
    response = client.post(
        f"/api/graphs/{graph_id}/run", json={"mode": "mock", "input": {"task": "先看看再决定"}}
    )
    assert response.status_code == 200, response.text
    run_id = str(response.json()["run_id"])
    return run_id, _until(client, run_id, {"awaiting_input"})


def trace(client: TestClient, run_id: str) -> list[dict[str, Any]]:
    response = client.get(f"/api/runs/{run_id}/trace")
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def test_approval_template_passes_full_validation(registry: Registry) -> None:
    """approval 模板自带 interrupts，L0–L4 不该有 error。"""
    doc = instantiate("approval", graph_id="s12-template", label="审批模板")
    diagnostics = Compiler(registry).validate(doc, level="full")
    errors = [item for item in diagnostics if item.level == "error"]
    assert not errors, [(item.code.value, item.message) for item in errors]


def test_agent_full_template_runs_tools_without_human(client: TestClient) -> None:
    """完整 Agent 默认全本地自动跑：工具循环真的走了，但不会停在人工审批。"""
    response = client.post(
        "/api/graphs", json={"template": "agent_full", "graph_id": "s12-full"}
    )
    assert response.status_code == 200, response.text
    started = client.post(
        "/api/graphs/s12-full/run",
        json={"mode": "mock", "input": {"task": "算一下 12*12"}},
    )
    assert started.status_code == 200, started.text
    run_id = str(started.json()["run_id"])
    final = _until(client, run_id, {"completed"}, timeout=20.0)
    assert final["status"] == "completed"
    events = trace(client, run_id)
    assert any(item["event"] == "tool_call" for item in events), events
    assert not any(item["event"] == "interrupt" for item in events), events


def test_run_pauses_at_human_node(client: TestClient) -> None:
    """S2：运行停在审批上，现场与 schema 都在 GET run 里说清楚。"""
    create_graph(client, "s12-pause")
    run_id, detail = start_and_wait(client, "s12-pause")

    assert detail["status"] == "awaiting_input"
    pending = detail["pending_interrupt"]
    assert pending["schema"] == "approval_decision"
    assert pending["node_id"] == "approve"
    assert "decision" in pending["schema_definition"]["properties"]

    payload = pending["payload"]
    assert payload["question"]
    assert payload["decision_options"] == ["approved", "rejected"]
    assert isinstance(payload["pending_action"], dict)

    events = trace(client, run_id)
    kinds = [item["event"] for item in events]
    assert "interrupt" in kinds
    assert "run_end" not in kinds, "停在审批不是终态，SSE 不能就此关闭"
    interrupt_event = next(item for item in events if item["event"] == "interrupt")
    assert interrupt_event["node_id"] == "approve"
    assert interrupt_event["payload"]["interrupt_id"] == pending["interrupt_id"]


def test_resume_approved_finishes_the_same_run(client: TestClient) -> None:
    """S3：resume 继续**原运行**——一个 run_id、一次 run_start、序号接着排。"""
    create_graph(client, "s12-ok")
    run_id, detail = start_and_wait(client, "s12-ok")

    response = client.post(
        f"/api/runs/{run_id}/resume",
        json={"interrupt_id": detail["pending_interrupt"]["interrupt_id"], "decision": "approved"},
    )
    assert response.status_code == 200, response.text
    final = _until(client, run_id, {"completed"})
    assert final["pending_interrupt"] is None

    events = trace(client, run_id)
    kinds = [item["event"] for item in events]
    assert kinds.count("run_start") == 1
    assert kinds.count("run_end") == 1
    assert [item["seq"] for item in events] == sorted(item["seq"] for item in events)
    assert {"interrupt", "resume"} <= set(kinds)

    resume_event = next(item for item in events if item["event"] == "resume")
    assert resume_event["node_id"] == "approve"
    assert resume_event["payload"]["decision"] == {"decision": "approved"}
    assert resume_event["payload"]["interrupt_id"] == detail["pending_interrupt"]["interrupt_id"]

    started = {item["node_id"] for item in events if item["event"] == "node_start"}
    assert "finish" in started
    assert "denied" not in started


def test_resume_rejected_takes_the_reject_branch(client: TestClient) -> None:
    """拒绝走 approval_decision 的另一支：收口在 denied，不碰 finish。"""
    create_graph(client, "s12-reject")
    run_id, _ = start_and_wait(client, "s12-reject")

    response = client.post(f"/api/runs/{run_id}/resume", json={"decision": "rejected"})
    assert response.status_code == 200, response.text
    _until(client, run_id, {"completed"})

    events = trace(client, run_id)
    started = {item["node_id"] for item in events if item["event"] == "node_start"}
    assert "denied" in started
    assert "finish" not in started
    decision = next(item for item in events if item["event"] == "route_decision")
    assert decision["payload"]["label"] == "rejected"


@pytest.mark.parametrize(
    ("body", "needle"),
    [
        ({"decision": "maybe"}, "decision"),
        ({"decision": "approved", "sudo": True}, "sudo"),
        ({"note": "忘了写 decision"}, "decision"),
    ],
)
def test_bad_payload_is_422_and_run_stays_awaiting(
    client: TestClient, body: dict[str, Any], needle: str
) -> None:
    """S4：不合 resume_schema（枚举、未声明字段、缺必填）→ 422，且 run 仍在等待。"""
    create_graph(client, "s12-422")
    run_id, _ = start_and_wait(client, "s12-422")

    response = client.post(f"/api/runs/{run_id}/resume", json=body)
    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_FAILED"
    assert any(needle in item for item in error["details"]["errors"]), error

    assert client.get(f"/api/runs/{run_id}").json()["status"] == "awaiting_input"
    # 422 没吃掉现场：改正之后照样能醒
    revived = client.post(f"/api/runs/{run_id}/resume", json={"decision": "approved"})
    assert revived.status_code == 200, revived.text


def test_resume_after_graph_changed_is_409(client: TestClient) -> None:
    """S5：改过图（config_hash 变了）就不许 resume，运行仍停在审批上。"""
    create_graph(client, "s12-409")
    run_id, _ = start_and_wait(client, "s12-409")

    document = instantiate("approval", graph_id="s12-409", label="改过").model_dump(mode="json")
    document["nodes"][1]["config"]["allow_reject"] = False
    saved = client.put("/api/graphs/s12-409", json={"document": document, "base_revision": 1})
    assert saved.status_code == 200, saved.text

    response = client.post(f"/api/runs/{run_id}/resume", json={"decision": "approved"})
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "INCOMPATIBLE_SNAPSHOT"
    assert client.get(f"/api/runs/{run_id}").json()["status"] == "awaiting_input"


def test_cancel_while_awaiting_drops_the_checkpoint(client: TestClient, settings: Settings) -> None:
    """S6：等待审批时取消 → cancelled，现场删掉，之后再 resume 只能 409。"""
    create_graph(client, "s12-cancel")
    run_id, _ = start_and_wait(client, "s12-cancel")
    assert has_thread(settings.data_dir, run_id), "停住的那一刻存档必须在盘上"

    cancelled = client.post(f"/api/runs/{run_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    body = client.get(f"/api/runs/{run_id}").json()
    assert body["status"] == "cancelled"
    assert body["pending_interrupt"] is None
    assert not has_thread(settings.data_dir, run_id)

    again = client.post(f"/api/runs/{run_id}/resume", json={"decision": "approved"})
    assert again.status_code == 409, again.text


def test_l1_requires_interrupt_declaration_on_human_nodes(registry: Registry) -> None:
    """D118 落地：human 节点没写 interrupts，或 schema 名解析不到实体 → error。"""
    doc = instantiate("approval", graph_id="s12-l1", label="缺声明")
    missing = doc.model_copy(update={"interrupts": {}})
    codes = [
        item.message
        for item in Compiler(registry).validate(missing, level="full")
        if item.level == "error"
    ]
    assert any("没有 interrupts 声明" in message for message in codes), codes

    data = doc.model_dump(mode="json")
    data["interrupts"]["approve"]["resume_schema"] = "mypack.decision"
    bogus = [
        item.message
        for item in Compiler(registry).validate(GraphDocument.model_validate(data), level="full")
        if item.level == "error"
    ]
    assert any("解析不到 schema 实体" in message for message in bogus), bogus


def test_l2_rejects_approval_that_cannot_escape(registry: Registry) -> None:
    """resume 之后两支都回到审批：人点多少次同意都出不去 → NO_TERMINAL。"""
    data = instantiate("approval", graph_id="s12-escape", label="环上审批").model_dump(mode="json")
    data["edges"][2]["routes"] = {"approved": "approve", "rejected": "approve"}
    bad = GraphDocument.model_validate(data)
    codes = {
        item.code.value
        for item in Compiler(registry).validate(bad, level="full")
        if item.level == "error"
    }
    assert "NO_TERMINAL" in codes, codes


async def test_resume_without_in_process_handle_is_refused(tmp_path: Path) -> None:
    """进程重启后的 awaiting run 不能 resume：新 Runner 没有那条运行的现场句柄。"""
    runner, _, _ = build_runner(tmp_path)
    with pytest.raises(RunNotResumableError):
        await runner.resume("run_from_earlier_process", {"decision": "approved"})
