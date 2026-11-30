"""Q14 F6：分支覆盖率口径（纯函数 + 真 HTTP 端点）。

覆盖率只报告，不补跑（D156 延续 D32）：补跑造出来的 trace 不是用户跑出来的绿。
"""

from __future__ import annotations

import time
from typing import Any

from fastapi.testclient import TestClient

from app.compiler.coverage import coverage, declared_branches
from app.generators.template import instantiate


def wait_done(client: TestClient, run_id: str, *, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = client.get(f"/api/runs/{run_id}").json()
        if body["status"] in {"completed", "failed", "cancelled"}:
            return body
        time.sleep(0.05)
    raise AssertionError(f"运行 {run_id} 没落终态")


def run_to_completion(client: TestClient, graph_id: str, template: str) -> str:
    created = client.post("/api/graphs", json={"template": template, "graph_id": graph_id})
    assert created.status_code == 200, created.text
    started = client.post(
        f"/api/graphs/{graph_id}/run", json={"mode": "mock", "input": {"task": "覆盖率"}}
    )
    assert started.status_code == 200, started.text
    run_id = str(started.json()["run_id"])
    assert wait_done(client, run_id)["status"] == "completed"
    return run_id


def test_declared_branches_count_router_labels_and_static_edges() -> None:
    doc = instantiate("react", graph_id="cov-react", label="覆盖率")
    keys = {branch.key for branch in declared_branches(doc)}
    # 条件边按 `源节点:label` 计（route_decision 的 payload 里没有 edge_id，只能这么对齐）
    assert "agent:tool" in keys and "agent:final" in keys, keys
    assert any(branch.label is None for branch in declared_branches(doc)), "静态边也得进分母"


def test_coverage_uses_only_what_the_trace_actually_walked() -> None:
    doc = instantiate("react", graph_id="cov-pure", label="覆盖率")
    events: list[dict[str, Any]] = [
        {"event": "node_start", "node_id": "agent"},
        {"event": "route_decision", "node_id": "agent", "payload": {"label": "final"}},
        {"event": "node_start", "node_id": "finish"},
    ]
    report = coverage(doc, events)
    assert {branch.key for branch in report.covered} >= {"agent:final"}
    assert any(branch.key == "agent:tool" for branch in report.uncovered), report.uncovered
    assert 0 < report.ratio < 1, report.ratio
    assert report.ratio == round(len(report.covered) / len(report.declared), 4)


def test_coverage_endpoint_reports_after_a_real_run(client: TestClient) -> None:
    run_id = run_to_completion(client, "cov-api", "react")
    response = client.get("/api/graphs/cov-api/coverage", params={"run_id": run_id})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["run_id"] == run_id
    assert set(body) == {"declared", "covered", "uncovered", "ratio", "run_id"}, body
    assert body["declared"], body
    assert 0 < body["ratio"] <= 1, body
    # react 的 Mock 脚本会走 tool 再走 final：两条分支都应算覆盖到
    covered_keys = {item["key"] for item in body["covered"]}
    assert {"agent:tool", "agent:final"} <= covered_keys, covered_keys
    assert body["uncovered"] == [] or all(
        item["key"] not in covered_keys for item in body["uncovered"]
    )


def test_coverage_endpoint_defaults_to_latest_completed_run(client: TestClient) -> None:
    run_to_completion(client, "cov-default", "linear")
    response = client.get("/api/graphs/cov-default/coverage")
    assert response.status_code == 200, response.text
    body = response.json()
    # linear 全是静态边：跑完就是 100%，且没有"补跑"这件事
    assert body["ratio"] == 1.0, body
    assert body["uncovered"] == [], body


def test_coverage_endpoint_without_any_run_is_404_not_zero(client: TestClient) -> None:
    created = client.post("/api/graphs", json={"template": "linear", "graph_id": "cov-none"})
    assert created.status_code == 200
    response = client.get("/api/graphs/cov-none/coverage")
    assert response.status_code == 404, response.text
    assert "还没有已完成的运行" in response.json()["error"]["message"]


def test_coverage_of_a_document_without_any_run_is_zero_not_crash() -> None:
    blank = instantiate("blank", graph_id="cov-blank", label="空图")
    report = coverage(blank, [])
    # 空白图也有声明的边（finish → __end__）：没跑过就是 0，不能因为分母为空而假装 100%
    assert report.declared, report
    assert report.ratio == 0.0, report
    assert {branch.key for branch in report.uncovered} == {
        branch.key for branch in report.declared
    }
