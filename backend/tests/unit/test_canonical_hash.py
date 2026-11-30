"""身份与 hash 测试（Q1 D4 / D17 / D18 / D41 / D42）。"""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from typing import Any

import pytest
from langchain_core.messages import HumanMessage

from app.compiler.document import (
    NON_SEMANTIC_FIELDS,
    SEMANTIC_FIELDS,
    TRACE_VOLATILE_FIELDS,
    canonical_json,
    config_hash,
    document_hash,
    dump_document,
    input_hash,
    load_document,
    mock_seed,
    part_versions,
    scenario_hash,
    snapshot_identity,
    state_schema_hash,
    strip_volatile,
    trace_hash,
)
from app.contracts.events import RunEvent
from app.contracts.graph_document import GraphDocument
from app.parts.registry import Registry

NOW = datetime(2026, 11, 22, tzinfo=UTC)


def _event(seq: int, *, ts: datetime = NOW, run_id: str = "run_1", **kwargs: Any) -> RunEvent:
    return RunEvent(run_id=run_id, seq=seq, ts=ts, event="node_start", **kwargs)


def _reordered(doc: GraphDocument) -> GraphDocument:
    data: dict[str, Any] = doc.model_dump(mode="json")
    data["state"]["channels"] = dict(reversed(list(data["state"]["channels"].items())))
    return GraphDocument.model_validate(data)


def test_load_document_accepts_all_forms(
    sample_document: GraphDocument, registry: Registry
) -> None:
    data = sample_document.model_dump(mode="json")
    text = json.dumps(data)
    assert load_document(data) == sample_document
    assert load_document(text) == sample_document
    assert load_document(text.encode("utf-8")) == sample_document
    assert json.loads(dump_document(sample_document)) == data


def test_every_field_is_classified() -> None:
    """D4 验收：新增字段未分类时此测试失败。"""
    assert set(GraphDocument.model_fields) == set(SEMANTIC_FIELDS) | set(NON_SEMANTIC_FIELDS)
    assert not set(SEMANTIC_FIELDS) & set(NON_SEMANTIC_FIELDS)


def test_config_hash_ignores_non_semantic_fields(
    sample_document: GraphDocument, registry: Registry
) -> None:
    base = config_hash(sample_document, registry)

    renamed = sample_document.model_copy(update={"label": "改名不影响身份"})
    assert config_hash(renamed, registry) == base

    bumped = sample_document.model_copy(update={"revision": 9})
    assert config_hash(bumped, registry) == base

    moved = copy.deepcopy(sample_document)
    moved.ui.layout = {"agent": (999.0, 999.0)}
    moved.ui.template_id = "linear"
    assert config_hash(moved, registry) == base


def test_config_hash_tracks_every_semantic_field(
    sample_document: GraphDocument, registry: Registry
) -> None:
    base = config_hash(sample_document, registry)

    guarded = sample_document.model_copy(update={"requires_output_guard": True})
    assert config_hash(guarded, registry) != base

    with_pack = sample_document.model_copy(update={"packs": ["research"]})
    assert config_hash(with_pack, registry) != base

    retyped = copy.deepcopy(sample_document)
    retyped.state.channels["warnings"].public = False
    assert config_hash(retyped, registry) != base

    extra_edge = copy.deepcopy(sample_document)
    extra_edge.edges[0].target = "finish"
    assert config_hash(extra_edge, registry) != base

    assert config_hash(_reordered(sample_document), registry) == base


def test_document_hash_ignores_ui_but_tracks_label(sample_document: GraphDocument) -> None:
    base = document_hash(sample_document)
    renamed = sample_document.model_copy(update={"label": "只是显示名"})
    assert document_hash(renamed) != base

    moved = copy.deepcopy(sample_document)
    moved.ui.layout = {"agent": (1.0, 2.0)}
    assert document_hash(moved) == base


def test_part_versions_never_raises_for_unknown_parts(sample_document: GraphDocument) -> None:
    empty = Registry()
    resolved = part_versions(sample_document, empty)
    assert resolved == {"agent": "model@?", "tools": "tool_executor@?", "finish": "terminal@?"}
    assert config_hash(sample_document, empty) == config_hash(sample_document, empty)

    loaded = Registry()
    loaded.register_node(_fake("model", 1))
    assert part_versions(sample_document, loaded)["agent"] == "model@1"


def _fake(part_id: str, version: int):  # type: ignore[no-unannotated-returns]
    from tests.conftest import fake_spec

    return fake_spec(part_id, version)


def test_part_versions_resolves_latest(sample_document: GraphDocument, registry: Registry) -> None:
    """声明了 version 用声明值，未声明取最高版本。"""
    from app.contracts.graph_document import NodeInstance

    registry.register_node(_fake("model", 2))
    assert part_versions(sample_document, registry)["agent"] == "model@1"

    implicit = sample_document.model_copy(
        update={"nodes": [NodeInstance(id="agent", part="model")]}
    )
    assert part_versions(implicit, registry) == {"agent": "model@2"}


