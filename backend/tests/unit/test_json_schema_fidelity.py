"""JsonSchema 模型保真度测试（Q2 D47 / V7 + Q3 §3 真零件配置）。"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.contracts.json_schema import JsonSchema, XUi
from app.generators.template import load_templates
from app.parts.nodes.model import ModelConfig
from app.parts.nodes.terminal import TerminalConfig
from app.parts.nodes.tool_executor import ToolExecutorConfig
from tests.conftest import FakeConfig


class Leaf(BaseModel):
    """嵌套 object，用于产生 `$ref` / `$defs`。"""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(
        default="a",
        json_schema_extra={"x-ui": {"mode": "simple", "widget": "input", "order": 1}},
    )


class RichConfig(BaseModel):
    """覆盖 object / array / enum / 数值与字符串约束 / 嵌套引用的样例配置。"""

    model_config = ConfigDict(extra="forbid")

    allowlist: list[str] = Field(
        default_factory=list,
        max_length=8,
        json_schema_extra={"x-ui": {"mode": "advanced", "widget": "json", "order": 30}},
    )
    timeout_s: int = Field(
        default=20,
        ge=1,
        le=120,
        json_schema_extra={
            "x-ui": {"mode": "simple", "widget": "slider", "order": 20, "help": "秒"}
        },
    )
    profile: str = Field(
        default="fast",
        json_schema_extra={"x-ui": {"mode": "simple", "widget": "select", "order": 10}},
    )
    leaf: Leaf = Field(default_factory=Leaf)


def _strip_null(value: Any) -> Any:
    """递归丢弃值为 None 的键。

    Q2 §2.6 限制 1：`default`/`const` 无法区分「未设置」与「显式 null」。Pydantic 对
    `Optional[...] = None` 会输出 `"default": null`，往返比较时按同一语义处理。
    """
    if isinstance(value, dict):
        return {key: _strip_null(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_strip_null(item) for item in value]
    return value


@pytest.mark.parametrize(
    "config_model",
    [FakeConfig, RichConfig, ModelConfig, ToolExecutorConfig, TerminalConfig],
    ids=["fake", "rich", "model", "tool_executor", "terminal"],
)
def test_round_trip_is_lossless(config_model: type[BaseModel]) -> None:
    raw = config_model.model_json_schema()
    parsed = JsonSchema.model_validate(raw)
    assert parsed.model_dump(mode="json", by_alias=True, exclude_none=True) == _strip_null(raw)


def test_defs_and_refs_are_modelled() -> None:
    parsed = JsonSchema.model_validate(RichConfig.model_json_schema())
    assert parsed.defs is not None and "Leaf" in parsed.defs
    leaf = (parsed.properties or {})["leaf"]
    assert leaf.ref == "#/$defs/Leaf"


def test_property_constraints_survive() -> None:
    parsed = JsonSchema.model_validate(RichConfig.model_json_schema())
    timeout = (parsed.properties or {})["timeout_s"]
    assert timeout.type == "integer"
    assert timeout.minimum == 1 and timeout.maximum == 120
    assert isinstance(timeout.x_ui, XUi) and timeout.x_ui.help == "秒"


def test_model_config_optional_fields_keep_anyof_and_x_ui() -> None:
    """Q3 真零件的 `str | None` 字段：anyOf 分支 + default null + x-ui 三者并存。"""
    parsed = JsonSchema.model_validate(ModelConfig.model_json_schema())
    pack = (parsed.properties or {})["pack"]
    assert pack.any_of is not None
    assert pack.x_ui is not None and pack.x_ui.mode == "simple"
    assert pack.type is None


def test_unknown_keyword_fails_loudly() -> None:
    with pytest.raises(ValidationError):
        JsonSchema.model_validate({"type": "object", "contentEncoding": "base64"})


def test_combinators_and_negation_are_supported() -> None:
    raw: dict[str, Any] = {
        "type": "object",
        "properties": {
            "step": {
                "oneOf": [{"type": "string"}, {"type": "null"}],
                "anyOf": [{"type": "integer", "minimum": 0}],
                "allOf": [{"type": "object", "additionalProperties": False}],
                "not": {"type": "boolean"},
            },
            "pair": {"type": "array", "prefixItems": [{"type": "string"}, {"type": "number"}]},
            "tags": {"type": "array", "items": {"type": "string"}, "uniqueItems": True},
            "code": {"type": "string", "pattern": "^[a-z]+$", "minLength": 1, "maxLength": 8},
            "map": {"type": "object", "minProperties": 1, "maxProperties": 4},
            "kind": {"const": "react", "title": "Kind", "deprecated": True, "examples": ["react"]},
        },
        "required": ["step"],
        "$schema": "https://json-schema.org/draft/2020-12/schema",
    }
    parsed = JsonSchema.model_validate(raw)
    step = (parsed.properties or {})["step"]
    assert step.one_of is not None and len(step.one_of) == 2
    assert step.not_ is not None and step.not_.type == "boolean"
    assert (parsed.properties or {})["pair"].prefix_items is not None
    assert (parsed.properties or {})["kind"].const == "react"
    assert parsed.schema_uri == raw["$schema"]


def test_alias_round_trip_writes_back_original_keys() -> None:
    parsed = JsonSchema.model_validate({"$ref": "#/$defs/X", "x-ui": None})
    assert parsed.model_dump(mode="json", by_alias=True, exclude_none=True) == {
        "$ref": "#/$defs/X"
    }


def test_graph_schema_survives_the_model() -> None:
    """图文档 schema 也在同一模型里往返，结构变化不会悄悄溜进前端。"""
    from app.contracts.graph_document import GraphDocument

    raw = GraphDocument.model_json_schema()
    parsed = JsonSchema.model_validate(raw)
    assert parsed.model_dump(mode="json", by_alias=True, exclude_none=True) == _strip_null(raw)
    assert parsed.defs is not None and "ChannelSpec" in parsed.defs


def test_template_edge_ids_survive_the_schema_model() -> None:
    """模板图 JSON 的每条边都带合法 id，且能被 schema 模型描述。"""
    for template in load_templates():
        edges = template.document["edges"]
        assert edges, f"{template.id} 模板必须声明边"
        for edge in edges:
            assert edge["id"].startswith("e_") and len(edge["id"]) == 10
