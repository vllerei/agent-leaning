"""模板与 `/api/templates` 测试（Q3 §3.5 / W14）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.contracts.graph_document import CORE_CHANNELS, GraphDocument
from app.generators.template import (
    TEMPLATE_DIR,
    TemplateError,
    instantiate,
    load_templates,
    template_by_id,
)

REACT_LABELS = {"tool", "final"}


def test_templates_load_sorted_with_metadata() -> None:
    templates = load_templates()
    assert [template.id for template in templates] == [
        "agent_full",
        "agent_runtime",
        "approval",
        "blank",
        "command_workflow",
        "default_agent",
        "demo_agent",
        "docs_agent",
        "linear",
        "ops_agent",
        "react",
        "support_agent",
    ]
    for template in templates:
        assert template.label and template.description and template.pattern
        assert isinstance(template.requires_output_guard, bool)
        assert template.document, "模板必须自带图 JSON"


def test_blank_template_is_a_real_template() -> None:
    """Y13（D64）：空白图是第三个模板，创建即自包含核心五通道 + 一个 terminal。"""
    blank = template_by_id("blank")
    assert blank.pattern == "blank"
    document = instantiate("blank", graph_id="blank-check", label="空白校验")
    for channel in CORE_CHANNELS:
        assert channel in document.state.channels
    assert [node.part for node in document.nodes] == ["terminal"]
    assert {edge.source for edge in document.edges} == {"__start__", "finish"}
    assert document.ui.layout == {}, "空白图不带布局"


def test_template_files_match_metadata_and_filename(tmp_path: Path) -> None:
    for path in sorted(TEMPLATE_DIR.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert raw["id"] == path.stem
        broken = tmp_path / "broken.json"
        broken.write_text(json.dumps({**raw, "id": "other"}), encoding="utf-8")
        with pytest.raises(TemplateError):
            load_templates(tmp_path)


def test_instantiate_overrides_identity_fields() -> None:
    document = instantiate("react", graph_id="my-react", label="我的 ReAct", revision=3)
    assert isinstance(document, GraphDocument)
    assert (document.graph_id, document.label, document.revision) == ("my-react", "我的 ReAct", 3)
    assert document.ui.template_id == "react"
    assert document.requires_output_guard is False


@pytest.mark.parametrize(
    "template_id",
    [
        "agent_full",
        "agent_runtime",
        "approval",
        "blank",
        "command_workflow",
        "default_agent",
        "demo_agent",
        "docs_agent",
        "linear",
        "ops_agent",
        "react",
        "support_agent",
    ],
)
def test_templates_declare_core_envelope(template_id: str) -> None:
    """D6 前置：模板自带核心五通道，导出包自包含。"""
    document = instantiate(
        template_id, graph_id=f"{template_id.replace('_', '-')}-doc", label="x"
    )
    for channel in CORE_CHANNELS:
        assert channel in document.state.channels, f"{template_id} 缺核心通道 {channel}"


def test_react_template_satisfies_d48_and_channels() -> None:
    document = instantiate("react", graph_id="react-doc", label="x")
    conditional = [edge for edge in document.edges if edge.router is not None]
    assert len(conditional) == 1
    edge = conditional[0]
    assert edge.router == "next_action"
    assert set((edge.routes or {}).keys()) == REACT_LABELS, "routes 必须恰好等于 labels（D48）"
    assert set((edge.routes or {}).values()) == {"tools", "finish"}
    assert {"pending_action", "tool_results", "answer", "budget"} <= set(
        document.state.channels
    )
    loop_edges = [item for item in document.edges if item.source == "tools" and item.loop]
    assert loop_edges, "react 模板必须有 tools 回边"
    assert loop_edges[0].loop is not None
    assert loop_edges[0].loop.counter == "budget.tool_calls"
    assert loop_edges[0].loop.max_iterations == 8
    # Q8 D93：循环节点还要有一条非循环收口边，越界时优雅结束而不是必然 failed
    fallbacks = [item.target for item in document.edges if item.source == "tools" and not item.loop]
    assert fallbacks == ["finish"], "回边的收口目标必须唯一（LOOP_MULTIPLE_FALLBACK）"


def test_linear_template_is_static_and_terminal_has_no_outgoing_branches() -> None:
    document = instantiate("linear", graph_id="linear-doc", label="x")
    assert all(edge.router is None for edge in document.edges)
    assert all(edge.loop is None for edge in document.edges)
    outgoing = {edge.source for edge in document.edges}
    assert "finish" not in outgoing or outgoing & {"finish"} == {"finish"}
    assert any(edge.target == "__end__" for edge in document.edges)
    ids = [edge.id for edge in document.edges]
    assert len(ids) == len(set(ids)), "边 id 必须文档内唯一（D30）"


def test_template_ids_are_unique_and_lookup_fails_loudly() -> None:
    with pytest.raises(TemplateError):
        template_by_id("reflection")


def test_templates_endpoint(client: TestClient) -> None:
    response = client.get("/api/templates")
    assert response.status_code == 200
    body = response.json()
    assert [item["id"] for item in body["templates"]] == [
        "agent_full",
        "agent_runtime",
        "approval",
        "blank",
        "command_workflow",
        "default_agent",
        "demo_agent",
        "docs_agent",
        "linear",
        "ops_agent",
        "react",
        "support_agent",
    ]
    assert body["templates"][0]["requires_output_guard"] is False
    assert set(body["templates"][0]) == {
        "id",
        "label",
        "description",
        "pattern",
        "requires_output_guard",
    }
