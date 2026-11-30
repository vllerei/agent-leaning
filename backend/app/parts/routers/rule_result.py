"""`rule_result` 条件边：按 `answer_check.ok` 分流（M5）。

labels：`pass` / `fail`。缺少检查结果时抛错，不静默放行。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.contracts.parts import RouterSpec
from app.parts.routers.next_action import RouterInputError
from app.parts.spec import register_router

SPECS: list[RouterSpec] = []

PASS = "pass"
FAIL = "fail"


@register_router(
    RouterSpec(
        id="rule_result",
        version=1,
        title="规则结果",
        description="按 guard 节点写入的 answer_check.ok 分流到通过与失败分支",
        labels=frozenset({PASS, FAIL}),
        config_model=None,
        fn=lambda state, config: FAIL,
    )
)
def rule_result(state: Mapping[str, Any], config: Any) -> str:
    """输出：`pass` 或 `fail`；异常：缺少 answer_check.ok 时抛 ``RouterInputError``。"""
    if not isinstance(state, Mapping):
        raise RouterInputError("rule_result 需要 mapping state")
    check = state.get("answer_check")
    if isinstance(check, Mapping) and isinstance(check.get("ok"), bool):
        return PASS if check["ok"] else FAIL
    raise RouterInputError("rule_result 需要 answer_check.ok")
