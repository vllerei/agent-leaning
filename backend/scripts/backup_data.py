#!/usr/bin/env python
"""备份 DATA_DIR 到 zip。

用法：
    cd backend && uv run python scripts/backup_data.py --out ../backups/agent-builder.zip
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import load_settings  # noqa: E402
from app.ops.backup import create_backup, verify_backup  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="备份 Agent Builder DATA_DIR")
    parser.add_argument("--out", required=True, help="输出 zip 路径")
    parser.add_argument("--data-dir", default="", help="覆盖 DATA_DIR")
    args = parser.parse_args()
    settings = load_settings()
    data_dir = Path(args.data_dir).resolve() if args.data_dir else settings.data_dir
    outcome = create_backup(data_dir, args.out)
    check = verify_backup(args.out)
    print(f"备份完成：{outcome['path']}（{outcome['files']} 个文件，{outcome['bytes']} 字节）")
    print(f"校验：{'通过' if check['ok'] else '失败'}")
    return 0 if check["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
