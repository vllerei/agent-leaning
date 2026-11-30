#!/usr/bin/env python
"""旧 blob 存储遗留行的回填脚本（Q6 D72 / Z10）。

用途：Q5 O1 之后图定义以 `data/graphs/<id>/<rev>.json` 为唯一真相，但 S3 时代写的行
只有 blob 文件（`graphs.content_hash` 指向 `data/blobs/<hash>.json`）→ GET/运行 404。

**这是一次性手动脚本，不做进 migration**：迁移保持纯 SQL、不带文件 IO 副作用（Q6 §2）。
不删行、不改索引内容，只把缺失的图文件按 blob 内容补齐；blob 也不存在时报告缺项。

用法：
    cd backend && uv run python scripts/backfill_graph_files.py [--dry-run]
"""

from __future__ import annotations

import argparse
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

if __package__ in {None, ""}:  # 直接以脚本路径运行时补上 backend 到 sys.path
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import Settings, load_settings  # noqa: E402
from app.storage.repositories.graphs import graph_file_path  # noqa: E402


@dataclass(frozen=True)
class BackfillRow:
    """一个待回填的 graph 版本。"""

    graph_id: str
    revision: int
    content_hash: str
    action: str


def _rows(connection: sqlite3.Connection) -> Sequence[sqlite3.Row]:
    """输出：索引库全部 graph 版本行。"""
    connection.row_factory = sqlite3.Row
    return connection.execute(
        "SELECT graph_id, revision, content_hash FROM graphs ORDER BY graph_id, revision"
    ).fetchall()


def plan(connection: sqlite3.Connection, settings: Settings) -> list[BackfillRow]:
    """输出：每个版本的动作（`already` / `backfill` / `missing`）；异常：无。"""
    results: list[BackfillRow] = []
    for row in _rows(connection):
        target = graph_file_path(settings.graphs_dir, row["graph_id"], int(row["revision"]))
        if target.exists():
            results.append(
                BackfillRow(row["graph_id"], int(row["revision"]), row["content_hash"], "already")
            )
            continue
        blob = settings.blobs_dir / f"{row['content_hash']}.json"
        action = "backfill" if blob.exists() else "missing"
        results.append(
            BackfillRow(row["graph_id"], int(row["revision"]), row["content_hash"], action)
        )
    return results


def apply_plan(
    connection: sqlite3.Connection,
    settings: Settings,
    *,
    dry_run: bool = False,
) -> Mapping[str, int]:
    """按 plan 写图文件；输出：各动作计数；异常：磁盘不可写抛 ``OSError``（不静默降级）。"""
    counts = {"already": 0, "backfilled": 0, "missing": 0}
    for item in plan(connection, settings):
        if item.action == "already":
            counts["already"] += 1
            continue
        if item.action == "missing":
            counts["missing"] += 1
            continue
        source = settings.blobs_dir / f"{item.content_hash}.json"
        target = graph_file_path(settings.graphs_dir, item.graph_id, item.revision)
        if not dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
        counts["backfilled"] += 1
    return counts


def main(
    argv: list[str] | None = None,
    *,
    settings: Settings | None = None,
    connection: sqlite3.Connection | None = None,
) -> int:
    """CLI 入口；输出：进程返回码（0 成功，1 仍有缺项需人工处理）。

    `settings` / `connection` 可注入（测试用），默认从环境读并自开库。
    """
    parser = argparse.ArgumentParser(description="回填旧 blob 存储时代的 graph 文件")
    parser.add_argument("--dry-run", action="store_true", help="只报告，不写文件")
    arguments = parser.parse_args(argv)

    resolved = settings if settings is not None else load_settings()
    owned = connection is None
    handle = sqlite3.connect(str(resolved.db_path)) if owned else connection
    assert handle is not None
    try:
        counts = apply_plan(handle, resolved, dry_run=arguments.dry_run)
    finally:
        if owned:
            handle.close()

    prefix = "dry-run" if arguments.dry_run else "done"
    print(f"{prefix} already={counts['already']} backfilled={counts['backfilled']} "
          f"missing={counts['missing']}")
    return 1 if counts["missing"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
