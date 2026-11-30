#!/usr/bin/env sh
# 手动 dev 运行（Q15 D168）：一次性 DATA_DIR + 可丢弃横幅。
#
# 为什么要脚本化：`data/` 是运行产物不是资产（Q12 D137/D141）。以前手动
# `uvicorn app.main:app` 直接写 backend/data，攒到 39M / 1162 张图才被发现一次，
# 而那些数据既不能复现也不该进版本库。现在默认给你一个**用完即删**的目录：
# 随手试、试完就扔。想保留数据时显式给目录：DATA_DIR=... sh run_dev.sh
set -eu

BACKEND_DIR=$(cd "$(dirname "$0")/backend" && pwd)
cd "$BACKEND_DIR"

if [ -x ".venv/Scripts/python.exe" ]; then
  PY=".venv/Scripts/python.exe"
else
  PY=".venv/bin/python"
fi

CLEANUP_DIR=""
if [ -z "${DATA_DIR:-}" ]; then
  DATA_DIR=$(mktemp -d "${TMPDIR:-/tmp}/agent-dev-XXXXXX")
  CLEANUP_DIR="$DATA_DIR"
fi
if command -v cygpath >/dev/null 2>&1; then
  # 后端是 Windows 进程，POSIX 路径要在 Git Bash 里换成它能认的形式
  DATA_DIR=$(cygpath -w "$DATA_DIR")
fi
export DATA_DIR
export PYTHONIOENCODING=utf-8

printf '== dev 数据目录：%s\n' "$DATA_DIR"
printf '== 此数据可丢弃：Ctrl+C 结束后不保留（要保留就用 DATA_DIR=<目录> 再起一次）\n'
printf '== 前端另开一个终端：cd frontend && npm run dev  （http://127.0.0.1:3000）\n\n'

cleanup() {
  # 显式收尾，不用 EXIT trap：trap 的最后一条命令会盖掉脚本退出码（G32 的教训）
  [ -n "$CLEANUP_DIR" ] && rm -rf "$CLEANUP_DIR"
}

status=0
"$PY" -m uvicorn app.main:app --host 127.0.0.1 --port "${API_PORT:-8000}" || status=$?
cleanup
printf '\n== dev 已退出（exit=%s），临时数据目录已丢弃\n' "$status"
exit "$status"
