"""运行端点：启动、摘要、trace 回放（Q1 §11.2 / Q6 §4.5-§4.7）。

Q6 §4.8 给本轮的端点范围是 `POST run / GET run / GET trace`，因此这里**不**新增
`cancel`、`wait` 等未列入 Q1 §12.2 的端点；取消能力留在 `Runner.cancel`，等 S7/S15
按各自薄片的规格接入。

状态码口径：
- L0 未过 → 400 `COMPILE_FAILED` + 诊断（S5 不接 L1–L5，D77）；
- 同 graph 已有 running run → 409 `RUN_IN_PROGRESS`（Q1 §9.1）；
- `mode="real"` 缺配置 → 422 并**点名缺哪几项**（D164），绝不静默退回 Mock；
- 图或版本不存在 → 404。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from app.api.deps import get_container
from app.compiler.assembler import AssembleError
from app.compiler.compiler import CompileError
from app.compiler.smoke import smoke_async
from app.contracts.api import (
    PinRequest,
    PinResult,
    ResumeRequest,
    RunBudget,
    RunDetail,
    RunList,
    RunRequest,
    RunRestore,
)
from app.contracts.runs import RunRecord
from app.core.errors import AppError, ErrorCode
from app.providers.chat import RealConfigMissingError
from app.runtime.runner import (
    GraphAlreadyRunningError,
    IncompatibleSnapshotError,
    ResumePayloadError,
    RunnerError,
    RunNotResumableError,
)
from app.runtime.snapshots import GraphSignature, compare, identity_for, sync_pinned
from app.skills import load_skills
from app.storage.repositories.graphs import get_graph_row, read_graph_document
from app.storage.repositories.runs import (
    PinLimitError,
    PinnedRunError,
    RunRecordError,
    delete_run,
    get_run_row,
    list_runs,
    row_to_record,
    set_pinned,
)
from app.storage.scenarios import ScenarioError, read_scenario

router = APIRouter(tags=["runs"])


def _read_graph_file(container: Any, graph_id: str, revision: int) -> Any:
    """从文件真相源读图（Q5 O1）；异常：文件缺失抛 ``LookupError``。"""
    return read_graph_document(container.settings.graphs_dir, graph_id, revision)


def _demo_unsafe_nodes(
    container: Any, document: Any, visited: set[str] | None = None
) -> list[dict[str, str]]:
    """演示环境不允许 shell / 外部进程 / MCP / 浏览器节点，也不允许带副作用的工具。

    子 Agent / Team 引用的子图也要递归检查，防止父图干净、子图带 command。

    工具这一侧不能只看 `tool_allowlist`：`make_tool_executor` 会在运行期把
    `skill_ids` 挂载的 skill 的 tools 并入白名单（tool_executor.py:103-108），
    所以"白名单干净、挂了 coding skill"的图照样能把 `write_file` 递给模型。
    判据取工具自己的声明（`side_effect` / `network`），不再枚举名字——
    以后新增的外部工具默认就被拦，而不是等着有人想起来往名单里加一行。
    """
    seen = visited if visited is not None else set()
    graph_id = str(getattr(document, "graph_id", ""))
    if graph_id in seen:
        return []
    seen.add(graph_id)
    unsafe: list[dict[str, str]] = []
    skills = load_skills()

    def demo_safe_tools(names: list[str]) -> list[str]:
        bad: list[str] = []
        for name in names:
            tool = container.tool_registry.get(name)
            # 查不到 = 未注册，运行期本来就执行不了；真正跑什么由编译层与白名单兜底。
            if tool is None:
                continue
            if tool.side_effect or tool.network or tool.name == "run_command":
                bad.append(name)
        return bad

    for node in document.nodes:
        config = node.config or {}
        requested = [str(item) for item in (config.get("tool_allowlist") or [])]
        for skill_id in [str(item) for item in (config.get("skill_ids") or [])]:
            skill = skills.get(skill_id)
            if skill:
                requested.extend(str(item) for item in skill.tools)
        bad_tools = demo_safe_tools(requested)
        if bad_tools:
            names = ", ".join(sorted(set(bad_tools)))
            unsafe.append({"node": node.id, "reason": f"工具具有副作用或外部访问：{names}"})
            continue
        try:
            spec = container.registry.node(node.part, node.version)
        except Exception:  # noqa: BLE001 - 未注册零件编译层同样解析不了，会在 L1/L2 死掉
            continue
        effects = set(getattr(spec, "side_effects", frozenset()))
        if node.part in {"command", "mcp_tool", "browser"} or effects & {"shell", "external"}:
            unsafe.append({"node": node.id, "reason": f"{node.part} 具有外部/命令执行能力"})
        refs: list[str] = []
        if node.part in {"subagent", "goal_loop"}:
            refs = [str(config.get("graph_id") or "")]
        elif node.part == "agent_team":
            refs = [str(item) for item in (config.get("graph_ids") or [])]
        for ref in [item for item in refs if item]:
            child = container.runner.graph_loader(ref) if container.runner.graph_loader else None
            if child is not None:
                unsafe.extend(_demo_unsafe_nodes(container, child, seen))
    return unsafe


@router.post("/graphs/{graph_id}/run", response_model=RunRecord)
async def start_run(request: Request, graph_id: str, body: RunRequest) -> RunRecord:
    """启动一次 Mock 运行；立即返回 `running` 记录，运行在 asyncio.Task 里推进。"""
    container = get_container(request)
    if container.settings.demo_mode:
        limit = max(1, int(container.settings.demo_max_tokens))
        current_budget = body.budget.model_dump() if body.budget else {}
        current_tokens = current_budget.get("max_tokens")
        if current_tokens is None or int(current_tokens) > limit:
            current_budget["max_tokens"] = limit
            body = body.model_copy(update={"budget": RunBudget(**current_budget)})
    row = await run_in_threadpool(get_graph_row, container.connection, graph_id, None)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "图不存在", {"graph_id": graph_id})

    revision = int(row["revision"])
    if body.document is not None:
        # 草稿模式：不落库、不覆盖共享图。用临时 graph_id 规避同图并发冲突。
        document = body.document.model_copy(
            update={"graph_id": f"draft-{uuid4().hex[:12]}", "revision": 1}
        )
    else:
        try:
            document = await run_in_threadpool(_read_graph_file, container, graph_id, revision)
        except LookupError as exc:
            raise AppError(
                ErrorCode.NOT_FOUND,
                f"图文件缺失（旧 blob 存储遗留）：{exc}；"
                "请运行 backend/scripts/backfill_graph_files.py 回填或重建图",
                {"graph_id": graph_id, "revision": revision},
            ) from exc

    if container.settings.demo_mode:
        unsafe = _demo_unsafe_nodes(container, document)
        if unsafe:
            raise AppError(
                ErrorCode.VALIDATION_FAILED,
                "演示环境不允许包含命令/MCP/浏览器等危险节点的工作流",
                {"graph_id": graph_id, "unsafe_nodes": unsafe},
            )

    # Q10 D114：某个 config_hash 第一次被运行时自动补一次 L5 冒烟（坏图不进运行，之后不重复）
    compiler = container.runner.compiler
    try:
        digest = compiler.blueprint(document).config_hash
    except CompileError as exc:
        raise AppError(
            ErrorCode.COMPILE_FAILED,
            str(exc),
            {
                "graph_id": graph_id,
                "diagnostics": [item.model_dump(mode="json") for item in exc.diagnostics],
            },
        ) from exc
    if compiler.needs_smoke(digest):
        outcome = await smoke_async(
            document,
            registry=container.registry,
            tool_registry=container.tool_registry,
            # D130：冒烟也得能解析已装包，否则挂包图在 L5 被误判成坏图（运行闸门拦合法图）
            pack_loader=compiler.pack_loader,
        )
        # Q11 D124：只有冒烟成功才记账。失败不缓存——环境性失败（磁盘、时钟）
        # 不该让这个 config_hash 永久跳过 L5。
        if outcome.ok:
            compiler.mark_smoked(digest)
        else:
            raise AppError(
                ErrorCode.COMPILE_FAILED,
                "冒烟未通过：" + outcome.message,
                {
                    "graph_id": graph_id,
                    "diagnostics": [
                        item.model_dump(mode="json") for item in outcome.diagnostics
                    ],
                },
            )

    # D161：带 scenario_id 却没显式给脚本 = 用存下来的配方。读不到就拒绝，
    # 不静默按空脚本跑——"场景不存在"与"场景是空的"必须是两个不同的结果。
    # 两处都给了则显式 `mock_script` 优先：面板上改过还没存的东西，比存档更能代表用户意图。
    script = body.mock_script
    payload = dict(body.input or {})
    if body.scenario_id and script is None:
        try:
            stored = await run_in_threadpool(
                read_scenario, container.settings.mocks_dir, body.scenario_id
            )
        except ScenarioError as exc:
            raise AppError(
                ErrorCode.VALIDATION_FAILED, str(exc), {"scenario_id": body.scenario_id}
            ) from exc
        if stored is None:
            raise AppError(
                ErrorCode.NOT_FOUND, "Mock 场景不存在", {"scenario_id": body.scenario_id}
            )
        script = stored.mock_script
        if not payload:
            payload = dict(stored.input)

    try:
        return await container.runner.start(
            doc=document,
            mode=body.mode,
            input=payload,
            scenario_id=body.scenario_id,
            mock_script=script,
            budget=body.budget,
        )
    except GraphAlreadyRunningError as exc:
        raise AppError(ErrorCode.RUN_IN_PROGRESS, str(exc), {"graph_id": graph_id}) from exc
    except RealConfigMissingError as exc:
        # D164：real 缺配置是 422 + 缺项清单，绝不"那就按 Mock 跑"——降级会把 Mock
        # 证据伪装成真实模型行为，那正是 Q1 §10.6 立这条安全底线要防的事。
        raise AppError(
            ErrorCode.VALIDATION_FAILED,
            str(exc),
            {"mode": body.mode, "missing": exc.missing},
        ) from exc
    except CompileError as exc:
        raise AppError(
            ErrorCode.COMPILE_FAILED,
            str(exc),
            {
                "graph_id": graph_id,
                "diagnostics": [item.model_dump(mode="json") for item in exc.diagnostics],
            },
        ) from exc
    except AssembleError as exc:
        raise AppError(ErrorCode.COMPILE_FAILED, str(exc), {"graph_id": graph_id}) from exc


def _current_signature(container: Any, graph_id: str) -> GraphSignature | None:
    """输出：该图最新 revision 的可比较身份；图或文件不在时 None（判为不兼容）。"""
    row = get_graph_row(container.connection, graph_id, None)
    if row is None:
        return None
    try:
        document = read_graph_document(
            container.settings.graphs_dir, graph_id, int(row["revision"])
        )
    except LookupError:
        return None
    try:
        build = container.runner.compiler.blueprint(document)
    except CompileError:
        # 当前草稿本身不合法（比如条件边分支没补全）不等于快照有问题：
        # 判为"无法比较"，回放页照样能开——不能一个 GET 详情打成 500。
        return None
    return GraphSignature(
        config_hash=build.config_hash, state_schema_hash=build.state_schema_hash
    )


def _cleanup_run_files(settings: Any, run_id: str) -> None:
    """删除运行的文件残留（trace + run 目录）；文件不在不算失败。"""
    import shutil

    trace = settings.traces_dir / f"{run_id}.jsonl"
    if trace.exists():
        trace.unlink()
    directory = settings.runs_dir / run_id
    if directory.exists():
        shutil.rmtree(directory, ignore_errors=True)


@router.get("/runs", response_model=RunList)
def read_runs(
    request: Request,
    graph_id: str | None = Query(default=None),
    mode: str | None = Query(default=None),
    status: str | None = Query(default=None),
    pinned: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> RunList:
    """`GET /api/runs`：工作区运行列表（过滤 + 分页，Q10 §3.1）。"""
    container = get_container(request)
    items, total = list_runs(
        container.connection,
        graph_id=graph_id,
        mode=mode,
        status=status,
        pinned_only=pinned,
        limit=limit,
        offset=offset,
    )
    return RunList(runs=items, total=total)


def _current_document(container: Any, graph_id: str) -> Any:
    """输出：该图**最新 revision** 的文档；图或文件不在时 None（resume 的兼容比较用它）。"""
    row = get_graph_row(container.connection, graph_id, None)
    if row is None:
        return None
    try:
        return read_graph_document(container.settings.graphs_dir, graph_id, int(row["revision"]))
    except LookupError:
        return None


def pending_interrupt_of(row: Any) -> dict[str, Any] | None:
    """输出：库里等待中的审批现场；没有则 None（列为空、JSON 坏掉都算没有）。"""
    keys = row.keys()
    if "pending_interrupt" not in keys:
        return None
    raw = row["pending_interrupt"]
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return None
    return raw if isinstance(raw, dict) else None


def build_run_detail(container: Any, row: Any) -> RunDetail:
    """运行详情 + 快照身份与兼容判定 + 等待中的审批（Q10 §2.1 / Q11 §2.1）。"""
    record = row_to_record(row)
    verdict = compare(record, _current_signature(container, record.graph_id))
    keys = row.keys()
    return RunDetail(
        run_id=record.run_id,
        graph_id=record.graph_id,
        revision=record.revision,
        mode=record.mode,
        status=str(record.status),
        pinned=record.pinned,
        created_at=record.created_at,
        updated_at=record.updated_at,
        trace_hash=record.trace_hash,
        checkpoint_deleted=bool(row["checkpoint_deleted"])
        if "checkpoint_deleted" in keys
        else False,
        trace_deleted=bool(row["trace_deleted"]) if "trace_deleted" in keys else False,
        config_hash=record.config_hash,
        state_schema_hash=record.state_schema_hash,
        parts_versions=record.parts_versions,
        scenario_hash=record.scenario_hash,
        snapshot_identity=identity_for(record),
        compatible=verdict.compatible,
        incompatible_reason=verdict.reason,
        pending_interrupt=pending_interrupt_of(row),
    )


@router.get("/runs/{run_id}", response_model=RunDetail)
def read_run(request: Request, run_id: str) -> RunDetail:
    """运行详情（Q10 §2.1）；异常：不存在 404。"""
    container = get_container(request)
    row = get_run_row(container.connection, run_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "运行不存在", {"run_id": run_id})
    return build_run_detail(container, row)


@router.post("/runs/{run_id}/resume", response_model=RunDetail)
async def resume_run(request: Request, run_id: str, body: ResumeRequest) -> RunDetail:
    """审批回执唤醒停在 human 节点的**原运行**（Q11 §2.1）。

    状态码口径：404 无此 run；409 `INCOMPATIBLE_SNAPSHOT` 现场不可恢复或快照不兼容；
    422 回执不合 resume_schema——此时 run 仍停在 awaiting_input，可以再审一次。
    """
    container = get_container(request)
    row = get_run_row(container.connection, run_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "运行不存在", {"run_id": run_id})
    pending = pending_interrupt_of(row)
    if pending is None:
        raise AppError(
            ErrorCode.INCOMPATIBLE_SNAPSHOT,
            "这条运行没有等待审批的中断（已终态，或 checkpoint 已回收）",
            {"run_id": run_id},
        )
    declared = body.interrupt_id
    if declared is not None and declared != pending.get("interrupt_id"):
        # 表单开久了这条 run 又停了一次：对不上号就不许把旧回执贴到新中断上
        raise AppError(
            ErrorCode.INCOMPATIBLE_SNAPSHOT,
            "审批对不上号：这条 run 等待的是另一个中断",
            {"run_id": run_id, "expected": pending.get("interrupt_id"), "given": declared},
        )
    try:
        await container.runner.resume(
            run_id,
            body.decision_payload(),
            current=await run_in_threadpool(
                _current_document, container, row_to_record(row).graph_id
            ),
        )
    except IncompatibleSnapshotError as exc:
        raise AppError(ErrorCode.INCOMPATIBLE_SNAPSHOT, str(exc), {"run_id": run_id}) from exc
    except RunNotResumableError as exc:
        raise AppError(ErrorCode.INCOMPATIBLE_SNAPSHOT, str(exc), {"run_id": run_id}) from exc
    except ResumePayloadError as exc:
        raise AppError(
            ErrorCode.VALIDATION_FAILED, str(exc), {"run_id": run_id, "errors": exc.errors}
        ) from exc
    fresh = await run_in_threadpool(get_run_row, container.connection, run_id)
    if fresh is None:
        raise AppError(ErrorCode.NOT_FOUND, "运行不存在", {"run_id": run_id})
    return build_run_detail(container, fresh)


@router.post("/runs/{run_id}/pin", response_model=PinResult)
async def pin_run(request: Request, run_id: str, body: PinRequest) -> PinResult:
    """pin / 取消 pin；超过 `Settings.pin_limit` 返回 409 `PIN_LIMIT_EXCEEDED`（Q10 §2.1）。"""
    container = get_container(request)
    if get_run_row(container.connection, run_id) is None:
        raise AppError(ErrorCode.NOT_FOUND, "运行不存在", {"run_id": run_id})
    from app.core.clock import SystemClock

    try:
        count = await run_in_threadpool(
            set_pinned,
            container.connection,
            container.write_lock,
            run_id=run_id,
            pinned=body.pinned,
            limit=container.settings.pin_limit,
            updated_at=SystemClock().now().isoformat(),
        )
    except PinLimitError as exc:
        raise AppError(ErrorCode.PIN_LIMIT_EXCEEDED, str(exc), {"run_id": run_id}) from exc
    except RunRecordError as exc:
        raise AppError(ErrorCode.NOT_FOUND, str(exc), {"run_id": run_id}) from exc
    await run_in_threadpool(
        sync_pinned, container.settings.runs_dir, run_id, pinned=body.pinned
    )
    return PinResult(
        run_id=run_id,
        pinned=body.pinned,
        pinned_count=count,
        limit=container.settings.pin_limit,
    )


@router.delete("/runs/{run_id}")
async def remove_run(request: Request, run_id: str) -> dict[str, str]:
    """删除运行记录与文件；pinned 的拒绝（Q10 §2.1：DELETE 仅非 pinned）。"""
    container = get_container(request)
    if get_run_row(container.connection, run_id) is None:
        raise AppError(ErrorCode.NOT_FOUND, "运行不存在", {"run_id": run_id})
    try:
        await run_in_threadpool(
            delete_run, container.connection, container.write_lock, run_id=run_id
        )
    except PinnedRunError as exc:
        raise AppError(ErrorCode.VALIDATION_FAILED, str(exc), {"run_id": run_id}) from exc
    _cleanup_run_files(container.settings, run_id)
    return {"run_id": run_id, "status": "deleted"}


@router.post("/runs/{run_id}/restore", response_model=RunRestore)
def restore_run(request: Request, run_id: str) -> RunRestore:
    """返回**这份快照自己的图**（run 当时的 revision），不是当前草稿（Q10 §2.2）。"""
    container = get_container(request)
    row = get_run_row(container.connection, run_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "运行不存在", {"run_id": run_id})
    record = row_to_record(row)
    try:
        document = read_graph_document(
            container.settings.graphs_dir, record.graph_id, record.revision
        )
    except LookupError as exc:
        raise AppError(
            ErrorCode.NOT_FOUND,
            f"快照图文件缺失：{exc}（旧 blob 遗留可跑 backfill 脚本）",
            {"run_id": run_id, "revision": record.revision},
        ) from exc
    verdict = compare(record, _current_signature(container, record.graph_id))
    return RunRestore(
        run_id=run_id,
        graph_id=record.graph_id,
        revision=record.revision,
        document=document,
        snapshot_identity=identity_for(record) or "",
        compatible=verdict.compatible,
        incompatible_reason=verdict.reason,
        config_hash=record.config_hash,
        state_schema_hash=record.state_schema_hash,
        parts_versions=record.parts_versions,
    )


@router.post("/runs/{run_id}/cancel", response_model=RunRecord)
async def cancel_run(request: Request, run_id: str) -> RunRecord:
    """取消运行中的 run（Q6 §4.9 的 TopBar 取消按钮需要它）。

    注意：Q1 §12.2 的端点全集没列这条，是 Q6 前端要求补的，见本轮报告的待追认项。
    """
    container = get_container(request)
    try:
        await container.runner.cancel(run_id)
    except RunnerError as exc:
        raise AppError(ErrorCode.RUN_IN_PROGRESS, str(exc), {"run_id": run_id}) from exc
    handle = container.runner.handle(run_id)
    if handle is None:
        raise AppError(ErrorCode.NOT_FOUND, "运行不存在或已出进程", {"run_id": run_id})
    return handle.record


@router.get("/runs/{run_id}/trace")
async def read_trace(request: Request, run_id: str) -> StreamingResponse:
    """NDJSON 回放：只读 trace，不依赖当前图定义（Q1 §17 验收项）。"""
    container = get_container(request)
    row = get_run_row(container.connection, run_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "运行不存在", {"run_id": run_id})
    if "trace_deleted" in row.keys() and bool(row["trace_deleted"]):
        raise AppError(ErrorCode.NOT_FOUND, "trace 已被回收（保留期外）", {"run_id": run_id})
    try:
        events = await container.runner.replay(run_id)
    except RunnerError as exc:
        raise AppError(ErrorCode.NOT_FOUND, str(exc), {"run_id": run_id}) from exc

    async def lines() -> AsyncIterator[str]:
        for event in events:
            yield json.dumps(event.model_dump(mode="json"), sort_keys=True) + "\n"

    return StreamingResponse(
        lines(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache"},
    )
