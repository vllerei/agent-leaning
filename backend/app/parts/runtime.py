"""Runtime 依赖容器（backend-spec §6.2）。

节点只能通过 Runtime 访问外部能力；节点内禁止读环境变量、直连数据库。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from app.contracts.graph_document import RunLimits
from app.contracts.runs import RunMode
from app.core.clock import Clock
from app.core.config import Settings
from app.packs.registry import PackRegistry
from app.parts.providers.chat import ChatProvider
from app.parts.providers.memory import MemoryProvider
from app.parts.providers.tools import ToolProvider
from app.runtime.events import EventSink


@dataclass
class Runtime:
    """一次运行注入给零件的依赖集合。"""

    settings: Settings
    clock: Clock
    chat: ChatProvider
    tools: ToolProvider
    memory: MemoryProvider
    packs: PackRegistry
    events: EventSink
    mode: RunMode
    run_id: str
    limits: RunLimits
    config_hash: str
    # Q8 D94：当前节点输入 state 的只读视图，由节点包装器每次调用前刷新。
    # `ChatProvider.complete` 签名冻结（Q1 §6.4），Mock 策略要读 budget 只能走这里。
    state_snapshot: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    # D167：故障板。包装器在**每次进入节点时**问一次"这次唤醒被注入了吗"，
    # 注入的错误因此走既有的 error_policy / RetryPolicy，而不是绕过它们。
    faults: Any | None = None
    # Subagent：Runner 注入的子图执行入口；smoke / 单测可为 None。
    subagent: Any | None = None
    subgraph_depth: int = 0
    # 节点级 hooks：由 Runner 注入异步回调 (event, node_id, status)。
    node_hook: Any | None = None
    # 当前图摘要；模型节点问“解释这张图”时需要它。
    graph_summary: str = ""

    @property
    def pack_rules(self) -> Mapping[str, Any]:
        """已装包里的规则 + 内置规则；同名时包内规则覆盖内置。"""
        from app.parts.rule_library import builtin_rules

        merged = builtin_rules()
        for pack in self.packs.list():
            merged.update(pack.rules)
        return merged

    @property
    def pack_schemas(self) -> Mapping[str, Any]:
        """已装包里的 schema **本体**（键 `<slug>.<name>`，D154）。

        刻意从 `self.packs` 现取而不是让每个构造点各传一份：Runtime 的构造点有四处
        （runner / 冒烟 / 导出 / 复现），传漏一处的表现是"审批节点说解析不到 schema"，
        而那四处其实都有包。属性化之后想漏都漏不掉。
        """
        from app.contracts.schemas import pack_schema_bodies

        return pack_schema_bodies({pack.slug: pack for pack in self.packs.list()})
