"""策略包目录端点（只读）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import AppError, ErrorCode
from app.skills import import_skill, load_skills

router = APIRouter(tags=["skills"])


class SkillImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=200_000)


@router.get("/skills")
def read_skills() -> dict[str, Any]:
    """输出：可挂载策略包列表。"""
    return {
        "skills": [
            {
                "id": skill.id,
                "label": skill.label,
                "description": skill.description,
                "tools": list(skill.tools),
            }
            for skill in load_skills().values()
        ]
    }


@router.post("/skills/import")
def upload_skill(body: SkillImportRequest) -> dict[str, Any]:
    """导入 Skill JSON；异常：id 非法、重复、缺 prompt。"""
    try:
        skill = import_skill(body.filename, body.content)
    except (ValueError, OSError) as exc:
        raise AppError(ErrorCode.VALIDATION_FAILED, str(exc)) from exc
    return {
        "id": skill.id,
        "label": skill.label,
        "description": skill.description,
        "tools": list(skill.tools),
    }
