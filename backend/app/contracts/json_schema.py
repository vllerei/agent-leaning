"""JSON Schema 子集 + x-ui 扩展的强类型模型（Q2 D47）。

覆盖 Pydantic v2 `model_json_schema()` 的实际输出；`extra="forbid"` 是**有意的
fail-loudly**：遇到未建模关键字就报错，由保真度测试驱动补关键字，不放宽成 allow。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

JsonSchemaType = Literal["object", "array", "string", "number", "integer", "boolean", "null"]


class XUi(BaseModel):
    """零件 config 字段的 UI 投影约定（Q1 D34 / frontend §10.1 / Q3 §2.3）。

    `strict=True`：`order` 必须是真正的整数，写成 `"10"` 这类字符串直接失败——
    注册期闸门（Q3-3）依赖它，前端排序也依赖它。
    """

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    mode: Literal["simple", "advanced"]
    widget: Literal["input", "select", "switch", "slider", "textarea", "json"]
    order: int
    group: str | None = None
    help: str | None = None


class JsonSchema(BaseModel):
    """JSON Schema 子集 + x-ui 扩展，含自引用。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True, frozen=True)

    # 结构
    type: JsonSchemaType | list[JsonSchemaType] | None = None
    properties: dict[str, JsonSchema] | None = None
    required: list[str] | None = None
    additional_properties: bool | JsonSchema | None = Field(
        default=None, alias="additionalProperties"
    )
    items: JsonSchema | None = None
    prefix_items: list[JsonSchema] | None = Field(default=None, alias="prefixItems")

    # 组合与引用
    ref: str | None = Field(default=None, alias="$ref")
    defs: dict[str, JsonSchema] | None = Field(default=None, alias="$defs")
    schema_uri: str | None = Field(default=None, alias="$schema")
    one_of: list[JsonSchema] | None = Field(default=None, alias="oneOf")
    any_of: list[JsonSchema] | None = Field(default=None, alias="anyOf")
    all_of: list[JsonSchema] | None = Field(default=None, alias="allOf")
    not_: JsonSchema | None = Field(default=None, alias="not")

    # 取值
    enum: list[Any] | None = None
    const: Any = None
    default: Any = None

    # 元信息
    title: str | None = None
    description: str | None = None
    examples: list[Any] | None = None
    deprecated: bool | None = None
    read_only: bool | None = Field(default=None, alias="readOnly")
    write_only: bool | None = Field(default=None, alias="writeOnly")
    format: str | None = None

    # 约束
    minimum: float | None = None
    maximum: float | None = None
    exclusive_minimum: float | None = Field(default=None, alias="exclusiveMinimum")
    exclusive_maximum: float | None = Field(default=None, alias="exclusiveMaximum")
    multiple_of: float | None = Field(default=None, alias="multipleOf")
    min_length: int | None = Field(default=None, alias="minLength")
    max_length: int | None = Field(default=None, alias="maxLength")
    pattern: str | None = None
    min_items: int | None = Field(default=None, alias="minItems")
    max_items: int | None = Field(default=None, alias="maxItems")
    unique_items: bool | None = Field(default=None, alias="uniqueItems")
    min_properties: int | None = Field(default=None, alias="minProperties")
    max_properties: int | None = Field(default=None, alias="maxProperties")

    # 扩展
    x_ui: XUi | None = Field(default=None, alias="x-ui")
    # D158（G33 的后续）：旧引用形式迁移来的**占位**本体带这个标记。
    # 它不是"一个很空的 schema"，而是"这里根本没有本体"——运行期与表单遇它必须 fail closed。
    x_unresolved: bool | None = Field(default=None, alias="x-unresolved")


JsonSchema.model_rebuild()
