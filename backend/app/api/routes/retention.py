"""回收端点（Q10 §3.1）：手动触发两阶段回收 + blob GC，返回计数。"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool

from app.api.deps import get_container
from app.contracts.api import RetentionReport
from app.runtime.retention import run_retention

router = APIRouter(tags=["retention"])


@router.post("/retention/run", response_model=RetentionReport)
async def trigger_retention(request: Request) -> RetentionReport:
    """`POST /api/retention/run`：立即扫一遍（后台任务同一入口，Q1 D20）。"""
    container = get_container(request)
    stats = await run_in_threadpool(
        run_retention, container.connection, container.write_lock, container.settings
    )
    return stats.as_report()
