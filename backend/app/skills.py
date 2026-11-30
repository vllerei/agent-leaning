"""可挂载 Skill 包：只读 JSON，注入系统提示；不是 MCP。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SKILLS_DIR = Path(__file__).resolve().parents[1] / "skills"
_SKILL_ID = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")


@dataclass(frozen=True)
class Skill:
    id: str
    label: str
    description: str
    prompt: str
    tools: tuple[str, ...]


def load_skills() -> dict[str, Skill]:
    """输出：id -> Skill；坏文件跳过，不让一个 skill 带崩启动。"""
    skills: dict[str, Skill] = {}
    if not SKILLS_DIR.exists():
        return skills
    for path in sorted(SKILLS_DIR.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            skill_id = str(payload["id"])
            skills[skill_id] = Skill(
                id=skill_id,
                label=str(payload.get("label") or skill_id),
                description=str(payload.get("description") or ""),
                prompt=str(payload.get("prompt") or ""),
                tools=tuple(str(item) for item in payload.get("tools") or []),
            )
        except (OSError, KeyError, ValueError, TypeError):
            continue
    return skills


def import_skill(filename: str, content: str) -> Skill:
    """导入一个 Skill JSON；只接受 id/label/description/prompt/tools，写入 skills/。"""
    payload = json.loads(content)
    if not isinstance(payload, dict):
        raise ValueError("Skill 必须是 JSON 对象")
    skill_id = str(payload.get("id") or Path(filename or "skill").stem).strip().lower()
    if not _SKILL_ID.fullmatch(skill_id):
        raise ValueError("skill id 只能是小写字母、数字、下划线或短横线，且以字母开头")
    target = SKILLS_DIR / f"{skill_id}.json"
    if target.exists():
        raise ValueError(f"Skill 已存在：{skill_id}")
    normalized: dict[str, Any] = {
        "id": skill_id,
        "label": str(payload.get("label") or skill_id),
        "description": str(payload.get("description") or ""),
        "prompt": str(payload.get("prompt") or ""),
        "tools": [str(item) for item in payload.get("tools") or []],
    }
    if not normalized["prompt"].strip():
        raise ValueError("Skill 必须有 prompt")
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(normalized, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return Skill(
        id=skill_id,
        label=normalized["label"],
        description=normalized["description"],
        prompt=normalized["prompt"],
        tools=tuple(normalized["tools"]),
    )


__all__ = ["SKILLS_DIR", "Skill", "import_skill", "load_skills"]
