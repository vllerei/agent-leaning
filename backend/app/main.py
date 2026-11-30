"""FastAPI 进程入口（Q1 §9.12 启动 7 步 / Q6 §4.3）。

启动顺序：Settings → 数据目录 → SQLite(WAL) → 迁移 → 零件 replay + seal →
内置工具表 → Runner → 容器 → `/api/health`。

启动时把残留 `running`/`awaiting_input` 写成 `interrupted`（Q1 D19），并起一个后台
retention 任务（Q1 D20 两阶段回收；手动入口是 `POST /api/retention/run`）。
关闭时取消仍在进行的 run 并写 `run_end(cancelled)`（Q1 §12.3）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections import defaultdict
from collections.abc import AsyncIterator, Iterable, Mapping
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.deps import AppContainer
from app.api.router import api_router
from app.core.clock import SystemClock
from app.core.config import Settings, load_settings
from app.core.cron import next_cron
from app.core.errors import AppError
from app.core.logging import configure_logging
from app.packs.installed import load_installed
from app.parts.registry import Registry
from app.parts.tools_registry import build_builtin_tools
from app.runtime.checkpoints import close_all_async_savers
from app.runtime.ownership import claim as claim_ownership
from app.runtime.retention import run_retention
from app.runtime.runner import Runner
from app.storage.db import connect, ensure_data_dirs
from app.storage.migrate import migrate
from app.storage.repositories.graphs import get_graph_row, read_graph_document
from app.storage.repositories.runs import recover_interrupted

logger = logging.getLogger("app.main")

# 后台回收轮询间隔：启动后先睡满一个周期再扫，避免刚打开的页面被立即改动
RETENTION_INTERVAL_S = 3600


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """启动装配与关闭清理。"""
    settings: Settings = app.state.settings
    registry: Registry = app.state.registry
    configure_logging()
    ensure_data_dirs(settings)
    connection = connect(settings.db_path)
    migrate(
        connection,
        db_path=settings.db_path,
        blobs_dir=settings.blobs_dir,
        backups_dir=settings.backups_dir,
    )
    registry.load_builtins()
    registry.seal()
    tool_registry = build_builtin_tools()
    write_lock = threading.Lock()

    def pack_loader(slugs: Iterable[str]) -> Mapping[str, Any]:
        """D130：给校验层一个"按 slug 读已装包"的入口；读不到 = 没装，由 L1 报 REF_NOT_FOUND。"""
        return load_installed(connection, settings.blobs_dir, slugs)

    def graph_loader(graph_id: str) -> Any:
        """Subagent 读子图：索引行 + 文件真相源。"""
        row = get_graph_row(connection, graph_id)
        if row is None:
            return None
        return read_graph_document(settings.graphs_dir, graph_id, int(row["revision"]))

    runner = Runner(
        settings=settings,
        registry=registry,
        tool_registry=tool_registry,
        connection=connection,
        write_lock=write_lock,
        pack_loader=pack_loader,
        graph_loader=graph_loader,
    )
    # Q11 D122：先接手 data/owner.pid，再决定能不能做崩溃恢复——
    # 上一个持有者还活着时不能把它在跑的 run 判成 interrupted（多开本就不推荐，但不能互相误伤）
    ownership = claim_ownership(settings.data_dir)
    if ownership.previous_pid is not None and ownership.previous_alive:
        logger.warning(
            "检测到另一个仍存活的持有者，跳过崩溃恢复",
            extra={
                "event": "ownership",
                "previous_pid": ownership.previous_pid,
                "pid": ownership.pid,
            },
        )
    recovered = (
        recover_interrupted(connection, write_lock, now=SystemClock().now().isoformat())
        if ownership.may_recover_runs
        else []
    )
    if recovered:
        logger.warning(
            "崩溃恢复：残留运行标记为 interrupted",
            extra={"event": "crash_recovery", "runs": len(recovered)},
        )
    app.state.container = AppContainer(
        settings=settings,
        connection=connection,
        write_lock=write_lock,
        registry=registry,
        tool_registry=tool_registry,
        runner=runner,
    )
    logger.info(
        "后端启动完成",
        extra={
            "event": "startup",
            "parts": registry.counts(),
            "tools": tool_registry.names(),
        },
    )
    sweep = asyncio.create_task(_retention_loop(app))
    scheduler = asyncio.create_task(_schedule_loop(app))
    app.state.retention_task = sweep
    app.state.scheduler_task = scheduler
    try:
        yield
    finally:
        sweep.cancel()
        scheduler.cancel()
        try:
            await sweep
        except asyncio.CancelledError:
            pass
        try:
            await scheduler
        except asyncio.CancelledError:
            pass
        await _shutdown(runner)
        # D136：异步 checkpoint 连接是线程，退出前收干净；守护标志只是兜底，不是收尾手段。
        await close_all_async_savers()
        connection.close()
        logger.info("后端已关闭", extra={"event": "shutdown"})


async def _retention_loop(app: FastAPI) -> None:
    """后台两阶段回收（Q1 D20）：单次失败只记日志，不能带崩服务。"""
    container: AppContainer = app.state.container
    while True:
        await asyncio.sleep(RETENTION_INTERVAL_S)
        try:
            await asyncio.to_thread(
                run_retention,
                container.connection,
                container.write_lock,
                container.settings,
            )
        except Exception:  # noqa: BLE001 - 回收失败不终止服务
            logger.exception("后台回收失败", extra={"event": "retention"})


SCHEDULE_POLL_S = 15


async def _schedule_loop(app: FastAPI) -> None:
    """轮询到期的 schedule；启动失败只改状态，不终止服务。"""
    container: AppContainer = app.state.container
    while True:
        await asyncio.sleep(SCHEDULE_POLL_S)
        try:
            await _run_due_schedules(container)
        except Exception:  # noqa: BLE001 - 调度失败不终止服务
            logger.exception("定时任务轮询失败", extra={"event": "schedule"})


async def _run_due_schedules(container: AppContainer) -> None:
    now = SystemClock().now().isoformat()
    rows = container.connection.execute(
        "SELECT * FROM schedules WHERE status = 'pending' AND run_at <= ? ORDER BY run_at LIMIT 10",
        (now,),
    ).fetchall()
    for row in rows:
        with container.write_lock:
            with container.connection:
                container.connection.execute(
                    "UPDATE schedules SET status = 'running', updated_at = ? WHERE id = ? AND status = 'pending'",
                    (now, row["id"]),
                )
        try:
            doc = (
                container.runner.graph_loader(row["graph_id"])
                if container.runner.graph_loader
                else None
            )
            if doc is None:
                raise RuntimeError(f"图不存在：{row['graph_id']}")
            payload = json.loads(row["input_json"] or "{}")
            record = await container.runner.start(doc=doc, mode=row["mode"], input=dict(payload))
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "定时运行启动失败",
                extra={"event": "schedule_failed", "id": row["id"], "error": str(exc)},
            )
            with container.write_lock:
                with container.connection:
                    container.connection.execute(
                        "UPDATE schedules SET status = 'failed', updated_at = ? WHERE id = ?",
                        (SystemClock().now().isoformat(), row["id"]),
                    )
            continue
        if row["cron"]:
            next_at = next_cron(str(row["cron"]), SystemClock().now()).isoformat()
            with container.write_lock:
                with container.connection:
                    container.connection.execute(
                        "UPDATE schedules SET status = 'pending', run_at = ?, run_id = ?, updated_at = ? WHERE id = ?",
                        (
                            next_at,
                            record.run_id,
                            SystemClock().now().isoformat(),
                            row["id"],
                        ),
                    )
        elif int(row["repeat_s"] or 0) > 0:
            from datetime import timedelta

            next_at = (SystemClock().now() + timedelta(seconds=int(row["repeat_s"]))).isoformat()
            with container.write_lock:
                with container.connection:
                    container.connection.execute(
                        "UPDATE schedules SET status = 'pending', run_at = ?, run_id = ?, updated_at = ? WHERE id = ?",
                        (
                            next_at,
                            record.run_id,
                            SystemClock().now().isoformat(),
                            row["id"],
                        ),
                    )
        else:
            with container.write_lock:
                with container.connection:
                    container.connection.execute(
                        "UPDATE schedules SET status = 'started', run_id = ?, updated_at = ? WHERE id = ?",
                        (record.run_id, SystemClock().now().isoformat(), row["id"]),
                    )


async def _shutdown(runner: Runner) -> None:
    """取消仍在进行的 run 并写 `run_end(cancelled)`（Q1 §12.3）；异常：单个失败不阻断其余。"""
    for run_id in runner.unfinished_run_ids():
        try:
            await runner.cancel(run_id)
        except (asyncio.CancelledError, RuntimeError):
            logger.exception(
                "关闭时取消运行失败",
                extra={"event": "shutdown_cancel", "run_id": run_id},
            )


def create_app(settings: Settings | None = None, *, registry: Registry | None = None) -> FastAPI:
    """构造应用；输入：可选 Settings 与可选 Registry（测试注入自己的实例）；输出：FastAPI 实例。"""
    resolved = settings or load_settings()
    app = FastAPI(title="Agent Builder API", version=resolved.app_version, lifespan=lifespan)
    app.state.settings = resolved
    app.state.registry = registry if registry is not None else Registry()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    if resolved.demo_mode:
        run_hits: dict[str, list[float]] = defaultdict(list)

        @app.middleware("http")
        async def demo_readonly(request: Request, call_next: Any) -> Any:
            """游客展示模式：禁止改图；可选的 run/cancel 只给交互演示。"""
            path = request.url.path
            # 游客不需要工作区/历史列表/系统路径；只给当前运行详情和画布。
            if request.method == "GET" and (
                path == "/api/runs"
                or path.startswith("/api/workspace/")
                or path.startswith("/api/memory")
                or path.startswith("/api/system")
            ):
                return JSONResponse(
                    status_code=403,
                    content={
                        "error": {
                            "code": "DEMO_PRIVATE",
                            "message": "演示模式不开放工作区、历史运行和系统信息",
                            "details": {},
                        }
                    },
                )
            mutating = request.method in {"POST", "PUT", "PATCH", "DELETE"}
            can_run_path = resolved.demo_allow_run and (
                (
                    request.method == "POST"
                    and path.startswith("/api/graphs/")
                    and path.endswith("/run")
                )
                or (
                    request.method == "POST"
                    and path.startswith("/api/runs/")
                    and path.endswith("/cancel")
                )
            )
            if mutating and path != "/api/graphs/validate" and not can_run_path:
                return JSONResponse(
                    status_code=403,
                    content={
                        "error": {
                            "code": "DEMO_READONLY",
                            "message": "当前是只读演示模式；编辑请在本地启动完整项目",
                            "details": {},
                        }
                    },
                )
            if can_run_path and path.endswith("/run"):
                direct_host = request.client.host if request.client else "unknown"
                forwarded = request.headers.get("x-forwarded-for", "")
                client = direct_host
                if direct_host in resolved.demo_trusted_proxies:
                    client = forwarded.split(",")[0].strip() or direct_host
                now = time.time()
                for key in list(run_hits):
                    if not any(now - item < 3600 for item in run_hits[key]):
                        run_hits.pop(key, None)
                recent = [item for item in run_hits[client] if now - item < 3600]
                if len(recent) >= max(1, int(resolved.demo_max_runs_per_hour)):
                    return JSONResponse(
                        status_code=429,
                        content={
                            "error": {
                                "code": "DEMO_RATE_LIMIT",
                                "message": f"演示环境每小时最多 {resolved.demo_max_runs_per_hour} 次运行，请稍后再试",
                                "details": {},
                            }
                        },
                    )
                recent.append(now)
                run_hits[client] = recent
            return await call_next(request)
    app.include_router(api_router)

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        """把 AppError 渲染成 Q1 §11.1 的冻结错误体。"""
        logger.warning(
            "请求失败",
            extra={"event": "request_error", "code": exc.code.value, "path": request.url.path},
        )
        return JSONResponse(status_code=exc.status_code, content=exc.to_body())

    return app


app = create_app()
