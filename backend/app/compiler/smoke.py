"""L5 冒烟（Q9 §2，S9）：坏图在 compile 之后、真实运行之前被拦住。

`validate` 不产生运行副作用，所以 L5 不进 validate；它挂在 `compile(smoke=True)` 上，
入口是 `POST /api/graphs/{graph_id}/smoke`。冒烟用 Mock 装配 + FrozenClock + 内存
memory provider 跑一遍**样例输入**，trace 写到临时目录后删除：冒烟不是运行，
不该污染 `data/traces/`，也不写 runs/DB 记录。
"""

from __future__ import annotations

import asyncio
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.compiler.document import input_hash, scenario_hash
from app.contracts.diagnostics import Diagnostic, DiagnosticCode
from app.contracts.graph_document import GraphDocument
from app.core.clock import utc_now
from app.core.config import Settings
from app.parts.registry import Registry
from app.parts.runtime import Runtime
from app.parts.tools_registry import ToolRegistry

SMOKE_TASK = "冒烟样例"
SMOKE_TIMEOUT_S = 5.0


@dataclass(frozen=True)
class SmokeOutcome:
    """一次冒烟的结论；`ok=false` 时 `diagnostics` 至少含一条 SMOKE_FAILED。"""

    ok: bool
    diagnostics: tuple[Diagnostic, ...]
    event_count: int

    @property
    def message(self) -> str:
        return self.diagnostics[0].message if self.diagnostics else ""


def sample_input(doc: GraphDocument) -> dict[str, Any]:
    """输出：冒烟用的最小运行输入（只喂图外通道，其余靠 default）。"""
    return {"task": SMOKE_TASK} if "task" in doc.state.channels else {}


def smoke_test(
    doc: GraphDocument,
    *,
    registry: Registry,
    tool_registry: ToolRegistry,
    timeout_s: float = SMOKE_TIMEOUT_S,
) -> SmokeOutcome:
    """同步入口（测试与非事件循环调用方用）；异常：不抛。"""
    return asyncio.run(
        smoke_async(doc, registry=registry, tool_registry=tool_registry, timeout_s=timeout_s)
    )


async def _smoke_subagent(graph_id: str, task: str, mode: Any, depth: int) -> dict[str, Any]:
    """L5 只验证拓扑，不真的去跑子图；返回占位，避免冒烟产生副作用。"""
    return {
        "answer": f"[smoke] 子 Agent {graph_id} 未执行",
        "run_id": "run_smoke",
        "status": "completed",
        "graph_id": graph_id,
    }


