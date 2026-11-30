"""`GET /api/templates`（Q1 §17.5 D35 / Q3 §3.5）。"""

from __future__ import annotations

from fastapi import APIRouter

from app.contracts.api import TemplateList, TemplateSummary
from app.generators.template import load_templates

router = APIRouter(tags=["templates"])


@router.get("/templates", response_model=TemplateList)
def list_templates() -> TemplateList:
    """输出：模板元数据，按 id 升序；异常：模板文件缺字段时抛 ``TemplateError``。"""
    return TemplateList(
        templates=[
            TemplateSummary(
                id=template.id,
                label=template.label,
                description=template.description,
                pattern=template.pattern,
                requires_output_guard=template.requires_output_guard,
            )
            for template in load_templates()
        ]
    )
