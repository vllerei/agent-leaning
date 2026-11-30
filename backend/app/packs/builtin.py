"""内置领域能力包（M7）。

它们是**只读默认包**：不需要 PUT /api/packs 安装，按 slug 直接可被模板/图引用；
`/api/packs` 仍只列数据库里用户安装的包，内置包走 `/api/domain-packs`。
"""

from __future__ import annotations

from app.contracts.packs import CapabilityPack, ToolDef
from app.contracts.rules import RuleDef, RuleFixture

SUPPORT = CapabilityPack(
    slug="support",
    label="客服 / FAQ",
    description="客服/FAQ 场景：友好回答、不承诺绝对结果、不带占位符。",
    tools=[
        ToolDef(
            id="docs_search",
            schema_ref="docs_search",
            impl_ref="docs_search",
            title="文档检索",
            description="检索 FAQ/政策文档",
        )
    ],
    prompts={
        "role_prompt": "你是客服助手。先确认用户问题，再给出可执行的解决步骤；不要承诺无法保证的结果。",
        "summary_prompt": "用友好、简洁的中文回答；给出下一步操作，不编造政策或数字。",
    },
    rules={
        "support_no_promise": RuleDef(
            id="support_no_promise",
            kind="output",
            title="不承诺绝对结果",
            description="客服回答不能包含「保证 / 100% / 绝对」这类承诺。",
            expr={
                "not": {
                    "contains_any": [
                        {"var": "answer"},
                        ["保证", "100%", "绝对"],
                    ]
                }
            },
            on_fail="revise",
            message="回答包含无法保证的承诺",
            fixtures=[
                RuleFixture(
                    name="正常",
                    state={"answer": "建议您先重启应用再试。"},
                    expect="pass",
                ),
                RuleFixture(
                    name="承诺", state={"answer": "保证 100% 解决。"}, expect="fail"
                ),
            ],
        )
    },
    node_defaults={
        "guard": {
            "rules": ["answer_not_empty", "no_placeholder", "support_no_promise"]
        },
    },
)

DOCS = CapabilityPack(
    slug="docs",
    label="文档 / 知识库问答",
    description="文档问答：必须带来源/引用，回答要有具体内容。",
    tools=[
        ToolDef(
            id="docs_search",
            schema_ref="docs_search",
            impl_ref="docs_search",
            title="文档检索",
            description="检索文档并返回片段",
        )
    ],
    prompts={
        "role_prompt": "你是文档问答助手。只根据给定资料回答；资料不足时明确说不知道，并给出下一步检索建议。",
        "plan_prompt": "先定位资料中的相关段落，再提炼结论；不要补充资料之外的事实。",
        "summary_prompt": "回答要带来源或引用位置；没有来源时明确说明。",
    },
    rules={
        "docs_citations": RuleDef(
            id="docs_citations",
            kind="output",
            title="文档回答必须带引用",
            description="回答里要出现「来源 / 参考 / http(s)」之一。",
            expr={
                "contains_any": [
                    {"var": "answer"},
                    ["来源", "参考", "http://", "https://"],
                ]
            },
            on_fail="revise",
            message="缺少来源或引用",
            fixtures=[
                RuleFixture(
                    name="带引用",
                    state={"answer": "根据来源 docs/faq.md，答案是 42。"},
                    expect="pass",
                ),
                RuleFixture(
                    name="无引用", state={"answer": "答案是 42。"}, expect="fail"
                ),
            ],
        )
    },
    node_defaults={
        "guard": {"rules": ["answer_min_chars", "docs_citations", "no_placeholder"]},
    },
)

GENERAL = CapabilityPack(
    slug="general",
    label="通用 Agent",
    description="通用任务：读写文件、建目录、运行测试/命令、计算与回显；适合代码和一般任务。",
    tools=[
        ToolDef(
            id="calc",
            schema_ref="calc",
            impl_ref="calc",
            title="计算",
            description="纯算术计算",
        ),
        ToolDef(
            id="echo",
            schema_ref="echo",
            impl_ref="echo",
            title="回显",
            description="回显参数",
        ),
        ToolDef(
            id="read_file",
            schema_ref="read_file",
            impl_ref="read_file",
            title="读文件",
            description="读取 workspace 文本文件",
        ),
        ToolDef(
            id="write_file",
            schema_ref="write_file",
            impl_ref="write_file",
            title="写文件",
            description="写入 workspace 文本文件",
            side_effect=True,
        ),
        ToolDef(
            id="create_dir",
            schema_ref="create_dir",
            impl_ref="create_dir",
            title="建目录",
            description="创建 workspace 目录，可一次建多层且允许留空",
            side_effect=True,
        ),
        ToolDef(
            id="list_files",
            schema_ref="list_files",
            impl_ref="list_files",
            title="列文件",
            description="列出 workspace 目录",
        ),
        ToolDef(
            id="run_command",
            schema_ref="run_command",
            impl_ref="run_command",
            title="运行命令",
            description="在 workspace 内运行 allowlist 命令；设置 WORKSPACE_COMMAND_SANDBOX=docker 可启用容器隔离",
            side_effect=True,
        ),
    ],
    prompts={
        "plan_prompt": "先识别任务类型和需要的工具，再规划步骤。",
        "summary_prompt": "总结实际执行结果，不要编造。",
    },
)


OPS = CapabilityPack(
    slug="ops",
    label="运维 / 审批",
    description="运维执行：工具白名单 + 审批 + 不留占位符。",
    prompts={
        "role_prompt": "你是运维执行助手。先给出将执行的命令与影响范围；有副作用的操作必须等待人工审批。",
        "summary_prompt": "汇总执行结果、退出码与下一步；失败时给出可回滚建议。",
    },
    rules={
        "ops_tool_whitelist": RuleDef(
            id="ops_tool_whitelist",
            kind="tool",
            title="运维工具白名单",
            description="pending_action.tool 只能是 calc / echo；没有工具动作时通过。",
            expr={
                "or": [
                    {"not": {"exists": "pending_action.tool"}},
                    {"in": [{"var": "pending_action.tool"}, ["calc", "echo"]]},
                ]
            },
            on_fail="block",
            message="工具不在运维白名单",
            fixtures=[
                RuleFixture(name="无工具", state={}, expect="pass"),
                RuleFixture(
                    name="允许",
                    state={"pending_action": {"tool": "calc"}},
                    expect="pass",
                ),
                RuleFixture(
                    name="拒绝",
                    state={"pending_action": {"tool": "shell"}},
                    expect="fail",
                ),
            ],
        )
    },
    node_defaults={
        "guard": {"rules": ["ops_tool_whitelist", "no_placeholder"]},
    },
)

BUILTIN_PACKS: dict[str, CapabilityPack] = {
    pack.slug: pack for pack in (GENERAL, SUPPORT, DOCS, OPS)
}


def builtin_pack(slug: str) -> CapabilityPack | None:
    """输出：内置包副本；不存在返回 None。"""
    pack = BUILTIN_PACKS.get(slug)
    return pack.model_copy(deep=True) if pack is not None else None
