"""Runner：启动一次运行、事件流、回放、取消（Q1 §8.1 / Q6 §4.4/§4.6）。

职责边界：
- **run reset 恰好一次**（D36）：初始 state = `{通道 default}` ∪ `{input}`，节点包装器不重置；
- seq / span_id / ts 由 EventBus 分配，Runner 不自己编号；
- 一个 graph 同时只允许一个 running run（Q1 §9.1 / D32）；
- trace 与 `meta.json` 在终态写；`snapshot_identity` 只在终态调用（D42）；
- `mode="real"` 由 modes 显式拒绝，绝不静默退回 Mock（Q1 §10.6 安全底线）。
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi.concurrency import run_in_threadpool

from app.compiler.assembler import RunFailedError
from app.compiler.compiler import CompileError, Compiler
from app.compiler.document import (
    input_hash as compute_input_hash,
)
from app.compiler.document import (
    scenario_hash as compute_scenario_hash,
)
from app.contracts.api import RunBudget
from app.contracts.errors import RunErrorCode
from app.contracts.events import RunEvent
from app.contracts.graph_document import GraphDocument
from app.contracts.mocks import MockScript
from app.contracts.runs import RunMode, RunRecord
from app.contracts.schemas import (
    is_unresolved,
    pack_schema_bodies,
    resolve_schema,
    unresolved_message,
    validate_instance,
)
from app.core.clock import SystemClock
from app.core.config import Settings
from app.core.ids import new_run_id
from app.parts.policies.limits import LoopLimitExceeded, StepLimitExceeded
from app.parts.runtime import Runtime
from app.parts.tools_registry import ToolRegistry
from app.providers.chat import require_real_config
from app.providers.usage import BudgetExceededError
from app.runtime.checkpoints import async_saver_for, drop_thread, has_thread
from app.runtime.event_bus import EventBus
from app.runtime.graph_summary import summarize_document
from app.runtime.modes import ModeBundle, build_mode_bundle
from app.runtime.snapshots import GraphSignature, compare, write_meta
from app.runtime.trace import read_events, trace_path
from app.storage.repositories.runs import finish_run, insert_run

logger = logging.getLogger("app.runtime.runner")

ACTIVE_STATUSES: tuple[str, ...] = ("running", "awaiting_input")


class RunnerError(RuntimeError):
    """run 不存在、已终态等编排层拒绝。"""


class RunNotResumableError(RunnerError):
    """当前进程没有这条 run 的可恢复现场：已终态、进程重启过，或 checkpoint 已回收。"""


class IncompatibleSnapshotError(RunnerError):
    """快照与当前图不一致（config_hash / state_schema_hash / mode），resume 拒绝（Q11 §2.1）。"""


class ResumePayloadError(RunnerError):
    """审批回执不符合 resume_schema；抛出时 run 仍停在 awaiting_input（API 映射 422）。"""

    def __init__(self, message: str, *, errors: list[str]) -> None:
        super().__init__(message)
        self.errors = errors


class GraphAlreadyRunningError(RunnerError):
    """同一 graph 已有运行中的 run（API 映射 409 `RUN_IN_PROGRESS`）。"""


@dataclass
class RunHandle:
    """一次运行的进程内句柄。"""

    record: RunRecord
    bus: EventBus
    document: GraphDocument
    task: asyncio.Task[Any] | None = None
    graph: Any | None = None
    final_state: dict[str, Any] | None = None
    # S12：停在 human 节点时记在这里（含 resume schema 本体），resume 或 cancel 才清。
    interrupt: dict[str, Any] | None = None
    interrupt_count: int = 0
    # D154：该图挂的包里 schema 本体（`<slug>.<name>` → 本体），暂停时解析 resume schema 用
    pack_schemas: dict[str, Any] = field(default_factory=dict)
    # Q15：模式装配留在句柄上——终态要报 real 的用量（D163），resume 要武装注入（D167）
    bundle: ModeBundle | None = None
    finished: asyncio.Event = field(default_factory=asyncio.Event)

    async def wait(self) -> RunRecord:
        """输出：终态后的 RunRecord。"""
        await self.finished.wait()
        return self.record


def _resume_command(payload: dict[str, Any]) -> Any:
    """LangGraph 的唤醒输入；延迟导入，不让 runner 模块加载期依赖 langgraph。"""
    from langgraph.types import Command

    return Command(resume=payload)


def _pending_from_snapshot(snapshot: Any) -> dict[str, Any] | None:
    """输出：等待中的 ``{node_id, payload}``；图没停在 human 节点时 None。

    判据是快照的 `next` 非空 + task 上挂着 interrupt，不去猜异常文本（Q11 §2.1）。
    """
    if not getattr(snapshot, "next", ()):
        return None
    for task in getattr(snapshot, "tasks", ()) or ():
        for item in getattr(task, "interrupts", ()) or ():
            value = getattr(item, "value", None)
            if isinstance(value, dict):
                return {"node_id": str(getattr(task, "name", "") or ""), "payload": dict(value)}
    return {"node_id": "", "payload": {}}


def _write_interrupt_state(
    connection: Any,
    write_lock: Any,
    *,
    run_id: str,
    status: str,
    interrupt: dict[str, Any] | None,
) -> None:
    """awaiting_input / pending_interrupt 落库；resume 或 cancel 后清空（D37）。

    状态与存档一条 UPDATE 写完：中间崩了不该出现"行还在 running 却停在 human"。
    """
    raw = (
        None
        if interrupt is None
        else json.dumps(interrupt, sort_keys=True, ensure_ascii=False)
    )
    with write_lock:
        with connection:
            connection.execute(
                "UPDATE runs SET status = ?, pending_interrupt = ?, updated_at = ?"
                " WHERE run_id = ?",
                (status, raw, SystemClock().now().isoformat(), run_id),
            )


def collect_tool_allowlist(doc: GraphDocument) -> list[str]:
    """汇总图里所有 `tool_executor` 节点的 allowlist。

    D75 的可用工具交集需要 allowlist，而 `ChatProvider.complete` 的签名（Q1 §6.4）
    拿不到图上下文，所以在装配 provider 时由 Runner 传入。
    """
    names: set[str] = set()
    for instance in doc.nodes:
        if instance.part == "tool_executor":
            names.update(str(item) for item in instance.config.get("tool_allowlist") or [])
    return sorted(names)


def initial_state(doc: GraphDocument, input: Mapping[str, Any]) -> dict[str, Any]:
    """输出：D36 的初始 state（所有通道先取 default，再用 input 覆盖）。"""
    state: dict[str, Any] = {
        name: channel.default
        for name, channel in doc.state.channels.items()
        if channel.default is not None
    }
    state.update(dict(input))
    return state


class Runner:
    """单进程内的运行编排器；一个实例服务整个应用生命周期。"""

    def __init__(
        self,
        *,
        settings: Settings,
        registry: Any,
        tool_registry: ToolRegistry,
        connection: Any,
        write_lock: Any,
        pack_loader: Any = None,
        graph_loader: Any = None,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.tool_registry = tool_registry
        self.connection = connection
        self.write_lock = write_lock
        self.graph_loader = graph_loader
        # D130：校验要能解析挂上去的包，编译器需要一个读已装包的入口
        self.compiler = Compiler(registry, tool_registry=tool_registry, pack_loader=pack_loader)
        self._handles: dict[str, RunHandle] = {}
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ 查询
    def handle(self, run_id: str) -> RunHandle | None:
        """输出：进程内 run 句柄（终态后仍保留，供 SSE 补发与回放）。"""
        return self._handles.get(run_id)

    def active_run_id(self, graph_id: str) -> str | None:
        """输出：该 graph 当前 running/awaiting_input 的 run_id，没有则 None。"""
        for handle in self._handles.values():
            if handle.record.graph_id == graph_id and handle.record.status in ACTIVE_STATUSES:
                return handle.record.run_id
        return None

    def unfinished_run_ids(self) -> list[str]:
        """输出：仍在进行的 run id 列表（关闭时逐个取消，Q1 §12.3）。"""
        return [
            handle.record.run_id
            for handle in self._handles.values()
            if not handle.finished.is_set()
        ]

    # ------------------------------------------------------------------ 启动
    async def start(
        self,
        *,
        doc: GraphDocument,
        mode: RunMode,
        input: dict[str, Any],
        scenario_id: str | None = None,
        mock_script: MockScript | Mapping[str, Any] | None = None,
        budget: RunBudget | None = None,
        subgraph_depth: int = 0,
    ) -> RunRecord:
        """启动一次运行并立刻返回 `running` 记录。

        异常：L0 未过抛 ``CompileError``（400）；同 graph 已有运行抛
        ``GraphAlreadyRunningError``（409）；real 缺配置抛 ``RealConfigMissingError``（422，
        点名缺哪几项，绝不静默退回 Mock）。
        """
        async with self._lock:
            existing = self.active_run_id(doc.graph_id)
            if existing is not None:
                raise GraphAlreadyRunningError(
                    f"graph {doc.graph_id} 已有运行中的 run：{existing}"
                )

            if mode == "real":
                # D164：缺配置就在**写 run 记录之前**拒绝。晚一步检查的表现是一条永远停在
                # running 的记录（还是 real 的），而这次运行其实一秒都没跑过。
                require_real_config(self.settings)

            build = self.compiler.blueprint(doc)
            run_id = new_run_id()
            scenario = compute_scenario_hash(
                input=input,
                mock_script=_script_payload(mock_script),
                scenario_id=scenario_id,
            )
            started_at = SystemClock().now()
            record = RunRecord(
                run_id=run_id,
                graph_id=doc.graph_id,
                revision=doc.revision,
                config_hash=build.config_hash,
                state_schema_hash=build.state_schema_hash,
                parts_versions=build.parts_versions,
                mode=mode,
                scenario_hash=scenario,
                trace_hash=None,
                status="running",
                pinned=False,
                created_at=started_at,
                updated_at=started_at,
            )
            await run_in_threadpool(insert_run, self.connection, self.write_lock, record)

            bundle = build_mode_bundle(
                mode=mode,
                settings=self.settings,
                tool_registry=self.tool_registry,
                scenario_hash=scenario,
                input_hash=compute_input_hash(input),
                tool_allowlist=collect_tool_allowlist(doc),
                mock_script=mock_script,
                max_tool_calls=doc.limits.max_tool_calls,
                started_at=started_at,
                packs=self.compiler.packs_for(doc),
                budget=budget,
            )
            bus = EventBus(
                run_id=run_id,
                mode=mode,
                clock=bundle.clock,
                traces_dir=self.settings.traces_dir,
            )
            # D102：被忽略的故障（slow/resume 待 S14、real 模式不注入）必须留痕，不静默
            for notice in bundle.faults.take_notices():
                bus.publish(
                    "log", status="warning", payload={"level": "warning", "message": notice}
                )
            # D154：包里的 schema 本体一次算好，运行期（human 零件）与暂停时（表单/校验）共用
            pack_schemas = pack_schema_bodies(self.compiler.packs_for(doc))
            runtime = Runtime(
                settings=self.settings,
                clock=bundle.clock,
                chat=bundle.chat,
                tools=bundle.tools,
                memory=bundle.memory,
                packs=bundle.packs,
                events=bus,
                mode=mode,
                run_id=run_id,
                limits=doc.limits,
                config_hash=build.config_hash,
                # D167：resume 注入的错误要在节点执行那一刻炸，包装器得能问到故障板
                faults=bundle.faults,
                subagent=self._run_subagent,
                subgraph_depth=subgraph_depth,
                graph_summary=summarize_document(doc),
            )
            # S12：checkpointer 是 interrupt 能停、能醒的前提（内存 saver 一重启就没）
            graph = self.compiler.compile(
                doc,
                runtime=runtime,
                pacing_ms=_pacing_ms(mock_script, mode=mode),
                checkpointer=await async_saver_for(self.settings.data_dir),
            )
            handle = RunHandle(
                record=record,
                bus=bus,
                document=doc,
                graph=graph,
                pack_schemas=pack_schemas,
                bundle=bundle,
            )
            runtime.node_hook = lambda event, node_id, status: self._dispatch_hooks(
                handle, event=event, status=status, node_id=node_id
            )
            self._handles[run_id] = handle
            handle.task = asyncio.create_task(
                self._execute(handle, initial=initial_state(doc, input))
            )
            return record

    async def _run_subagent(
        self, graph_id: str, task: str, mode: RunMode, depth: int
    ) -> dict[str, Any]:
        """执行一个子图并返回 `{answer, run_id, status}`；深度上限 3。"""
        if depth > 3:
            raise RunnerError("子 Agent 嵌套超过 3 层")
        if self.graph_loader is None:
            raise RunnerError("当前 Runner 没有配置 graph_loader，不能运行子 Agent")
        doc = await run_in_threadpool(self.graph_loader, graph_id)
        if doc is None:
            raise RunnerError(f"子 Agent 图不存在：{graph_id}")
        record = await self.start(
            doc=doc,
            mode=mode,
            input={"task": task},
            subgraph_depth=depth,
        )
        handle = self.handle(record.run_id)
        if handle is None:
            raise RunnerError(f"子 Agent 句柄缺失：{record.run_id}")
        try:
            result = await asyncio.wait_for(handle.wait(), timeout=120)
        except TimeoutError as exc:
            await self.cancel(record.run_id)
            raise RunnerError(f"子 Agent 超时：{graph_id}") from exc
        state = handle.final_state or {}
        return {
            "answer": str(state.get("answer") or ""),
            "run_id": result.run_id,
            "status": result.status,
            "graph_id": graph_id,
        }

    async def _execute(self, handle: RunHandle, *, initial: dict[str, Any]) -> None:
        bus = handle.bus
        doc = handle.document
        bus.publish(
            "run_start",
            payload={
                "mode": handle.record.mode,
                "graph_id": doc.graph_id,
                "revision": doc.revision,
                "input_preview": _preview(initial.get("task", initial)),
            },
        )
        await self._dispatch_hooks(handle, event="run_start", status="running")
        await self._drive(handle, graph_input=initial)

    async def _drive(self, handle: RunHandle, *, graph_input: Any) -> None:
        """跑一段图（首次 invoke 或 `Command(resume=…)`）。

        停在 human 节点时**不写终态**：trace 已落盘、SSE 保持打开，等 resume 或 cancel（Q11 §2.1）。
        """
        bus = handle.bus
        doc = handle.document
        status = "completed"
        paused = False
        try:
            assert handle.graph is not None
            paused = await self._step(handle, graph_input=graph_input)
        except asyncio.CancelledError:
            status = "cancelled"
        except CompileError as exc:
            status = "failed"
            bus.publish(
                "log",
                status="error",
                payload={"level": "error", "message": str(exc), "error_code": "COMPILE_FAILED"},
            )
        except Exception as exc:  # noqa: BLE001 - 运行期失败必须落 trace，不让异常逃逸
            status = "failed"
            logger.exception(
                "运行失败",
                extra={
                    "event": "run_failed",
                    "code": _run_error_code(exc),
                    "run_id": handle.record.run_id,
                    "graph_id": doc.graph_id,
                },
            )
            bus.publish(
                "log",
                status="error",
                payload={
                    "level": "error",
                    "message": f"{type(exc).__name__}: {exc}",
                    "error_code": _run_error_code(exc),
                },
            )
        finally:
            if not paused:
                await self._finish(handle, status=status)

    async def _step(self, handle: RunHandle, *, graph_input: Any) -> bool:
        """输出：True = 停在 human 节点等审批；False = 图跑到终态（final_state 已写）。"""
        assert handle.graph is not None
        config = {
            "configurable": {"thread_id": handle.record.run_id},
            "recursion_limit": max(25, handle.document.limits.max_steps * 2 + 10),
        }
        compiled = await handle.graph.ainvoke(graph_input, config=config)
        pending = _pending_from_snapshot(await handle.graph.aget_state(config))
        if pending is not None:
            await self._pause(handle, node_id=pending["node_id"], payload=pending["payload"])
            return True
        handle.final_state = dict(compiled)
        return False

    async def _pause(self, handle: RunHandle, *, node_id: str, payload: dict[str, Any]) -> None:
        """写 awaiting_input + pending_interrupt，trace 记 `interrupt` 事件（不记 run_end）。"""
        spec = handle.document.interrupts.get(node_id)
        schema_name = spec.resume_schema if spec is not None else "approval_decision"
        handle.interrupt_count += 1
        interrupt = {
            "interrupt_id": f"{handle.record.run_id}#{handle.interrupt_count}",
            "node_id": node_id,
            "payload": payload,
            "schema": schema_name,
            # 表单照着它生成、回执照着它校验：存档里带本体，跨请求不必重编译图
            # D154：包体 schema 现在解析得到（G11 的 fail closed 在这条路上解除）
            "schema_definition": resolve_schema(schema_name, handle.pack_schemas),
        }
        handle.interrupt = interrupt
        handle.bus.publish("interrupt", node_id=node_id, payload=interrupt)
        await run_in_threadpool(
            _write_interrupt_state,
            self.connection,
            self.write_lock,
            run_id=handle.record.run_id,
            status="awaiting_input",
            interrupt=interrupt,
        )
        handle.record = handle.record.model_copy(update={"status": "awaiting_input"})

    async def _finish(self, handle: RunHandle, *, status: str) -> None:
        bus = handle.bus
        state = handle.final_state or {}
        warnings = state.get("warnings")
        warning_count = len(warnings) if isinstance(warnings, list) else 0

        payload: dict[str, Any] = {
            "status": status,
            "duration_ms": _run_duration_ms(handle),
            "warning_count": warning_count,
        }
        usage = _usage_of(handle)
        if usage is not None:
            payload["usage"] = usage
        bus.publish("run_end", status=status, payload=payload)
        digest = bus.trace_hash()
        now = SystemClock().now()
        handle.record = handle.record.model_copy(
            update={"status": status, "trace_hash": digest, "updated_at": now}  # type: ignore[arg-type]
        )
        _write_meta(
            record=handle.record,
            runs_dir=self.settings.runs_dir,
            digest=digest,
            moment=now,
        )
        await run_in_threadpool(
            finish_run,
            self.connection,
            self.write_lock,
            run_id=handle.record.run_id,
            status=status,
            trace_hash=digest,
            updated_at=now.isoformat(),
        )
        bus.close()
        handle.finished.set()
        await self._dispatch_hooks(handle, event="run_end", status=status)

    async def _dispatch_hooks(
        self, handle: RunHandle, *, event: str, status: str, node_id: str | None = None
    ) -> None:
        """把 run/node 事件 POST 给图配置的 webhook；host 必须在 HOOK_ALLOWED_HOSTS。"""
        from app.core.hooks import allowed_hosts, host_allowed

        allowed = allowed_hosts()
        rows = await run_in_threadpool(
            lambda: self.connection.execute(
                "SELECT url FROM hooks WHERE graph_id = ? AND event = ? AND enabled = 1"
                " AND (node_id IS NULL OR node_id = ?)",
                (handle.record.graph_id, event, node_id),
            ).fetchall()
        )
        if not rows:
            return
        payload = {
            "run_id": handle.record.run_id,
            "graph_id": handle.record.graph_id,
            "revision": handle.record.revision,
            "status": status,
            "trace_hash": handle.record.trace_hash,
            "event": event,
            "node_id": node_id,
        }

        async with httpx.AsyncClient(timeout=5, follow_redirects=False, trust_env=False) as client:
            for row in rows:
                url = str(row["url"])
                if not host_allowed(url, allowed):
                    continue
                try:
                    await client.post(url, json=payload)
                except httpx.HTTPError:
                    logger.warning(
                        "hook 投递失败",
                        extra={"event": "hook_failed", "run_id": handle.record.run_id},
                    )

    # ------------------------------------------------------------------ 取消 / 回放
    async def cancel(self, run_id: str) -> None:
        """取消运行中的 run；异常：句柄缺失或已终态抛 ``RunnerError``。"""
        handle = self._handles.get(run_id)
        if handle is None:
            raise RunnerError(f"运行不存在或已出进程：{run_id}")
        if handle.interrupt is not None:
            # 等审批的运行没有活着的任务：直接收口，并删掉再也不会被 resume 的存档
            handle.interrupt = None
            await self._finish(handle, status="cancelled")
            await run_in_threadpool(
                _write_interrupt_state,
                self.connection,
                self.write_lock,
                run_id=run_id,
                status="cancelled",
                interrupt=None,
            )
            drop_thread(self.settings.data_dir, run_id)
            return
        if handle.task is None or handle.finished.is_set():
            raise RunnerError(f"运行已终态：{run_id}")
        # D174：先断在飞的模型流，再 cancel task。只 cancel 的表现是 LangGraph 那层断了、
        # httpx 的连接与服务端的流还挂着——那"取消"就只是改了个状态字段。
        if handle.bundle is not None:
            await handle.bundle.chat.aclose()
        handle.task.cancel()
        await asyncio.gather(handle.task, return_exceptions=True)
        if not handle.finished.is_set():
            # 任务尚未进入 `_execute` 就被取消：它的 try/finally 没跑过，终态只能在这里补
            await self._finish(handle, status="cancelled")

    async def resume(
        self, run_id: str, payload: Mapping[str, Any], *, current: GraphDocument | None = None
    ) -> RunRecord:
        """用审批回执唤醒停在 human 节点的原运行（Q11 §2.1）。

        `current` 是**该图当前 revision 的文档**：拿运行时的旧文档比等于永远一致，
        "改过图就不许 resume"就没地方成立（S5）。读不到就拒绝（D133）——图被删了还要"继续运行"
        是危险动作，不是可以退化的边界。

        校验顺序：现场在 → 快照兼容 → payload 合 resume_schema。三步都不启动运行，
        所以非法 payload 的 run 仍停在 awaiting_input，可以再审一次（S4）。
        异常：``RunNotResumableError`` / ``IncompatibleSnapshotError`` / ``ResumePayloadError``。
        """
        handle = self._handles.get(run_id)
        if handle is None or handle.interrupt is None or handle.finished.is_set():
            raise RunNotResumableError(
                f"运行 {run_id} 没有等待审批的现场（已终态、进程已重启，或 checkpoint 已回收）"
            )
        if not has_thread(self.settings.data_dir, run_id):
            raise RunNotResumableError(f"运行 {run_id} 的 checkpoint 已回收，只能回放不能继续运行")

        # D133：拿不到"当前图"就拒绝，不退化成拿运行时的旧文档比——那等于永远兼容，
        # 而恢复一张已删除图的运行本身就是危险动作（路由层负责给 409）。
        if current is None:
            raise RunNotResumableError(
                f"运行 {run_id} 无法判定兼容：当前图定义读不到（图已删除或图文件缺失）"
            )
        build = self.compiler.blueprint(current)
        verdict = compare(
            handle.record,
            GraphSignature(
                config_hash=build.config_hash, state_schema_hash=build.state_schema_hash
            ),
        )
        if not verdict.compatible:
            raise IncompatibleSnapshotError(
                f"这份快照不能继续运行：{verdict.reason or '快照与当前图不兼容'}"
            )

        definition = handle.interrupt.get("schema_definition")
        if not isinstance(definition, dict):
            name = str(handle.interrupt.get("schema") or "")
            raise ResumePayloadError(
                f"resume schema「{name}」无法解析，不能放行未校验的审批回执",
                errors=[f"resume_schema「{name}」无法解析（包体 schema 属 S14）"],
            )
        # D158：旧引用形式迁移来的**占位**本体在这里也算"解析不到实体"——
        # 它形状合法，validate_instance 会对任何对象点头，放行等于让未校验的回回执通过。
        if is_unresolved(definition):
            placeholder = str(handle.interrupt.get("schema") or "")
            raise ResumePayloadError(
                unresolved_message(placeholder), errors=[unresolved_message(placeholder)]
            )
        decision = dict(payload)
        errors = validate_instance(definition, decision)
        if errors:
            raise ResumePayloadError(
                "审批回执不符合 resume_schema：" + "；".join(errors), errors=errors
            )

        node_id = str(handle.interrupt.get("node_id") or "")
        interrupt_id = str(handle.interrupt.get("interrupt_id") or "")
        handle.interrupt = None
        await run_in_threadpool(
            _write_interrupt_state,
            self.connection,
            self.write_lock,
            run_id=run_id,
            status="running",
            interrupt=None,
        )
        handle.record = handle.record.model_copy(update={"status": "running"})
        handle.bus.publish(
            "resume",
            node_id=node_id,
            payload={"interrupt_id": interrupt_id, "decision": decision},
        )
        if handle.bundle is not None:
            # D167：mode=resume 的注入在"唤醒这一次"生效——错误在节点重新执行的那一刻抛，
            # 于是审批之后的重试/降级路径被真实走到，而不是只在 runner 里演一下。
            handle.bundle.faults.arm_resume(node_id)
        # 同一条 run 继续跑：不新建 run_id、不重发 run_start，trace 序号接着走
        handle.task = asyncio.create_task(
            self._drive(handle, graph_input=_resume_command(decision))
        )
        try:
            await asyncio.wait_for(asyncio.shield(handle.task), timeout=0.2)
        except TimeoutError:
            pass
        return handle.record

    async def wait(self, run_id: str) -> RunRecord:
        """输出：等该 run 终态后的记录；异常：句柄缺失抛 ``RunnerError``。"""
        handle = self._handles.get(run_id)
        if handle is None:
            raise RunnerError(f"运行不存在或已出进程：{run_id}")
        return await handle.wait()

    async def replay(self, run_id: str) -> list[RunEvent]:
        """输出：只读 trace 的事件序列（不重新执行，也不依赖当前图定义）。"""
        handle = self._handles.get(run_id)
        if handle is not None:
            return handle.bus.trace_events()
        path = trace_path(self.settings.traces_dir, run_id)
        if not path.exists():
            raise RunnerError(f"trace 不存在：{run_id}")
        return read_events(path)

    def events_after(self, run_id: str, after_seq: int) -> list[RunEvent]:
        """输出：进程内缓冲里 `seq > after_seq` 的事件（SSE 断线重连补发）。"""
        handle = self._handles.get(run_id)
        if handle is None:
            return []
        return handle.bus.events_after(after_seq)


def _script_payload(mock_script: MockScript | Mapping[str, Any] | None) -> Any:
    if mock_script is None:
        return None
    if isinstance(mock_script, MockScript):
        return mock_script.model_dump(mode="json", exclude_none=True)
    return dict(mock_script)


def _pacing_ms(mock_script: MockScript | Mapping[str, Any] | None, *, mode: RunMode) -> int:
    """输出：Mock 节点事件间隔毫秒（Q7 D85）；real 模式与非 MockScript 一律 0。"""
    if mode != "mock":
        return 0
    if isinstance(mock_script, MockScript):
        return mock_script.pacing_ms
    if isinstance(mock_script, Mapping):
        return int(mock_script.get("pacing_ms") or 0)
    return 0


def _preview(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= 2048 else text[:2048] + "…[截断]"


def _run_duration_ms(handle: RunHandle) -> int | None:
    """输出：real 运行的墙钟总时长（D163）；Mock 仍是 None（时间戳是推导的，不是量的）。"""
    if handle.record.mode == "mock":
        return None
    return int((SystemClock().now() - handle.record.created_at).total_seconds() * 1000)


def _usage_of(handle: RunHandle) -> dict[str, Any] | None:
    """输出：real 的 token/成本累计；Mock 返回 None 而不是全 0。

    给 0 会被读成"这次运行真的没花钱"，而事实是**这条路径不产生账单**——两种模式
    成本口径本就分叉（D163），键不在场比一个假数字更诚实。
    """
    if handle.record.mode == "mock" or handle.bundle is None:
        return None
    return handle.bundle.usage.as_payload()


def _run_error_code(exc: BaseException) -> str:
    # 节点里的失败会被 `RunFailedError` 包一层再逃到 run 这一层；错误码要说**根因**，
    # 否则预算超限、注入故障在 run_end 全变成 INTERNAL，等于把最有信息量的一行洗白了。
    cause = exc.cause if isinstance(exc, RunFailedError) else exc
    if isinstance(cause, (StepLimitExceeded, LoopLimitExceeded, BudgetExceededError)):
        return RunErrorCode.BUDGET_EXCEEDED.value
    code = getattr(cause, "code", None)
    if isinstance(code, RunErrorCode):
        return code.value
    if isinstance(exc, RunFailedError) and isinstance(exc.cause, TimeoutError):
        return RunErrorCode.NODE_TIMEOUT.value
    return RunErrorCode.INTERNAL.value


def _write_meta(
    *, record: RunRecord, runs_dir: Path, digest: str, moment: datetime
) -> None:
    """写 `runs/<run_id>/meta.json`（快照文件层归 `runtime.snapshots`，Q10 §2.1）。

    异常：磁盘不可写只记日志——不能因为元数据落不下去就把已完成的运行判成失败。
    """
    try:
        write_meta(record=record, runs_dir=runs_dir, digest=digest, moment=moment)
    except OSError:
        logger.exception(
            "meta.json 写入失败",
            extra={"event": "meta_write", "code": RunErrorCode.INTERNAL.value},
        )
