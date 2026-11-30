"""Q12 S13 验收的真实 HTTP 面（R2 后端一半 / R5 / R7）。

与 `verify_s5/s6/s7/s9/s10/s12.py` 同一形态（D101：verify_s* 全进每片回归）。
先起真服务（从 backend/ 目录，DATA_DIR 才落在 backend/data）：
  cd backend && uv run uvicorn app.main:app --port 8000
再跑：python backend/scripts/verify_s13.py
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8000/api"
# D148：一次性 DATA_DIR（run_verify.sh 注入）
DATA = Path(os.environ.get("DATA_DIR") or "backend/data")
SLUG = "verify-s13-pack"


def call(path: str, body: dict | None = None, method: str = "POST") -> tuple[int, dict]:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + path,
        data=data,
        headers={"content-type": "application/json; charset=utf-8"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw[:200]}


def get(path: str) -> dict:
    with urllib.request.urlopen(BASE + path, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def linear(graph_id: str) -> dict:
    status, _ = call("/graphs", {"template": "linear", "graph_id": graph_id})
    assert status in (200, 409), status
    return get(f"/graphs/{graph_id}")["document"]


def wait_state(run_id: str, wanted: set[str], *, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = get(f"/runs/{run_id}")
        if str(body["status"]) in wanted:
            return body
        time.sleep(0.2)
    raise AssertionError(f"运行 {run_id} 没进入 {wanted}")


print("== R2 后端：三级来源 default → pack → node ==")
pack = {
    "slug": SLUG,
    "label": "S13 校验包",
    # Q14 D155：pack 这一级兜底来自 node_defaults，不再是"取工具的 timeout_s"那条单例规则
    "tools": [{"id": "echo", "schema_ref": "echo", "impl_ref": "echo", "timeout_s": 20}],
    "node_defaults": {"tool_executor": {"timeout_s": 35}},
    "prompts": {},
    "schemas": {},
    "context_policies": {},
    "guards": [],
    "model_profiles": {},
    "retrieval": {},
    "evaluation": {},
}
status, _ = call(f"/packs/{SLUG}", pack, method="PUT")
assert status == 200, status
print(f"   PUT /api/packs/{SLUG} → 200")

doc = linear("s13-verify-default")
code, result = call("/graphs/validate", {"document": doc, "level": "full"})
assert code == 200, result
tools_id = next(
    node_id
    for node_id, item in result["effective_configs"].items()
    if item["sources"].get("timeout_s") == "default"
)
assert result["effective_configs"][tools_id]["config"]["timeout_s"] == 20, result
print("   没写 → default 20（节点", tools_id, "）")

doc2 = dict(doc)
doc2["packs"] = [SLUG]
_, with_pack = call("/graphs/validate", {"document": doc2, "level": "full"})
assert with_pack["ok"] is True, with_pack["errors"]
entry = with_pack["effective_configs"][tools_id]
assert entry["sources"]["timeout_s"] == "pack", entry
assert entry["config"]["timeout_s"] == 35, entry
print("   挂了已装包 → pack 35（D130/D29）")

doc3 = {**doc2, "nodes": [dict(n) for n in doc2["nodes"]]}
doc3["nodes"][1]["config"] = {**doc3["nodes"][1]["config"], "timeout_s": 12}
_, overridden = call("/graphs/validate", {"document": doc3, "level": "full"})
entry = overridden["effective_configs"][tools_id]
assert entry["sources"]["timeout_s"] == "node" and entry["config"]["timeout_s"] == 12, entry
print("   写了 12 → node 12（node > pack > default）")

print("== R5：挂包图能跑起来（D130 之前一律 REF_NOT_FOUND 拦死） ==")
graph_id = "s13-verify-run"
doc = linear(graph_id)
doc["packs"] = [SLUG]
code, saved = call(f"/graphs/{graph_id}", {"document": doc, "base_revision": doc["revision"]}, "PUT")
assert code == 200, saved
code, record = call(f"/graphs/{graph_id}/run", {"mode": "mock", "input": {"task": "挂包跑一次"}})
assert code == 200, record
wait_state(record["run_id"], {"completed", "failed"})
print("   run", record["run_id"], "→", get(f"/runs/{record['run_id']}")["status"])

print("== 未装的包仍然是错误（解析不到不静默放行） ==")
doc_ghost = linear("s13-verify-ghost")
doc_ghost["packs"] = ["never-installed"]
_, ghost = call("/graphs/validate", {"document": doc_ghost, "level": "full"})
assert ghost["ok"] is False, ghost
pack_issue = next(item for item in ghost["errors"] if item["field"] == "packs")
assert pack_issue["code"] == "REF_NOT_FOUND", pack_issue
print("   REF_NOT_FOUND：", pack_issue["message"])

print("== R7：图文件被删后 resume 显式拒绝（D133，不退化成按旧文档比） ==")
graph_id = "s13-verify-gone"
status, _ = call("/graphs", {"template": "approval", "graph_id": graph_id})
assert status in (200, 409), status
code, record = call(f"/graphs/{graph_id}/run", {"mode": "mock", "input": {"task": "删图再看"}})
assert code == 200, record
run_id = record["run_id"]
wait_state(run_id, {"awaiting_input"})
for path in (DATA / "graphs" / graph_id).glob("*.json"):
    path.unlink()
code, refused = call(f"/runs/{run_id}/resume", {"decision": "approved"})
assert code == 409, (code, refused)
assert refused["error"]["code"] == "INCOMPATIBLE_SNAPSHOT", refused
assert "当前图定义读不到" in refused["error"]["message"], refused
print("   409：", refused["error"]["message"])
call(f"/runs/{run_id}/cancel")

print("\nS13 HTTP 面通过：三级来源 / 挂包可运行 / 未装包报错 / 删图拒绝 resume")
