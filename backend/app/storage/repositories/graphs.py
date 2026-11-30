"""`graphs` 的文件真相源与索引事务（Q5 §2 / O1 / D60）。

`data/graphs/<graph_id>/<revision>.json` 是唯一内容来源（`dump_document` 全量含 `ui.layout`，
见 Q5 R3）；`graphs.content_hash` = 该文件字节的 sha256。blob/blob_refs 不再参与 graph 存储。

事务口径：**先写文件 → 单事务 INSERT graphs → 失败时删除本次新建的文件**。
补偿只在「该 revision 文件由本次调用创建」时删除已存在文件，且失败只记日志不掩盖原异常。
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from app.compiler.document import (
    config_hash,
    document_hash,
    dump_document,
    load_document,
    state_schema_hash,
)
from app.contracts.api import (
    GraphDetail,
    GraphDiff,
    GraphDiffEntry,
    GraphList,
    GraphListItem,
    GraphSummary,
    GraphVersion,
    RunStatusName,
)
from app.contracts.graph_document import GraphDocument
from app.core.clock import SystemClock

if TYPE_CHECKING:
    from app.parts.registry import Registry

logger = logging.getLogger("app.storage.repositories.graphs")


class GraphConflictError(RuntimeError):
    """同一 `(graph_id, revision)` 已存在（主键冲突）。"""


class GraphFileMissingError(LookupError):
    """索引行在但 graph 文件不见了；视为资源不存在（路由映射 404）。

    基类必须是 ``LookupError``：路由层六处读图都按"文件缺失 → 404/None"写（含 Q12 D133 的
    "当前图定义读不到要显式拒绝"），挂在 ``RuntimeError`` 上时那些 except 全部落空，
    读不到文件的表现是 500 而不是拒绝。
    """


def _iso(moment: datetime) -> str:
    return moment.isoformat()


def _parse(text: str) -> datetime:
    return datetime.fromisoformat(text)


def graph_file_path(graphs_dir: Path, graph_id: str, revision: int) -> Path:
    """输出：graph 文件路径 `data/graphs/<graph_id>/<revision>.json`。"""
    return graphs_dir / graph_id / f"{revision}.json"


def write_graph_file(graphs_dir: Path, doc: GraphDocument) -> tuple[Path, bool, str]:
    """写入 graph 文件。

    输出：`(路径, 是否本次新建, 文件字节 sha256)`；异常：磁盘不可写抛 ``OSError``
    （此时事务尚未开始，无需补偿）。
    """
    text = dump_document(doc)
    payload = text.encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()
    path = graph_file_path(graphs_dir, doc.graph_id, doc.revision)
    if path.exists():
        return path, False, digest
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(payload)
    temporary.replace(path)
    return path, True, digest


def read_graph_document(graphs_dir: Path, graph_id: str, revision: int) -> GraphDocument:
    """读取并还原 graph 文件；异常：文件缺失抛 ``GraphFileMissingError``。"""
    path = graph_file_path(graphs_dir, graph_id, revision)
    if not path.exists():
        raise GraphFileMissingError(f"graph 文件缺失：{path}")
    return load_document(path.read_text(encoding="utf-8"))


def save_graph(
    connection: sqlite3.Connection,
    write_lock: threading.Lock,
    *,
    doc: GraphDocument,
    graphs_dir: Path,
    registry: Registry,
    pack_hashes: Mapping[str, str] | None = None,
) -> GraphSummary:
    """写文件 + 同事务写索引行。

    输入：连接、全局写锁、待存文档（revision 已由调用方定）、graph 目录、
    注册表（`config_hash` 需要版本解析，Q2 D41 / R2）；
    输出：`GraphSummary`；异常：主键冲突抛 ``GraphConflictError``，其他失败原样抛出。
    """
    path, created, content_digest = write_graph_file(graphs_dir, doc)
    digest = config_hash(doc, registry, pack_hashes=pack_hashes)
    now = SystemClock().now()
    timestamp = _iso(now)

    with write_lock:
        try:
            with connection:
                connection.execute(
                    "INSERT INTO graphs (graph_id, revision, label, config_hash, content_hash,"
                    " packs, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        doc.graph_id,
                        doc.revision,
                        doc.label,
                        digest,
                        content_digest,
                        json.dumps(doc.packs, ensure_ascii=False),
                        timestamp,
                        timestamp,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            _compensate(path, created)
            raise GraphConflictError(
                f"图版本已存在：{doc.graph_id}@{doc.revision}"
            ) from exc
        except Exception:
            _compensate(path, created)
            raise

    return GraphSummary(
        graph_id=doc.graph_id,
        revision=doc.revision,
        label=doc.label,
        config_hash=digest,
        updated_at=now,
    )


def _compensate(path: Path, created: bool) -> None:
    """事务失败后删除本次新建的 graph 文件；异常：删除失败只记日志，不掩盖原异常。"""
    if not created:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.exception(
            "graph 文件补偿失败",
            extra={"event": "graph_compensation", "code": "GRAPH_COMPENSATION_FAILED"},
        )


def get_graph_row(
    connection: sqlite3.Connection, graph_id: str, revision: int | None = None
) -> sqlite3.Row | None:
    """输出：指定版本或最新版本索引行；不存在返回 None。"""
    if revision is None:
        return connection.execute(
            "SELECT * FROM graphs WHERE graph_id = ? ORDER BY revision DESC LIMIT 1",
            (graph_id,),
        ).fetchone()
    return connection.execute(
        "SELECT * FROM graphs WHERE graph_id = ? AND revision = ?",
        (graph_id, revision),
    ).fetchone()


def get_latest_revision(connection: sqlite3.Connection, graph_id: str) -> int | None:
    """输出：该图最新 revision；无记录返回 None。"""
    row = connection.execute(
        "SELECT MAX(revision) AS revision FROM graphs WHERE graph_id = ?", (graph_id,)
    ).fetchone()
    if row is None or row["revision"] is None:
        return None
    return int(row["revision"])


def list_graphs(
    connection: sqlite3.Connection, limit: int, offset: int
) -> tuple[list[GraphListItem], int]:
    """输出：按 `updated_at desc` 的图列表与总数（每图取最新 revision 的元数据）。"""
    rows = connection.execute(
        "SELECT graph_id, MAX(label) AS label, MAX(revision) AS latest_revision,"
        " MAX(updated_at) AS updated_at"
        " FROM graphs GROUP BY graph_id"
        " ORDER BY updated_at DESC, graph_id ASC LIMIT ? OFFSET ?",
        (limit, offset),
    ).fetchall()
    total_row = connection.execute(
        "SELECT COUNT(DISTINCT graph_id) AS total FROM graphs"
    ).fetchone()
    items: list[GraphListItem] = []
    for row in rows:
        graph_id = str(row["graph_id"])
        latest = get_graph_row(connection, graph_id, int(row["latest_revision"]))
        packs: list[str] = []
        if latest is not None and "packs" in latest.keys():
            try:
                packs = sorted({str(item) for item in json.loads(latest["packs"] or "[]")})
            except json.JSONDecodeError:
                packs = []
        last = connection.execute(
            "SELECT status FROM runs WHERE graph_id = ? ORDER BY created_at DESC LIMIT 1",
            (graph_id,),
        ).fetchone()
        items.append(
            GraphListItem(
                graph_id=graph_id,
                label=row["label"],
                latest_revision=int(row["latest_revision"]),
                updated_at=_parse(row["updated_at"]),
                pack_slugs=packs,
                last_run_status=cast(RunStatusName, str(last["status"])) if last else None,
            )
        )
    return items, int(total_row["total"])


def list_versions(connection: sqlite3.Connection, graph_id: str) -> list[GraphVersion]:
    """输出：某图的全部 revision（新的在前，Q10 §3.1 `/versions`）。"""
    rows = connection.execute(
        "SELECT revision, label, config_hash, created_at, updated_at FROM graphs"
        " WHERE graph_id = ? ORDER BY revision DESC",
        (graph_id,),
    ).fetchall()
    return [
        GraphVersion(
            revision=int(row["revision"]),
            label=str(row["label"]),
            config_hash=str(row["config_hash"]),
            created_at=_parse(row["created_at"]),
            updated_at=_parse(row["updated_at"]),
        )
        for row in rows
    ]


def diff_documents(
    *, graph_id: str, from_revision: int, to_revision: int, before: Any, after: Any
) -> GraphDiff:
    """输出：两个 revision 的结构化差异（Q11 D125：含 label，不含 ui 布局——布局不是语义）。"""
    entries: list[GraphDiffEntry] = []

    def key_list(document: Any, attr: str, key: str) -> dict[str, Any]:
        return {getattr(item, key): item for item in getattr(document, attr)}

    before_nodes, after_nodes = key_list(before, "nodes", "id"), key_list(after, "nodes", "id")
    for node_id in sorted(set(before_nodes) - set(after_nodes)):
        entries.append(GraphDiffEntry(path=f"nodes[{node_id}]", change="removed"))
    for node_id in sorted(set(after_nodes) - set(before_nodes)):
        entries.append(
            GraphDiffEntry(
                path=f"nodes[{node_id}]",
                change="added",
                after=after_nodes[node_id].model_dump(mode="json"),
            )
        )
    for node_id in sorted(set(before_nodes) & set(after_nodes)):
        left = before_nodes[node_id].model_dump(mode="json")
        right = after_nodes[node_id].model_dump(mode="json")
        if left != right:
            entries.append(
                GraphDiffEntry(
                    path=f"nodes[{node_id}]",
                    change="changed",
                    before=left,
                    after=right,
                )
            )

    before_edges, after_edges = key_list(before, "edges", "id"), key_list(after, "edges", "id")
    for edge_id in sorted(set(before_edges) - set(after_edges)):
        entries.append(GraphDiffEntry(path=f"edges[{edge_id}]", change="removed"))
    for edge_id in sorted(set(after_edges) - set(before_edges)):
        entries.append(
            GraphDiffEntry(
                path=f"edges[{edge_id}]",
                change="added",
                after=after_edges[edge_id].model_dump(mode="json"),
            )
        )
    for edge_id in sorted(set(before_edges) & set(after_edges)):
        left = before_edges[edge_id].model_dump(mode="json")
        right = after_edges[edge_id].model_dump(mode="json")
        if left != right:
            entries.append(
                GraphDiffEntry(path=f"edges[{edge_id}]", change="changed", before=left, after=right)
            )

    before_channels = dict(before.state.channels)
    after_channels = dict(after.state.channels)
    for name in sorted(set(before_channels) - set(after_channels)):
        entries.append(GraphDiffEntry(path=f"state.channels[{name}]", change="removed"))
    for name in sorted(set(after_channels) - set(before_channels)):
        entries.append(
            GraphDiffEntry(
                path=f"state.channels[{name}]",
                change="added",
                after=after_channels[name].model_dump(mode="json"),
            )
        )
    for name in sorted(set(before_channels) & set(after_channels)):
        left = before_channels[name].model_dump(mode="json")
        right = after_channels[name].model_dump(mode="json")
        if left != right:
            entries.append(
                GraphDiffEntry(
                    path=f"state.channels[{name}]", change="changed", before=left, after=right
                )
            )

    if before.label != after.label:
        entries.append(
            GraphDiffEntry(path="label", change="changed", before=before.label, after=after.label)
        )

    left_limits = before.limits.model_dump(mode="json")
    right_limits = after.limits.model_dump(mode="json")
    if left_limits != right_limits:
        entries.append(
            GraphDiffEntry(
                path="limits", change="changed", before=left_limits, after=right_limits
            )
        )

    return GraphDiff(
        graph_id=graph_id,
        from_revision=from_revision,
        to_revision=to_revision,
        changed=bool(entries),
        entries=entries,
    )


def summary_from_row(row: sqlite3.Row) -> GraphSummary:
    """索引行 -> `GraphSummary`。"""
    return GraphSummary(
        graph_id=row["graph_id"],
        revision=int(row["revision"]),
        label=row["label"],
        config_hash=row["config_hash"],
        updated_at=_parse(row["updated_at"]),
    )


def detail_from_row(
    row: sqlite3.Row,
    *,
    document: GraphDocument,
    latest_revision: int,
    registry: Registry,
    pack_hashes: Mapping[str, str] | None = None,
) -> GraphDetail:
    """索引行 + 文件还原的文档 -> `GraphDetail`；三个 hash 读时计算（Q5 R3 投影口径）。"""
    return GraphDetail(
        document=document,
        revision=int(row["revision"]),
        latest_revision=latest_revision,
        config_hash=config_hash(document, registry, pack_hashes=pack_hashes),
        state_schema_hash=state_schema_hash(document),
        document_hash=document_hash(document),
        updated_at=_parse(row["updated_at"]),
    )


def graph_list_payload(items: list[GraphListItem], total: int) -> GraphList:
    """输出：`GET /api/graphs` 响应体。"""
    return GraphList(graphs=items, total=total)
