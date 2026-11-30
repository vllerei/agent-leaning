"""零件目录端点（Q1 D9 三数组 + Q2 §2.7 + Q3 §4.6 状态码分派）。"""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.api.deps import get_registry
from app.contracts.api import PartsCatalog, PartVersions, build_catalog
from app.core.errors import AppError, ErrorCode

router = APIRouter(tags=["parts"])

VERSION_KINDS: frozenset[str] = frozenset({"node", "router", "reducer"})
"""路径参数允许的 kind 全集：`reducer` 合法但**不支持版本化**（Q2-3）。"""


@router.get("/parts", response_model=PartsCatalog)
def list_parts(request: Request) -> PartsCatalog:
    """输出：`{nodes, routers, reducers}` 三数组，各自稳定排序。"""
    return build_catalog(get_registry(request))


@router.get("/parts/{kind}/{part_id}/versions", response_model=PartVersions)
def list_part_versions(kind: str, part_id: str, request: Request) -> PartVersions:
    """输出：`{kind, id, versions}`；异常与状态码见 Q3 §4.6。

    - `kind` 不在 `{node, router, reducer}` → 422（客户端构造了非法路径参数）；
    - `kind=reducer` → 404 且 message 写明不参与版本化；
    - 合法 kind + 未注册 id → 404。
    """
    if kind not in VERSION_KINDS:
        raise AppError(
            ErrorCode.VALIDATION_FAILED,
            f"非法的零件类型：{kind}",
            {"kind": kind, "allowed": sorted(VERSION_KINDS)},
        )
    try:
        versions = get_registry(request).versions(kind, part_id)
    except LookupError as exc:
        raise AppError(
            ErrorCode.NOT_FOUND,
            f"零件版本不可用：{exc}",
            {"kind": kind, "id": part_id},
        ) from exc
    return PartVersions(kind=kind, id=part_id, versions=versions)  # type: ignore[arg-type]
