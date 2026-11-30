"""系统状态端点（P3）：平台自检 / 存储占用 / 运行计数 / 最近失败。

只读，不触发回收、不读密钥值；诊断复制由前端基于本响应拼装。
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Request

from app.api.deps import get_container
from app.contracts.api import (
    ModelStatus,
    RecentFailure,
    RetentionInfo,
    RunStatusCounts,
    StorageUsage,
    SystemStatus,
)
from app.packs.builtin import BUILTIN_PACKS
from app.providers.chat import missing_real_config
from app.storage.repositories.packs import list_packs

router = APIRouter(tags=["system"])


def _dir_usage(name: str, path: Path) -> StorageUsage:
    if not path.exists():
        return StorageUsage(name=name, path=str(path), exists=False)
    files = 0
    total = 0
    for item in path.rglob("*"):
        if not item.is_file():
            continue
        try:
            total += item.stat().st_size
            files += 1
        except OSError:
            continue
    return StorageUsage(
        name=name,
        path=str(path),
        exists=True,
        file_count=files,
        bytes=total,
    )


@router.get("/system/status", response_model=SystemStatus)
def system_status(request: Request) -> SystemStatus:
    """输出：平台自检快照；不包含任何凭据值。"""
    container = get_container(request)
    settings = container.settings
    connection = container.connection
    counts = {
        str(row[0]): int(row[1])
        for row in connection.execute("SELECT status, COUNT(*) FROM runs GROUP BY status")
    }
    runs = RunStatusCounts(
        total=sum(counts.values()),
        running=counts.get("running", 0),
        awaiting_input=counts.get("awaiting_input", 0),
        completed=counts.get("completed", 0),
        failed=counts.get("failed", 0),
        cancelled=counts.get("cancelled", 0),
        interrupted=counts.get("interrupted", 0),
    )
    recent = [
        RecentFailure(
            run_id=str(row[0]),
            graph_id=str(row[1]),
            mode=str(row[2]),
            status=str(row[3]),
            updated_at=datetime.fromisoformat(str(row[4])),
        )
        for row in connection.execute(
            "SELECT run_id, graph_id, mode, status, updated_at FROM runs"
            " WHERE status = 'failed' ORDER BY updated_at DESC LIMIT 10"
        )
    ]
    installed = list_packs(connection, settings.blobs_dir)
    storage = [
        _dir_usage("data", settings.data_dir),
        _dir_usage("graphs", settings.graphs_dir),
        _dir_usage("runs", settings.runs_dir),
        _dir_usage("traces", settings.traces_dir),
        _dir_usage("exports", settings.exports_dir),
        _dir_usage("blobs", settings.blobs_dir),
    ]
    missing = missing_real_config(settings)
    return SystemStatus(
        app_version=settings.app_version,
        catalog_version=settings.catalog_version,
        app_env=settings.app_env,
        default_mode=settings.default_mode,
        parts=container.registry.counts(),
        tools=container.tool_registry.names(),
        builtin_packs=sorted(BUILTIN_PACKS),
        installed_packs=sorted(item.slug for item in installed),
        model=ModelStatus(
            base_url=str(settings.llm_base_url or ""),
            model=str(settings.llm_model or ""),
            api_key_set=bool(settings.llm_api_key or ""),
            configured=not missing,
            missing=missing,
        ),
        storage=storage,
        runs=runs,
        pending_approvals=runs.awaiting_input,
        recent_failures=recent,
        retention=RetentionInfo(
            snapshot_limit=settings.snapshot_limit,
            snapshot_ttl_days=settings.snapshot_ttl_days,
            trace_ttl_days=settings.trace_ttl_days,
            pin_limit=settings.pin_limit,
        ),
        time=datetime.now(UTC),
    )
