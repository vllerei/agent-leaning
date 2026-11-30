"""`runs` 表读写（Q1 §10.2 表结构 / §10.3 事务 / Q6 §4.6）。

Q6 §4.8 的文件清单里没有这个仓库文件，但「运行开始写 run 目录 → 写 runs 行」和
「运行结束更新 runs 行 + meta.json」是 Q1 §10.3 的硬要求，所以按层拆分单独建文件。
所有写操作都在传入的全局写锁内执行（Q1 D44）。
"""

from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any

from app.contracts.api import RunListItem
from app.contracts.runs import RUN_STATUSES, RunRecord

COLUMNS = (
    "run_id",
    "graph_id",
    "revision",
    "config_hash",
    "state_schema_hash",
    "parts_versions",
    "mode",
    "scenario_hash",
    "trace_hash",
    "status",
    "pinned",
    "created_at",
    "updated_at",
)


class RunRecordError(RuntimeError):
    """runs 行写入失败（状态非法、主键冲突等）。"""


def record_values(record: RunRecord) -> tuple[Any, ...]:
    """输出：按 `COLUMNS` 顺序的插入参数。"""
    if record.status not in RUN_STATUSES:
        raise RunRecordError(f"非法运行状态：{record.status}")
    return (
        record.run_id,
        record.graph_id,
        record.revision,
        record.config_hash,
        record.state_schema_hash,
        json.dumps(record.parts_versions, sort_keys=True, ensure_ascii=False),
        record.mode,
        record.scenario_hash,
        record.trace_hash,
        record.status,
        int(record.pinned),
        record.created_at.isoformat(),
        record.updated_at.isoformat(),
    )


def insert_run(
    connection: sqlite3.Connection, write_lock: threading.Lock, record: RunRecord
) -> None:
    """写入 runs 行；异常：重复 run_id 抛 ``RunRecordError``。"""
    placeholders = ", ".join("?" for _ in COLUMNS)
    with write_lock:
        try:
            with connection:
                connection.execute(
                    f"INSERT INTO runs ({', '.join(COLUMNS)}) VALUES ({placeholders})",
                    record_values(record),
                )
        except sqlite3.IntegrityError as exc:
            raise RunRecordError(f"运行记录已存在：{record.run_id}") from exc


def finish_run(
    connection: sqlite3.Connection,
    write_lock: threading.Lock,
    *,
    run_id: str,
    status: str,
    trace_hash: str | None,
    updated_at: str,
) -> None:
    """运行终态回写 status 与 trace_hash；异常：行不存在抛 ``RunRecordError``。"""
    if status not in RUN_STATUSES:
        raise RunRecordError(f"非法运行状态：{status}")
    with write_lock:
        with connection:
            cursor = connection.execute(
                "UPDATE runs SET status = ?, trace_hash = ?, updated_at = ? WHERE run_id = ?",
                (status, trace_hash, updated_at, run_id),
            )
        if cursor.rowcount == 0:
            raise RunRecordError(f"运行记录不存在：{run_id}")


def get_run_row(connection: sqlite3.Connection, run_id: str) -> sqlite3.Row | None:
    """输出：runs 行；不存在返回 None。"""
    return connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()


def get_running_row_for_graph(
    connection: sqlite3.Connection, graph_id: str
) -> sqlite3.Row | None:
    """输出：该 graph 仍在 running/awaiting_input 的行（一 graph 一 running，Q1 §9.1）。"""
    return connection.execute(
        "SELECT * FROM runs WHERE graph_id = ? AND status IN ('running', 'awaiting_input')"
        " ORDER BY created_at DESC LIMIT 1",
        (graph_id,),
    ).fetchone()


