"""两阶段回收（Q10 §3.1，S11；Q1 D8/D10/D20）。

阶段①（checkpoint）：每个 graph 只保留最近 `settings.snapshot_limit`(15) 条**非 pinned** 运行，
  以及超过 `settings.snapshot_ttl_days`(7) 的；命中的删 `runs/<id>/` 下的 checkpoint/mock 文件，
  置 `checkpoint_deleted=1`（`meta.json` 保留：快照身份要能一直说出来，D42）。
阶段②（trace）：超过 `settings.trace_ttl_days`(30) 的非 pinned 运行，删
  `data/traces/<run_id>.jsonl` + `runs/<id>/` 残留目录，置 `trace_deleted=1`。
pinned（≤ `settings.pin_limit`=5）**永久豁免**，两个阶段都跳过。

裁决落地说明（Q10 §8.2.1 登记）：§3.1 同时写了"删 runs 行"和"置 trace_deleted"，
两者互斥——行没了标志就没地方放，工作区历史也会凭空消失。这里选择**保留行 + 置标志**，
`GET /api/runs/{id}/trace` 因此返回 404 而不是 500，列表里仍能看到"这条跑过、trace 已回收"。
"""

from __future__ import annotations

import shutil
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.contracts.api import RetentionReport
from app.runtime.checkpoints import drop_thread
from app.storage.blobs import blob_path

RUN_TIME_FILES = ("mock.json", "checkpoint.json")


@dataclass
class SweepCounters:
    """一次回收的计数（也是测试断言的抓手）。"""

    checkpoints_deleted: int = 0
    traces_deleted: int = 0
    runs_expired: int = 0
    blobs_deleted: int = 0
    skipped_pinned: int = 0
    removed_run_ids: list[str] = field(default_factory=list)

    def as_report(self) -> RetentionReport:
        return RetentionReport(
            checkpoints_deleted=self.checkpoints_deleted,
            traces_deleted=self.traces_deleted,
            runs_expired=self.runs_expired,
            blobs_deleted=self.blobs_deleted,
            skipped_pinned=self.skipped_pinned,
        )


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


def sweep_checkpoints(
    connection: sqlite3.Connection,
    write_lock: threading.Lock,
    settings: Any,
    *,
    now: datetime | None = None,
    counters: SweepCounters | None = None,
) -> SweepCounters:
    """阶段①：每 graph 保留最近 N 条 + TTL 内的非 pinned 运行的文件。"""
    stats = counters or SweepCounters()
    moment = now or datetime.now(UTC)
    cutoff = _iso(moment - timedelta(days=settings.snapshot_ttl_days))
    rows = connection.execute(
        "SELECT run_id, graph_id, created_at, pinned, checkpoint_deleted FROM runs"
        " WHERE status NOT IN ('running', 'awaiting_input') ORDER BY graph_id, created_at DESC"
    ).fetchall()

    per_graph: dict[str, int] = {}
    for row in rows:
        graph_id = str(row["graph_id"])
        rank = per_graph.get(graph_id, 0)  # 0 = 最近一条
        per_graph[graph_id] = rank + 1
        if bool(row["pinned"]):
            stats.skipped_pinned += 1
            continue
        if bool(row["checkpoint_deleted"]):
            continue
        inside_count = rank < settings.snapshot_limit
        inside_ttl = str(row["created_at"]) >= cutoff
        if inside_count and inside_ttl:
            continue
        removed = _delete_run_files(settings.runs_dir / str(row["run_id"]), keep_meta=True)
        del removed  # 有没有文件可删都要置标志：回放页据此说明"checkpoint 已回收"
        # S12：checkpoint 从 runs/<id>/ 搬进了 checkpoints.sqlite 的 thread。
        # 不删这里的话回收只清了目录，resume 的前置检查仍会说"现场还在"。
        drop_thread(Path(settings.data_dir), str(row["run_id"]))
        with write_lock:
            with connection:
                connection.execute(
                    "UPDATE runs SET checkpoint_deleted = 1 WHERE run_id = ?",
                    (str(row["run_id"]),),
                )
        stats.checkpoints_deleted += 1
    return stats


