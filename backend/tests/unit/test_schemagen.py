"""schemagen 测试（Q1 D11、Q2 §2.2/§2.3、Q3 §2.1/§2.2）。"""

from __future__ import annotations

import json
from collections.abc import Callable

import pytest
from pydantic import BaseModel, ConfigDict, Field

from app.contracts.events import ENVELOPE_FIELDS
from app.contracts.json_schema import JsonSchema, XUi
from app.generators import schemas
from app.generators.schemas import (
    ARTIFACTS,
    INPUT_ROOTS,
    MODEL_FLOW,
    OUTPUT_ROOTS,
    ROOT_MODELS,
    UNION_TYPES,
    FlowError,
    build_documents,
    build_flow_map,
    build_manifest,
    build_typescript,
    contract_counts,
    flow_of,
    frozen_tables,
    verify_counts,
)


class UnsupportedModel(BaseModel):
    """含 TS 生成器不支持的注解，用于验证「不静默产出错误类型」。"""

    model_config = ConfigDict(extra="forbid")

    action: Callable[[], None]


class UnclassifiedModel(BaseModel):
    """不可达且未登记的模型，必须让生成失败（V16 / Q3 §2.1）。"""

    model_config = ConfigDict(extra="forbid")

    label: str


class Shared(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = "x"


class RootIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shared: Shared = Field(default_factory=Shared)


class RootOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shared: Shared = Field(default_factory=Shared)


def test_roots_are_disjoint_and_every_root_has_flow() -> None:
    assert not set(INPUT_ROOTS) & set(OUTPUT_ROOTS)
    assert set(ROOT_MODELS) <= set(MODEL_FLOW)


def test_closure_finds_nested_models() -> None:
    """W4：嵌套成员由闭包推导，流向与父根一致。"""
    from app.contracts.api import NodeSummary
    from app.contracts.graph_document import ChannelSpec
    from app.contracts.mocks import FaultSpec, MockNodeAction
    from app.contracts.packs import ToolDef

    for model, expected in (
        (NodeSummary, "output_only"),
        # D154：pack PUT 收 schema 本体 → JsonSchema/XUi 同时被输入根引用，
        # 按 W5「冲突取宽松方向」落到 input（这曾它们是纯输出模型）。
        (XUi, "input"),
        (ChannelSpec, "input"),
        (ToolDef, "input"),
        (MockNodeAction, "input"),
        (FaultSpec, "input"),
    ):
        assert flow_of(model) == expected, model.__name__


def test_conflict_resolves_to_input() -> None:
    """W5：同一模型被两类根引用时取宽松方向。"""
    flows = build_flow_map(input_roots=[RootIn], output_roots=[RootOut])
    assert flows[Shared] == "input"
    reversed_flows = build_flow_map(input_roots=[RootIn], output_roots=[RootOut])
    assert reversed_flows[Shared] == "input"


def test_recursive_model_terminates() -> None:
    """W5：JsonSchema 自引用不死循环。"""
    flows = build_flow_map(input_roots=[], output_roots=[JsonSchema])
    assert flows[JsonSchema] == "output_only"
    assert flows[XUi] == "output_only"


def test_unreachable_model_raises() -> None:
    with pytest.raises(FlowError):
        flow_of(UnclassifiedModel)
    with pytest.raises(FlowError):
        build_typescript(roots=[UnclassifiedModel])


def test_typescript_is_deterministic() -> None:
    assert build_typescript() == build_typescript()


def test_output_only_models_have_no_optional_keys() -> None:
    text = build_typescript()
    assert "mock: boolean;" in text
    assert "mock?: boolean;" not in text
    assert "payload: Record<string, unknown>;" in text
    assert "attempt: number;" in text
    assert "revision_round: number;" in text
    assert 'kind: "node";' in text
    assert 'kind: "router";' in text
    assert 'kind: "reducer";' in text
    # ToolAuth 是输入模型，kind 可选是合法的；这里只守输出模型的判别字段不能可选。
    assert 'kind?: "node"' not in text
    assert 'kind?: "router"' not in text
    assert 'kind?: "reducer"' not in text
    assert "fields: string[];" in text
    assert 'kind: "node" | "router";' in text
    assert "pattern: string;" in text


def test_input_models_keep_optionality() -> None:
    text = build_typescript()
    assert "limits?: RunLimits;" in text
    assert "ui?: UISpec;" in text
    assert "packs?: string[];" in text
    assert "default?: unknown;" in text
    assert "state: StateSpec;" in text
    assert "side_effect?: boolean;" in text


def test_alias_keys_are_quoted_only_for_non_identifiers() -> None:
    """V4 / W8：`x-ui` 加引号；`$ref`/`$defs`/`not`/`additionalProperties` 不加。"""
    text = build_typescript()
    # D154 之后 JsonSchema 走 input 流：字段一律可选（`?`），别名键的加引号规则不变
    assert '"x-ui"?: XUi | null;' in text
    assert "$ref?: string | null;" in text
    assert "$defs?: Record<string, JsonSchema> | null;" in text
    assert "$schema?: string | null;" in text
    assert "additionalProperties?: boolean | JsonSchema | null;" in text
    assert "not?: JsonSchema | null;" in text
    assert "prefixItems?: JsonSchema[] | null;" in text
    assert '"$ref":' not in text
    assert "x_ui" not in text
    assert "config_schema: JsonSchema;" in text


def test_generator_docstring_matches_the_emitter() -> None:
    """W8：文档例子被测试钉住，避免再次写错。"""
    doc = schemas.__doc__ or ""
    assert "不加引号" in doc
    assert '"x-ui"' in doc


def test_json_schema_self_reference_is_valid_ts() -> None:
    text = build_typescript()
    assert "export interface JsonSchema {" in text
    assert "properties?: Record<string, JsonSchema> | null;" in text
    assert "items?: JsonSchema | null;" in text
    assert "export type JsonSchemaType = " in text


def test_template_dto_is_emitted() -> None:
    text = build_typescript()
    assert "export interface TemplateSummary {" in text
    assert "requires_output_guard: boolean;" in text
    assert "templates: TemplateSummary[];" in text


def test_generated_file_carries_no_handwritten_marker() -> None:
    assert "手抄" not in build_typescript()


def test_unsupported_annotation_fails_loudly() -> None:
    with pytest.raises(RuntimeError):
        schemas._ts_type(UnsupportedModel.model_fields["action"].annotation, {}, "x.action")


def test_manifest_is_the_authority_for_lists_and_counts() -> None:
    """W6：manifest 的 artifacts / 流向 / 计数与代码一致。"""
    manifest = build_manifest()
    assert set(manifest) == {
        "generator",
        "artifacts",
        "model_flows",
        "counts",
        "frozen_tables",
        "migration_version",
    }
    assert manifest["artifacts"] == list(ARTIFACTS)
    assert manifest["model_flows"]["RunEvent"] == "output_only"
    assert manifest["model_flows"]["GraphDocument"] == "input"
    assert manifest["counts"] == contract_counts()
    assert manifest["frozen_tables"] == [
        "blob_refs",
        "blobs",
        "graphs",
        "hooks",
        "packs",
        "runs",
        "schedules",
    ]
    assert manifest["migration_version"] == 9
    assert verify_counts(manifest) == []


def test_verify_counts_catches_drift() -> None:
    """W6：故意改一个计数 → --check 的等价校验必须报错。"""
    manifest = build_manifest()
    manifest["counts"]["diagnostic_codes"] = 31
    manifest["counts"]["reducers"] = 7
    assert verify_counts(manifest) == ["diagnostic_codes", "reducers"]


def test_frozen_tables_derives_from_migrations() -> None:
    tables = frozen_tables()
    assert "graphs_new" not in tables
    assert len(tables) == 7


def test_documents_cover_every_artifact() -> None:
    documents = build_documents()
    assert set(documents) == set(ARTIFACTS)
    events = json.loads(documents["events.schema.json"])
    assert set(events["$defs"]["RunEvent"]["required"]) == set(ENVELOPE_FIELDS)
    assert len(events["event_types"]) == 15

    graph = json.loads(documents["graph.schema.json"])
    assert "ui" not in graph["required"]
    assert "limits" not in graph["required"]

    channels = json.loads(documents["channels.json"])
    assert channels["standard_channels"]["budget"]["reducer"] == "merge"
    assert channels["implicit_producers"] == {"budget": "compiler:loop"}

    manifest = json.loads(documents["manifest.json"])
    assert manifest["counts"]["diagnostic_codes"] == 36
    assert len(UNION_TYPES) >= 11
    assert set(manifest["model_flows"]) >= {"GraphDocument", "RunEvent", "ToolDef", "XUi"}


def test_openapi_output_defs_are_fully_required() -> None:
    schemas_ = json.loads(build_documents()["openapi.json"])["components"]["schemas"]
    assert set(schemas_["PartsCatalog"]["required"]) == {
        "nodes",
        "routers",
        "reducers",
        "standard_channels",
        "core_channels",
    }
    # D154：JsonSchema 被输入根与输出根同时引用，pydantic 因此拆出 -Input/-Output，
    # 两者字段都不再"全 required"（宽松方向）；XUi 本身仍是单一 def 且 required 完整。
    assert "JsonSchema" not in schemas_
    assert {"JsonSchema-Input", "JsonSchema-Output"} <= set(schemas_)
    for name in ("JsonSchema-Input", "JsonSchema-Output"):
        assert "x-ui" in schemas_[name]["properties"], name
        assert "$ref" in schemas_[name]["properties"], name
        assert "x_ui" not in schemas_[name]["properties"], name
    assert "order" in schemas_["XUi"]["required"]
    assert "version" not in schemas_["ReducerSummary"]["required"]
    assert set(schemas_["PartVersions"]["required"]) == {"kind", "id", "versions"}


def test_s4_dto_flows_and_typescript() -> None:
    """Q5 §5.1/§5.2：ValidateResult 出、请求体进；ChannelSpec 因冲突规则留在 input。"""
    from app.contracts.api import UpdateGraphRequest, ValidateGraphRequest, ValidateResult
    from app.contracts.graph_document import ChannelSpec
    from app.storage.migrate import migration_files

    assert flow_of(ValidateResult) == "output_only"
    assert flow_of(UpdateGraphRequest) == "input"
    assert flow_of(ValidateGraphRequest) == "input"
    assert flow_of(ChannelSpec) == "input"
    assert build_manifest()["migration_version"] == len(migration_files()) == 9

    text = build_typescript()
    assert "export interface ValidateResult {" in text
    assert "errors: Diagnostic[];" in text
    assert "ok: boolean;" in text
    assert "standard_channels: Record<string, ChannelSpec>;" in text
    assert "base_revision: number;" in text
    assert "level?: " in text