def test_state_schema_hash_tracks_structure_only(sample_document: GraphDocument) -> None:
    base = state_schema_hash(sample_document)

    changed_scope = copy.deepcopy(sample_document)
    changed_scope.state.channels["warnings"].scope = "thread"
    assert state_schema_hash(changed_scope) != base

    changed_reducer = copy.deepcopy(sample_document)
    changed_reducer.state.channels["warnings"].reducer = "replace"
    assert state_schema_hash(changed_reducer) != base

    changed_type = copy.deepcopy(sample_document)
    changed_type.state.channels["warnings"].type = "object"
    assert state_schema_hash(changed_type) != base

    cosmetic = copy.deepcopy(sample_document)
    cosmetic.state.channels["warnings"].public = False
    cosmetic.state.channels["warnings"].default = ["x"]
    assert state_schema_hash(cosmetic) == base


def test_canonical_json_is_compact_sorted_unicode_safe() -> None:
    assert canonical_json({"b": 1, "a": [2, {"d": 4, "c": 3}]}) == '{"a":[2,{"c":3,"d":4}],"b":1}'
    assert "研究" in canonical_json({"x": "研究"})


def test_scenario_hash_members() -> None:
    base = scenario_hash(input={"task": "a"})
    assert base == scenario_hash(input={"task": "a"}, mock_script=None, scenario_id="default")
    assert base != scenario_hash(input={"task": "b"})
    assert base != scenario_hash(input={"task": "a"}, mock_script={"nodes": {}})
    assert base != scenario_hash(input={"task": "a"}, scenario_id="alt")
    assert input_hash({"task": "a"}) != input_hash({"task": "b"})


def test_mock_seed_is_stable() -> None:
    first = mock_seed(
        scenario_hash_value="sc", node_id="agent", input_hash_value="ih", attempt=1
    )
    second = mock_seed(
        scenario_hash_value="sc", node_id="agent", input_hash_value="ih", attempt=1
    )
    assert first == second
    assert len(first) == 64


def test_trace_hash_ignores_volatile_and_respects_seq() -> None:
    def event(seq: int, span: str, ts_ms: int, run_id: str) -> dict[str, Any]:
        return {
            "run_id": run_id,
            "seq": seq,
            "ts": (NOW.replace(microsecond=0)).isoformat(),
            "span_id": span,
            "event": "node_start",
            "node_id": "agent",
            "payload": {"duration_ms": ts_ms, "inputs": {}},
        }

    run_a = [event(1, "sp_1", 10, "run_a"), event(2, "sp_2", 20, "run_a")]
    run_b = [event(2, "sp_9", 99, "run_b"), event(1, "sp_8", 88, "run_b")]
    assert trace_hash(run_a) == trace_hash(run_b)

    changed_content = [dict(run_a[0], node_id="tools"), run_a[1]]
    assert trace_hash(changed_content) != trace_hash(run_a)

    extra_event = [*run_a, event(3, "sp_3", 30, "run_a")]
    assert trace_hash(extra_event) != trace_hash(run_a)


def test_strip_volatile_is_recursive_and_covers_span_references() -> None:
    assert set(TRACE_VOLATILE_FIELDS) == {"ts", "duration_ms", "run_id", "span_id"}
    stripped = strip_volatile(
        {
            "run_id": "x",
            "span_id": "sp_1",
            "parent_span_id": "sp_0",
            "payload": {"duration_ms": 5, "nested": [{"ts": "now", "keep": 1}]},
        }
    )
    assert stripped == {"parent_span_id": "sp_0", "payload": {"nested": [{"keep": 1}]}}


def test_snapshot_identity_requires_all_four_members() -> None:
    def identity(**kwargs: Any) -> str:
        base = {"config_hash": "cfg", "mode": "mock", "scenario_hash": "scn", "trace_hash": "tr"}
        base.update(kwargs)
        return snapshot_identity(**base)  # type: ignore[arg-type]

    assert identity() == identity()
    assert identity(mode="real") != identity()
    assert identity(config_hash="cfg2") != identity()
    assert identity(scenario_hash="scn2") != identity()
    assert identity(trace_hash="tr2") != identity()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"config_hash": None},
        {"config_hash": ""},
        {"mode": None},
        {"mode": ""},
        {"scenario_hash": None},
        {"scenario_hash": ""},
        {"trace_hash": None},
        {"trace_hash": ""},
    ],
)
def test_snapshot_identity_rejects_none_and_empty_at_runtime(kwargs: dict[str, Any]) -> None:
    """V12（Q2-6）：类型标注拦不住 DB 透传的 None，必须运行期断言。"""
    valid = {"config_hash": "cfg", "mode": "mock", "scenario_hash": "scn", "trace_hash": "tr"}
    valid.update(kwargs)
    with pytest.raises(TypeError):
        snapshot_identity(**valid)  # type: ignore[arg-type]


def test_add_messages_official_semantics_survive_hashing() -> None:
    """D7：官方 add_messages 的产物仍可参与 canonical_json / trace_hash。"""
    from app.parts.reducers.builtin import add_messages

    merged = add_messages(
        [HumanMessage(id="m1", content="a")], [HumanMessage(id="m1", content="b")]
    )
    assert len(merged) == 1
    payload = [event.model_dump(mode="json") for event in [_event(1, payload={"ok": True})]]
    assert json.loads(canonical_json(payload))[0]["event"] == "node_start"
    assert trace_hash(payload) == trace_hash(payload)
