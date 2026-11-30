"""文件节点：在 workspace_dir 内读/写/列目录；路径逃逸直接拒绝。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.parts import ErrorPolicy, NodeFn, NodeSpec, RetryPolicy, UIProjection
from app.parts.approval import is_smoke, require_approval
from app.parts.runtime import Runtime
from app.parts.spec import register_node

SPECS: list[NodeSpec] = []
MAX_READ = 200_000


class FileConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["read", "write", "list"] = Field(
        default="read",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 10,
                "group": "basic",
                "help": "read / write / list",
            }
        },
    )
    path: str = Field(
        default=".",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 20,
                "group": "basic",
                "help": "相对 workspace_dir 的路径",
            }
        },
    )
    content: str = Field(
        default="",
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "textarea",
                "order": 30,
                "group": "basic",
                "help": "写入内容；留空写 answer/task",
            }
        },
    )
    requires_approval: bool = Field(
        default=False,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "switch",
                "order": 40,
                "group": "policy",
                "help": "写入前需要 approval=approved",
            }
        },
    )


def _unbound_factory(config: Any, runtime: Runtime) -> Any:
    raise NotImplementedError("_unbound_factory 不应被调用")


def _jail(root: Path, relative: str) -> Path:
    base = root.resolve()
    target = (base / relative).resolve()
    if target != base and base not in target.parents:
        raise ValueError(f"路径逃逸 workspace：{relative}")
    return target


@register_node(
    NodeSpec(
        id="file",
        version=1,
        title="文件",
        description="在 workspace_dir 内读/写/列文件；路径不能逃逸",
        inputs={"messages": "messages"},
        outputs={"messages": "messages"},
        optional_inputs={"answer": "string"},
        config_model=FileConfig,
        capabilities=frozenset({"file", "read", "write"}),
        emits=(UIProjection(event="node_end", fields=("messages",), mode="append"),),
        side_effects=frozenset({"write"}),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=1, backoff_ms=0),
        factory=_unbound_factory,
    )
)
def make_file(config: FileConfig, runtime: Runtime) -> NodeFn:
    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        root = runtime.settings.workspace_dir
        root.mkdir(parents=True, exist_ok=True)
        target = _jail(root, config.path or ".")
        if config.mode == "list":
            if not target.exists() or not target.is_dir():
                raise ValueError(f"目录不存在：{config.path}")
            names = sorted(item.name + ("/" if item.is_dir() else "") for item in target.iterdir())
            text = "\n".join(names[:500])
        elif config.mode == "read":
            if not target.exists() or not target.is_file():
                raise ValueError(f"文件不存在：{config.path}")
            text = target.read_text(encoding="utf-8", errors="replace")[:MAX_READ]
        else:
            require_approval(
                state,
                config.requires_approval,
                f"写文件 {config.path}",
                runtime=runtime,
            )
            if is_smoke(runtime):
                return {"messages": [{"role": "user", "content": "[smoke] 文件写入已跳过"}]}
            content = config.content or str(state.get("answer") or state.get("task") or "")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            text = f"已写入 {config.path}（{len(content)} 字）"
        return {
            "messages": [
                {
                    "role": "user",
                    "content": f"文件 {config.mode} {config.path}：\n{text}",
                }
            ]
        }

    return node_fn


__all__ = ["FileConfig", "make_file"]
