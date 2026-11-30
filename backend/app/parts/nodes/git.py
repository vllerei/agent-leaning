"""Git 节点：status / diff / add / commit / init，限制在 workspace 内。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.parts import ErrorPolicy, NodeFn, NodeSpec, RetryPolicy, UIProjection
from app.parts.approval import is_smoke, require_approval
from app.parts.nodes.file import _jail
from app.parts.runtime import Runtime
from app.parts.spec import register_node

SPECS: list[NodeSpec] = []
MAX_OUTPUT = 100_000


class GitConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["status", "diff", "add", "commit", "init"] = Field(
        default="status",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 10,
                "group": "basic",
                "help": "status / diff / add / commit / init",
            }
        },
    )
    repo: str = Field(
        default=".",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 20,
                "group": "basic",
                "help": "相对 workspace 的仓库目录",
            }
        },
    )
    message: str = Field(
        default="agent: update",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 30,
                "group": "basic",
                "help": "commit message",
            }
        },
    )
    requires_approval: bool = Field(
        default=True,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "switch",
                "order": 40,
                "group": "policy",
                "help": "commit 前需要 approval=approved",
            }
        },
    )


def _unbound_factory(config: Any, runtime: Runtime) -> Any:
    raise NotImplementedError("_unbound_factory 不应被调用")


async def _git(repo: Path, args: list[str]) -> tuple[int, str, str]:
    process = await asyncio.create_subprocess_exec(
        "git",
        "-C",
        str(repo),
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=30)
    return (
        int(process.returncode or 0),
        stdout.decode("utf-8", errors="replace")[:MAX_OUTPUT],
        stderr.decode("utf-8", errors="replace")[:MAX_OUTPUT],
    )


@register_node(
    NodeSpec(
        id="git",
        version=1,
        title="Git",
        description="在 workspace 内执行 git status/diff/add/commit/init；commit 默认需审批",
        inputs={"messages": "messages"},
        outputs={"messages": "messages"},
        optional_inputs={},
        config_model=GitConfig,
        capabilities=frozenset({"git", "read", "write"}),
        emits=(UIProjection(event="node_end", fields=("messages",), mode="append"),),
        side_effects=frozenset({"write", "shell"}),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=1, backoff_ms=0),
        factory=_unbound_factory,
    )
)
def make_git(config: GitConfig, runtime: Runtime) -> NodeFn:
    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        root = runtime.settings.workspace_dir
        root.mkdir(parents=True, exist_ok=True)
        repo = _jail(root, config.repo or ".")
        if is_smoke(runtime):
            return {
                "messages": [
                    {"role": "user", "content": f"[smoke] git {config.action} 已跳过"}
                ]
            }
        if config.action == "init":
            repo.mkdir(parents=True, exist_ok=True)
            args = ["init"]
        elif config.action == "status":
            args = ["status", "--short"]
        elif config.action == "diff":
            args = ["diff", "--stat"]
        elif config.action == "add":
            args = ["add", "-A"]
        else:
            require_approval(
                state,
                config.requires_approval,
                f"git commit {config.repo}",
                runtime=runtime,
            )
            args = ["commit", "-m", config.message]
        code, stdout, stderr = await _git(repo, args)
        text = stdout.strip() or stderr.strip() or "(无输出)"
        if code != 0:
            raise ValueError(f"git {config.action} 失败（exit {code}）：{text}")
        return {"messages": [{"role": "user", "content": f"git {config.action}：\n{text}"}]}

    return node_fn


__all__ = ["GitConfig", "make_git"]
