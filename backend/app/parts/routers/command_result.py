"""`command_result` 条件边：按命令节点输出分流。

labels：`pass` / `fail`。输入不合法时抛错，不静默走某一支。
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
        id="command_result",
        version=1,
        title="命令结果",
        description="按命令 ok / exit_code 分流到成功或失败分支",
        labels=frozenset({PASS, FAIL}),
        config_model=None,
        fn=lambda state, config: FAIL,
    )
)
def command_result(state: Mapping[str, Any], config: Any) -> str:
    """输出：`pass` 或 `fail`；异常：缺少 ok/exit_code 时抛 ``RouterInputError``。"""
    if not isinstance(state, Mapping):
        raise RouterInputError("command_result 需要 mapping state")
    ok = state.get("ok")
    if isinstance(ok, bool):
        return PASS if ok else FAIL
    code = state.get("exit_code")
    if isinstance(code, (int, float)):
        return PASS if code == 0 else FAIL
    raise RouterInputError("command_result 需要 boolean ok 或 number exit_code")
