"""领域模板 Blueprint（M8）。

一个 Blueprint 把“图 + 能力包 + 向导预设 + 验收场景”绑在一起；
模板 JSON 只负责拓扑，Blueprint 负责这个领域怎么用、怎么验收。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class DomainPreset(BaseModel):
    """向导预设：状态模式、工具、规则。"""

    model_config = ConfigDict(extra="forbid")

    pattern: str = ""
    tools: list[str] = Field(default_factory=list)
    rules: list[str] = Field(default_factory=list)


class DomainBlueprint(BaseModel):
    """一个领域 Starter Kit 的元数据。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    description: str
    pack: str
    template: str
    archetype: Literal["qa", "task", "approval", "batch"]
    preset: DomainPreset = Field(default_factory=DomainPreset)
    scenarios: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    acceptance: list[str] = Field(default_factory=list)
    requires: list[str] = Field(default_factory=list)
    ready: bool = False
    docs: str = ""


SUPPORT = DomainBlueprint(
    id="support",
    label="客服 / FAQ",
    description="客服/FAQ Starter Kit：Agent 运行时 + 输出守卫，不承诺、不留占位符，失败有收口。",
    pack="support",
    template="support_agent",
    archetype="qa",
    preset=DomainPreset(
        pattern="conversation",
        tools=[],
        rules=["answer_not_empty", "no_placeholder", "support_no_promise"],
    ),
    scenarios=["happy_path", "rule_fail", "empty_answer"],
    steps=[
        "用户提问",
        "Agent 判断问题类型",
        "检索 FAQ/文档（可选）",
        "生成不含承诺的答复",
        "守卫检查空话/承诺/占位符",
        "失败进 support_fail",
    ],
    acceptance=[
        "能回答 FAQ",
        "不承诺无法保证的结果",
        "空答案/占位符会失败",
        "失败有终态",
    ],
    requires=["模型连接", "可选：DOCS_DIR 文档目录"],
    ready=True,
    docs="design/domains/support.md",
)

DOCS = DomainBlueprint(
    id="docs",
    label="文档 / 知识库问答",
    description="文档问答 Starter Kit：需要 docs_search 工具 + 引用守卫；工具与模板待沉淀。",
    pack="docs",
    template="docs_agent",
    archetype="qa",
    preset=DomainPreset(
        pattern="conversation",
        tools=["docs_search"],
        rules=["answer_min_chars", "docs_citations", "no_placeholder"],
    ),
    scenarios=["happy_path", "missing_citation", "doc_missing"],
    steps=[
        "用户提问",
        "Agent 判断是否需要检索",
        "调用 docs_search",
        "基于文档片段回答并带来源",
        "守卫检查引用/长度/占位符",
        "资料不足时明确说明",
    ],
    acceptance=["回答必须带来源/引用", "资料不足不编造", "空答案/占位符会失败"],
    requires=["模型连接", "文档目录（DOCS_DIR）"],
    ready=True,
    docs="design/domains/docs.md",
)

OPS = DomainBlueprint(
    id="ops",
    label="运维 / 审批",
    description="运维 Starter Kit：command → test → guard → human → finish；模板与审批收件箱待沉淀。",
    pack="ops",
    template="ops_agent",
    archetype="approval",
    preset=DomainPreset(
        pattern="approval",
        tools=[],
        rules=["ops_tool_whitelist", "no_placeholder"],
    ),
    scenarios=["happy_path", "test_fail", "approval_rejected"],
    steps=[
        "规划执行命令和风险",
        "人工审批",
        "批准后执行命令",
        "运行检查命令",
        "守卫检查占位符/工具白名单",
        "成功/拒绝/失败分别收口",
    ],
    acceptance=[
        "未审批不执行",
        "命令失败进入 ops_fail",
        "审批拒绝进入 denied",
        "成功进入 finish",
    ],
    requires=["模型连接", "可替换的本地命令", "审批人"],
    ready=True,
    docs="design/domains/ops.md",
)

class DomainBlueprintList(BaseModel):
    """`GET /api/domain-blueprints` 响应体。"""

    model_config = ConfigDict(extra="forbid")

    blueprints: list[DomainBlueprint]


BUILTIN_BLUEPRINTS: dict[str, DomainBlueprint] = {
    item.id: item for item in (SUPPORT, DOCS, OPS)
}


def builtin_blueprint(blueprint_id: str) -> DomainBlueprint | None:
    """输出：Blueprint 副本；不存在返回 None。"""
    item = BUILTIN_BLUEPRINTS.get(blueprint_id)
    return item.model_copy(deep=True) if item is not None else None
