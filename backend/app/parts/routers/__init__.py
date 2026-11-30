"""内置条件边函数包（Q1 D26 / Q3 §3.5 / Q4 §5.4）。

`MODULES` 必须与目录下的实际模块一致，由 `test_part_manifest.py` 守住。
`approval_decision` 已由 S12（Q11）交付；`predicates` 属 MVP 外（Q1 §19.2）。
"""

from __future__ import annotations

from app.contracts.parts import RouterSpec
from app.parts.routers import approval_decision, command_result, next_action, rule_result

MODULES: tuple[str, ...] = (
    "approval_decision",
    "command_result",
    "next_action",
    "rule_result",
)

SPECS: list[RouterSpec] = [
    *approval_decision.SPECS,
    *command_result.SPECS,
    *next_action.SPECS,
    *rule_result.SPECS,
]
