"""Q15 S15 验收的真实进程 + 真实 HTTP 面（H2/H3/H4/H5，退出条件三条都在里面）。

形态与 `verify_s5..s13.py` 一致（D101：verify_s* 进每片回归），但这里**自己起两个后端**：

- 一个**不带**任何 LLM 配置 —— 用来验"缺配置就拒绝运行并点名缺项，不静默退 Mock"（H2/D164）；
- 一个**带着**指向本地假 LLM 的配置 —— 用来验 real 真跑得起来：真墙钟耗时、token 事件、
  成本累计（H3/D163）、超预算当次终止（H4/D166），以及导出包里没有凭据（H5/D162）。

为什么不用 run_verify 起的那个后端：它的 env 决定了它只能是其中一种，而这两件事
必须**同时**被证明——只验其中一个，等于没立这条安全底线。

用法（run_verify.sh 已经带上；手动跑）：
  cd backend && DATA_DIR=$(mktemp -d) .venv/Scripts/python.exe scripts/verify_s15.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.fake_llm_server import fake_app, serve  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]
SENTINEL_KEY = "sk-verify-s15-must-never-be-exported"
PORT_CONFIGURED = 8123
PORT_BARE = 8124


def call(
    port: int, path: str, body: dict | None = None, method: str = "POST"
) -> tuple[int, dict]:
    """真实 HTTP 调用；输出：(状态码, JSON 体)——坏 JSON 时给 raw 前 200 字。"""
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api{path}",
        data=data,
        headers={"content-type": "application/json; charset=utf-8"},
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read().decode("utf-8")
            return response.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8", "replace")
        try:
            return error.code, json.loads(raw)
        except json.JSONDecodeError:
            return error.code, {"raw": raw[:200]}


def get(port: int, path: str) -> dict[str, Any]:
    status, body = call(port, path, method="GET")
    assert status == 200, (status, body)
    return body


def spawn(port: int, env: dict[str, str], log: Path) -> subprocess.Popen:
    """起一个真后端进程并等它健康；异常：起不来时把它的日志贴出来。"""
    handle = log.open("w", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--no-access-log"],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=handle,
        stderr=subprocess.STDOUT,
    )
    deadline = time.time() + 40
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2):
                return process
        except (urllib.error.URLError, TimeoutError, OSError):
            if process.poll() is not None:
                break
            time.sleep(0.3)
    log_text = log.read_text(encoding="utf-8", errors="replace")[-800:]
    raise AssertionError(f"后端（:{port}）没起来，日志：\n{log_text}")


def wait_run(port: int, run_id: str, wanted: set[str], *, timeout: float = 40.0) -> dict:
    """轮询到终态/期望态；异常：超时把期望与实际状态一起报出来。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = get(port, f"/runs/{run_id}")
        if str(body["status"]) in wanted:
            return body
        time.sleep(0.2)
    raise AssertionError(f"运行 {run_id} 没进入 {wanted}")


