"""能力包契约（Q1 §5.8、D2/D22）。

能力包是纯数据包：`impl_ref` 只能是已注册工具名，包内路径不得越界；
业务词只允许出现在能力包里。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.contracts.graph_document import ContextPolicy
from app.contracts.json_schema import JsonSchema
from app.contracts.rules import RuleDef


class ToolAuth(BaseModel):
    """工具鉴权声明：只引用环境变量名，永不回显值。"""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["none", "secret"] = "none"
    name: str | None = None


class ToolPolicy(BaseModel):
    """工具沙箱声明；空 network 表示不允许任何网络访问。"""

    model_config = ConfigDict(extra="forbid")

    network: list[str] = Field(default_factory=list)
    methods: list[str] = Field(default_factory=lambda: ["GET"])
    filesystem: Literal["none", "read", "workspace"] = "none"


class ToolDef(BaseModel):
    """工具声明：schema 引用（包内相对路径）+ 已注册工具名。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    schema_ref: str
    impl_ref: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    side_effect: bool = False
    idempotency: str | None = None
    timeout_s: int = 20
    # 以下为增量字段，全部有默认值：旧包无需迁移
    version: int = Field(default=1, ge=1)
    title: str = ""
    description: str = ""
    output_schema_ref: str | None = None
    auth: ToolAuth = Field(default_factory=ToolAuth)
    policy: ToolPolicy = Field(default_factory=ToolPolicy)
    fixtures: list[str] = Field(default_factory=list)
    health_check: str | None = None


LEGACY_SCHEMA_NOTE = "旧引用形式迁移而来的占位本体（S14/D154 起包体应直接写 JSON Schema 本体）"


class ModelProfile(BaseModel):
    """一档模型档位：用哪个模型 + 这一档的真实价（D172）。

    价格按**每 1k token 的美元**记——与供应商账单同单位，比"每 token"少一堆零。
    两项都缺就当"这一档没价"：`max_cost_usd` 预算随之**禁用并留 warning**（D172），
    而不是拿一个假价去判超——假价算出来的"没超预算"是骗人的。
    """

    model_config = ConfigDict(extra="forbid")

    model: str | None = None
    input_usd_per_1k: float | None = Field(default=None, ge=0)
    output_usd_per_1k: float | None = Field(default=None, ge=0)
    max_tokens: int | None = Field(default=None, ge=1)


def normalize_model_profiles(raw: object) -> object:
    """旧形式 `{"fast": "gpt-x"}`（档位名→模型串）读入时规范化成 `{"model": ...}`（D172 兼容）。

    与 D154 的 `schemas` 同一条路子：值类型变了但**不炸旧包**，旧包只是没有价，
    而"没有价"这件事由 `ModelProfile` 的两个 None 明说，不靠猜。
    """
    if not isinstance(raw, dict):
        return raw
    out: dict[str, object] = {}
    for name, value in raw.items():
        out[str(name)] = {"model": value} if isinstance(value, (str, bytes)) else value
    return out


def normalize_schemas(raw: object) -> object:
    """把 Q13 及以前的 `schemas: {name: 引用串}` 就地升级成 `{name: 本体}`（D154 兼容读取）。

    引用串当初只是个别名，**没有**任何地方存着它的本体，所以这里不猜内容：给出一个
    合法但明示来历的 `{"type": "object"}` 占位本体，`description` 里写清原来的引用串。
    这样旧包体读得进来，同时"我们其实没有本体"这件事仍然看得见，不会被静默抹平。

    D158：占位本体带 `x-unresolved: true`。读取与导出兼容（不炸旧数据），但**校验不放宽**——
    运行期与审批表单遇到它仍然 fail closed（422），因为"空对象"和"没有本体"是两回事，
    把前者当后者放行等于让未校验的审批回执通过。
    """
    if not isinstance(raw, dict):
        return raw
    normalized: dict[str, object] = {}
    for name, value in raw.items():
        if isinstance(value, (str, bytes)):
            normalized[str(name)] = {
                "type": "object",
                "title": str(name),
                "description": f"{LEGACY_SCHEMA_NOTE}：原引用 {value!r}",
                "x-unresolved": True,
            }
        else:
            normalized[str(name)] = value
    return normalized


class CapabilityPack(BaseModel):
    """一组工具、prompt、schema、上下文策略、guard、模型档位与检索/评测配置。"""

    model_config = ConfigDict(extra="forbid")

    slug: str
    label: str
    description: str = ""
    tools: list[ToolDef] = Field(default_factory=list)
    prompts: dict[str, str] = Field(default_factory=dict)
    # D154：schemas 从"引用名"改成存**本体**；导出、审批表单与运行期都直接用它。
    schemas: dict[str, JsonSchema] = Field(default_factory=dict)
    # D155：按零件 id 给配置默认值，`effective_configs` 的 pack 一级从这儿取。
    node_defaults: dict[str, dict[str, Any]] = Field(default_factory=dict)
    context_policies: dict[str, ContextPolicy] = Field(default_factory=dict)
    # M5：规则随包版本化；guard 节点按 id 引用
    rules: dict[str, RuleDef] = Field(default_factory=dict)
    guards: list[str] = Field(default_factory=list)
    # D172：档位值从"模型名字符串"扩成结构化档位（模型 + 每 1k token 真实价 + 可选输出上限）
    model_profiles: dict[str, ModelProfile] = Field(default_factory=dict)
    retrieval: dict[str, Any] = Field(default_factory=dict)
    evaluation: dict[str, Any] = Field(default_factory=dict)

    _coerce_legacy_schemas = field_validator("schemas", mode="before")(normalize_schemas)
    _coerce_legacy_model_profiles = field_validator("model_profiles", mode="before")(
        normalize_model_profiles
    )
