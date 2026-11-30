#!/usr/bin/env python
"""从 zip 恢复 DATA_DIR。目标非空时必须 --force。

用法：
    cd backend && uv run python scripts/restore_data.py --backup ../backups/agent-builder.zip --force
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import load_settings  # noqa: E402
from app.ops.backup import restore_backup, verify_backup  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="恢复 Agent Builder DATA_DIR")
    parser.add_argument("--backup", required=True, help="备份 zip 路径")
    parser.add_argument("--data-dir", default="", help="覆盖 DATA_DIR")
    parser.add_argument("--force", action="store_true", help="允许写入非空目录")
    args = parser.parse_args()
    check = verify_backup(args.backup)
    if not check["ok"]:
        print("备份文件校验失败，拒绝恢复")
        return 1
    settings = load_settings()
    data_dir = Path(args.data_dir).resolve() if args.data_dir else settings.data_dir
    outcome = restore_backup(args.backup, data_dir, force=args.force)
    print(f"恢复完成：{outcome['path']}（{outcome['files']} 个文件）")
    print("请重启后端，让 SQLite/checkpoint 重新打开。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
