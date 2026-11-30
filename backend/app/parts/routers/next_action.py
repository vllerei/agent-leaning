"""`next_action` 条件边函数（Q3 §3.4）。

labels 唯一口径 `{tool, final}`（Q1 §7.3）。fn 是纯函数，S2 即给出真实实现：
读 `pending_action.action`，非法输入**抛错而不是静默兜底成 final**——静默兜底会把
配置错误伪装成正常分支，违反「看懂一次执行」。条件边包装器（S6）负责把它转成
`node_error`。

不在 router 里检查 `max_tool_calls`：`RouterSpec.fn` 签名拿不到 `Runtime.limits`，
调用上限由 model 的 Mock 生成策略与 `parts/policies/limits.py` 承担（Q1 §10.2）。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.contracts.parts import RouterSpec
from app.parts.spec import register_router

SPECS: list[RouterSpec] = []

TOOL = "tool"
FINAL = "final"


class RouterInputError(ValueError):
    """`pending_action` 缺失、非 mapping 或 action 非法（Q3 §3.4）。"""


@register_router(
    RouterSpec(
        id="next_action",
        version=1,
        title="下一步动作",
        description="按 pending_action.action 路由到工具执行或最终回答",
        labels=frozenset({TOOL, FINAL}),
        config_model=None,
        fn=lambda state, config: FINAL,
    )
)
def next_action(state: Mapping[str, Any], config: Any) -> str:
    """输出：`"tool"` 或 `"final"`；异常：输入不合法时抛 ``RouterInputError``。"""
    action = state.get("pending_action") if isinstance(state, Mapping) else None
    if not isinstance(action, Mapping):
        raise RouterInputError(
            f"next_action 需要 mapping 类型的 pending_action，收到 {type(action).__name__}"
        )
    label = action.get("action")
    if label not in {TOOL, FINAL}:
        raise RouterInputError(f"next_action 收到未知 action：{label!r}，期望 tool / final")
    return str(label)
