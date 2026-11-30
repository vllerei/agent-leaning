"""Q13 S16 验收：L1 定义包七类产物 + 独立复现（E2/E3/E4/E9 的后端一半）。

E3 用真脚本：`scripts/load_definition.py` 只读包内文件、换一个全新临时目录再跑一次 Mock，
trace 必须逐条对得上。复现失败（包括被篡改的包）也要能测出来，否则"逐条比对"是假的。
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app.contracts.packs import CapabilityPack, ToolDef
from app.core.config import Settings
from app.generators.export import MOCK_NOTICE, TODO_SECTIONS
from app.parts.tools_registry import build_builtin_tools
from app.storage.repositories.packs import upsert_pack

BACKEND_ROOT = Path(__file__).resolve().parents[2]
DECISION_BODY = {
    "type": "object",
    "additionalProperties": False,
    "required": ["decision"],
    "properties": {"decision": {"enum": ["approved", "rejected"]}},
}

PACK = CapabilityPack(
    slug="s16-pack",
    label="S16 包",
    tools=[ToolDef(id="echo", schema_ref="echo", impl_ref="echo", timeout_s=35)],
    # D154：包里存 **本体**；同时留一条 Q13 式的旧引用，验证兼容读取也落得下合法本体
    schemas={"decision": DECISION_BODY, "echo_result": "echo_result_ref"},
    node_defaults={"tool_executor": {"timeout_s": 35}},
)


def _load_script_module():
    """按文件路径加载 scripts/load_definition.py（scripts/ 不是包，不进 sys.path）。"""
    path = BACKEND_ROOT / "scripts" / "load_definition.py"
    spec = importlib.util.spec_from_file_location("load_definition_script", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


load_definition = _load_script_module()


def create_graph(client: TestClient, graph_id: str, template: str = "linear") -> None:
    created = client.post("/api/graphs", json={"template": template, "graph_id": graph_id})
    assert created.status_code == 200, created.text


def export_body(client: TestClient, graph_id: str) -> dict:
    response = client.post(f"/api/graphs/{graph_id}/export")
    assert response.status_code == 200, response.text
    return response.json()


def test_export_writes_all_seven_artifacts(client: TestClient, settings: Settings) -> None:
    """E2：七类产物齐全，manifest 说清 config_hash / pack_hashes / Mock 水印。"""
    create_graph(client, "s16-full")
    body = export_body(client, "s16-full")
    root = Path(body["path"])
    assert root == settings.exports_dir / "s16-full"

    for name in ("graph.json", "manifest.json", "report.md", "requirements.txt"):
        assert (root / name).exists(), name
    assert list((root / "schemas").glob("*.json")), "schemas/ 不能是空的"
    assert list((root / "traces").glob("*.jsonl")), "traces/ 是复现的依据"
    assert list((root / "mocks").glob("*.json")), "mocks/ 带的是黄金运行的场景与输入"

    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["graph_id"] == "s16-full"
    assert manifest["config_hash"] == body["config_hash"]
    assert manifest["level"] == "definition"
    # E9：Mock 水印第四处（横幅/节点/事件之外的导出侧）
    assert manifest["mock"] is True and manifest["mock_notice"] == MOCK_NOTICE
    assert manifest["parts_versions"], "零件版本清单是目标项目的对齐依据"
    assert isinstance(manifest["pack_hashes"], dict)
    for item in manifest["includes"]:
        assert (root / item).exists(), f"includes 说了但文件不在：{item}"


def test_project_export_is_a_runnable_python_project(
    client: TestClient, settings: Settings
) -> None:
    """可运行项目：入口、Agent 循环、工具、依赖、env 模板齐全，且能编译。"""
    create_graph(client, "s16-project")
    response = client.post("/api/graphs/s16-project/export/project")
    assert response.status_code == 200, response.text
    root = Path(response.json()["path"])
    assert root == settings.workspace_dir / "projects" / "s16-project"
    for name in (
        "main.py",
        "agent.py",
        "tools.py",
        "requirements.txt",
        ".env.example",
        "README.md",
        "workspace/.gitkeep",
    ):
        assert (root / name).exists(), name
    for name in ("main.py", "agent.py", "tools.py"):
        subprocess.run(
            [sys.executable, "-m", "py_compile", str(root / name)],
            check=True,
            capture_output=True,
        )
    assert "LLM_API_KEY" in (root / ".env.example").read_text(encoding="utf-8")
    assert "FAKE" not in (root / ".env.example").read_text(encoding="utf-8")


def test_export_report_lists_the_four_placeholders(client: TestClient) -> None:
    """E4：待实现清单四项；自定义工具只给 schema + 占位，不给实现。"""
    create_graph(client, "s16-report")
    report = (Path(export_body(client, "s16-report")["path"]) / "report.md").read_text("utf-8")
    for section in TODO_SECTIONS:
        assert section in report, section
    assert MOCK_NOTICE in report
    assert "实现不在包内" in report


def test_export_requires_valid_graph(client: TestClient) -> None:
    """坏图不导出：400 `COMPILE_FAILED` + 诊断。"""
    create_graph(client, "s16-blank", template="blank")
    response = client.post("/api/graphs/s16-blank/export")
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "COMPILE_FAILED"


def _attach_pack(client: TestClient, settings: Settings, graph_id: str) -> Path:
    container = client.app.state.container
    upsert_pack(
        container.connection,
        container.write_lock,
        pack=PACK,
        blobs_dir=settings.blobs_dir,
        tool_registry=build_builtin_tools(),
    )
    graph = client.get(f"/api/graphs/{graph_id}").json()["document"]
    graph["packs"] = [PACK.slug]
    saved = client.put(
        f"/api/graphs/{graph_id}",
        json={"document": graph, "base_revision": graph["revision"]},
    )
    assert saved.status_code == 200, saved.text
    return Path(export_body(client, graph_id)["path"])


def test_pack_body_is_carried_and_package_reproduces(
    client: TestClient, settings: Settings
) -> None:
    """E3：挂包图导出后包体进 `packs/`，独立再跑一次 Mock，trace 逐条相同。"""
    create_graph(client, "s16-pack-run")
    root = _attach_pack(client, settings, "s16-pack-run")

    assert (root / "packs" / f"{PACK.slug}.json").exists()
    manifest = json.loads((root / "manifest.json").read_text("utf-8"))
    assert PACK.slug in manifest["pack_hashes"], manifest["pack_hashes"]
    # F2：包体 schema 的 **本体** 落进 schemas/（G29 的"引用+占位"到 S14 作废）
    bodies = {
        path.name: json.loads(path.read_text("utf-8"))
        for path in (root / "schemas").glob(f"{PACK.slug}.*.json")
    }
    assert bodies, manifest["includes"]
    decision = bodies[f"{PACK.slug}.decision.json"]
    assert decision["required"] == ["decision"], decision
    assert decision["properties"]["decision"]["enum"] == ["approved", "rejected"], decision
    # 旧引用形式（Q13 的包体）读进来时被规范化成合法占位本体，并老实写明原引用串
    legacy = bodies[f"{PACK.slug}.echo_result.json"]
    assert legacy["type"] == "object" and "echo_result_ref" in legacy["description"], legacy

    assert asyncio.run(load_definition.main(root)) == 0, "复现 trace 与包内黄金 trace 不一致"


def test_load_definition_cli_reproduces_in_a_real_subprocess(client: TestClient) -> None:
    """E3 的"真实执行"版本：起真 CLI，而不是在测试进程里调函数。"""
    create_graph(client, "s16-cli")
    body = export_body(client, "s16-cli")
    result = subprocess.run(  # noqa: S603 - 本地脚本，路径来自仓库自身
        [sys.executable, str(BACKEND_ROOT / "scripts" / "load_definition.py"), body["path"]],
        capture_output=True,
        encoding="utf-8",
        timeout=180,
        cwd=str(BACKEND_ROOT),
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert result.returncode == 0, f"stdout={result.stdout}\nstderr={result.stderr}"
    assert "复现一致" in result.stdout


def test_load_definition_detects_a_tampered_package(client: TestClient) -> None:
    """被篡改的包必须复现失败——否则"逐条比对"只是装饰。"""
    create_graph(client, "s16-tamper")
    root = Path(export_body(client, "s16-tamper")["path"])
    trace = next(iter((root / "traces").glob("*.jsonl")))
    lines = trace.read_text("utf-8").splitlines()
    trace.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    assert asyncio.run(load_definition.main(root)) == 1
