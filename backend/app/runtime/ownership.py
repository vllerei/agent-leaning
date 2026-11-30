"""进程所有权（Q11 D122）。

`data/` 是单进程沙箱的目录：崩溃恢复靠"上一个持有者是否还活着"来判断残留运行归谁，
而不是无脑把所有 `running` 写成 `interrupted`——否则第二个进程会把第一个正在跑的 run 误伤。

不加数据库列（迁移数冻结在 5）：上一个 owner 的 pid 就是归属凭据，写在 `data/owner.pid`。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

OWNER_FILE = "owner.pid"


@dataclass(frozen=True)
class Ownership:
    """本次启动接手的 ownership 结论。"""

    pid: int
    previous_pid: int | None
    previous_alive: bool

    @property
    def may_recover_runs(self) -> bool:
        """只有"没有上一个持有者"或"上一个已经死了"才允许把 running 判成 interrupted。"""
        return self.previous_pid is None or not self.previous_alive


def owner_path(data_dir: Path) -> Path:
    return Path(data_dir) / OWNER_FILE


def read_owner(data_dir: Path) -> int | None:
    """输出：上一个持有者的 pid；文件不存在或内容损坏返回 None。"""
    path = owner_path(data_dir)
    if not path.exists():
        return None
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def pid_alive(pid: int) -> bool:
    """探活：不发送真信号。Windows 没有 SIG 语义，改用 OpenProcess 句柄判断。"""
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        process_query_limited_information = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(  # type: ignore[attr-defined]
            process_query_limited_information, False, pid
        )
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)  # type: ignore[attr-defined]
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # 进程在，只是不属于当前用户
    except OSError:
        return False
    return True


def claim(data_dir: Path) -> Ownership:
    """把 `owner.pid` 换成本进程；输出：接手结论（含上一个持有者是否还活着）。"""
    previous = read_owner(data_dir)
    alive = pid_alive(previous) if previous is not None else False
    path = owner_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(os.getpid()), encoding="utf-8")
    return Ownership(pid=os.getpid(), previous_pid=previous, previous_alive=alive)


__all__ = ["OWNER_FILE", "Ownership", "claim", "owner_path", "pid_alive", "read_owner"]
