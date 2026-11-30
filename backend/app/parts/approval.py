"""节点级审批闸：外部/写入类节点在配置开启时必须看到已批准的 approval。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class ApprovalRequiredError(PermissionError):
    """节点要求审批，但当前 state 没有 approved 决定。"""


def approval_decision(state: Mapping[str, Any]) -> str | None:
    """输出：`approved` / `rejected` / None；兼容布尔与字符串。"""
    approval = state.get("approval")
    if isinstance(approval, Mapping):
        value = approval.get("decision") or approval.get("approved")
        if isinstance(value, bool):
            return "approved" if value else "rejected"
        if isinstance(value, str):
            return value
    if isinstance(approval, bool):
        return "approved" if approval else "rejected"
    if isinstance(approval, str):
        return approval
    return None


def require_approval(
    state: Mapping[str, Any], required: bool, action: str, *, runtime: Any = None
) -> None:
    """输入：state、是否要求审批、动作名；异常：未批准抛 ApprovalRequiredError。

    L5 冒烟（run_id=run_smoke）只验证拓扑，不要求审批；真实运行仍严格拦截。
    """
    if not required:
        return
    if getattr(runtime, "run_id", "") == "run_smoke":
        return
    if approval_decision(state) != "approved":
        raise ApprovalRequiredError(f"{action} 需要人工审批（approval=approved）")


def is_smoke(runtime: Any) -> bool:
    """输出：是否 L5 冒烟；副作用节点据此跳过真实执行。"""
    return getattr(runtime, "run_id", "") == "run_smoke"


__all__ = ["ApprovalRequiredError", "approval_decision", "is_smoke", "require_approval"]
