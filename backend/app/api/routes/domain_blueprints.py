"""领域 Blueprint 目录（M8）：只读元数据，不执行、不建图。"""

from __future__ import annotations

from fastapi import APIRouter

from app.core.errors import AppError, ErrorCode
from app.domains.blueprints import (
    BUILTIN_BLUEPRINTS,
    DomainBlueprint,
    DomainBlueprintList,
    builtin_blueprint,
)

router = APIRouter(tags=["domain-blueprints"])


@router.get("/domain-blueprints", response_model=DomainBlueprintList)
def list_domain_blueprints() -> DomainBlueprintList:
    """输出：内置领域 Blueprint 列表。"""
    return DomainBlueprintList(
        blueprints=[
            item.model_copy(deep=True)
            for item in sorted(BUILTIN_BLUEPRINTS.values(), key=lambda x: x.id)
        ]
    )


@router.get("/domain-blueprints/{blueprint_id}", response_model=DomainBlueprint)
def read_domain_blueprint(blueprint_id: str) -> DomainBlueprint:
    """输出：单个 Blueprint；异常：不存在 404。"""
    item = builtin_blueprint(blueprint_id)
    if item is None:
        raise AppError(ErrorCode.NOT_FOUND, "领域 Blueprint 不存在", {"id": blueprint_id})
    return item
