"""L1 定义包导出（Q13 §2.1，S16 = MVP 最后一块）。

导出包必须**自己说得清、也自己跑得起来**：`graph.json` + `packs/` + `schemas/` +
`mocks/` + `traces/` + `report.md` + `manifest.json` + `requirements.txt`。
黄金 trace 是导出时**当场跑一次 Mock** 得到的（样例输入、临时目录、不留 run 记录），
这样 `scripts/load_definition.py` 在另一个目录里用同一份定义再跑一次，
剔掉 `{ts, duration_ms, run_id, span_id}` 之后必须逐条相等——否则"自包含"只是话术。

三条纪律（Q1 §14.4）：
- 自定义工具只导出 schema + 占位说明，**不导出实现**；
- report.md 明确列出目标项目要手工实现的东西（工具实现 / Guard / 模型凭据 / 持久化）；
- Mock 水印进 manifest 与 report（补齐 Q1 §13.10 的四处一致）。
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import mkdtemp
from typing import Any

from app.compiler.compiler import Compiler
from app.compiler.document import config_hash as compute_config_hash
from app.compiler.document import input_hash as compute_input_hash
from app.compiler.document import scenario_hash as compute_scenario_hash
from app.compiler.readiness import build_readiness
from app.compiler.smoke import _allowlist, sample_input
from app.contracts.channels import STANDARD_CHANNELS
from app.contracts.graph_document import GraphDocument
from app.contracts.packs import CapabilityPack
from app.contracts.schemas import BUILTIN_SCHEMAS
from app.core.config import Settings
from app.parts.registry import Registry
from app.parts.rule_library import builtin_rules
from app.parts.tools_registry import ToolRegistry
from app.runtime.checkpoints import async_saver_for, close_async_saver
from app.runtime.event_bus import EventBus
from app.runtime.modes import build_mode_bundle
from app.runtime.runner import initial_state

EXPORT_DIR_NAME = "exports"
MOCK_NOTICE = "Mock 预览 · 非真实模型返回（duration 一律不报，节点标 M）"
TODO_SECTIONS = ("工具实现", "Guard", "模型凭据", "持久化")
# L1 是"定义包"，不是可运行工程：明确写出来，免得目标项目以为拿到就能跑
PLACEHOLDER_TOOLS = "自定义工具只导出 schema 与占位说明；实现不在包内（Q1 §14.4 L1 纪律）。"

# trace 比较时剔除的易变字段（Q13 §2.2）
VOLATILE_EVENT_KEYS = ("ts", "run_id", "span_id", "parent_span_id")


@dataclass(frozen=True)
class ExportOutcome:
    """导出结果；`path` 是包目录，`includes` 是产物清单（相对路径）。"""

    graph_id: str
    revision: int
    path: str
    config_hash: str
    includes: list[str]
    manifest: dict[str, Any]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_json(path: Path, payload: Any) -> None:
    _write(path, json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, default=str))


async def golden_run(
    doc: GraphDocument,
    *,
    registry: Registry,
    tool_registry: ToolRegistry,
    packs: dict[str, CapabilityPack],
    app_version: str,
    catalog_version: str,
    sample: dict[str, Any] | None = None,
    scenario_hash: str | None = None,
    run_id: str = "run_export",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """输出：(黄金 trace 事件, 场景说明)；临时目录里真跑一次 Mock，不留 run 记录。

    `sample` / `scenario_hash` 可以由调用方**从包里**给（`load_definition.py` 就是这么复现的），
    这样导出与复现共用同一套 Mock 装配代码——两处各写一份 harness，早晚会写成两个口径，
    而"复现一致"最怕的就是口径不一致。
    异常：跑不起来就抛——导出一个"跑不起来"的定义包比不导出更糟。
    """
    base = Path(mkdtemp(prefix="export-"))
    settings = Settings(data_dir=base / "data", db_path=base / "data" / "index.sqlite")
    payload = dict(sample if sample is not None else sample_input(doc))
    scenario = scenario_hash or compute_scenario_hash(
        input=payload, mock_script=None, scenario_id=None
    )
    # 黄金运行必须带 pack_loader：不带就是"G19 那个坑"——挂包图在这里被 L1 判成 REF_NOT_FOUND
    compiler = Compiler(
        registry,
        tool_registry=tool_registry,
        pack_loader=lambda slugs: {s: packs[s] for s in slugs if s in packs},
    )
    bundle = build_mode_bundle(
        mode="mock",
        settings=settings,
        tool_registry=tool_registry,
        scenario_hash=scenario,
        input_hash=compute_input_hash(payload),
        tool_allowlist=_allowlist(doc),
        mock_script=None,
        max_tool_calls=doc.limits.max_tool_calls,
        started_at=datetime.now(UTC),
        # D154：黄金运行同样带包体；漏了它，挂了包的审批图在导出这一步就死
        packs=packs,
    )
    bus = EventBus(
        run_id=run_id,
        mode="mock",
        clock=bundle.clock,
        traces_dir=settings.traces_dir,
    )
    bus.publish(
        "run_start",
        payload={
            "mode": "mock",
            "graph_id": doc.graph_id,
            "revision": doc.revision,
            "input_preview": str(payload.get("task", payload)),
        },
    )
    try:
        from app.parts.runtime import Runtime  # 局部导入：只有真跑时才需要

        runtime = Runtime(
            settings=settings,
            clock=bundle.clock,
            chat=bundle.chat,
            tools=bundle.tools,
            memory=bundle.memory,
            packs=bundle.packs,
            events=bus,
            mode="mock",
            run_id=run_id,
            limits=doc.limits,
            config_hash=compute_config_hash(
                doc, registry, catalog_version=catalog_version, app_version=app_version
            ),
        )
        final = await asyncio.wait_for(
            _compile_and_run(doc, compiler, runtime, settings, payload, run_id),
            timeout=30.0,
        )
    finally:
        await close_async_saver(settings.data_dir)
    # 终态 state 不进包：可复现的是 trace，不是某一次运行的 state 值
    warnings = final.get("warnings") if isinstance(final, dict) else None
    bus.publish(
        "run_end",
        status="completed",
        payload={
            "status": "completed",
            "duration_ms": None,
            "warning_count": len(warnings) if isinstance(warnings, list) else 0,
        },
    )

    events = [item.model_dump(mode="json") for item in bus.trace_events()]
    scenario_body = {
        "scenario_hash": scenario,
        "mode": "mock",
        "input": payload,
        "mock_script": None,
        "note": "黄金 trace 由这份输入与这个场景跑出；load_definition.py 用同一份再跑一次比对。",
    }
    return events, scenario_body


async def _compile_and_run(
    doc: GraphDocument,
    compiler: Compiler,
    runtime: Any,
    settings: Settings,
    sample: dict[str, Any],
    run_id: str = "run_export",
) -> Any:
    graph = compiler.compile(
        doc, runtime=runtime, checkpointer=await async_saver_for(settings.data_dir)
    )
    return await graph.ainvoke(
        initial_state(doc, sample),
        config={
            "configurable": {"thread_id": run_id},
            "recursion_limit": max(25, doc.limits.max_steps * 2 + 10),
        },
    )


def _node_table(doc: GraphDocument, registry: Registry) -> str:
    rows = ["| 节点 | 零件 | 版本 | 标题 | 已写配置 |", "| --- | --- | --- | --- | --- |"]
    for node in sorted(doc.nodes, key=lambda item: item.id):
        declared = sorted(node.config) if node.config else []
        suffix = "" if registry.has_node(node.part, node.version) else " ← 不在此 catalog"
        rows.append(
            f"| `{node.id}` | `{node.part}` | {node.version} | {node.title or '—'} | "
            f"{', '.join(declared) if declared else '—（全部走默认）'}{suffix} |"
        )
    return "\n".join(rows)


def _event_table(events: list[dict[str, Any]]) -> str:
    counts: dict[str, int] = {}
    for event in events:
        counts[str(event.get("event"))] = counts.get(str(event.get("event")), 0) + 1
    rows = ["| 事件 | 条数 |", "| --- | --- |"]
    for name in sorted(counts):
        rows.append(f"| `{name}` | {counts[name]} |")
    return "\n".join(rows)


def _coverage(doc: GraphDocument, events: list[dict[str, Any]]) -> str:
    taken = {
        str((event.get("payload") or {}).get("label"))
        for event in events
        if event.get("event") == "route_decision"
    }
    declared = {
        label for edge in doc.edges for label in (edge.routes or {}).keys()
    }
    missed = sorted(declared - taken)
    loops = [
        f"{edge.source}→{edge.target}（上限 {edge.loop.max_iterations}）"
        for edge in doc.edges
        if edge.loop
    ]
    return (
        f"- 条件分支：声明 {len(declared)} 条，黄金 trace 走过 {len(taken & declared)} 条"
        f"{'；未走过：' + ', '.join(missed) if missed else '；全部覆盖'}\n"
        f"- 循环：{'; '.join(loops) if loops else '无'}\n"
        f"- 事件总数：{len(events)}（Mock 运行不报真实耗时与 token 成本）\n"
        "- 成本口径：本包证据全是 Mock；real 运行按 `run_end.payload.usage` 报 "
        "`total_tokens` 与 `cost_usd`，两者不共用一个数字（Q15 D163）。\n"
    )


def export_definition(
    doc: GraphDocument,
    *,
    registry: Registry,
    tool_registry: ToolRegistry,
    events: list[dict[str, Any]],
    scenario: dict[str, Any],
    packs: dict[str, CapabilityPack],
    pack_hashes: dict[str, str],
    out_dir: Path,
    app_version: str,
    catalog_version: str,
) -> ExportOutcome:
    """写七类产物；输出：`ExportOutcome`。异常：写盘失败原样抛出（不假装导出成功）。"""
    root = out_dir / doc.graph_id
    root.mkdir(parents=True, exist_ok=True)
    includes: list[str] = []

    graph_payload = doc.model_dump(mode="json")
    _write_json(root / "graph.json", graph_payload)
    includes.append("graph.json")

    for slug, pack in sorted(packs.items()):
        _write_json(root / "packs" / f"{slug}.json", pack.model_dump(mode="json"))
        includes.append(f"packs/{slug}.json")

    # schemas：内置本体 + **包体本体**（D154 起包里存的就是本体，不再只给引用+占位）
    for name, definition in sorted(BUILTIN_SCHEMAS.items()):
        _write_json(root / "schemas" / f"{name}.json", definition)
        includes.append(f"schemas/{name}.json")
    for slug, pack in sorted(packs.items()):
        for name, body_schema in sorted((pack.schemas or {}).items()):
            dumped = (
                body_schema
                if isinstance(body_schema, dict)
                else body_schema.model_dump(mode="json", by_alias=True, exclude_none=True)
            )
            _write_json(root / "schemas" / f"{slug}.{name}.json", dumped)
            includes.append(f"schemas/{slug}.{name}.json")

    # 规则与发布检查：导出的定义包必须能复现“哪些规则在守、哪些检查曾经通过”。
    rule_catalog = builtin_rules()
    for pack in packs.values():
        rule_catalog.update(pack.rules)
    used_rules: dict[str, Any] = {}
    for node in doc.nodes:
        if node.part != "guard" or not isinstance(node.config, dict):
            continue
        for rule_id in node.config.get("rules") or []:
            rule = rule_catalog.get(str(rule_id))
            if rule is not None:
                used_rules[rule.id] = rule.model_dump(mode="json")
    _write_json(root / "rules.json", used_rules)
    includes.append("rules.json")

    readiness = build_readiness(doc, registry, tool_registry, packs)
    _write_json(root / "readiness.json", readiness.model_dump(mode="json"))
    includes.append("readiness.json")

    # 代码骨架：定义包不是可运行工程，但要把“还需要实现什么”变成可交付的桩。
    tool_ids = sorted(
        {
            str(name)
            for node in doc.nodes
            for name in (node.config.get("tool_allowlist") or [])
            if isinstance(node.config, dict)
        }
        | {item.impl_ref for pack in packs.values() for item in pack.tools}
    )
    rule_ids = sorted(used_rules)
    _write(
        root / "scaffold" / "README.md",
        "\n".join(
            [
                "# 代码骨架（scaffold）",
                "",
                "这是从 L1 定义包生成的实现桩，不是可运行工程。",
                "",
                "需要补齐：",
                "- 工具适配器：`tool_adapter.py` 里的 `TOOLS`；凭据只从环境变量读取。",
                "- 代码规则：`rule_adapter.py`；数据规则已在 `rules.json` 里。",
                "- 运行时/持久化/Guard：由目标项目接入，不在定义包里。",
                "",
                f"工具：{', '.join(tool_ids) or '（无）'}",
                f"规则：{', '.join(rule_ids) or '（无）'}",
            ]
        )
        + "\n",
    )
    includes.append("scaffold/README.md")
    _write(
        root / "scaffold" / "tool_adapter.py",
        f'''"""工具适配器桩；凭据只能从环境变量读取，不要写进代码或 trace。"""

TOOLS = {tool_ids!r}


async def call(tool: str, args: dict) -> dict:
    """实现一个工具；未实现时 fail loudly。"""
    raise NotImplementedError(f"工具适配器未实现：{{tool}}")
''',
    )
    includes.append("scaffold/tool_adapter.py")
    _write(
        root / "scaffold" / "rule_adapter.py",
        f'''"""代码规则桩；数据规则见 ../rules.json。"""

RULES = {rule_ids!r}


async def evaluate(rule_id: str, state: dict) -> tuple[bool, str]:
    """输出 (ok, reason)；未实现时 fail loudly。"""
    raise NotImplementedError(f"代码规则未实现：{{rule_id}}")
''',
    )
    includes.append("scaffold/rule_adapter.py")
    _write(
        root / "scaffold" / "test_tool_contracts.py",
        f'''"""工具契约测试桩；接到真实适配器后逐个打开。"""

TOOL_IDS = {tool_ids!r}


def test_tools_declared() -> None:
    assert isinstance(TOOL_IDS, list)
''',
    )
    includes.append("scaffold/test_tool_contracts.py")

    scenario_name = str(scenario["scenario_hash"])[:16]
    _write_json(root / "mocks" / f"{scenario_name}.json", scenario)
    includes.append(f"mocks/{scenario_name}.json")

    trace_name = "run_export"
    lines = "\n".join(json.dumps(item, ensure_ascii=False, default=str) for item in events)
    _write(root / "traces" / f"{trace_name}.jsonl", lines + "\n")
    includes.append(f"traces/{trace_name}.jsonl")

    digest = compute_config_hash(
        doc, registry, catalog_version=catalog_version, app_version=app_version,
        pack_hashes=pack_hashes,
    )
    manifest = {
        "graph_id": doc.graph_id,
        "revision": doc.revision,
        "config_hash": digest,
        "pack_hashes": dict(sorted(pack_hashes.items())),
        "parts_versions": {
            node.part: str(node.version) for node in sorted(doc.nodes, key=lambda n: n.id)
        },
        "app_version": app_version,
        "catalog_version": catalog_version,
        "created_at": datetime.now(UTC).isoformat(),
        "level": "definition",
        "state_channels": sorted(doc.state.channels),
        "core_channels": sorted(STANDARD_CHANNELS),
        "mock": True,
        "mock_notice": MOCK_NOTICE,
        "readiness_ok": readiness.ok,
        "includes": sorted(includes),
        "how_to_verify": "python backend/scripts/load_definition.py <本目录>",
        "not_included": [
            PLACEHOLDER_TOOLS,
            "L2 运行时嵌入与 L3 Python 骨架不在 L1（Q1 §14.4；L2/L3 已推后）。",
        ],
    }
    _write_json(root / "manifest.json", manifest)
    includes.append("manifest.json")

    _write(root / "report.md", _report(doc, registry, events, manifest, scenario))
    includes.append("report.md")

    _write(
        root / "requirements.txt",
        "fastapi>=0.115\npydantic>=2.9\nlanggraph>=0.2,<0.3\nlanggraph-checkpoint-sqlite>=2\n"
        "aiosqlite<0.21\n",
    )
    includes.append("requirements.txt")

    return ExportOutcome(
        graph_id=doc.graph_id,
        revision=doc.revision,
        path=str(root),
        config_hash=digest,
        includes=sorted(includes),
        manifest=manifest,
    )


def _todo_lines(doc: GraphDocument) -> str:
    """待实现清单四项（E4）：说清"包里没有、目标项目要自己补"的东西。"""
    return "\n".join(
        [
            f"1. **工具实现**：包内只有工具 schema 与 `impl_ref` 名字。{PLACEHOLDER_TOOLS}",
            (
                f"2. **Guard**：`requires_output_guard={doc.requires_output_guard}`；"
                "输出的实质校验与拒答策略在目标项目实现，本包只提供声明。"
            ),
            (
                "3. **模型凭据与档位**：真实模型凭据（`LLM_BASE_URL` / `LLM_MODEL` / "
                "`LLM_API_KEY`）只在环境变量或 `backend/.env.local`（已 gitignore）里，"
                "**绝不进这个包**（D162）；配额与计费也在目标项目侧。"
            ),
            (
                "4. **持久化**：checkpoint 是本地 SQLite（`data/checkpoints.sqlite`）；"
                "生产要换持久 checkpointer，`thread_id = run_id` 语义与回收标志需自行迁移。"
            ),
        ]
    )


def _report(
    doc: GraphDocument,
    registry: Registry,
    events: list[dict[str, Any]],
    manifest: dict[str, Any],
    scenario: dict[str, Any],
) -> str:
    interrupt_lines = [
        f"- `{node_id}`：payload={spec.payload_schema} / resume={spec.resume_schema}"
        for node_id, spec in sorted(doc.interrupts.items())
    ]
    generated = (
        f"- 生成：{manifest['created_at']}"
        f" · app {manifest['app_version']} · catalog {manifest['catalog_version']}"
    )
    sample = json.dumps(scenario["input"], ensure_ascii=False)
    return f"""# 定义包报告 · {doc.label}（r{doc.revision}）

