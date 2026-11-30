#!/usr/bin/env sh
# Q13 D148：verify_* 统一一次性 DATA_DIR。
#
# 理由与 E2E 同一条：这些脚本会真改数据（pin、回收、删 trace）。跑在 backend/data 上，
# 上一轮的残留会决定下一轮的结果，"绿"就不可信了。目录用完即删。
#
# 用法（仓库根或 backend/ 都行）：
#   sh backend/scripts/run_verify.sh            # 全跑：s5 s6 s7 s9 s10 s12 s13 s15 s16
#   sh backend/scripts/run_verify.sh s12 s13    # 只跑指定的
set -eu

BACKEND_DIR=$(cd "$(dirname "$0")/.." && pwd)
cd "$BACKEND_DIR"

if [ -x ".venv/Scripts/python.exe" ]; then
  PY=".venv/Scripts/python.exe"
else
  PY=".venv/bin/python"
fi

DATA_DIR=$(mktemp -d "${TMPDIR:-/tmp}/agent-verify-XXXXXX")
if command -v cygpath >/dev/null 2>&1; then
  DATA_DIR=$(cygpath -w "$DATA_DIR")
fi
export DATA_DIR
# 这些脚本往 stdout 打中文与 ✓；Git Bash 下不设这个就会被 GBK 码页噎住（UnicodeEncodeError）
export PYTHONIOENCODING=utf-8
printf 'verify 临时数据目录：%s\n' "$DATA_DIR"

# 端口占用守护：下面那个 health-ready 循环只问"8000 上有没有健康响应"，
# 若上一个探针/playwright 的 uvicorn 还占着 8000（且 DATA_DIR 不是这份临时目录），
# 我们起的这个会因端口占用绑不上，而循环却对着**旧**服务通过——于是验的是别人的数据。
# 这就是"绿得不对"（和 D169 防的同类）。所以先探一次：已经有服务就直接红，别跑。
if "$PY" -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=2)" 2>/dev/null; then
  printf '!! :8000 已有后端在跑（多半是上个探针没清干净）。它用的不是本次 DATA_DIR，\n' >&2
  printf '   继续跑会验到旧服务的数据、health 循环还会误通过。请先释放 8000 端口再来。\n' >&2
  rm -rf "$DATA_DIR"
  exit 1
fi

"$PY" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log > /tmp/verify-uvicorn.log 2>&1 &
SERVER=$!
# 只在被中断时兜底；正常收尾走下面的 cleanup，因为 EXIT trap 的最后一条命令
# 会把脚本的退出码盖掉（实测出现过"日志全绿、退出码 1"）。
trap 'kill "$SERVER" 2>/dev/null || true; rm -rf "$DATA_DIR"; exit 130' INT TERM

cleanup() {
  kill "$SERVER" 2>/dev/null || true
  wait "$SERVER" 2>/dev/null || true
  rm -rf "$DATA_DIR"
}

ready=0
i=0
while [ $i -lt 60 ]; do
  if "$PY" -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=2)" 2>/dev/null; then
    ready=1
    break
  fi
  i=$((i + 1))
  sleep 1
done
[ "$ready" = "1" ] || { echo "后端没起来，看 /tmp/verify-uvicorn.log" >&2; tail -20 /tmp/verify-uvicorn.log >&2; exit 1; }

if [ "$#" -gt 0 ]; then
  names="$*"
else
  names="s5 s6 s7 s9 s10 s12 s13 s15 s16"
fi

status=0
for name in $names; do
  script="scripts/verify_$name.py"
  if [ ! -f "$script" ]; then
    printf '没有 %s\n' "$script" >&2
    status=1
    break
  fi
  printf '== verify_%s\n' "$name"
  if ! "$PY" "$script"; then
    printf '!! verify_%s 失败\n' "$name" >&2
    status=1
    break
  fi
done

cleanup
if [ "$status" = "0" ]; then
  printf '== verify 全过（临时目录已丢弃）\n'
fi
# 显式带码退出：EXIT trap 里的 kill/rm 会把上一条命令的状态盖掉，
# 出现过"日志全绿、退出码 1"就是这么来的。
exit "$status"
