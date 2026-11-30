"""真实工具 provider（Q15 §2.1，S15）。

与 Mock 的差别只有一处：**耗时来源**（real 测墙钟，Mock 在源就报 None，D84/D163）。
allowlist、未注册、超时三条判定沿用同一条实现——"这次能不能调这个工具"在两种模式里
必须是同一个答案，否则用户换模式就会拿到不同的拒绝理由。

故障注入在这里不接（`faults=None`）：D167 明确 real 下 faults 忽略并出 warning，
那条留痕由 `FaultBoard(mock=False)` 在装配期发，不靠工具侧再判一次。
"""

from __future__ import annotations

from app.mock.provider import FixtureToolProvider, MockBudget
from app.parts.tools_registry import ToolRegistry


class RealToolProvider(FixtureToolProvider):
    """注册工具的真实执行（G42：继承 Mock 的实现，而不是抄一份）。"""

    def __init__(self, *, tools: ToolRegistry, budget: MockBudget) -> None:
        super().__init__(tools=tools, budget=budget, mode="real", faults=None)


__all__ = ["RealToolProvider"]