def trace_of(port: int, run_id: str) -> list[dict[str, Any]]:
    """输出：该运行的 trace 行（NDJSON 回放端点，只读文件不重跑）。"""
    with urllib.request.urlopen(  # noqa: S310 - 固定本机 API，不做重定向
        f"http://127.0.0.1:{port}/api/runs/{run_id}/trace", timeout=30
    ) as response:
        raw = response.read().decode("utf-8")
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def events(rows: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    return [item for item in rows if item["event"] == name]


def base_env(data_dir: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["DATA_DIR"] = str(data_dir)
    env["PYTHONIOENCODING"] = "utf-8"
    for key in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
        env.pop(key, None)  # 别让调用者的 shell 悄悄把"缺配置"这一路验成"有配置"
    return env


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="verify-s15-"))
    processes: list[subprocess.Popen] = []
    try:
        with serve(fake_app()) as llm_base:
            print(f"== 假 LLM 起在 {llm_base}（D163：real 证据用本地替身，不要求真凭据）")

            bare_dir, real_dir = root / "bare", root / "real"
            bare_dir.mkdir(), real_dir.mkdir()
            processes.append(spawn(PORT_BARE, base_env(bare_dir), root / "bare.log"))

            print("== H2：real 缺配置 → 422 逐项点名，且不留下半条运行")
            created = call(PORT_BARE, "/graphs", {"template": "linear", "graph_id": "s15-bare"})
            assert created[0] == 200, created
            status, refused = call(
                PORT_BARE, "/graphs/s15-bare/run", {"mode": "real", "input": {"task": "真跑"}}
            )
            assert status == 422, (status, refused)
            error = refused["error"]
            for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
                assert name in error["message"], error
                assert name in error["details"]["missing"], error
            assert "不会静默退回 Mock" in error["message"], error
            listed = get(PORT_BARE, "/runs?graph_id=s15-bare&mode=real")
            assert listed["total"] == 0, listed
            print(f"   422：{error['message']}")
            print("   这条 real 运行一条记录都没留下（拒绝发生在写库之前）")

            configured = base_env(real_dir)
            configured.update(
                {
                    "LLM_BASE_URL": llm_base,
                    "LLM_MODEL": "fake-model",
                    "LLM_API_KEY": SENTINEL_KEY,
                    # D172：价表显式配上，成本才算得出来（不配时 cost_usd=None 而非 0）
                    "LLM_INPUT_USD_PER_1K": "0.01",
                    "LLM_OUTPUT_USD_PER_1K": "0.03",
                }
            )
            processes.append(spawn(PORT_CONFIGURED, configured, root / "real.log"))

            print("== H3：假 base_url 的 real 运行——真耗时、token 事件、成本累计")
            assert call(
                PORT_CONFIGURED, "/graphs", {"template": "linear", "graph_id": "s15-real"}
            )[0] == 200
            started = call(
                PORT_CONFIGURED,
                "/graphs/s15-real/run",
                {"mode": "real", "input": {"task": "真跑一次"}},
            )
            assert started[0] == 200, started
            run_id = str(started[1]["run_id"])
            detail = wait_run(PORT_CONFIGURED, run_id, {"completed", "failed"})
            rows = trace_of(PORT_CONFIGURED, run_id)
            assert detail["status"] == "completed", detail
            end = events(rows, "run_end")[-1]["payload"]
            assert isinstance(end["duration_ms"], int) and end["duration_ms"] > 0, end
            tokens = events(rows, "token")
            # D174：trace 里每个节点只有**一条**聚合 token（全文在里面），逐字那份活在 live 通道；
            # 长回答不再吃满事件数与文件体积，回放照样看得到完整输出
            assert len(tokens) == 1, tokens
            assert len(str(tokens[0]["payload"]["text"])) > 20, tokens
            assert all(item["mock"] is False for item in tokens), tokens[:1]
            assert end["usage"]["total_tokens"] == 18, end
            assert end["usage"]["cost_usd"] and end["usage"]["priced"] is True, end
            node_ends = events(rows, "node_end")
            assert all(isinstance(i["payload"]["duration_ms"], int) for i in node_ends), node_ends
            summary_chars = len(str(tokens[0]["payload"]["text"]))
            print(
                f"   run {run_id}：duration={end['duration_ms']}ms "
                f"trace token={len(tokens)} 条（聚合全文 {summary_chars} 字） "
                f"cost={end['usage']['cost_usd']}usd"
            )

            print("== H4：run 级预算超限 → 当次终止 + BUDGET_EXCEEDED")
            over = call(
                PORT_CONFIGURED,
                "/graphs/s15-real/run",
                {"mode": "real", "input": {"task": "超预算"}, "budget": {"max_tokens": 1}},
            )
            assert over[0] == 200, over
            over_id = str(over[1]["run_id"])
            ended = wait_run(PORT_CONFIGURED, over_id, {"failed"})
            rows = trace_of(PORT_CONFIGURED, over_id)
            codes = [
                item["payload"].get("error_code")
                for item in rows
                if item["event"] == "log" and item.get("status") == "error"
            ]
            assert "BUDGET_EXCEEDED" in codes, codes
            assert ended["status"] == "failed", ended
            print(f"   超预算的运行停在 failed，错误码：{codes[-1]}")

            print("== H5：导出包里没有凭据（manifest / report / packs 全扫一遍）")
            exported = call(PORT_CONFIGURED, "/graphs/s15-real/export", {}, method="POST")
            assert exported[0] == 200, exported
            package = Path(exported[1]["path"])
            leaks = [
                str(item.relative_to(package))
                for item in package.rglob("*")
                if item.is_file()
                and SENTINEL_KEY in item.read_text(encoding="utf-8", errors="replace")
            ]
            assert leaks == [], f"凭据漏进导出包：{leaks}"
            manifest = json.dumps(json.loads((package / "manifest.json").read_text("utf-8")))
            report = (package / "report.md").read_text(encoding="utf-8")
            assert SENTINEL_KEY not in manifest + report
            assert "真实模型凭据" in report, report[:400]
            print(f"   包内 {len(exported[1]['includes'])} 项产物，无一含 {SENTINEL_KEY[:8]}…")

        print("\nS15 真实面通过：缺配置拒绝 / real 跑通带成本 / 预算终止 / 凭据不外泄")
        return 0
    finally:
        for process in processes:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