- 图：`{doc.graph_id}` revision {doc.revision}
- `config_hash`：`{manifest['config_hash']}`
- 包内容摘要：`{json.dumps(manifest['pack_hashes'], ensure_ascii=False)}`
{generated}
- **{MOCK_NOTICE}** —— 本包全部证据来自 Mock 运行，不代表真实模型行为。

## 节点

{_node_table(doc, registry)}

## 事件（黄金 trace）

{_event_table(events)}

## 分支覆盖与成本

{_coverage(doc, events)}

输入样例：`{sample}`

scenario_hash：`{scenario['scenario_hash']}`

## 中断声明

{chr(10).join(interrupt_lines) if interrupt_lines else "- 无（这张图不停在人工审批）"}

## 待实现清单（目标项目要自己补的）

{_todo_lines(doc)}

## 怎么验证这个包是自包含的

```bash
python backend/scripts/load_definition.py <本包目录>
```

它会用 `graph.json` + `packs/` + `mocks/` 在独立目录里再跑一次 Mock，
并把 trace 与 `traces/` 逐条比对（剔除 `{', '.join(VOLATILE_EVENT_KEYS)}` 与 `duration_ms`）。
"""


async def export_graph_package(
    doc: GraphDocument,
    *,
    registry: Registry,
    tool_registry: ToolRegistry,
    packs: dict[str, CapabilityPack],
    pack_hashes: dict[str, str],
    out_root: Path,
    app_version: str,
    catalog_version: str,
) -> ExportOutcome:
    """导出 = 先跑出一份黄金 trace，再落七类产物。"""
    events, scenario = await golden_run(
        doc,
        registry=registry,
        tool_registry=tool_registry,
        packs=packs,
        app_version=app_version,
        catalog_version=catalog_version,
    )
    return export_definition(
        doc,
        registry=registry,
        tool_registry=tool_registry,
        events=events,
        scenario=scenario,
        packs=packs,
        pack_hashes=pack_hashes,
        out_dir=out_root,
        app_version=app_version,
        catalog_version=catalog_version,
    )


__all__ = [
    "EXPORT_DIR_NAME",
    "MOCK_NOTICE",
    "TODO_SECTIONS",
    "VOLATILE_EVENT_KEYS",
    "ExportOutcome",
    "export_definition",
    "export_graph_package",
    "golden_run",
]