async def smoke_async(
    doc: GraphDocument,
    *,
    registry: Registry,
    tool_registry: ToolRegistry,
    timeout_s: float = SMOKE_TIMEOUT_S,
    pack_loader: Any = None,
) -> SmokeOutcome:
    """输出：``SmokeOutcome``；异常：不抛——一切失败折算成 SMOKE_FAILED 诊断。

    `pack_loader` 与真实运行同源（D130）：不给的话挂包图在冒烟阶段就被判"包引用无法解析"，
    L5 会把合法图拦在门外。
    """
    from app.compiler.compiler import Compiler
    from app.runtime.checkpoints import async_saver_for, close_async_saver
    from app.runtime.event_bus import EventBus
    from app.runtime.modes import build_mode_bundle
    from app.runtime.runner import initial_state  # 与真实运行同一份 run reset 口径（D36）

    base = Path(tempfile.mkdtemp(prefix="smoke-"))
    settings = Settings(data_dir=base / "data", db_path=base / "data" / "index.sqlite")
    try:
        compiler = Compiler(registry, tool_registry=tool_registry, pack_loader=pack_loader)
        errors = [item for item in compiler.validate(doc, level="full") if item.level == "error"]
        if errors:
            codes = ", ".join(sorted({item.code.value for item in errors}))
            return _failed(
                f"冒烟未执行：L0–L4 已有 error 级诊断（{codes}）",
                hint="先修掉问题面板里的错误",
            )

        sample = sample_input(doc)
        bundle = build_mode_bundle(
            mode="mock",
            settings=settings,
            tool_registry=tool_registry,
            scenario_hash=scenario_hash(input=sample, mock_script=None, scenario_id=None),
            input_hash=input_hash(sample),
            tool_allowlist=_allowlist(doc),
            mock_script=None,
            max_tool_calls=doc.limits.max_tool_calls,
            started_at=utc_now(),
            # D154：冒烟也要能看到包里的 schema 本体，否则审批节点在 L5 就说解析不到
            packs=compiler.packs_for(doc),
        )
        bus = EventBus(
            run_id="run_smoke", mode="mock", clock=bundle.clock, traces_dir=settings.traces_dir
        )
        runtime = Runtime(
            settings=settings,
            clock=bundle.clock,
            chat=bundle.chat,
            tools=bundle.tools,
            memory=bundle.memory,
            packs=bundle.packs,
            events=bus,
            mode="mock",
            run_id="run_smoke",
            limits=doc.limits,
            config_hash="0" * 64,
            subagent=_smoke_subagent,
        )
        bus.publish(
            "run_start",
            payload={"mode": "mock", "graph_id": doc.graph_id, "revision": doc.revision,
                     "input_preview": str(sample.get("task", sample))},
        )
        try:
            # S12：冒烟也得带 checkpointer，否则带 human 的图一 interrupt 就直接报错
            graph = compiler.compile(
                doc, runtime=runtime, checkpointer=await async_saver_for(settings.data_dir)
            )
            result = await asyncio.wait_for(
                graph.ainvoke(
                    initial_state(doc, sample),
                    config={
                        "configurable": {"thread_id": "run_smoke"},
                        "recursion_limit": max(25, doc.limits.max_steps * 2 + 10),
                    },
                ),
                timeout=timeout_s,
            )
        except TimeoutError:
            return _failed(f"冒烟超过 {timeout_s}s 未收口：图里可能有阻塞或无界循环")
        except Exception as exc:  # noqa: BLE001 - 装配/运行失败正是冒烟要拦的
            return _failed(f"冒烟失败：{type(exc).__name__}: {exc}")
        finally:
            bus.close()
            await close_async_saver(settings.data_dir)

        events = bus.trace_events()
        node_errors = [item for item in events if item.event == "node_error"]
        if node_errors:
            first = node_errors[0]
            return _failed(
                "冒烟出现 node_error："
                f"{first.payload.get('error_code')} {first.payload.get('message')}"
            )
        bus.publish(
            "run_end",
            status="completed",
            payload={"status": "completed", "duration_ms": None, "warning_count": 0},
        )
        events = bus.trace_events()
        run_end = next((item for item in reversed(events) if item.event == "run_end"), None)
        status = (run_end.payload.get("status") if run_end else None) or "unknown"
        if status != "completed":
            return _failed(f"冒烟终态不是 completed：{status}")
        if not isinstance(result, dict):
            return _failed(f"冒烟终态不可序列化：{type(result).__name__}")
        return SmokeOutcome(ok=True, diagnostics=(), event_count=len(events))
    except Exception as exc:  # noqa: BLE001 - 冒烟执行器本身出错也不能抛给调用方
        return _failed(f"冒烟执行器异常：{type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _allowlist(doc: GraphDocument) -> list[str]:
    names: set[str] = set()
    for node in doc.nodes:
        if node.part == "tool_executor":
            names.update(str(item) for item in (node.config or {}).get("tool_allowlist") or [])
    return sorted(names)


def _failed(message: str, *, hint: str = "修好图再冒烟（Q9 §2 L5）") -> SmokeOutcome:
    return SmokeOutcome(
        ok=False,
        diagnostics=(
            Diagnostic(
                code=DiagnosticCode.SMOKE_FAILED,
                level="error",
                message=message,
                field="smoke",
                hint=hint,
            ),
        ),
        event_count=0,
    )


__all__ = [
    "SMOKE_TASK",
    "SMOKE_TIMEOUT_S",
    "SmokeOutcome",
    "sample_input",
    "smoke_async",
    "smoke_test",
]
