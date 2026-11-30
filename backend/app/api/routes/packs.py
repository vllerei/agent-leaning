"""能力包端点（Q10 §3.1，S11 只存不用，装载推 S14）。"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool

from app.api.deps import get_container
from app.contracts.api import PackList
from app.contracts.packs import CapabilityPack
from app.core.errors import AppError, ErrorCode
from app.storage.repositories.packs import (
    PackValidationError,
    list_packs,
    read_pack,
    upsert_pack,
)

router = APIRouter(tags=["packs"])


@router.get("/packs", response_model=PackList)
def read_packs(request: Request) -> PackList:
    """`GET /api/packs`：包目录（内容寻址存储，装载与覆盖率属 S14）。"""
    container = get_container(request)
    items = list_packs(container.connection, container.settings.blobs_dir)
    return PackList(packs=items, total=len(items))


@router.put("/packs/{slug}", response_model=PackList)
async def write_pack(request: Request, slug: str, body: CapabilityPack) -> PackList:
    """`PUT /api/packs/{slug}`：整体覆盖；`impl_ref` 未注册直接 422（Q1 D22）。"""
    container = get_container(request)
    if body.slug != slug:
        raise AppError(
            ErrorCode.VALIDATION_FAILED,
            f"路径 slug={slug} 与包体 slug={body.slug} 不一致",
            {"slug": slug},
        )
    try:
        await run_in_threadpool(
            upsert_pack,
            container.connection,
            container.write_lock,
            pack=body,
            blobs_dir=container.settings.blobs_dir,
            tool_registry=container.tool_registry,
            # D155：node_defaults 里的零件名/字段名要有零件目录才能判
            registry=container.registry,
        )
    except PackValidationError as exc:
        raise AppError(ErrorCode.VALIDATION_FAILED, str(exc), {"slug": slug}) from exc
    return read_packs(request)


@router.get("/packs/{slug}")
def read_one_pack(request: Request, slug: str) -> dict[str, object]:
    """`GET /api/packs/{slug}`：回显包体（S14 的 Mock 面板要读它）。"""
    container = get_container(request)
    pack = read_pack(container.connection, container.settings.blobs_dir, slug)
    if pack is None:
        raise AppError(ErrorCode.NOT_FOUND, "能力包不存在", {"slug": slug})
    return pack.model_dump(mode="json")
