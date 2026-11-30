#!/usr/bin/env sh
# 本地一条命令验证全部（Q3 §4.3 / Q3-7 / Q12 D136）。本机无 make，验证纪律不能只存在于 CI。
#
# D136：入口不再走 `uv run`（实测在 `--check` 步骤挂住不返回），改为 backend/.venv 直调；
# 每一步都带超时与 faulthandler——真挂住时把线程栈打出来，而不是让人对着黑屏猜。
# 超时用 SIGABRT：Python 的 faulthandler 收到它才会 dump 全部线程栈。
set -eu

TIMEOUT=${CHECK_STEP_TIMEOUT:-300}

step() {
  name=$1
  shift
  printf '== %s\n' "$name"
  # shellcheck disable=SC2069
  timeout -s ABRT "$TIMEOUT" "$@" || {
    code=$?
    printf '!! %s 失败或超时（exit=%s；超时上限 %ss）\n' "$name" "$code" "$TIMEOUT" >&2
    exit "$code"
  }
}

cd backend
if [ -x ".venv/Scripts/python.exe" ]; then
  PY=".venv/Scripts/python.exe"
else
  PY=".venv/bin/python"
fi

step "ruff"         "$PY" -m ruff check app tests
step "mypy"         "$PY" -m mypy app
step "pytest"       "$PY" -X faulthandler -m pytest -q
step "types-check"  "$PY" -X faulthandler -m app.generators.schemas --check

cd ../frontend
step "typecheck"    npm run typecheck
step "lint"         npm run lint
step "vitest"       npm run test

printf '== 全部通过\n'
