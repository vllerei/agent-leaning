"""`GET /api/health`（Q1 §12.2）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from app.api.deps import get_container
from app.core.clock import utc_now

router = APIRouter(tags=["health"])


@router.get("/health")
def health(request: Request) -> dict[str, Any]:
    """输出：健康状态、版本与零件计数。"""
    container = get_container(request)
    return {
        "status": "ok",
        "app": "agent-builder-backend",
        "version": container.settings.app_version,
        "catalog_version": container.settings.catalog_version,
        "app_env": container.settings.app_env,
        "default_mode": container.settings.default_mode,
        "parts": container.registry.counts(),
        "tools": container.tool_registry.names(),
        "time": utc_now().isoformat(),
    }
