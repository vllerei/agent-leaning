"""M4：Tool Manifest / 工具测试 / Channel Pattern。"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.contracts.packs import ToolAuth, ToolDef, ToolPolicy
from app.parts.tools_registry import build_builtin_tools


def test_tools_list_exposes_manifest_without_impl(client: TestClient) -> None:
    response = client.get("/api/tools")
    assert response.status_code == 200, response.text
    tools = {item["id"]: item for item in response.json()["tools"]}
    assert {"calc", "echo"} <= set(tools)
    calc = tools["calc"]
    assert calc["title"] == "安全计算器"
    assert calc["side_effect"] is False
    assert calc["idempotent"] is True
    assert calc["input_schema"]["properties"]["expression"]["type"] == "string"
    assert calc["hints"]["expression"]
    assert "impl" not in calc


def test_tool_detail_and_404(client: TestClient) -> None:
    response = client.get("/api/tools/calc")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == "calc"
    assert body["output_schema"]["properties"]["value"]["type"] == "number"
    assert body["methods"] == ["GET"]
    assert body["timeout_s"] == 5

    missing = client.get("/api/tools/nope")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"


def test_tool_test_runs_registered_impl(client: TestClient) -> None:
    response = client.post(
        "/api/tools/calc/test",
        json={"args": {"expression": "2 * (3 + 4)"}},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["result"]["value"] == 14
    assert body["duration_ms"] >= 0
    assert body["side_effect"] is False

    echo = client.post("/api/tools/echo/test", json={"args": {"query": "hi"}})
    assert echo.status_code == 200
    assert echo.json()["result"]["echoed"]["query"] == "hi"


def test_tool_test_reports_failure_and_unknown(client: TestClient) -> None:
    failed = client.post("/api/tools/calc/test", json={"args": {"expression": "1 / 0"}})
    assert failed.status_code == 200
    assert failed.json()["ok"] is False
    assert failed.json()["error_type"] in {"ZeroDivisionError", "ValueError"}

    missing = client.post("/api/tools/nope/test", json={"args": {}})
    assert missing.status_code == 404


def test_channel_patterns_catalog(client: TestClient) -> None:
    response = client.get("/api/channel-patterns")
    assert response.status_code == 200, response.text
    patterns = {item["id"]: item for item in response.json()["patterns"]}
    assert {"conversation", "task_steps", "tool_loop", "approval", "domain_object"} <= set(patterns)
    steps = patterns["task_steps"]
    assert {"plan", "step_results", "answer", "task", "messages"} <= set(steps["channels"])
    for pattern in patterns.values():
        for name, spec in pattern["channels"].items():
            assert spec["type"] in {"string", "number", "boolean", "object", "list", "messages"}
            assert spec["reducer"] in {
                "replace",
                "append",
                "add_messages",
                "merge",
                "max",
                "min",
                "sum",
                "last_non_none",
            }, name


def test_http_request_tool_is_opt_in_and_host_allowlisted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HTTP_TOOL_ENABLED", raising=False)
    assert build_builtin_tools().get("http_request") is None

    monkeypatch.setenv("HTTP_TOOL_ENABLED", "1")
    monkeypatch.delenv("HTTP_TOOL_ALLOWED_HOSTS", raising=False)
    tool = build_builtin_tools().get("http_request")
    assert tool is not None
    assert tool.side_effect is True
    with pytest.raises(ValueError, match="HTTP_TOOL_ALLOWED_HOSTS"):
        asyncio.run(tool.impl({"url": "https://example.com"}))

    monkeypatch.setenv("HTTP_TOOL_ALLOWED_HOSTS", "api.example.com")
    tool = build_builtin_tools().get("http_request")
    assert tool is not None
    with pytest.raises(ValueError, match="不允许访问 host"):
        asyncio.run(tool.impl({"url": "https://evil.example.net"}))


def test_tool_def_accepts_manifest_fields_and_legacy_defaults() -> None:
    legacy = ToolDef(id="echo", schema_ref="echo", impl_ref="echo")
    assert legacy.version == 1
    assert legacy.auth.kind == "none"
    assert legacy.policy.network == []
    assert legacy.fixtures == []

    extended = ToolDef(
        id="http_request",
        schema_ref="schemas/http.json",
        impl_ref="http_request",
        title="HTTP 请求",
        side_effect=True,
        auth=ToolAuth(kind="secret", name="SERVICE_TOKEN"),
        policy=ToolPolicy(network=["api.example.com"], methods=["GET", "POST"]),
        fixtures=["fixtures/http_200.json"],
    )
    assert extended.auth.name == "SERVICE_TOKEN"
    assert extended.policy.methods == ["GET", "POST"]
    assert extended.fixtures == ["fixtures/http_200.json"]
