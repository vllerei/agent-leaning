"""error_policy 四语义（Q1 §6.5）。

**统一由节点包装器处理**，零件内部不各自 try/except：
- `raise`：节点异常 → run failed；
- `fallback`：写入声明的 fallback 值（`fallback_node` 的路由式回退属 S7/S8，本轮只支持值）；
- `degrade`：不写业务输出，附 warning，继续；
- `skip`：跳过该节点输出，附 warning，继续。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from app.contracts.parts import ErrorPolicy

OutcomeKind = Literal["raise", "fallback", "degrade", "skip"]


@dataclass(frozen=True)
class ErrorOutcome:
    """错误策略的处理结果；包装器据此发事件并决定后续。"""

    kind: OutcomeKind
    payload: dict[str, Any]
    warning: str | None
    status: str
    run_failed: bool


def apply_error_policy(policy: ErrorPolicy, *, node_id: str, exc: Exception) -> ErrorOutcome:
    """把异常按 error_policy 折算成结果；异常：本函数不抛（`raise` 由调用方决定再抛）。"""
    detail = f"{type(exc).__name__}: {exc}"

    if policy.policy == "raise":
        return ErrorOutcome(
            kind="raise", payload={}, warning=None, status="error", run_failed=True
        )

    if policy.policy == "fallback":
        payload = (
            {"answer": policy.fallback_value}
            if isinstance(policy.fallback_value, str)
            else (dict(policy.fallback_value) if isinstance(policy.fallback_value, dict) else {})
        )
        return ErrorOutcome(
            kind="fallback",
            payload=payload,
            warning=f"{node_id} 失败已用 fallback 值兜底：{detail}",
            status="degraded",
            run_failed=False,
        )

    if policy.policy == "degrade":
        return ErrorOutcome(
            kind="degrade",
            payload={},
            warning=f"{node_id} 降级继续：{detail}",
            status="degraded",
            run_failed=False,
        )

    return ErrorOutcome(
        kind="skip",
        payload={},
        warning=f"{node_id} 已跳过：{detail}",
        status="skipped",
        run_failed=False,
    )
