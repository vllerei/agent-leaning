"""拓扑模板 -> 图 JSON（Q1 D35 / Q3 §3.5）。

模板文件是**图 JSON，不是代码**（Q1 §14.2）。元数据字段 `id/label/description/pattern/
requires_output_guard` 供 `GET /api/templates` 与 L4 判定使用；`document` 是一份完整
GraphDocument，实例化时只覆盖 `graph_id`/`label`/`revision`/`ui.template_id`。

`approval` 模板需要 `human` 零件，属 S12（Q3 §3.5 已登记），本轮只有 linear 与 react。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.contracts.graph_document import GraphDocument

TEMPLATE_DIR = Path(__file__).with_name("templates")

METADATA_KEYS = ("id", "label", "description", "pattern", "requires_output_guard")


class TemplateError(RuntimeError):
    """模板文件缺字段或与图 JSON 不一致；异常一律 fail loudly。"""


@dataclass(frozen=True)
class Template:
    """一个模板的元数据 + 图 JSON 主体。"""

    id: str
    label: str
    description: str
    pattern: str
    requires_output_guard: bool
    document: dict[str, Any]


def load_templates(directory: Path | None = None) -> list[Template]:
    """输出：按 id 升序的模板列表；异常：元数据缺键或 id 不一致时抛 ``TemplateError``。"""
    root = directory if directory is not None else TEMPLATE_DIR
    templates: list[Template] = []
    for path in sorted(root.glob("*.json")):
        raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        missing = [key for key in METADATA_KEYS if key not in raw]
        if missing:
            raise TemplateError(f"模板 {path.name} 缺少元数据字段：{', '.join(missing)}")
        if raw["id"] != path.stem:
            raise TemplateError(f"模板 {path.name} 的 id 与文件名不一致：{raw['id']!r}")
        templates.append(
            Template(
                id=str(raw["id"]),
                label=str(raw["label"]),
                description=str(raw["description"]),
                pattern=str(raw["pattern"]),
                requires_output_guard=bool(raw["requires_output_guard"]),
                document=dict(raw.get("document") or {}),
            )
        )
    return templates


def template_by_id(template_id: str, directory: Path | None = None) -> Template:
    """输出：指定模板；异常：不存在时抛 ``TemplateError``。"""
    for template in load_templates(directory):
        if template.id == template_id:
            return template
    known = [template.id for template in load_templates(directory)]
    raise TemplateError(f"模板不存在：{template_id!r}，已知 {known}")


def instantiate(
    template_id: str,
    *,
    graph_id: str,
    label: str,
    revision: int = 1,
    directory: Path | None = None,
) -> GraphDocument:
    """把模板实例化成可保存的图文档。

    覆盖 `graph_id`/`label`/`revision`，写入 `ui.template_id` 与元数据里的
    `requires_output_guard`（Q1 §17.5 D35）；异常：模板缺失或文档非法时抛错。
    """
    template = template_by_id(template_id, directory)
    data = json.loads(json.dumps(template.document))
    data["graph_id"] = graph_id
    data["label"] = label
    data["revision"] = revision
    data["requires_output_guard"] = template.requires_output_guard
    ui = data.get("ui") or {}
    ui["template_id"] = template.id
    data["ui"] = ui
    return GraphDocument.model_validate(data)
