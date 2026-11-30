"""`approval_decision` 条件边：按人工审批结果分流（Q11 §2.1）。

labels 唯一口径 `{approved, rejected}`。与 `next_action` 同一纪律：输入不合法**抛错**
而不是静默走某一支——静默兜底会把"审批没生效"伪装成"审批通过了"。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.contracts.parts import RouterSpec
from app.parts.routers.next_action import RouterInputError
from app.parts.spec import register_router

SPECS: list[RouterSpec] = []

APPROVED = "approved"
REJECTED = "rejected"


@register_router(
    RouterSpec(
        id="approval_decision",
        version=1,
        title="审批结果",
        description="按 approval.decision 分流到批准分支或拒绝分支",
        labels=frozenset({APPROVED, REJECTED}),
        config_model=None,
        fn=lambda state, config: REJECTED,
    )
)
def approval_decision(state: Mapping[str, Any], config: Any) -> str:
    """输出：`"approved"` 或 `"rejected"`；异常：`approval` 缺失或非法时抛 ``RouterInputError``。"""
    approval = state.get("approval") if isinstance(state, Mapping) else None
    if not isinstance(approval, Mapping):
        raise RouterInputError(
            f"approval_decision 需要 mapping 类型的 approval，收到 {type(approval).__name__}"
        )
    decision = approval.get("decision")
    if decision not in {APPROVED, REJECTED}:
        raise RouterInputError(
            f"approval_decision 收到未知 decision：{decision!r}，期望 approved / rejected"
        )
    return str(decision)
