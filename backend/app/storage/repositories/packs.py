"""`packs` 表读写（Q10 §3.1，S11：只存不用，装载推 S14）。

能力包是**纯数据**（Q1 D22）：`impl_ref` 必须是已注册工具名，因此写入时就按工具表校验，
不把坏引用留到运行期。包体本身落 `blobs/`（内容寻址），索引行只存摘要与引用。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.compiler.document import canonical_json
from app.contracts.api import PackSummary
from app.contracts.packs import CapabilityPack
from app.parts.tools_registry import ToolRegistry
from app.storage.blobs import put_blob, read_blob


class PackValidationError(RuntimeError):
    """包内容不合法（未知 impl_ref 等）；API 映射 422。"""


def pack_config_hash(pack: CapabilityPack) -> str:
    """输出：包内容的稳定摘要（与图 config_hash 同族算法，各自独立命名空间）。"""
    payload = canonical_json(pack.model_dump(mode="json"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def validate_pack(pack: CapabilityPack, tool_registry: ToolRegistry, registry: Any = None) -> None:
    """异常：`impl_ref` 未注册、`node_defaults` 指到不存在的零件或字段时抛 ``PackValidationError``。

    D155：包既然能给零件配置兜底，就必须说清兜的是**哪个零件的哪个字段**——
    写错名字不会运行期炸，只会永远不生效（静默失效最难查），所以在这就拒。
    """
    unknown = sorted(
        {tool.impl_ref for tool in pack.tools if not tool_registry.has(tool.impl_ref)}
    )
    if unknown:
        raise PackValidationError(
            f"impl_ref 未注册：{', '.join(unknown)}（能力包必须保持纯数据，只能用已注册工具名）"
        )
    if registry is None or not pack.node_defaults:
        return
    for part_id, defaults in sorted(pack.node_defaults.items()):
        if not registry.has_node(part_id, 1):
            raise PackValidationError(
                f"node_defaults 引用了不存在的零件：{part_id}（内置零件版本均为 1）"
            )
        fields = registry.node(part_id, 1).config_model
        declared = set(fields.model_fields) if fields is not None else set()
        stray = sorted(key for key in defaults if key not in declared)
        if stray:
            raise PackValidationError(
                f"零件 {part_id} 没有这些配置字段：{', '.join(stray)}"
                "（包默认值必须写在该零件的 config_schema 里）"
            )


def upsert_pack(
    connection: sqlite3.Connection,
    write_lock: threading.Lock,
    *,
    pack: CapabilityPack,
    blobs_dir: Path,
    tool_registry: ToolRegistry,
    registry: Any = None,
) -> PackSummary:
    """写入/覆盖一个包；输出：列表项。异常：校验失败抛 ``PackValidationError``。"""
    validate_pack(pack, tool_registry, registry)
    text = json.dumps(pack.model_dump(mode="json"), sort_keys=True, indent=2)
    digest, _created = put_blob(blobs_dir, text)
    now = datetime.now(UTC).isoformat()
    with write_lock:
        with connection:
            previous = connection.execute(
                "SELECT blob_hash FROM packs WHERE slug = ?", (pack.slug,)
            ).fetchone()
            connection.execute(
                "INSERT OR REPLACE INTO packs (slug, config_hash, blob_hash, updated_at)"
                " VALUES (?, ?, ?, ?)",
                (pack.slug, pack_config_hash(pack), digest, now),
            )
            connection.execute(
                "DELETE FROM blob_refs WHERE owner_kind = 'pack' AND owner_id = ?",
                (pack.slug,),
            )
            connection.execute(
                "INSERT INTO blob_refs (hash, owner_kind, owner_id) VALUES (?, 'pack', ?)",
                (digest, pack.slug),
            )
    if previous is not None and previous["blob_hash"] != digest:
        _drop_unreferenced(connection, write_lock, previous["blob_hash"])
    return PackSummary(
        slug=pack.slug,
        label=pack.label,
        config_hash=pack_config_hash(pack),
        updated_at=datetime.fromisoformat(now),
        tool_count=len(pack.tools),
    )


def _drop_unreferenced(
    connection: sqlite3.Connection, write_lock: threading.Lock, digest: str
) -> None:
    """旧版本 blob 没人引用了就删掉（Q1 D21 引用差集）。"""
    with write_lock:
        refs = connection.execute("SELECT COUNT(*) AS n FROM blob_refs WHERE hash = ?", (digest,))
        count = int(refs.fetchone()["n"])
        if count == 0:
            with connection:
                connection.execute("DELETE FROM blobs WHERE hash = ?", (digest,))


def list_packs(connection: sqlite3.Connection, blobs_dir: Path) -> list[PackSummary]:
    """输出：全部包（按 slug 升序）。包体读不出来时跳过并留空计数。"""
    rows = connection.execute("SELECT * FROM packs ORDER BY slug").fetchall()
    items: list[PackSummary] = []
    for row in rows:
        payload = _read_pack_body(connection, blobs_dir, str(row["blob_hash"]))
        items.append(
            PackSummary(
                slug=str(row["slug"]),
                label=str(payload.get("label") or row["slug"]),
                config_hash=str(row["config_hash"]),
                updated_at=datetime.fromisoformat(str(row["updated_at"])),
                tool_count=len(payload.get("tools") or []),
            )
        )
    return items


def read_pack(
    connection: sqlite3.Connection, blobs_dir: Path, slug: str
) -> CapabilityPack | None:
    """输出：包体；slug 不存在返回 None。异常：内容不合法时由 Pydantic 抛。"""
    row = connection.execute(
        "SELECT blob_hash FROM packs WHERE slug = ?", (slug,)
    ).fetchone()
    if row is None:
        return None
    body = _read_pack_body(connection, blobs_dir, str(row["blob_hash"]))
    return CapabilityPack.model_validate(body)


def _read_pack_body(
    connection: sqlite3.Connection, blobs_dir: Path, digest: str
) -> dict[str, Any]:
    path = blobs_dir / f"{digest}.json"
    if not path.exists():
        return {}
    del connection  # blob 文件是真相源，这里不需要索引
    return json.loads(read_blob(blobs_dir, digest))


__all__ = [
    "PackValidationError",
    "list_packs",
    "pack_config_hash",
    "read_pack",
    "upsert_pack",
    "validate_pack",
]
