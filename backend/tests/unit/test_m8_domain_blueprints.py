"""M8：领域 Blueprint 与 support 参考模板。"""

from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from app.parts.tools_registry import build_builtin_tools
from tests.unit.test_s12_interrupt import trace


def _until_status(
    client: TestClient, run_id: str, statuses: set[str], timeout: float = 20.0
) -> dict:
    deadline = time.time() + timeout
    body: dict = {}
    while time.time() < deadline:
        body = client.get(f"/api/runs/{run_id}").json()
        if body.get("status") in statuses:
            return body
        time.sleep(0.02)
    raise AssertionError(f"run 未进入 {statuses}：{body.get('status')}")


def _until(client: TestClient, run_id: str, timeout: float = 20.0) -> dict:
    return _until_status(client, run_id, {"completed", "failed", "cancelled"}, timeout)


def test_domain_blueprints_catalog(client: TestClient) -> None:
    response = client.get("/api/domain-blueprints")
    assert response.status_code == 200, response.text
    items = {item["id"]: item for item in response.json()["blueprints"]}
    assert {"support", "docs", "ops"} <= set(items)
    assert items["support"]["ready"] is True
    assert items["support"]["template"] == "support_agent"
    assert items["support"]["preset"]["rules"]
    assert items["docs"]["ready"] is True
    assert client.get("/api/domain-blueprints/nope").status_code == 404


def test_support_template_is_clean_and_runs(client: TestClient) -> None:
    created = client.post(
        "/api/graphs",
        json={"template": "support_agent", "graph_id": "m8-support"},
    )
    assert created.status_code == 200, created.text
    detail = client.get("/api/graphs/m8-support").json()["document"]
    assert detail["packs"] == ["support"]
    assert any(node["part"] == "guard" for node in detail["nodes"])

    started = client.post(
        "/api/graphs/m8-support/run",
        json={"mode": "mock", "input": {"task": "你好，怎么重置密码？"}},
    )
    assert started.status_code == 200, started.text
    run_id = str(started.json()["run_id"])
    final = _until(client, run_id)
    assert final["status"] == "completed"
    events = trace(client, run_id)
    assert any(item["event"] == "guard_result" for item in events)

    readiness = client.get("/api/graphs/m8-support/readiness")
    assert readiness.status_code == 200, readiness.text
    assert readiness.json()["ok"] is True


def test_docs_search_is_readonly_and_scoped(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("DOCS_DIR", str(tmp_path))
    (tmp_path / "faq.md").write_text(
        "# 重置密码\n先打开设置，再点击重置密码。", encoding="utf-8"
    )
    (tmp_path / "other.txt").write_text("无关内容", encoding="utf-8")
    tool = build_builtin_tools().get("docs_search")
    assert tool is not None
    result = asyncio.run(tool.impl({"query": "重置密码", "limit": 2}))
    assert result["results"]
    assert result["results"][0]["path"] == "faq.md"
    assert "重置密码" in result["results"][0]["snippet"]

    monkeypatch.delenv("DOCS_DIR", raising=False)
    monkeypatch.delenv("WORKSPACE_DIR", raising=False)
    with pytest.raises(ValueError, match="DOCS_DIR"):
        asyncio.run(tool.impl({"query": "x"}))


def test_docs_template_runs_and_checks_citations(client: TestClient) -> None:
    created = client.post(
        "/api/graphs", json={"template": "docs_agent", "graph_id": "m8-docs"}
    )
    assert created.status_code == 200, created.text
    document = client.get("/api/graphs/m8-docs").json()["document"]
    runner = next(node for node in document["nodes"] if node["part"] == "agent")
    assert "docs_search" in runner["config"]["tool_allowlist"]
    assert document["packs"] == ["docs"]

    started = client.post(
        "/api/graphs/m8-docs/run",
        json={"mode": "mock", "input": {"task": "怎么重置密码？"}},
    )
    assert started.status_code == 200, started.text
    run_id = str(started.json()["run_id"])
    final = _until(client, run_id)
    assert final["status"] == "completed"
    events = trace(client, run_id)
    assert any(item["event"] == "guard_result" for item in events)

    readiness = client.get("/api/graphs/m8-docs/readiness")
    assert readiness.status_code == 200
    assert readiness.json()["ok"] is True


def test_ops_template_guard_then_approval(client: TestClient) -> None:
    created = client.post(
        "/api/graphs", json={"template": "ops_agent", "graph_id": "m8-ops"}
    )
    assert created.status_code == 200, created.text
    started = client.post(
        "/api/graphs/m8-ops/run",
        json={"mode": "mock", "input": {"task": "检查磁盘空间"}},
    )
    assert started.status_code == 200, started.text
    run_id = str(started.json()["run_id"])
    detail = _until_status(client, run_id, {"awaiting_input"})
    assert detail["status"] == "awaiting_input"
    assert detail["pending_interrupt"]["node_id"] == "approve"

    resumed = client.post(
        f"/api/runs/{run_id}/resume",
        json={
            "interrupt_id": detail["pending_interrupt"]["interrupt_id"],
            "decision": "approved",
        },
    )
    assert resumed.status_code == 200, resumed.text
    final = _until(client, run_id)
    assert final["status"] == "completed"
    events = trace(client, run_id)
    assert any(item["event"] == "guard_result" for item in events)
    command_done = [
        item for item in events
        if item["event"] == "node_end" and item.get("node_id") == "run"
    ]
    assert command_done
    assert "stdout" in command_done[-1]["payload"]["outputs"]

    readiness = client.get("/api/graphs/m8-ops/readiness")
    assert readiness.status_code == 200
    assert readiness.json()["ok"] is True
