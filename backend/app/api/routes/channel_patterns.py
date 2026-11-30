"""Channel Pattern 目录端点（M4）。

前端用它做“新建 Agent 时选状态模式”和“给现有图补通道”；不执行任何写入。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.contracts.api import ChannelPatternList, ChannelPatternSummary
from app.parts.channel_patterns import list_patterns

router = APIRouter(tags=["channel-patterns"])


@router.get("/channel-patterns", response_model=ChannelPatternList)
def read_channel_patterns() -> ChannelPatternList:
    """输出：内置状态通道模式目录。"""
    return ChannelPatternList(
        patterns=[
            ChannelPatternSummary(
                id=pattern.id,
                label=pattern.label,
                description=pattern.description,
                channels=pattern.channels,
                recommended_inputs=pattern.recommended_inputs,
                recommended_outputs=pattern.recommended_outputs,
            )
            for pattern in list_patterns()
        ]
    )
