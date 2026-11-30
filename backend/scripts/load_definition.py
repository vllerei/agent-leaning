"""独立加载一个 L1 定义包并复现它的黄金 trace（Q13 §2.2，E3）。

这是"S16 = MVP 完成"的硬证据：定义包离开沙箱、换一个新数据目录、只用包里的
`graph.json` + `packs/` + `mocks/`，再跑一次 Mock，trace 必须逐条对得上
（剔除 `{ts, run_id, span_id, parent_span_id, duration_ms}`）。

用法：
    python backend/scripts/load_definition.py backend/data/exports/<graph_id>
退出码：0 复现一致；1 不一致或缺产物。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.contracts.graph_document import GraphDocument  # noqa: E402
from app.contracts.packs import CapabilityPack  # noqa: E402
from app.generators.export import VOLATILE_EVENT_KEYS, golden_run  # noqa: E402
from app.parts.registry import Registry  # noqa: E402
from app.parts.tools_registry import build_builtin_tools  # noqa: E402

DROPPED_KEYS = (*VOLATILE_EVENT_KEYS, "duration_ms")


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _normalize(events: list[dict]) -> list[dict]:
    """剔掉易变字段：时间戳、run/span 身份、以及 Mock 本就不报的 duration_ms。"""

    def clean(event: dict) -> dict:
        copied = {key: value for key, value in event.items() if key not in DROPPED_KEYS}
        payload = copied.get("payload")
        if isinstance(payload, dict):
            copied["payload"] = {
                key: value for key, value in payload.items() if key not in DROPPED_KEYS
            }
        return copied

    return [clean(event) for event in events]


def load_package(package: Path) -> tuple[GraphDocument, dict[str, CapabilityPack], dict, dict]:
    """输出：(图, 包目录, 场景, manifest)；异常：缺产物直接抛——包不完整就不是自包含。"""
    doc = GraphDocument.model_validate(_read_json(package / "graph.json"))
    packs: dict[str, CapabilityPack] = {}
    for path in sorted((package / "packs").glob("*.json")):
        pack = CapabilityPack.model_validate(_read_json(path))
        packs[pack.slug] = pack
    scenarios = sorted((package / "mocks").glob("*.json"))
    if not scenarios:
        raise AssertionError(f"定义包缺少 mocks/ 场景：{package}")
    return doc, packs, _read_json(scenarios[0]), _read_json(package / "manifest.json")


async def rerun(
    doc: GraphDocument, packs: dict[str, CapabilityPack], scenario: dict, manifest: dict
) -> list[dict]:
    """只用包内定义，在全新临时目录里再跑一次 Mock。

    刻意复用 `golden_run`：导出与复现共用同一套 Mock 装配代码，两边才不会长成两个口径；
    包外的东西一样都不读——输入、场景、包体全部来自包文件。
    """
    registry = Registry()
    registry.load_builtins()
    events, _ = await golden_run(
        doc,
        registry=registry,
        tool_registry=build_builtin_tools(),
        packs=packs,
        app_version=str(manifest.get("app_version", "")),
        catalog_version=str(manifest.get("catalog_version", "")),
        sample=dict(scenario["input"]),
        scenario_hash=str(scenario["scenario_hash"]),
        run_id="run_reload",
    )
    return events


async def main(package: Path) -> int:
    doc, packs, scenario, manifest = load_package(package)
    print(f"载入定义包：{package}（{doc.graph_id} r{doc.revision}，挂包 {len(packs)} 个）")
    golden_path = next(iter(sorted((package / "traces").glob("*.jsonl"))), None)
    if golden_path is None:
        print("定义包没有 traces/：无从复现", file=sys.stderr)
        return 1
    golden = [
        json.loads(line) for line in golden_path.read_text(encoding="utf-8").splitlines() if line
    ]
    mine = await rerun(doc, packs, scenario, manifest)

    expected, actual = _normalize(golden), _normalize(mine)
    if expected == actual:
        print(f"复现一致：{len(actual)} 条事件逐条相同（已剔除 {', '.join(DROPPED_KEYS)}）")
        return 0
    print(f"复现不一致：包内 {len(expected)} 条 vs 复现 {len(actual)} 条", file=sys.stderr)
    for index, (before, after) in enumerate(zip(expected, actual, strict=False)):
        if before != after:
            print(
                f"  第 {index + 1} 条不同：\n    包内 {json.dumps(before, ensure_ascii=False)}"
                f"\n    复现 {json.dumps(after, ensure_ascii=False)}",
                file=sys.stderr,
            )
            break
    else:
        extra = actual[len(expected):] or expected[len(actual):]
        print(f"  多出来的事件：{json.dumps(extra[:2], ensure_ascii=False)}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(asyncio.run(main(Path(sys.argv[1]))))
