"""真实运行的用量与预算（Q15 §2.1 D166，Q16 §1.1 D172 改成真实价）。

预算是 **run 请求级**的（`RunRequest.budget`），不是图级的：步数/工具数/节点超时是图的
结构约束，留在 `document.limits`；token 与钱是"这一次愿意花多少"，属于运行请求。

`mode="mock"` 不产生 token 账单，所以预算在 Mock 下**被忽略并留一条 warning**（D166），
不静默、也不假装它生效。

D172 的关键一条：**没价就不判成本**。S15 用的是硬编码假价，那时的 `max_cost_usd`
报"没超"其实只是假价算出来的巧合。现在价表来自 `pack.model_profiles`（优先）或
Settings 兜底；两处都没有 → `priced=False`，成本预算禁用（provider 出一条 warning），
而 `max_tokens` 预算照常生效。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.contracts.api import RunBudget
from app.contracts.errors import RunErrorCode
from app.parts.tiers import PriceTable


class BudgetExceededError(RuntimeError):
    """run 级预算超限；`code` 让运行期错误码折算成 `BUDGET_EXCEEDED`（Q1 §8.9.1）。"""

    code = RunErrorCode.BUDGET_EXCEEDED

    def __init__(self, message: str, *, used: dict[str, Any], limit: str) -> None:
        super().__init__(f"{message}（已用 {used}，上限 {limit}）")
        self.used = dict(used)
        self.limit = limit


@dataclass
class UsageMeter:
    """一次运行的 token/成本累计（provider 每调一次加一次，超限在这里判）。"""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0
    cost_usd: float = 0.0
    priced: bool = True

    def add(
        self,
        *,
        prompt_tokens: int,
        completion_tokens: int,
        price: PriceTable | None = None,
    ) -> None:
        """记一次调用的 usage。

        缺 usage 的响应按 0 计（不猜）；**任何一次调用没价**就把整次运行标成"成本说不清"
        （`priced=False`）——一部分按价算、一部分按 0 算，加出来的总数既不是成本也不是零，
        是最难解释的那种数字。
        """
        self.prompt_tokens += int(prompt_tokens or 0)
        self.completion_tokens += int(completion_tokens or 0)
        self.calls += 1
        if price is None:
            self.priced = False
            return
        self.cost_usd = round(
            self.cost_usd + price.cost_usd(int(prompt_tokens or 0), int(completion_tokens or 0)),
            8,
        )

    @property
    def total_tokens(self) -> int:
        """输出：prompt + completion token 总数。"""
        return self.prompt_tokens + self.completion_tokens

    def check(self, budget: RunBudget | None) -> None:
        """异常：超出 `max_tokens` / `max_cost_usd` 时抛 ``BudgetExceededError``。

        在**这次调用之后**立刻判，而不是等运行跑完再算总账：超预算的下一步本来就不该发生。
        成本上限只在算得出成本时生效（D172）；`max_tokens` 与价表无关，永远生效。
        """
        if budget is None:
            return
        if budget.max_tokens is not None and self.total_tokens > budget.max_tokens:
            raise BudgetExceededError(
                "run 预算超限：token",
                used={"total_tokens": self.total_tokens},
                limit=f"max_tokens={budget.max_tokens}",
            )
        if (
            budget.max_cost_usd is not None
            and self.priced
            and self.cost_usd > budget.max_cost_usd
        ):
            raise BudgetExceededError(
                "run 预算超限：成本",
                used={"cost_usd": self.cost_usd},
                limit=f"max_cost_usd={budget.max_cost_usd}",
            )

    def as_payload(self) -> dict[str, Any]:
        """输出：进 `run_end.payload.usage` 的成本口径（D163/D172）。

        没价时 `cost_usd` 给 None 而不是 0——0 会被读成"确实没花钱"，
        事实是"这次运行算不出成本"。
        """
        return {
            "calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "cost_usd": self.cost_usd if self.priced else None,
            "priced": self.priced,
        }


__all__ = ["BudgetExceededError", "UsageMeter"]
