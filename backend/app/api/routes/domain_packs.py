"""内置领域能力包（M7）：只读；不落库、不需要安装。

前端用它做“领域包”选择；图通过 `document.packs` 引用 slug，运行时由
`load_installed` 回落到内置包。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.contracts.api import DomainPackList, DomainPackSummary
from app.contracts.packs import CapabilityPack
from app.core.errors import AppError, ErrorCode
from app.packs.builtin import BUILTIN_PACKS, builtin_pack

router = APIRouter(tags=["domain-packs"])


@router.get("/domain-packs", response_model=DomainPackList)
def list_domain_packs() -> DomainPackList:
    """输出：内置领域包概览。"""
    items: list[DomainPackSummary] = []
    for slug, pack in sorted(BUILTIN_PACKS.items()):
        if slug == "general":
            continue
        guard_defaults = (pack.node_defaults.get("guard") or {}).get("rules") or []
        items.append(
            DomainPackSummary(
                slug=slug,
                label=pack.label,
                description=pack.description,
                tool_count=len(pack.tools),
                rule_count=len(pack.rules),
                guard_rules=[str(item) for item in guard_defaults],
                parts=sorted(pack.node_defaults),
                prompts=sorted(pack.prompts),
            )
        )
    return DomainPackList(packs=items)


@router.get("/domain-packs/{slug}", response_model=CapabilityPack)
def read_domain_pack(slug: str) -> CapabilityPack:
    """输出：完整内置包体；异常：不存在 404。"""
    pack = builtin_pack(slug)
    if pack is None:
        raise AppError(ErrorCode.NOT_FOUND, "领域包不存在", {"slug": slug})
    return pack
