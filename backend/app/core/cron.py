"""极简 5 段 cron（分 时 日 月 周），只支持 * / 数字 / 列表 / 范围 / */n。"""

from __future__ import annotations

from datetime import datetime, timedelta


def _field(expr: str, low: int, high: int) -> set[int]:
    values: set[int] = set()
    for part in expr.split(","):
        part = part.strip()
        if not part:
            raise ValueError("cron 字段为空")
        step = 1
        if "/" in part:
            part, raw_step = part.split("/", 1)
            step = int(raw_step)
            if step <= 0:
                raise ValueError("cron step 必须是正数")
        if part == "*":
            start, end = low, high
        elif "-" in part:
            raw_start, raw_end = part.split("-", 1)
            start, end = int(raw_start), int(raw_end)
        else:
            start = end = int(part)
        if start < low or end > high or start > end:
            raise ValueError(f"cron 字段越界：{part}（{low}-{high}）")
        values.update(range(start, end + 1, step))
    return values


def parse_cron(expr: str) -> tuple[set[int], set[int], set[int], set[int], set[int]]:
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError("cron 需要 5 段：分 时 日 月 周")
    return (
        _field(fields[0], 0, 59),
        _field(fields[1], 0, 23),
        _field(fields[2], 1, 31),
        _field(fields[3], 1, 12),
        _field(fields[4], 0, 6),
    )


def next_cron(expr: str, after: datetime) -> datetime:
    minutes, hours, days, months, weekdays = parse_cron(expr)
    candidate = (after + timedelta(minutes=1)).replace(second=0, microsecond=0)
    limit = candidate + timedelta(days=366)
    while candidate <= limit:
        if (
            candidate.minute in minutes
            and candidate.hour in hours
            and candidate.day in days
            and candidate.month in months
            and ((candidate.weekday() + 1) % 7) in weekdays
        ):
            return candidate
        candidate += timedelta(minutes=1)
    raise ValueError("cron 在一年内没有下一次运行")


__all__ = ["next_cron", "parse_cron"]
