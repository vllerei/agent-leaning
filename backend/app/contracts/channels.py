"""标准扩展通道与 ReAct 输出 schema（Q1 D23 / §5.9）。

编译器不自动注入：图必须显式声明所需通道，模板生成器负责写入。
"""

from __future__ import annotations

from typing import Any

from app.contracts.graph_document import ChannelSpec

STANDARD_CHANNELS: dict[str, ChannelSpec] = {
    "pending_action": ChannelSpec(type="object", reducer="replace", scope="run", public=True),
    "tool_results": ChannelSpec(
        type="list", reducer="append", scope="run", public=True, default=[]
    ),
    "answer": ChannelSpec(type="string", reducer="last_non_none", scope="run", public=True),
    "approval": ChannelSpec(type="object", reducer="replace", scope="run", public=False),
    "answer_check": ChannelSpec(type="object", reducer="replace", scope="run", public=True),
    "memory_refs": ChannelSpec(
        type="list", reducer="append", scope="run", public=False, default=[]
    ),
    "budget": ChannelSpec(type="object", reducer="merge", scope="run", public=True, default={}),
}

REACT_STEP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["action"],
    "properties": {
        "thought": {"type": ["string", "null"]},
        "action": {"enum": ["tool", "final"]},
        "tool": {"type": ["string", "null"]},
        "args": {"type": "object"},
        "text": {"type": ["string", "null"]},
    },
}

IMPLICIT_PRODUCERS: dict[str, str] = {"budget": "compiler:loop"}
