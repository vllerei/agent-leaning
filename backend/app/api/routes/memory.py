"""长期记忆查看端点（只读）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_container
from app.core.errors import AppError, ErrorCode
from app.parts.providers.memory import SqliteMemoryProvider

router = APIRouter(tags=["memory"])


@router.get("/memory")
async def read_memory(
    request: Request, namespace: str = "", query: str = "", limit: int = 30
) -> dict[str, Any]:
    """输出：最近/匹配的长期记忆；不返回过期项。"""
    settings = get_container(request).settings
    provider = SqliteMemoryProvider(settings.data_dir / "memory.sqlite")
    rows = await provider.search(query, None, max(1, min(100, limit)))  # type: ignore[arg-type]
    if namespace:
        rows = [row for row in rows if str(row["key"]).startswith(f"{namespace}:")]
    return {"entries": rows}


class MemoryWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=500)
    value: str = ""
    ttl_days: int = Field(default=0, ge=0, le=3650)


@router.post("/memory")
async def write_memory(request: Request, body: MemoryWrite) -> dict[str, Any]:
    """直接写一条长期记忆；给记忆库编辑器和长篇写作准备。"""
    settings = get_container(request).settings
    key = body.key.strip()
    if not key:
        raise AppError(ErrorCode.VALIDATION_FAILED, "记忆 key 不能为空")
    provider = SqliteMemoryProvider(settings.data_dir / "memory.sqlite")
    await provider.write_ttl(key, body.value, None, body.ttl_days)  # type: ignore[arg-type]
    return {"key": key, "value": body.value, "ttl_days": body.ttl_days, "status": "saved"}


@router.delete("/memory")
async def delete_memory(request: Request, key: str) -> dict[str, Any]:
    """删除一条长期记忆。"""
    settings = get_container(request).settings
    provider = SqliteMemoryProvider(settings.data_dir / "memory.sqlite")
    deleted = await provider.delete(key)
    return {"key": key, "deleted": deleted}
