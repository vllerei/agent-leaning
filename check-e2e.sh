#!/usr/bin/env sh
# E2E 单独一层（E2E 分层规则）：不进 check.sh。
#
# 三条纪律分开管：
# - **门禁（D182）**：chromium + narrow 两个 project，**本机单轮**；结论只计"断言红"。
#   环境红（端口被残留进程占用 / worker 进程崩 / dev server worker 异常 / goto 冷编译超时）
#   分类后单独报，exit=2——既不洗成绿，也不冒充产品缺陷。跑之前请把这台机器让给这一条命令。
#   退出码：0 断言全绿 / 1 断言红（或无法分类，保守按红）/ 2 环境红（本轮无门禁结论）。
# - **非门禁（D150）**：`drag` project（4 个端口拖拽例）。它们对布局抖动本质脆弱，
#   跑红只报告、不 gate 退出；结论等 CI/另一环境的对照（见 KNOWN_ISSUES.md KI-1）。
# - **观测（D176）**：`observation` project（顶栏高度这类量测），只报数字。
#
# D135：每次运行换一个新的临时 DATA_DIR 给后端。共享 backend/data 时跨用例状态串扰，
# "绿"就不是可复现的绿。目录用完即删。
set -eu

DATA_DIR=$(mktemp -d "${TMPDIR:-/tmp}/agent-e2e-XXXXXX")
if command -v cygpath >/dev/null 2>&1; then
  # 后端是 Windows 进程，POSIX 路径要在 Git Bash 里换成它能认的形式
  DATA_DIR=$(cygpath -w "$DATA_DIR")
fi
export DATA_DIR
printf 'E2E 临时数据目录：%s\n' "$DATA_DIR"

cd frontend
set +e

# D169：门禁**用例数**断言。Q14 实测踩过一次"绿得不对"——`grep` 匹配的是 titlePath
# （含文件路径），用 ^ 锚定标题后 4 个拖拽例在两个 project 里同时消失，门禁一条都没跑却全绿。
# 退出码只能证明"跑的都绿"，证明不了"该跑的都在"。所以先数一遍 project 选择结果，
# 再和预期常数比：少一条就红，哪怕剩下的全绿。
listed=$(npx playwright test --project=chromium --project=narrow --list 2>&1 | tr -d '\r' \
  | sed -n 's/.*Total: *\([0-9][0-9]*\) tests.*/\1/p' | tail -1)
if [ -z "$listed" ]; then
  printf '!! 门禁用例数取不到（playwright --list 输出形状变了）：D169 要求显式处理，不放行\n' >&2
  rm -rf "$DATA_DIR"
  exit 1
fi
# 62 = 当前门禁 chromium+narrow 的全部用例。这个数字必须跟着用例走：
# 加了不改它、删了不改它，这里都会红——那正是目的（D169）。
if [ "$listed" != "${EXPECTED_GATE_TESTS:-62}" ]; then
  printf '!! 门禁只列出 %s 例，预期 %s 例（D169）：有用例从两个 project 里同时消失了\n' \
    "$listed" "${EXPECTED_GATE_TESTS:-62}" >&2
  printf '   先看 playwright.config 的 testMatch/grep/grepInvert 是否把用例筛没了\n' >&2
  rm -rf "$DATA_DIR"
  exit 1
fi
printf '门禁用例数核对通过：%s 例（与预期一致）\n' "$listed"

# D182：端口预探。残留的 uvicorn/next 会让 playwright 报 "already used"（响亮、不是假绿），
# 但也可能让整轮在错误的数据目录上跑——先把话说死：这是环境红（exit 2），不是产品缺陷。
for port in 8000 3000; do
  if command -v netstat >/dev/null 2>&1 \
    && netstat -ano 2>/dev/null | tr -d '\r' | grep -qE ":$port .*(LISTENING)"; then
    printf '!! :%s 已被监听进程占用（多半是上个探针/后台任务没清）。\n' "$port" >&2
    printf '   这是环境红：本轮没有有效门禁结论。清掉占用进程后重跑（exit=2）\n' >&2
    rm -rf "$DATA_DIR"
    exit 2
  fi
done

gate_log=$(npx playwright test --project=chromium --project=narrow "$@" 2>&1)
gate=$?
printf '%s\n' "$gate_log" | tail -12

if [ "$gate" != "0" ]; then
  # D182：门禁结论只计**断言红**。环境红（端口占用 / worker 进程崩 / dev server worker 异常 /
  # 连接被重置 / 冷编译 goto 超时）单独登记、不洗成绿，也不冒充产品缺陷。
  assertions=$(printf '%s' "$gate_log" | grep -cE "Error: expect\(|Error: locator\.|Test timeout of [0-9]+ms exceeded.*(toHaveURL|toContainText|toBeVisible|toHaveCount)" || true)
  infra=$(printf '%s' "$gate_log" | grep -cE "is already used|worker process exited unexpectedly|Jest worker encountered|ERR_CONNECTION_REFUSED|ConnectionResetError" || true)
  timeouts=$(printf '%s' "$gate_log" | grep -c "Test timeout of" || true)
  printf '\n-- 门禁失败分类（D182）--\n'
  printf '   断言红=%s 环境红签名=%s 超时条数=%s\n' "$assertions" "$infra" "$timeouts"
  if [ "${assertions:-0}" -gt 0 ]; then
    printf '   判定：**断言红**（产品缺陷）→ exit 1\n' >&2
    rm -rf "$DATA_DIR"
    exit 1
  fi
  if [ "${infra:-0}" -gt 0 ] || [ "${timeouts:-0}" -gt 0 ]; then
    printf '   判定：**环境红**（非产品缺陷）。并发跑 E2E/pytest/verify、或残留进程占端口会造成它。\n' >&2
    printf '   本轮**不计入门禁结论**（KI-5 口径）：清干净端口、串行重跑再来一次（exit=2）\n' >&2
    rm -rf "$DATA_DIR"
    exit 2
  fi
  printf '   判定：无法分类，保守按**断言红**处理（宁可多看一眼，不放过产品缺陷）→ exit 1\n' >&2
  rm -rf "$DATA_DIR"
  exit 1
fi
printf '门禁单轮全绿（%s 例，D182：结论只看这一条）\n' "$listed"

printf '\n-- 端口拖拽族（D150：非门禁，只报告）--\n'
# 只跑单个 spec 时，drag project 里可能一条都不匹配：那是"没这条用例"，不是"跑红了"
drag_log=$(npx playwright test --project=drag "$@" 2>&1)
drag_code=$?
printf '%s\n' "$drag_log" | tail -4
if [ "$drag_code" = "0" ]; then
  printf '   拖拽族本轮全绿\n'
elif printf '%s' "$drag_log" | grep -q "No tests found"; then
  printf '   本轮选择器没有匹配的拖拽用例：跳过\n'
else
  printf '   拖拽族本轮有红：不 gate 退出，登记在 KNOWN_ISSUES.md KI-1（等 CI/另一环境对照）\n'
fi
set +e
printf '\n-- 观测族（D176：非门禁，只报告数字）--\n'
# 顶栏高度这类"有参考价值但不该决定红绿灯"的量测：跑、把 console 里的数字带出来、不 gate
observe_log=$(npx playwright test --project=observation "$@" 2>&1)
observe_code=$?
printf '%s\n' "$observe_log" | grep -E "\[observation\]|passed|failed" | tail -4
if [ "$observe_code" != "0" ]; then
  printf '   观测族本轮有红：不 gate 退出，仅作参考（D176）\n'
fi
set -e
cd ..

rm -rf "$DATA_DIR"
exit "$gate"
