"""workspace 文件选择器端点：只读列目录，限制在工作区根内。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_container
from app.core.errors import AppError, ErrorCode

router = APIRouter(tags=["workspace"])


class WorkspaceWriteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=500)
    content: str = Field(default="", max_length=1_000_000)


class WorkspaceImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=0, max_length=1_000_000)


def _jail(root: Path, relative: str) -> Path:
    base = root.resolve()
    target = (base / (relative or ".")).resolve()
    if target != base and base not in target.parents:
        raise AppError(ErrorCode.VALIDATION_FAILED, f"路径逃逸 workspace：{relative}")
    return target


@router.get("/workspace/files")
def list_workspace(request: Request, path: str = "", deep: bool = False) -> dict[str, Any]:
    """输出：工作区某目录下的文件/子目录；用于节点配置的路径选择。"""
    settings = get_container(request).settings
    root = settings.workspace_dir
    root.mkdir(parents=True, exist_ok=True)
    target = _jail(root, path)
    if not target.exists() or not target.is_dir():
        raise AppError(ErrorCode.NOT_FOUND, f"工作区目录不存在：{path or '.'}")
    items: list[dict[str, Any]] = []
    children = target.rglob("*") if deep else target.iterdir()
    for child in sorted(children, key=lambda item: (not item.is_dir(), item.as_posix().lower())):
        try:
            relative = child.relative_to(root.resolve()).as_posix()
        except ValueError:
            continue
        if len(items) >= 500:
            break
        try:
            stat = child.stat()
            size = 0 if child.is_dir() else int(stat.st_size)
            modified_at = datetime.fromtimestamp(stat.st_mtime, UTC).isoformat()
        except OSError:
            size = 0
            modified_at = ""
        items.append({
            "name": child.name + ("/" if child.is_dir() else ""),
            "path": relative + ("/" if child.is_dir() else ""),
            "dir": child.is_dir(),
            "size": size,
            "modified_at": modified_at,
        })
    return {
        "root": str(root.resolve()),
        "path": (
            target.relative_to(root.resolve()).as_posix()
            if target != root.resolve()
            else ""
        ),
        "items": items,
    }


@router.get("/workspace/file")
def read_workspace_file(request: Request, path: str) -> dict[str, Any]:
    """读取 workspace 内的文本文件，供前端文件面板预览。"""
    settings = get_container(request).settings
    root = settings.workspace_dir
    target = _jail(root, path)
    if not target.is_file():
        raise AppError(ErrorCode.NOT_FOUND, f"文件不存在：{path}")
    if target.stat().st_size > 1_000_000:
        raise AppError(ErrorCode.VALIDATION_FAILED, "文件超过 1MB，暂不预览")
    try:
        content = target.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise AppError(ErrorCode.VALIDATION_FAILED, "二进制文件暂不支持预览") from exc
    return {
        "path": target.relative_to(root.resolve()).as_posix(),
        "bytes": target.stat().st_size,
        "content": content,
    }


@router.put("/workspace/file")
def write_workspace_file(request: Request, body: WorkspaceWriteRequest) -> dict[str, Any]:
    """保存/新建 workspace 内文本文件；路径必须留在工作区内。"""
    settings = get_container(request).settings
    root = settings.workspace_dir
    root.mkdir(parents=True, exist_ok=True)
    target = _jail(root, body.path)
    if target == root.resolve() or target.is_dir():
        raise AppError(ErrorCode.VALIDATION_FAILED, "path 必须是文件路径")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body.content, encoding="utf-8")
    return {
        "path": target.relative_to(root.resolve()).as_posix(),
        "bytes": len(body.content.encode("utf-8")),
    }


@router.post("/workspace/import")
def import_workspace_file(request: Request, body: WorkspaceImportRequest) -> dict[str, Any]:
    """把前端读取的文本文件保存到 workspace；只允许相对路径，不能覆盖已存在文件。"""
    settings = get_container(request).settings
    root = settings.workspace_dir
    root.mkdir(parents=True, exist_ok=True)
    relative = Path(body.filename.replace("\\", "/")).as_posix().lstrip("/")
    if not relative or relative.startswith("..") or "/../" in relative:
        raise AppError(ErrorCode.VALIDATION_FAILED, "文件名不能逃逸 workspace")
    target = _jail(root, relative)
    if target.exists():
        raise AppError(ErrorCode.VALIDATION_FAILED, f"文件已存在：{relative}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body.content, encoding="utf-8")
    return {"path": relative, "bytes": len(body.content.encode("utf-8"))}
