"""内置规则库（M5）。

规则是数据；这里给的是“开箱可用”的最小集合，前端可以直接引用/测试。
业务规则应写进能力包 `rules`，而不是塞回提示词。
"""

from __future__ import annotations

from app.contracts.rules import RuleDef, RuleFixture

BUILTIN_RULES: dict[str, RuleDef] = {
    "answer_not_empty": RuleDef(
        id="answer_not_empty",
        kind="output",
        title="回答不能为空",
        description="最终 answer 至少 1 个字符。",
        expr={"gte": [{"len": {"var": "answer"}}, 1]},
        on_fail="route",
        message="回答为空",
        fixtures=[
            RuleFixture(name="有回答", state={"answer": "这是回答"}, expect="pass"),
            RuleFixture(name="空回答", state={"answer": ""}, expect="fail"),
        ],
    ),
    "answer_min_chars": RuleDef(
        id="answer_min_chars",
        kind="output",
        title="回答至少 20 字",
        description="避免只回一句“已完成”；长任务可以按需调高。",
        expr={"gte": [{"len": {"var": "answer"}}, 20]},
        on_fail="revise",
        message="回答过短，补充具体内容",
        fixtures=[
            RuleFixture(
                name="足够长",
                state={"answer": "这是一段足够长的回答，包含具体步骤和结果。"},
                expect="pass",
            ),
            RuleFixture(name="太短", state={"answer": "已完成"}, expect="fail"),
        ],
    ),
    "citations_required": RuleDef(
        id="citations_required",
        kind="output",
        title="必须包含来源",
        description="回答里要出现来源/参考/URL 之一，避免无依据结论。",
        expr={
            "contains_any": [{"var": "answer"}, ["来源", "参考", "http://", "https://"]]
        },
        on_fail="revise",
        message="缺少来源或引用",
        fixtures=[
            RuleFixture(
                name="带来源",
                state={"answer": "根据来源 docs.example.com，结果是 42。"},
                expect="pass",
            ),
            RuleFixture(
                name="无来源", state={"answer": "结果就是 42。"}, expect="fail"
            ),
        ],
    ),
    "no_placeholder": RuleDef(
        id="no_placeholder",
        kind="output",
        title="不能留占位符",
        description="回答不能包含 TODO / 待补充 / 还没写完。",
        expr={
            "not": {"contains_any": [{"var": "answer"}, ["TODO", "待补充", "还没写完"]]}
        },
        on_fail="revise",
        message="回答里有占位符",
        fixtures=[
            RuleFixture(name="完整", state={"answer": "完整回答"}, expect="pass"),
            RuleFixture(
                name="TODO", state={"answer": "这里 TODO 后面补"}, expect="fail"
            ),
        ],
    ),
    "tool_in_allowlist": RuleDef(
        id="tool_in_allowlist",
        kind="tool",
        title="工具必须在白名单",
        description="pending_action.tool 只能取 calc / echo；没有工具动作时通过。",
        expr={
            "or": [
                {"not": {"exists": "pending_action.tool"}},
                {"in": [{"var": "pending_action.tool"}, ["calc", "echo"]]},
            ]
        },
        on_fail="block",
        message="工具不在允许列表",
        fixtures=[
            RuleFixture(name="无工具", state={}, expect="pass"),
            RuleFixture(
                name="允许", state={"pending_action": {"tool": "calc"}}, expect="pass"
            ),
            RuleFixture(
                name="不允许",
                state={"pending_action": {"tool": "shell"}},
                expect="fail",
            ),
        ],
    ),
}


def builtin_rules() -> dict[str, RuleDef]:
    """输出：内置规则副本（调用方可以安全合并）。"""
    return {key: rule.model_copy(deep=True) for key, rule in BUILTIN_RULES.items()}
