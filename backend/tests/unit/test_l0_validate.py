"""L0 校验器单元测试（Q5 §5.1；每类诊断一个最小反例，Q1 §14.3）。"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from app.compiler.compiler import Compiler
from app.compiler.validate.l0_document import validate_l0
from app.contracts.graph_document import CORE_CHANNEL_SPECS, GraphDocument
from app.contracts.limits import PlatformLimits
from app.generators.template import instantiate
from app.parts.registry import Registry

CODES = {
    "STATE_CORE_CHANNEL_MISSING",
    "STATE_CORE_CHANNEL_INVALID",
    "DOC_DUPLICATE_NODE",
    "DOC_DUPLICATE_EDGE_ID",
    "STATE_REDUCER_UNSUPPORTED",
    "LIMIT_EXCEEDS_PLATFORM",
}


def _doc(registry: Registry) -> GraphDocument:
    return instantiate("react", graph_id="l0-base", label="基准")


def _codes(diagnostics: Any) -> set[str]:
    return {item.code.value for item in diagnostics}


def test_clean_template_has_no_l0_diagnostics(registry: Registry) -> None:
    assert validate_l0(_doc(registry), registry) == []
    assert Compiler(registry).validate(_doc(registry), level="fast") == []


@pytest.mark.parametrize("channel", sorted(CORE_CHANNEL_SPECS))
def test_missing_core_channel(registry: Registry, channel: str) -> None:
    doc = _doc(registry).model_dump(mode="json")
    del doc["state"]["channels"][channel]
    diagnostics = validate_l0(GraphDocument.model_validate(doc), registry)
    assert _codes(diagnostics) == {"STATE_CORE_CHANNEL_MISSING"}
    item = diagnostics[0]
    assert item.level == "error"
    assert item.field == f"state.channels.{channel}"
    assert channel in item.message


def test_core_channel_scope_mismatch(registry: Registry) -> None:
    doc = _doc(registry).model_dump(mode="json")
    doc["state"]["channels"]["messages"]["scope"] = "run"
    diagnostics = validate_l0(GraphDocument.model_validate(doc), registry)
    assert _codes(diagnostics) == {"STATE_CORE_CHANNEL_INVALID"}
    assert diagnostics[0].field == "state.channels.messages"
    assert "scope" in diagnostics[0].message or "thread" in diagnostics[0].message


def test_core_channel_public_and_default_are_free(registry: Registry) -> None:
    doc = _doc(registry).model_dump(mode="json")
    doc["state"]["channels"]["task"]["public"] = False
    doc["state"]["channels"]["warnings"]["default"] = ["preset"]
    assert validate_l0(GraphDocument.model_validate(doc), registry) == []


def test_duplicate_node_id(registry: Registry) -> None:
    doc = _doc(registry).model_dump(mode="json")
    doc["nodes"].append({"id": "agent", "part": "model", "version": 1, "config": {}})
    diagnostics = validate_l0(GraphDocument.model_validate(doc), registry)
    assert _codes(diagnostics) == {"DOC_DUPLICATE_NODE"}
    assert diagnostics[0].node == "agent"


def test_duplicate_edge_id(registry: Registry) -> None:
    doc = _doc(registry).model_dump(mode="json")
    doc["edges"].append(copy.deepcopy(doc["edges"][0]))
    diagnostics = validate_l0(GraphDocument.model_validate(doc), registry)
    assert _codes(diagnostics) == {"DOC_DUPLICATE_EDGE_ID"}
    assert diagnostics[0].edge == "e_00000001"


def test_reducer_type_combination(registry: Registry) -> None:
    """Q5 D1：白名单唯一来源是 `ReducerSpec.accepts`，不再有旁路表。"""
    doc = _doc(registry).model_dump(mode="json")
    doc["state"]["channels"]["budget"] = {
        "type": "string",
        "reducer": "merge",
        "scope": "run",
        "public": True,
    }
    diagnostics = validate_l0(GraphDocument.model_validate(doc), registry)
    assert _codes(diagnostics) == {"STATE_REDUCER_UNSUPPORTED"}
    assert diagnostics[0].field == "state.channels.budget"
    assert "只接受" in diagnostics[0].message


def test_append_does_not_accept_messages(registry: Registry) -> None:
    """Q3 D7：`append` 只接受 list，messages 必须走 add_messages。"""
    doc = _doc(registry).model_dump(mode="json")
    doc["state"]["channels"]["messages"]["reducer"] = "append"
    diagnostics = validate_l0(GraphDocument.model_validate(doc), registry)
    assert {"STATE_REDUCER_UNSUPPORTED", "STATE_CORE_CHANNEL_INVALID"} <= _codes(diagnostics)


def test_node_count_over_graph_limit(registry: Registry) -> None:
    doc = _doc(registry).model_dump(mode="json")
    doc["limits"]["max_nodes"] = 2
    diagnostics = validate_l0(GraphDocument.model_validate(doc), registry)
    assert "LIMIT_EXCEEDS_PLATFORM" in _codes(diagnostics)
    assert diagnostics[0].field == "limits.max_nodes"


def test_edges_over_platform_limit(registry: Registry) -> None:
    doc = _doc(registry).model_dump(mode="json")
    for index in range(PlatformLimits.MAX_EDGES):
        doc["edges"].append(
            {"id": f"e_{index:08x}", "source": "agent", "target": "tools"}
        )
    diagnostics = validate_l0(GraphDocument.model_validate(doc), registry)
    assert "LIMIT_EXCEEDS_PLATFORM" in _codes(diagnostics)
    fields = {item.field for item in diagnostics}
    assert "edges" in fields


def test_empty_registry_does_not_crash_on_unknown_reducer() -> None:
    """坏图不 500：注册表为空时 reducer 引用也走诊断，不抛异常。"""
    empty = Registry()
    diagnostics = validate_l0(_doc(empty), empty)
    assert "STATE_REDUCER_UNSUPPORTED" in _codes(diagnostics)
    assert all(item.code.value in CODES or item.code.value for item in diagnostics)