def row_to_record(row: sqlite3.Row) -> RunRecord:
    """输出：runs 行 -> RunRecord；异常：行内容不合法时由 Pydantic 抛 ``ValidationError``。"""
    from datetime import datetime

    return RunRecord(
        run_id=row["run_id"],
        graph_id=row["graph_id"],
        revision=int(row["revision"]),
        config_hash=row["config_hash"],
        state_schema_hash=row["state_schema_hash"],
        parts_versions=json.loads(row["parts_versions"]),
        mode=row["mode"],  # type: ignore[arg-type]
        scenario_hash=row["scenario_hash"],
        trace_hash=row["trace_hash"],
        status=row["status"],  # type: ignore[arg-type]
        pinned=bool(row["pinned"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


class PinLimitError(RuntimeError):
    """pin 数量超过 `Settings.pin_limit`（API 映射 409 `PIN_LIMIT_EXCEEDED`）。"""


class PinnedRunError(RuntimeError):
    """pinned 的运行不允许删除（Q10 §2.1：DELETE 仅非 pinned）。"""


def _lifecycle_flags(row: sqlite3.Row) -> tuple[bool, bool]:
    """输出：`(checkpoint_deleted, trace_deleted)`；老库没有这两列时按 False 处理。"""
    keys = row.keys()
    return (
        bool(row["checkpoint_deleted"]) if "checkpoint_deleted" in keys else False,
        bool(row["trace_deleted"]) if "trace_deleted" in keys else False,
    )


def row_to_list_item(row: sqlite3.Row) -> RunListItem:
    """输出：runs 行 -> 列表项（投影同名字段，不造语义）。"""
    from datetime import datetime

    checkpoint_deleted, trace_deleted = _lifecycle_flags(row)
    return RunListItem(
        run_id=row["run_id"],
        graph_id=row["graph_id"],
        revision=int(row["revision"]),
        mode=row["mode"],  # type: ignore[arg-type]
        status=row["status"],  # type: ignore[arg-type]
        pinned=bool(row["pinned"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
        trace_hash=row["trace_hash"],
        checkpoint_deleted=checkpoint_deleted,
        trace_deleted=trace_deleted,
    )


def list_runs(
    connection: sqlite3.Connection,
    *,
    graph_id: str | None = None,
    mode: str | None = None,
    status: str | None = None,
    pinned_only: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[RunListItem], int]:
    """输出：按 `created_at DESC` 的运行列表与过滤后总数（Q10 §3.1 工作区真数据）。"""
    where: list[str] = []
    args: list[Any] = []
    for column, value in (("graph_id", graph_id), ("mode", mode), ("status", status)):
        if value:
            where.append(f"{column} = ?")
            args.append(value)
    if pinned_only:
        where.append("pinned = 1")
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    total = connection.execute(f"SELECT COUNT(*) AS n FROM runs{clause}", args).fetchone()["n"]
    rows = connection.execute(
        f"SELECT * FROM runs{clause} ORDER BY created_at DESC LIMIT ? OFFSET ?",
        [*args, limit, offset],
    ).fetchall()
    return [row_to_list_item(row) for row in rows], int(total)


def count_pinned(connection: sqlite3.Connection, graph_id: str | None = None) -> int:
    """输出：pinned 运行数；给 `graph_id` 时只数那张图（Q11 D123：上限是 per-graph 的）。"""
    if graph_id is None:
        row = connection.execute("SELECT COUNT(*) AS n FROM runs WHERE pinned = 1").fetchone()
    else:
        row = connection.execute(
            "SELECT COUNT(*) AS n FROM runs WHERE pinned = 1 AND graph_id = ?", (graph_id,)
        ).fetchone()
    return int(row["n"])


def set_pinned(
    connection: sqlite3.Connection,
    write_lock: threading.Lock,
    *,
    run_id: str,
    pinned: bool,
    limit: int,
    updated_at: str,
) -> int:
    """改 pin 状态；输出：改后的 pinned 总数。

    异常：行不存在抛 ``RunRecordError``；超过 `limit` 抛 ``PinLimitError`` 且不落库。
    """
    with write_lock:
        row = connection.execute(
            "SELECT pinned, graph_id FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if row is None:
            raise RunRecordError(f"运行记录不存在：{run_id}")
        graph_id = str(row["graph_id"])
        if pinned and not bool(row["pinned"]):
            current = count_pinned(connection, graph_id)
            if current + 1 > limit:
                raise PinLimitError(
                    f"图 {graph_id} 的 pinned 上限 {limit} 条已满，先取消一个再 pin（Q11 D123）"
                )
        with connection:
            connection.execute(
                "UPDATE runs SET pinned = ?, updated_at = ? WHERE run_id = ?",
                (int(pinned), updated_at, run_id),
            )
    return count_pinned(connection, graph_id)


def mark_lifecycle(
    connection: sqlite3.Connection,
    write_lock: threading.Lock,
    *,
    run_id: str,
    checkpoint_deleted: bool | None = None,
    trace_deleted: bool | None = None,
    updated_at: str | None = None,
) -> None:
    """回写回收标志（Q10 §3.1：删了文件必须让索引库知道）。"""
    sets: list[str] = []
    args: list[Any] = []
    if checkpoint_deleted is not None:
        sets.append("checkpoint_deleted = ?")
        args.append(int(checkpoint_deleted))
    if trace_deleted is not None:
        sets.append("trace_deleted = ?")
        args.append(int(trace_deleted))
    if updated_at:
        sets.append("updated_at = ?")
        args.append(updated_at)
    if not sets:
        return
    with write_lock:
        with connection:
            connection.execute(
                f"UPDATE runs SET {', '.join(sets)} WHERE run_id = ?", [*args, run_id]
            )


def delete_run(
    connection: sqlite3.Connection, write_lock: threading.Lock, *, run_id: str
) -> None:
    """删除 runs 行；异常：不存在抛 ``RunRecordError``，pinned 抛 ``PinnedRunError``。"""
    row = connection.execute(
        "SELECT pinned FROM runs WHERE run_id = ?", (run_id,)
    ).fetchone()
    if row is None:
        raise RunRecordError(f"运行记录不存在：{run_id}")
    if bool(row["pinned"]):
        raise PinnedRunError(f"pinned 的运行不能删除：{run_id}（先取消 pin）")
    with write_lock:
        with connection:
            connection.execute("DELETE FROM runs WHERE run_id = ?", (run_id,))


def set_status(
    connection: sqlite3.Connection,
    write_lock: threading.Lock,
    *,
    run_id: str,
    status: str,
    updated_at: str,
) -> None:
    """只改状态（崩溃恢复把残留 running 写成 interrupted，Q1 D19）。"""
    if status not in RUN_STATUSES:
        raise RunRecordError(f"非法运行状态：{status}")
    with write_lock:
        with connection:
            connection.execute(
                "UPDATE runs SET status = ?, updated_at = ? WHERE run_id = ?",
                (status, updated_at, run_id),
            )


def recover_interrupted(
    connection: sqlite3.Connection, write_lock: threading.Lock, *, now: str
) -> list[str]:
    """输出：被改写成 `interrupted` 的残留 run_id（重启后不可能还在跑，Q1 D19）。"""
    rows = connection.execute(
        "SELECT run_id FROM runs WHERE status IN ('running', 'awaiting_input')"
    ).fetchall()
    for row in rows:
        set_status(
            connection, write_lock, run_id=str(row["run_id"]), status="interrupted", updated_at=now
        )
    return [str(row["run_id"]) for row in rows]
