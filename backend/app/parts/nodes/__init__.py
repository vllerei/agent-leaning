"""内置节点包（Q1 D26 / Q3 §3.5 / Q4 §5.4）。

子模块通过 `@register_node` 把自己的 spec 追加进**本模块的** `SPECS`；本 `__init__`
按 `MODULES` 清单汇总，供 `Registry.load_builtins()` replay 到具体实例。
`MODULES` 必须与目录下的实际模块一致，由 `test_part_manifest.py` 守住。
"""

from __future__ import annotations

from app.contracts.parts import NodeSpec
from app.parts.nodes import (
    agent,
    agent_team,
    browser,
    command,
    file,
    git,
    goal_loop,
    guard,
    human,
    mcp_tool,
    memory,
    model,
    skill,
    subagent,
    terminal,
    tool_executor,
)

MODULES: tuple[str, ...] = (
    "agent",
    "agent_team",
    "browser",
    "command",
    "file",
    "git",
    "goal_loop",
    "guard",
    "human",
    "mcp_tool",
    "memory",
    "model",
    "skill",
    "subagent",
    "tool_executor",
    "terminal",
)

SPECS: list[NodeSpec] = [
    *agent.SPECS,  # type: ignore[attr-defined]
    *agent_team.SPECS,
    *browser.SPECS,
    *command.SPECS,  # type: ignore[attr-defined]
    *file.SPECS,
    *git.SPECS,
    *goal_loop.SPECS,
    *guard.SPECS,
    *human.SPECS,
    *mcp_tool.SPECS,
    *memory.SPECS,
    *model.SPECS,
    *skill.SPECS,
    *subagent.SPECS,
    *tool_executor.SPECS,
    *terminal.SPECS,
]
