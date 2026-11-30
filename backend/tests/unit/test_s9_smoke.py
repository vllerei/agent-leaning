"""L5 冒烟测试（Q9 §2 / U6）：坏图在 compile 后被拦下，不产 CompiledGraph。"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.compiler.smoke import sample_input, smoke_test
from app.generators.template import instantiate
from app.parts.registry import Registry
from app.parts.tools_registry import build_builtin_tools


def _registry() -> Registry:
    registry = Registry()
    registry.load_builtins()
    return registry


def test_linear_smoke_passes() -> None:
    """样例输入能跑通；冒烟用的是自己的临时 Settings，不落 `data/traces/`。"""
    doc = instantiate("linear", graph_id="smoke-linear", label="冒烟")
    outcome = smoke_test(doc, registry=_registry(), tool_registry=build_builtin_tools())
    assert outcome.ok, outcome.message
    assert outcome.event_count >= 8


def test_smoke_rejects_graph_with_validation_errors() -> None:
    """L0–L4 已有 error 时不执行冒烟，直接给 SMOKE_FAILED（不静默放行）。"""
    doc = instantiate("blank", graph_id="smoke-blank", label="空白图")
    outcome = smoke_test(doc, registry=_registry(), tool_registry=build_builtin_tools())
    assert not outcome.ok
    assert outcome.diagnostics[0].code.value == "SMOKE_FAILED"
    assert "L0–L4" in outcome.message


def test_smoke_reports_unassemblable_graph() -> None:
    """过得了 L0–L4、但零件 config 装配即炸 → 冒烟必须拦住而不是运行期才崩。"""
    bad = instantiate("linear", graph_id="smoke-bad", label="坏配置")
    payload: dict[str, Any] = bad.model_dump(mode="json")
    for node in payload["nodes"]:
        if node["part"] == "tool_executor":
            node["config"] = {"tool_allowlist": "echo"}  # list[str] 位置塞了字符串
    from app.contracts.graph_document import GraphDocument

    outcome = smoke_test(
        GraphDocument.model_validate(payload),
        registry=_registry(),
        tool_registry=build_builtin_tools(),
    )
    assert not outcome.ok
    assert "冒烟" in outcome.message


def test_smoke_endpoint_on_saved_graph(client: TestClient) -> None:
    """真实 HTTP：`POST /api/graphs/{id}/smoke` 返回 ValidateResult。"""
    created = client.post("/api/graphs", json={"template": "linear", "graph_id": "smoke-api"})
    assert created.status_code == 200
    result = client.post("/api/graphs/smoke-api/smoke")
    assert result.status_code == 200, result.text
    body = result.json()
    assert set(body) == {"ok", "errors", "warnings", "effective_configs"}
    assert (body["ok"], body["errors"], body["warnings"]) == (True, [], [])
    # S13：冒烟也回生效配置；linear 的 tools 节点没写 timeout_s → 来源是 default
    sources = [item["sources"] for item in body["effective_configs"].values()]
    assert any("timeout_s" in item and item["timeout_s"] == "default" for item in sources), body
    missing = client.post("/api/graphs/never-created/smoke")
    assert missing.status_code == 404


def test_sample_input_only_feeds_external_channels() -> None:
    doc = instantiate("react", graph_id="smoke-sample", label="样例")
    assert sample_input(doc) == {"task": "冒烟样例"}
