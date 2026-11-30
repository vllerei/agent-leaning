"""契约层测试（Q1 §5、§17）。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, get_args

import pytest
from pydantic import ValidationError

from app.contracts.api import (
    NodeRunStatus,
    PartsCatalog,
    ReducerSummary,
    UpdateGraphRequest,
    ValidateGraphRequest,
    ValidateResult,
)
from app.contracts.channels import REACT_STEP_SCHEMA, STANDARD_CHANNELS
from app.contracts.diagnostics import DIAGNOSTIC_CODES, Diagnostic, DiagnosticCode
from app.contracts.errors import RUN_ERROR_CODES, RunErrorCode
from app.contracts.events import ENVELOPE_FIELDS, EVENT_TYPES, RunEvent
from app.contracts.graph_document import (
    CORE_CHANNEL_SPECS,
    CORE_CHANNELS,
    ChannelSpec,
    GraphDocument,
    RunLimits,
)
from app.contracts.limits import PlatformLimits
from app.contracts.mocks import FaultSpec, MockScript
from app.contracts.packs import CapabilityPack
from app.contracts.parts import ErrorPolicy, ReducerSpec, RetryPolicy, UIProjection
from app.contracts.runs import RUN_STATUSES, RunRecord
from app.contracts.snapshots import RetentionPolicy, SnapshotMeta
from app.core.errors import AppError, ErrorCode

NOW = datetime(2026, 11, 22, tzinfo=UTC)


def test_sample_document_round_trip(sample_document: GraphDocument) -> None:
    assert GraphDocument.model_validate_json(sample_document.model_dump_json()) == sample_document


def test_core_channels_match_frozen_specs(sample_document: GraphDocument) -> None:
    for name in CORE_CHANNELS:
        spec = sample_document.state.channels[name]
        expected = CORE_CHANNEL_SPECS[name]
        assert (spec.type, spec.reducer, spec.scope) == (
            expected.type,
            expected.reducer,
            expected.scope,
        )


def test_extra_field_is_rejected(sample_document: GraphDocument) -> None:
    data: dict[str, Any] = sample_document.model_dump(mode="json")
    data["python_module"] = "os"
    with pytest.raises(ValidationError):
        GraphDocument.model_validate(data)


def test_edge_id_is_required_and_pattern_checked(sample_document: GraphDocument) -> None:
    data: dict[str, Any] = sample_document.model_dump(mode="json")
    del data["edges"][0]["id"]
    with pytest.raises(ValidationError):
        GraphDocument.model_validate(data)

    data = sample_document.model_dump(mode="json")
    data["edges"][0]["id"] = "edge-1"
    with pytest.raises(ValidationError):
        GraphDocument.model_validate(data)


def test_bad_node_id_and_state_type_rejected(sample_document: GraphDocument) -> None:
    data: dict[str, Any] = sample_document.model_dump(mode="json")
    data["nodes"][0]["id"] = "Bad-Node"
    with pytest.raises(ValidationError):
        GraphDocument.model_validate(data)

    data = sample_document.model_dump(mode="json")
    data["state"]["channels"]["task"]["type"] = "float"
    with pytest.raises(ValidationError):
        GraphDocument.model_validate(data)


def test_run_limits_cannot_exceed_platform() -> None:
    with pytest.raises(ValidationError):
        RunLimits(max_nodes=PlatformLimits.MAX_NODES + 1)
    with pytest.raises(ValidationError):
        GraphDocument.model_validate(
            {
                "graph_id": "ok-graph",
                "revision": 1,
                "label": "x",
                "state": {"channels": {}},
                "nodes": [],
                "edges": [],
                "limits": {"max_steps": PlatformLimits.MAX_STEPS + 1},
            }
        )


def test_document_accepts_packs_and_guard_flag(sample_document: GraphDocument) -> None:
    data: dict[str, Any] = sample_document.model_dump(mode="json")
    data["packs"] = ["research"]
    data["requires_output_guard"] = True
    data["ui"]["template_id"] = "react"
    parsed = GraphDocument.model_validate(data)
    assert parsed.packs == ["research"]
    assert parsed.requires_output_guard is True
    assert parsed.ui.template_id == "react"


def test_envelope_fields_and_defaults() -> None:
    assert list(RunEvent.model_fields) == list(ENVELOPE_FIELDS)
    assert len(ENVELOPE_FIELDS) == 15
    assert len(EVENT_TYPES) == 15
    event = RunEvent(run_id="run_1", seq=1, ts=NOW, event="node_start", span_id="sp_000000000001")
    assert (event.attempt, event.iteration, event.revision_round) == (1, 1, 1)
    assert event.span_id == "sp_000000000001"
    assert event.mock is False


def test_event_rejects_unknown_type_and_zero_seq() -> None:
    with pytest.raises(ValidationError):
        RunEvent(run_id="run_1", seq=1, ts=NOW, event="not_an_event")
    with pytest.raises(ValidationError):
        RunEvent(run_id="run_1", seq=0, ts=NOW, event="run_start")


def test_diagnostic_codes_are_the_frozen_36() -> None:
    """Q2 §4.2 定 32 项；Q8 D95 +3、Q10 D112 +1 → 36 项。"""
    assert len(DIAGNOSTIC_CODES) == 36
    for code in (
        "EDGE_MULTIPLE_ROUTER",
        "EDGE_LOOP_ROUTER_CONFLICT",
        "LOOP_MULTIPLE_FALLBACK",
        "EDGE_MULTIPLE_LOOP",
    ):
        assert code in DIAGNOSTIC_CODES, f"Q8 D95 新增码缺失：{code}"
    assert "PRIVATE_FIELD_LEAKED" in DIAGNOSTIC_CODES
    assert "PUBLIC_FIELD_UNREDACTED" not in DIAGNOSTIC_CODES
    for code in (
        "DOC_DUPLICATE_EDGE_ID",
        "REF_NOT_FOUND",
        "EMITS_UNKNOWN_EVENT",
        "ROUTE_EXTRA_LABEL",
    ):
        assert code in DIAGNOSTIC_CODES


def test_run_error_codes_are_the_frozen_9() -> None:
    assert len(RUN_ERROR_CODES) == 9
    assert RunErrorCode.CASSETTE_MISS in RUN_ERROR_CODES
    assert RunErrorCode.REDUCER_TYPE_MISMATCH in RUN_ERROR_CODES
    assert "CASSETTE_MISS" not in DIAGNOSTIC_CODES


def test_diagnostic_edge_is_edge_id() -> None:
    diagnostic = Diagnostic(
        code=DiagnosticCode.ROUTE_INCOMPLETE,
        level="error",
        message="缺少 label: final",
        edge="e_00000002",
        field="routes",
    )
    assert diagnostic.edge == "e_00000002"
    assert diagnostic.node is None


def test_run_status_has_eight_values() -> None:
    assert len(RUN_STATUSES) == 8
    assert "interrupted" in RUN_STATUSES


def test_run_record_defaults(sample_document: GraphDocument) -> None:
    record = RunRecord(
        run_id="run_1",
        graph_id=sample_document.graph_id,
        revision=1,
        config_hash="h",
        state_schema_hash="s",
        parts_versions={"agent": "model@1"},
        mode="mock",
        scenario_hash="sc",
        status="running",
        created_at=NOW,
        updated_at=NOW,
    )
    assert record.trace_hash is None
    assert record.pinned is False


def test_retention_and_snapshot_meta() -> None:
    policy = RetentionPolicy()
    assert policy.trace_ttl_days == 30
    with pytest.raises(ValidationError):
        SnapshotMeta(
            run_id="run_1",
            config_hash="h",
            state_schema_hash="s",
            parts_versions={},
            mode="mock",
            scenario_hash="sc",
            pinned=False,
            created_at=NOW,
        )
    meta = SnapshotMeta(
        run_id="run_1",
        config_hash="h",
        state_schema_hash="s",
        parts_versions={},
        mode="mock",
        scenario_hash="sc",
        trace_hash="th",
        pinned=False,
        created_at=NOW,
    )
    assert meta.trace_hash == "th"


@pytest.mark.parametrize(
    "fault",
    [
        {"target": "agent", "mode": "raise"},
        {"target": "agent", "mode": "partial"},
        {"target": "agent", "mode": "slow"},
        {"target": "agent", "mode": "timeout", "at_call": 0},
        {"target": "agent", "mode": "unknown"},
    ],
)
def test_fault_spec_rejects_invalid_combinations(fault: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        FaultSpec.model_validate(fault)


def test_fault_spec_accepts_valid_combinations() -> None:
    script = MockScript.model_validate(
        {
            "nodes": {"agent": {"action": "tool", "tool": "search", "args": {"q": "x"}}},
            "faults": [
                {"target": "agent", "mode": "raise", "error": "boom"},
                {"target": "tools", "mode": "partial", "answers": [{"a": 1}]},
                {"target": "tools", "mode": "slow", "delay_ms": 50},
            ],
        }
    )
    assert script.faults[2].delay_ms == 50


def test_pack_impl_ref_rejects_module_paths() -> None:
    with pytest.raises(ValidationError):
        CapabilityPack.model_validate(
            {
                "slug": "research",
                "label": "研究",
                "tools": [
                    {
                        "id": "search",
                        "schema_ref": "schemas/search.json",
                        "impl_ref": "os.system",
                    }
                ],
            }
        )
    pack = CapabilityPack.model_validate(
        {
            "slug": "research",
            "label": "研究",
            "tools": [
                {"id": "search", "schema_ref": "schemas/search.json", "impl_ref": "search"}
            ],
            "context_policies": {"short": {"pack_ref": "research:short", "max_chars": 800}},
        }
    )
    assert pack.tools[0].impl_ref == "search"
    assert pack.context_policies["short"].max_chars == 800


def test_standard_channels_and_react_schema() -> None:
    assert set(STANDARD_CHANNELS) == {
        "pending_action",
        "tool_results",
        "answer",
        "approval",
        "answer_check",
        "memory_refs",
        "budget",
    }
    assert STANDARD_CHANNELS["budget"].reducer == "merge"
    assert REACT_STEP_SCHEMA["properties"]["action"]["enum"] == ["tool", "final"]
    assert all(isinstance(spec, ChannelSpec) for spec in STANDARD_CHANNELS.values())


def test_reducer_accepts_is_a_frozenset() -> None:
    spec = ReducerSpec(id="x", accepts=frozenset({"list"}), fn=lambda old, new: new)
    assert spec.accepts == frozenset({"list"})


def test_policies_are_frozen_models() -> None:
    policy = ErrorPolicy()
    assert policy.policy == "raise"
    assert not hasattr(policy, "max_attempts")
    with pytest.raises(ValidationError):
        policy.policy = "skip"  # type: ignore[misc]
    assert RetryPolicy().max_attempts == 1
    with pytest.raises(ValidationError):
        UIProjection(event="not_an_event")  # type: ignore[arg-type]


def test_parts_catalog_shape() -> None:
    catalog = PartsCatalog(
        nodes=[], routers=[], reducers=[], standard_channels={}, core_channels={}
    )
    assert set(catalog.model_dump()) == {
        "nodes",
        "routers",
        "reducers",
        "standard_channels",
        "core_channels",
    }
    assert {"standard_channels", "core_channels"} <= set(PartsCatalog.model_fields)
    summary = ReducerSummary(id="append", accepts=["list"])
    assert summary.kind == "reducer"


def test_graph_write_and_validate_dto_shapes() -> None:
    """Q5 D61/D65：PUT 请求体不带独立 label；Q12 S13 起 ValidateResult 带 effective_configs。"""
    document = GraphDocument.model_validate(
        {
            "graph_id": "dto-check",
            "revision": 1,
            "label": "形状",
            "state": {"channels": {}},
            "nodes": [],
            "edges": [],
        }
    )
    assert set(UpdateGraphRequest.model_fields) == {"document", "base_revision"}
    request = UpdateGraphRequest(document=document, base_revision=1)
    assert request.document.label == "形状"
    with pytest.raises(ValidationError):
        UpdateGraphRequest.model_validate(
            {"document": document.model_dump(mode="json"), "base_revision": 0}
        )

    # D65 推到这里：S13 交付 effective_configs（additive），前三个字段口径不变
    assert set(ValidateResult.model_fields) == {
        "ok",
        "errors",
        "warnings",
        "effective_configs",
    }
    assert set(ValidateGraphRequest.model_fields) == {"document", "level"}
    assert ValidateGraphRequest(document=document).level == "full"
    with pytest.raises(ValidationError):
        ValidateGraphRequest(document=document, level="deep")


def test_error_code_table_has_nine_members() -> None:
    """Q5 §3.1：ErrorCode 7 → 9（追认 ALREADY_EXISTS + 新增 REVISION_CONFLICT）。"""
    assert len(ErrorCode) == 9
    assert AppError(ErrorCode.REVISION_CONFLICT, "x").status_code == 409
    assert AppError(ErrorCode.ALREADY_EXISTS, "x").status_code == 409


def test_node_run_status_has_seven_values() -> None:
    assert set(get_args(NodeRunStatus)) == {
        "idle",
        "running",
        "awaiting_input",
        "ok",
        "error",
        "skipped",
        "retrying",
    }
