"""内容寻址存储最小版（Q4 §2.3 / D53）。

blob 文件名 `data/blobs/<sha256(文本字节)>.json`；相同内容只存一份。
写入用「临时文件 + rename」保证读者看不到半截文件；删除必须经引用检查。
"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

_BLOB_SUFFIX = ".json"


def blob_path(blobs_dir: Path, digest: str) -> Path:
    """输出：blob 文件路径。"""
    return blobs_dir / f"{digest}{_BLOB_SUFFIX}"


def put_blob(blobs_dir: Path, text: str) -> tuple[str, bool]:
    """内容寻址写入。

    输入：blob 目录与文本；输出：`(sha256, 是否本次新建)`；
    异常：磁盘写入失败抛 ``OSError``（此时事务尚未开始，无需补偿）。
    """
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    target = blob_path(blobs_dir, digest)
    if target.exists():
        return digest, False
    blobs_dir.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(target)
    return digest, True


def read_blob(blobs_dir: Path, digest: str) -> str:
    """读取 blob 文本；异常：文件不存在抛 ``KeyError``（路由映射为 404）。"""
    target = blob_path(blobs_dir, digest)
    if not target.exists():
        raise KeyError(digest)
    return target.read_text(encoding="utf-8")


def other_references_exist(
    connection: sqlite3.Connection, digest: str, *, exclude_owner: str | None = None
) -> bool:
    """判断该 blob 是否还被别的 owner 引用（补偿判据，Q4 §2.3 第 3 步）。"""
    rows = connection.execute(
        "SELECT owner_id FROM blob_refs WHERE hash = ?", (digest,)
    ).fetchall()
    owners = {row["owner_id"] for row in rows}
    if exclude_owner is not None:
        owners.discard(exclude_owner)
    return bool(owners)


def delete_blob_if_unreferenced(
    connection: sqlite3.Connection,
    blobs_dir: Path,
    digest: str,
    *,
    exclude_owner: str | None = None,
) -> bool:
    """仅在无其他引用时删除 blob 文件；输出：是否真的删了。"""
    if other_references_exist(connection, digest, exclude_owner=exclude_owner):
        return False
    target = blob_path(blobs_dir, digest)
    if not target.exists():
        return False
    target.unlink()
    return True