def sweep_traces(
    connection: sqlite3.Connection,
    write_lock: threading.Lock,
    settings: Any,
    *,
    now: datetime | None = None,
    counters: SweepCounters | None = None,
) -> SweepCounters:
    """阶段②：TTL 外的非 pinned 运行删 trace 与目录残留，置 trace_deleted。"""
    stats = counters or SweepCounters()
    moment = now or datetime.now(UTC)
    cutoff = _iso(moment - timedelta(days=settings.trace_ttl_days))
    rows = connection.execute(
        "SELECT run_id, pinned, trace_deleted, created_at FROM runs"
        " WHERE status NOT IN ('running', 'awaiting_input')"
    ).fetchall()
    for row in rows:
        run_id = str(row["run_id"])
        if bool(row["pinned"]):
            continue
        if bool(row["trace_deleted"]):
            continue
        if str(row["created_at"]) >= cutoff:
            continue
        trace = settings.traces_dir / f"{run_id}.jsonl"
        if trace.exists():
            trace.unlink()
            stats.traces_deleted += 1
        directory = settings.runs_dir / run_id
        if directory.exists():
            shutil.rmtree(directory, ignore_errors=True)
        with write_lock:
            with connection:
                connection.execute(
                    "UPDATE runs SET trace_deleted = 1 WHERE run_id = ?", (run_id,)
                )
                connection.execute("DELETE FROM blob_refs WHERE owner_kind = 'graph'")
        stats.runs_expired += 1
    return stats


def collect_orphan_blobs(connection: sqlite3.Connection, blobs_dir: Path) -> list[str]:
    """输出：没有任何引用、且磁盘上还存在的 blob 摘要（Q1 D21 的差集 GC）。"""
    referenced = {row["hash"] for row in connection.execute("SELECT DISTINCT hash FROM blob_refs")}
    on_disk = {
        path.name.removesuffix(".json")
        for path in blobs_dir.glob("*.json")
        if blobs_dir.exists()
    }
    # 表里有记录但没人引用 = 孤儿；文件名去掉 `.json` 才是摘要本身
    return sorted(on_disk - referenced)


def gc_blobs(
    connection: sqlite3.Connection,
    write_lock: threading.Lock,
    settings: Any,
    *,
    counters: SweepCounters | None = None,
) -> SweepCounters:
    """删孤儿 blob 文件与其索引行。"""
    stats = counters or SweepCounters()
    for digest in collect_orphan_blobs(connection, settings.blobs_dir):
        path = blob_path(settings.blobs_dir, digest)
        if path.exists():
            path.unlink()
        with write_lock:
            with connection:
                connection.execute("DELETE FROM blobs WHERE hash = ?", (digest,))
        stats.blobs_deleted += 1
    return stats


def run_retention(
    connection: sqlite3.Connection,
    write_lock: threading.Lock,
    settings: Any,
    *,
    now: datetime | None = None,
) -> SweepCounters:
    """输出：两阶段 + blob GC 的合并计数（手动端点与后台任务共用）。"""
    stats = sweep_checkpoints(connection, write_lock, settings, now=now)
    sweep_traces(connection, write_lock, settings, now=now, counters=stats)
    gc_blobs(connection, write_lock, settings, counters=stats)
    return stats


def _delete_run_files(directory: Path, *, keep_meta: bool) -> bool:
    """删运行目录里的 checkpoint/mock 文件；输出：是否真的删掉了东西。"""
    if not directory.exists():
        return False
    removed = False
    for name in RUN_TIME_FILES:
        target = directory / name
        if target.exists():
            target.unlink()
            removed = True
    if not keep_meta:
        shutil.rmtree(directory, ignore_errors=True)
        return True
    return removed


__all__ = [
    "SweepCounters",
    "collect_orphan_blobs",
    "gc_blobs",
    "run_retention",
    "sweep_checkpoints",
    "sweep_traces",
]
