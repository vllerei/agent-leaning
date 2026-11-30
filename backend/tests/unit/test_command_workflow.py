"""命令工作流模板：节点执行 + command_result 分支。"""

from __future__ import annotations

import json
import time

from fastapi.testclient import TestClient


def test_command_workflow_runs_and_routes_pass(client: TestClient) -> None:
    created = client.post(
        "/api/graphs",
        json={"template": "command_workflow", "graph_id": "command-flow-test"},
    )
    assert created.status_code == 200, created.text
    started = client.post(
        "/api/graphs/command-flow-test/run",
        json={"mode": "mock", "input": {"task": "demo"}},
    )
    assert started.status_code == 200, started.text
    run_id = started.json()["run_id"]
    deadline = time.time() + 20
    detail = {}
    while time.time() < deadline:
        detail = client.get(f"/api/runs/{run_id}").json()
        if detail["status"] not in {"running"}:
            break
        time.sleep(0.05)
    assert detail["status"] == "awaiting_input", detail
    pending = detail["pending_interrupt"]
    resumed = client.post(
        f"/api/runs/{run_id}/resume",
        json={
            "interrupt_id": pending["interrupt_id"],
            "decision": "approved",
            "note": "测试批准",
        },
    )
    assert resumed.status_code == 200, resumed.text
    deadline = time.time() + 20
    while time.time() < deadline:
        detail = client.get(f"/api/runs/{run_id}").json()
        if detail["status"] not in {"running"}:
            break
        time.sleep(0.05)
    assert detail["status"] == "completed", detail
    events = [
        json.loads(line)
        for line in client.get(f"/api/runs/{run_id}/trace").text.splitlines()
        if line.strip()
    ]
    assert any(item["event"] == "node_end" and item["node_id"] == "agent" for item in events)
    routes = [
        item
        for item in events
        if item["event"] == "route_decision"
        and item["payload"].get("router") == "command_result@1"
    ]
    assert routes and routes[-1]["payload"]["label"] == "pass", routes
