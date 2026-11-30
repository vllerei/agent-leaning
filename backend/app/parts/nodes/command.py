"""`command` 零件：在工作区执行命令 / CLI（Claude Code、Codex、测试命令）。

它是可视化工作流的执行基元：命令模板 + 工作目录 + 超时，输出 stdout/stderr/
exit_code/ok。真正的权限审批、沙箱和工作区挂载由宿主层负责；零件本身不读密钥。
"""

from __future__ import annotations

import asyncio
import os
import shlex
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.parts import ErrorPolicy, NodeFn, NodeSpec, RetryPolicy, UIProjection
from app.parts.approval import require_approval
from app.parts.runtime import Runtime
from app.parts.spec import register_node

MAX_OUTPUT = 200_000


class CommandConfig(BaseModel):
    """命令节点配置。"""

    model_config = ConfigDict(extra="forbid")

    command: str = Field(
        default='echo "{prompt}"',
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "textarea",
                "order": 10,
                "group": "command",
                "help": "命令模板；{prompt} 会被替换成当前任务。不要用 shell 管道，参数按 argv 解析",
            }
        },
    )
    cwd: str = Field(
        default=".",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 20,
                "group": "command",
                "help": "工作目录；本地默认当前目录，Docker 中通常是 /workspace",
            }
        },
    )
    write_answer: bool = Field(
        default=False,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "switch",
                "order": 25,
                "group": "output",
                "help": "把 stdout 写入 answer 通道，供最终输出节点使用",
            }
        },
    )
    timeout_s: int = Field(
        default=120,
        ge=1,
        le=3600,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 30,
                "group": "limits",
                "help": "命令超时秒数；超时会终止进程",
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
                "help": "开启后需要先有 approval=approved 才执行命令",
            }
        },
    )
    workspace_jail: bool = Field(
        default=False,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "switch",
                "order": 50,
                "group": "policy",
                "help": "开启后 cwd 必须位于 workspace_dir 内，并只传最小环境变量",
            }
        },
    )
    allowed_commands: list[str] = Field(
        default_factory=list,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "json",
                "order": 60,
                "group": "policy",
                "help": "允许的 argv[0] 列表；空表示不额外限制",
            }
        },
    )
    sandbox: Literal["none", "docker"] = Field(
        default="none",
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 70,
                "group": "policy",
                "help": "none=本机进程；docker=容器沙箱（无网络、只挂 workspace）",
            }
        },
    )
    docker_image: str = Field(
        default="python:3.11-slim",
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 80,
                "group": "policy",
                "help": "docker 沙箱镜像；需要本机已有",
            }
        },
    )
    docker_memory_mb: int = Field(
        default=256,
        ge=32,
        le=4096,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 90,
                "group": "policy",
                "help": "容器内存上限 MB",
            }
        },
    )


def _unbound_factory(config: Any, runtime: Runtime) -> Any:
    raise NotImplementedError("_unbound_factory 不应被调用")


@register_node(
    NodeSpec(
        id="command",
        version=1,
        title="命令 / CLI",
        description="执行命令模板并返回 stdout/stderr/exit_code；用于 Claude/Codex、测试、脚本",
        inputs={"task": "string"},
        outputs={
            "stdout": "string",
            "stderr": "string",
            "exit_code": "number",
            "ok": "boolean",
            "answer": "string",
            "pending_action": "object",
        },
        optional_inputs={},
        config_model=CommandConfig,
        capabilities=frozenset({"shell", "command"}),
        emits=(
            UIProjection(event="log", fields=(), mode="append"),
            UIProjection(
                event="node_end",
                fields=(
                    "stdout",
                    "stderr",
                    "exit_code",
                    "ok",
                    "answer",
                    "pending_action",
                ),
                mode="replace",
            ),
        ),
        side_effects=frozenset({"shell"}),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=1, backoff_ms=0),
        factory=_unbound_factory,
    )
)
def make_command(config: CommandConfig, runtime: Runtime) -> NodeFn:
    """实例化命令节点；不经过 shell，避免管道/重定向/注入。"""

    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        require_approval(state, config.requires_approval, f"命令 {config.command}", runtime=runtime)
        task = str(state.get("task") or "") if isinstance(state, Mapping) else ""
        try:
            argv = [
                part.replace("{prompt}", task)
                for part in shlex.split(config.command, posix=os.name != "nt")
            ]
        except ValueError as exc:
            raise ValueError(f"命令模板无法解析：{exc}") from exc
        if not argv:
            raise ValueError("命令模板为空")
        if config.allowed_commands and os.path.basename(argv[0]) not in set(
            config.allowed_commands
        ):
            raise ValueError(f"命令不在 allowlist：{os.path.basename(argv[0])}")
        cwd = os.path.expanduser(config.cwd or ".")
        if config.workspace_jail:
            root = runtime.settings.workspace_dir.resolve()
            root.mkdir(parents=True, exist_ok=True)
            target = (root / cwd).resolve() if not os.path.isabs(cwd) else Path(cwd).resolve()
            if target != root and root not in target.parents:
                raise ValueError(f"命令 cwd 逃逸 workspace：{cwd}")
            cwd = str(target)
        if config.sandbox != "docker" and not os.path.isdir(cwd):
            raise ValueError(f"工作目录不存在：{cwd}")
        env = None
        process_cwd: str | None = cwd
        if config.sandbox == "docker":
            root = runtime.settings.workspace_dir.resolve()
            root.mkdir(parents=True, exist_ok=True)
            relative = "." if config.cwd in ("", ".") else config.cwd
            target = (
                (root / relative).resolve()
                if not os.path.isabs(relative)
                else Path(relative).resolve()
            )
            if target != root and root not in target.parents:
                raise ValueError(f"容器 cwd 逃逸 workspace：{config.cwd}")
            container_cwd = (
                "/workspace"
                if target == root
                else f"/workspace/{target.relative_to(root).as_posix()}"
            )
            argv = [
                "docker", "run", "--rm",
                "--network", "none",
                "--memory", f"{config.docker_memory_mb}m",
                "--cpus", "1",
                "--pids-limit", "128",
                "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges",
                "-v", f"{root}:/workspace",
                "-w", container_cwd,
                config.docker_image,
                *argv,
            ]
            process_cwd = None
        elif config.workspace_jail:
            keep = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT"}
            env = {key: value for key, value in os.environ.items() if key in keep}
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=process_cwd,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        timed_out = False
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=config.timeout_s)
        except TimeoutError:
            timed_out = True
            proc.kill()
            out_b, err_b = await proc.communicate()
        except asyncio.CancelledError:
            proc.kill()
            await proc.wait()
            raise
        stdout = out_b.decode("utf-8", "replace")[:MAX_OUTPUT]
        stderr = err_b.decode("utf-8", "replace")[:MAX_OUTPUT]
        code = -1 if timed_out else int(proc.returncode or 0)
        if timed_out:
            stderr = (stderr + f"\n命令超时 {config.timeout_s}s，已终止进程").strip()
        runtime.events.publish(
            "log",
            status="warning" if code != 0 else None,
            payload={
                "level": "warning" if code != 0 else "info",
                "message": f"命令退出码 {code}",
                "command": argv,
                "cwd": cwd,
            },
        )
        update: dict[str, Any] = {
            "stdout": stdout,
            "stderr": stderr,
            "exit_code": code,
            "ok": code == 0,
        }
        if config.write_answer:
            update["answer"] = stdout
            update["pending_action"] = {
                "action": "final",
                "tool": None,
                "args": {},
                "text": stdout,
            }
        return update

    return node_fn


__all__ = ["CommandConfig", "make_command"]
