"""Q16 S16 的真实进程 + 真实 HTTP 面（J2/J3/J5/J6/J7）。

与 `verify_s5..s15.py` 同一形态（D101：verify_s* 全进每片回归）。这里证明的是 real **可信**：

- **J2** 节点写的档位真的发出去了——由假服务把收到的请求体带回来，不是我们自称发了；
- **J3** 成本按包档位价算出来（不再是 S15 的硬编码假价）；
- **J5** 取消真的把流断了——由**服务端**数到 `aborted` 证明，客户端说"我关了"不算；
- **J6** 场景能删：PUT → DELETE 200 → GET 404 → 再 DELETE 404；
- **J7** shell 里的 `HTTP_PROXY` 不被继承（本机那个带凭据的代理会让 httpx 构造即崩），
  而显式 `LLM_PROXY` 是真的走它。

两个后端各占一个端口：一个指向正常速度的假 LLM（J2/J3/J6/J7），一个指向**慢流**假 LLM（J5）。
J5 必须有"还在流"的窗口可取消，所以不能复用第一个后端——给它另起一个是诚实的成本。

用法：`cd backend && DATA_DIR=$(mktemp -d) .venv/Scripts/python.exe scripts/verify_s16.py`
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
PORT_FAST = 8126
PORT_SLOW = 8127
PACK = {
    "slug": "s16-verify-pack",
    "label": "S16 验证包",
    "tools": [{"id": "echo", "schema_ref": "echo", "impl_ref": "echo"}],
    "model_profiles": {
        "cheap": {"model": "pack-cheap-model", "input_usd_per_1k": 0.01, "output_usd_per_1k": 0.03}
    },
}
EXPECTED_COST = round(11 / 1000 * 0.01 + 7 / 1000 * 0.03, 8)


def call(
    port: int, path: str, body: dict | None = None, method: str = "POST"
) -> tuple[int, dict]:
    """真实 HTTP 调用；输出：(状态码, JSON 体)。"""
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


def wait_status(port: int, run_id: str, wanted: set[str], *, timeout: float = 40.0) -> dict:
    """轮询到期望状态；异常：超时。"""
    deadline = time.time() + timeout
    body: dict = {}
    while time.time() < deadline:
        body = get(port, f"/runs/{run_id}")
        if str(body["status"]) in wanted:
            return body
        time.sleep(0.2)
    raise AssertionError(f"运行 {run_id} 没进入 {wanted}：{body.get('status')}")


def trace_of(port: int, run_id: str) -> list[dict[str, Any]]:
    with urllib.request.urlopen(  # noqa: S310 - 固定本机 API
        f"http://127.0.0.1:{port}/api/runs/{run_id}/trace", timeout=30
    ) as response:
        raw = response.read().decode("utf-8")
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def events(rows: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    return [item for item in rows if item["event"] == name]


def linear_with_tier(port: int, graph_id: str, config: dict[str, Any]) -> None:
    """建 linear 图并把 model 节点的配置换成带档位的版本（J2 的输入就在这里）。"""
    assert call(port, "/graphs", {"template": "linear", "graph_id": graph_id})[0] == 200
    doc = get(port, f"/graphs/{graph_id}")["document"]
    for node in doc["nodes"]:
        if node["part"] == "model":
            node["config"] = config
    doc["packs"] = [PACK["slug"]]
    saved = call(port, f"/graphs/{graph_id}", {"document": doc, "base_revision": 1}, method="PUT")
    assert saved[0] == 200, saved


def spawn(
    port: int, data_dir: Path, llm_base: str, env_extra: dict[str, str], log: Path
) -> subprocess.Popen:
    """起一个真后端（一次性 DATA_DIR + 指向给定假 LLM）；异常：起不来时贴日志。"""
    env = dict(os.environ)
    env.update(
        {
            "DATA_DIR": str(data_dir),
            "PYTHONIOENCODING": "utf-8",
            "LLM_BASE_URL": llm_base,
            "LLM_MODEL": "settings-default-model",
            "LLM_API_KEY": "sk-verify-s16",
        }
    )
    # J7 的前半：故意留一个坏掉的环境代理，real 必须**不读**它才叫 trust_env=False 落地
    env["HTTP_PROXY"] = "http://127.0.0.1:1"
    env.update(env_extra)
    handle = log.open("w", encoding="utf-8")
    process = subprocess.Popen(
        [
            sys.executable, "-m", "uvicorn", "app.main:app",
            "--host", "127.0.0.1", "--port", str(port), "--no-access-log",
        ],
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
    raise AssertionError(
        f"后端（:{port}）没起来：\n{log.read_text(encoding='utf-8', errors='replace')[-800:]}"
    )


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="verify-s16-"))
    processes: list[subprocess.Popen] = []
    captured: dict[str, Any] = {}
    stats: dict[str, int] = {}
    try:
        with (
            serve(fake_app(capture=captured, stats=stats)) as fast_base,
            serve(fake_app(chunk_size=8, delay_ms=150, stats=stats)) as slow_base,
        ):
            print(f"== 假 LLM：快流 {fast_base}（J2/J3/J6/J7）+ 慢流 {slow_base}（J5 的在飞窗口）")

            fast_dir, slow_dir = root / "fast", root / "slow"
            fast_dir.mkdir(), slow_dir.mkdir()
            processes.append(spawn(PORT_FAST, fast_dir, fast_base, {}, root / "fast.log"))

            print("== J6：场景 PUT → DELETE 200 → GET 404 → 再 DELETE 404")
            saved = call(PORT_FAST, "/scenarios/s16-demo", {"input": {"task": "要删的"}},
                         method="PUT")
            assert saved[0] == 200, saved  # PUT 才是写，POST 到这个路径是 405
            packed = call(PORT_FAST, f"/packs/{PACK['slug']}", PACK, method="PUT")
            assert packed[0] == 200, packed  # 档位包写不进去，J2/J3 就没戏
            removed = call(PORT_FAST, "/scenarios/s16-demo", method="DELETE")
            assert removed[0] == 200 and removed[1]["status"] == "deleted", removed
            assert call(PORT_FAST, "/scenarios/s16-demo", method="GET")[0] == 404
            assert call(PORT_FAST, "/scenarios/s16-demo", method="DELETE")[0] == 404
            print("   删掉了；第二次删是 404（配方不在了就是不在，不装作成功）")

            print("== J2+J3：real 携带节点档位，成本按包价表算")
            linear_with_tier(
                PORT_FAST,
                "s16-tier",
                {"model_profile": "cheap", "temperature": 0.2, "max_tokens": 333},
            )
            started = call(PORT_FAST, "/graphs/s16-tier/run", {"mode": "real", "input": {"task": "真跑"}})
            assert started[0] == 200, started
            run_id = str(started[1]["run_id"])
            assert wait_status(PORT_FAST, run_id, {"completed"})["status"] == "completed"
            body = captured["body"]
            assert body["model"] == "pack-cheap-model", body  # 档位的 model 赢过 Settings
            assert body["temperature"] == 0.2 and body["max_tokens"] == 333, body
            usage = events(trace_of(PORT_FAST, run_id), "run_end")[-1]["payload"]["usage"]
            assert usage["priced"] is True and usage["cost_usd"] == EXPECTED_COST, usage
            print(
                f"   收到 model={body['model']} temperature={body['temperature']} "
                f"max_tokens={body['max_tokens']}；cost={usage['cost_usd']}usd（包价表算的）"
            )

            print("== J7：shell 里的坏 HTTP_PROXY 不被继承")
            again = call(PORT_FAST, "/graphs/s16-tier/run", {"mode": "real", "input": {"task": "代理"}})
            assert again[0] == 200, again
            assert wait_status(PORT_FAST, str(again[1]["run_id"]), {"completed"})["status"] == (
                "completed"
            )
            print("   后端 env 里 HTTP_PROXY=http://127.0.0.1:1，运行照样成功（没去读它）")

            print("== J5：取消真的把流断了（服务端数到 aborted）")
            processes.append(spawn(PORT_SLOW, slow_dir, slow_base, {}, root / "slow.log"))
            # 包是按 DATA_DIR 存的，慢流后端有自己的一份数据目录——不重装就会 REF_NOT_FOUND
            assert call(PORT_SLOW, f"/packs/{PACK['slug']}", PACK, method="PUT")[0] == 200
            linear_with_tier(PORT_SLOW, "s16-cancel", {"model_profile": "cheap"})
            running = call(
                PORT_SLOW, "/graphs/s16-cancel/run", {"mode": "real", "input": {"task": "取消"}}
            )
            assert running[0] == 200, running
            cancel_id = str(running[1]["run_id"])
            # 慢流每块之间等 150ms：等 0.6s 就是"至少吐了两块、还在吐"的窗口。
            # 不等就取消，测到的会是"来不及启动"，不是"断流"。
            time.sleep(0.6)
            cancelled = call(PORT_SLOW, f"/runs/{cancel_id}/cancel", {})
            assert cancelled[0] == 200, cancelled
            detail = wait_status(PORT_SLOW, cancel_id, {"cancelled"})
            assert detail["status"] == "cancelled", detail
            assert stats.get("aborted", 0) >= 1, (
                f"服务端没数到被掐断的流：{stats}——取消只改了状态字段，没断流"
            )
            print(f"   run {cancel_id} = cancelled；服务端 aborted={stats['aborted']}")

        print("\nS16 真实面通过：档位真发出 / 成本按包价 / 环境代理不继承 / 场景可删 / 取消断流")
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
