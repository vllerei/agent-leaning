"""M5：规则求值 / 规则端点 / 守卫节点 / ReliabilityProfile。"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.compiler.document import config_hash
from app.contracts.graph_document import GraphDocument, ReliabilityProfile, RetrySpec
from app.parts.registry import Registry
from app.parts.rules import RuleEvalError, evaluate
from tests.unit.test_s12_interrupt import trace


def _until(client: TestClient, run_id: str, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    body: dict = {}
    while time.time() < deadline:
        body = client.get(f"/api/runs/{run_id}").json()
        if body.get("status") in {"completed", "failed", "cancelled"}:
            return body
        time.sleep(0.02)
    raise AssertionError(f"run 未结束：{body.get('status')}")


def test_rules_catalog_and_test_endpoint(client: TestClient) -> None:
    response = client.get("/api/rules")
    assert response.status_code == 200, response.text
    rules = {item["id"]: item for item in response.json()["rules"]}
    assert {"answer_not_empty", "answer_min_chars", "citations_required"} <= set(rules)
    assert rules["answer_min_chars"]["kind"] == "output"
    assert rules["answer_min_chars"]["fixtures"]

    short = client.post(
        "/api/rules/test",
        json={"rule_id": "answer_min_chars", "state": {"answer": "已完成"}},
    )
    assert short.status_code == 200
    assert short.json()["ok"] is False
    assert short.json()["reason"]

    long = client.post(
        "/api/rules/test",
        json={
            "rule_id": "answer_min_chars",
            "state": {"answer": "这是一段足够长的回答，包含具体步骤和结果。"},
        },
    )
    assert long.json()["ok"] is True

    inline = client.post(
        "/api/rules/test",
        json={
            "rule": {
                "id": "inline_check",
                "kind": "output",
                "expr": {"contains": [{"var": "answer"}, "来源"]},
            },
            "state": {"answer": "没有引用"},
        },
    )
    assert inline.status_code == 200
    assert inline.json()["ok"] is False

    missing = client.post("/api/rules/test", json={"rule_id": "nope", "state": {}})
    assert missing.status_code == 404


def test_rule_evaluator_is_whitelisted() -> None:
    state = {"answer": "来自 docs.example.com 的结论", "pending_action": {"tool": "calc"}}
    assert evaluate({"len": {"var": "answer"}}, state) > 0
    assert evaluate({"contains_any": [{"var": "answer"}, ["来源", "docs"]]}, state) is True
    assert evaluate({"in": [{"var": "pending_action.tool"}, ["calc", "echo"]]}, state) is True
    assert evaluate({"not": {"exists": "pending_action.args"}}, state) is True
    with pytest.raises(RuleEvalError):
        evaluate({"eval": "1 + 1"}, state)
    with pytest.raises(RuleEvalError):
        evaluate({"gt": [{"var": "answer"}, 1]}, state)


def test_agent_full_guard_writes_guard_result(client: TestClient) -> None:
    response = client.post(
        "/api/graphs", json={"template": "agent_full", "graph_id": "m5-guard"}
    )
    assert response.status_code == 200, response.text
    started = client.post(
        "/api/graphs/m5-guard/run",
        json={"mode": "mock", "input": {"task": "算一下 6*7"}},
    )
    assert started.status_code == 200, started.text
    run_id = str(started.json()["run_id"])
    final = _until(client, run_id)
    assert final["status"] == "completed"
    events = trace(client, run_id)
    guards = [item for item in events if item["event"] == "guard_result"]
    assert guards, events
    assert isinstance(guards[-1]["payload"].get("ok"), bool)


def test_readiness_and_export_include_rules(client: TestClient) -> None:
    created = client.post(
        "/api/graphs", json={"template": "agent_full", "graph_id": "m5-ready"}
    )
    assert created.status_code == 200, created.text
    report = client.get("/api/graphs/m5-ready/readiness")
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["ok"] is True
    ids = {item["id"] for item in body["checks"]}
    assert {"input_contract", "output_contract", "side_effect_approval", "rule_fixtures"} <= ids

    exported = client.post("/api/graphs/m5-ready/export")
    assert exported.status_code == 200, exported.text
    includes = set(exported.json()["includes"])
    assert {"graph.json", "rules.json", "readiness.json"} <= includes


def test_reliability_default_keeps_config_hash_stable(
    sample_document: GraphDocument, registry: Registry
) -> None:
    base = config_hash(sample_document, registry)
    defaulted = sample_document.model_copy(update={"reliability": ReliabilityProfile()})
    assert config_hash(defaulted, registry) == base

    tuned = sample_document.model_copy(
        update={
            "reliability": ReliabilityProfile(
                retry=RetrySpec(max_attempts=2, backoff_ms=100),
                node_overrides={"agent": {"timeout_s": 90}},
            )
        }
    )
    assert config_hash(tuned, registry) != base
