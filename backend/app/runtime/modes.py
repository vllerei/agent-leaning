"""运行模式装配（Q1 §8.7 / Q6 §4.3 / Q15 §2.1 S15）。

模式是 run 身份的一部分，不能跨模式 resume；S5 只交付 `mock`，S15 补上 `real`
（HTTPChatProvider + RealToolProvider + SystemClock）。

一条纪律不能动摇（Q1 §10.6 的安全底线）：**real 缺配置就拒绝这次运行并点名缺哪一项**，
绝不静默退回 Mock。表现上必须是 422 而不是"跑出来一份看着像真跑的 Mock 结果"。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.contracts.api import RunBudget
from app.contracts.mocks import MockScript
from app.contracts.runs import RunMode
from app.core.clock import Clock, FrozenClock, SystemClock
from app.core.config import Settings
from app.mock.faults import FaultBoard
from app.mock.provider import FixtureToolProvider, MockBudget, MockChatProvider
from app.packs.registry import PackRegistry
from app.parts.providers.chat import ChatProvider
from app.parts.providers.memory import MemoryProvider, SqliteMemoryProvider
from app.parts.providers.tools import ToolProvider
from app.parts.tools_registry import ToolRegistry
from app.providers.chat import HTTPChatProvider, require_real_config
from app.providers.tools import RealToolProvider
from app.providers.usage import UsageMeter


@dataclass(frozen=True)
class ModeBundle:
    """一次运行的外部能力集合。"""

    chat: ChatProvider
    tools: ToolProvider
    memory: MemoryProvider
    packs: PackRegistry
    clock: Clock
    budget: MockBudget
    faults: FaultBoard
    mock: bool
    # D166：token/成本累计器；Mock 用它记 0，real 由 provider 逐次累加、runner 终态取用
    usage: UsageMeter


def build_mode_bundle(
    *,
    mode: RunMode,
    settings: Settings,
    tool_registry: ToolRegistry,
    scenario_hash: str,
    input_hash: str,
    tool_allowlist: list[str],
    mock_script: MockScript | Mapping[str, Any] | None,
    max_tool_calls: int,
    started_at: datetime,
    packs: Mapping[str, Any] | None = None,
    budget: RunBudget | None = None,
) -> ModeBundle:
    """输出：ModeBundle；异常：`mode="real"` 且缺配置时抛 ``RealConfigMissingError``（D164）。"""
    script = (
        mock_script
        if isinstance(mock_script, MockScript) or mock_script is None
        else MockScript.model_validate(dict(mock_script))
    )
    counter = MockBudget(max_tool_calls=max_tool_calls)
    faults = FaultBoard(script, mock=mode == "mock")
    packs_registry = PackRegistry(list((packs or {}).values()))

    if mode == "mock":
        if budget is not None:
            # D166：预算在 Mock 下不生效，但必须留痕——"这次没花钱"不等于"预算被尊重了"
            faults.add_notice(
                f"Mock 模式不产生 token 成本，run 预算被忽略：{ _budget_text(budget) }"
            )
        return ModeBundle(
            chat=MockChatProvider(
                scenario_hash=scenario_hash,
                input_hash=input_hash,
                tools=tool_registry,
                budget=counter,
                tool_allowlist=tool_allowlist,
                mock_script=script,
                faults=faults,
            ),
            tools=FixtureToolProvider(
                tools=tool_registry, budget=counter, mode="mock", faults=faults
            ),
            memory=SqliteMemoryProvider(settings.data_dir / "memory.sqlite"),
            # D154：包体（含 schema 本体）随 bundle 进 Runtime，四个构造点都不用各传一份
            packs=packs_registry,
            clock=FrozenClock(started_at),
            budget=counter,
            faults=faults,
            mock=True,
            usage=UsageMeter(),
        )

    # real：先验配置再装配，缺项当场拒绝（不留下"半装配"的运行）
    require_real_config(settings)
    usage = UsageMeter()
    return ModeBundle(
        chat=HTTPChatProvider(
            settings=settings,
            tools=tool_registry,
            usage=usage,
            tool_allowlist=tool_allowlist,
            budget=budget,
        ),
        tools=RealToolProvider(tools=tool_registry, budget=counter),
        memory=SqliteMemoryProvider(settings.data_dir / "memory.sqlite"),
        packs=packs_registry,
        # D163：real 的时间是真墙钟，事件 ts 与 duration 都可信
        clock=SystemClock(),
        budget=counter,
        faults=faults,
        mock=False,
        usage=usage,
    )


def _budget_text(budget: RunBudget) -> str:
    parts = [f"{name}={value}" for name, value in budget.model_dump().items() if value is not None]
    return "、".join(parts) if parts else "（空预算）"


__all__ = ["ModeBundle", "build_mode_bundle"]
