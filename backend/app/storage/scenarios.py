"""Mock 场景（scenario）的文件存储（Q15 §1.1 D161）。

场景 = 一份运行输入 + 一份 `MockScript`，是"这次怎么跑"的可复用配方：
分支指定、故障注入、节奏都写在里面，**不属于图定义**，所以不参与保存、不参与 config_hash。

落在 `data/mocks/<scenario_id>.json`（Q14 §1.3 说复用这个目录）。为什么不进 DB：
`frozen_tables` 是冻结契约，为一个本地可丢弃的配方开一张表不值得；它的生命周期和
`graphs/` 一样——文件就是真相源，索引里没有它需要被查询的维度。
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.contracts.api import ScenarioResult, ScenarioSummary
from app.contracts.mocks import MockScript

logger = logging.getLogger("app.storage.scenarios")

SCENARIO_ID_PATTERN = re.compile(r"^[a-z][a-z0-9-]{0,63}$")


class ScenarioError(RuntimeError):
    """场景 id 非法，或场景文件存在但读不出合法载荷；API 映射 422。"""


def scenario_path(mocks_dir: Path, scenario_id: str) -> Path:
    """输出：场景文件路径；异常：id 不合 `^[a-z][a-z0-9-]{0,63}$` 时抛 ``ScenarioError``。

    这个 pattern 同时是路径安全边界：不匹配就没有 `..`、没有 `/`、没有绝对路径的可能。
    """
    if not SCENARIO_ID_PATTERN.match(scenario_id):
        raise ScenarioError(
            f"场景 id「{scenario_id}」非法：只允许小写字母开头、字母数字与连字符，最长 64"
        )
    return mocks_dir / f"{scenario_id}.json"


def write_scenario(
    mocks_dir: Path,
    scenario_id: str,
    *,
    input: dict[str, Any],
    mock_script: MockScript | None,
) -> ScenarioResult:
    """写入/覆盖一个场景；输出：落盘后的 `ScenarioResult`。异常：见 ``scenario_path``。"""
    path = scenario_path(mocks_dir, scenario_id)
    moment = datetime.now(UTC)
    result = ScenarioResult(
        scenario_id=scenario_id,
        input=dict(input or {}),
        mock_script=mock_script,
        updated_at=moment,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(result.model_dump(mode="json"), sort_keys=True, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return result


def read_scenario(mocks_dir: Path, scenario_id: str) -> ScenarioResult | None:
    """输出：场景载荷；文件不存在返回 None。异常：文件坏掉抛 ``ScenarioError``（不静默当空）。"""
    path = scenario_path(mocks_dir, scenario_id)
    if not path.exists():
        return None
    try:
        return ScenarioResult.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (ValueError, TypeError) as exc:
        raise ScenarioError(f"场景文件「{path.name}」读不出来：{exc}") from exc


def delete_scenario(mocks_dir: Path, scenario_id: str) -> bool:
    """删掉一份场景；输出：`True` = 真删了一个文件，`False` = 本来就没有。

    "本来就没有"不当错误抛：DELETE 是幂等的意图（用户点第二次的表现应该是没发生事，
    而不是 500），404 由路由层根据返回值决定——返回值说事实，状态码说结论。
    """
    path = scenario_path(mocks_dir, scenario_id)
    if not path.exists():
        return False
    path.unlink()
    return True


def list_scenarios(mocks_dir: Path) -> list[ScenarioSummary]:
    """输出：全部场景摘要，按 id 升序；坏掉的文件跳过（列表不该被一个坏文件打死）。"""
    items: list[ScenarioSummary] = []
    for path in sorted(mocks_dir.glob("*.json")) if mocks_dir.exists() else []:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            items.append(_summary_of(ScenarioResult.model_validate(payload)))
        except (ValueError, TypeError) as exc:
            _skip_corrupt(path, exc)
    return items


def _skip_corrupt(path: Path, exc: Exception) -> None:
    """坏文件只影响那一条列表项；记清楚是哪个文件，别让人对着少一项的列表猜。"""
    logger.warning(
        "场景文件读不出来，列表跳过",
        extra={"event": "scenario_read", "code": "VALIDATION_FAILED", "path": path.name},
    )
    logger.debug("场景解析原始错误", exc_info=exc)


def _summary_of(scenario: ScenarioResult) -> ScenarioSummary:
    script = scenario.mock_script
    return ScenarioSummary(
        scenario_id=scenario.scenario_id,
        updated_at=scenario.updated_at,
        node_count=len(script.nodes) if script else 0,
        fault_count=len(script.faults) if script else 0,
        pacing_ms=script.pacing_ms if script else 0,
    )


__all__ = [
    "SCENARIO_ID_PATTERN",
    "ScenarioError",
    "delete_scenario",
    "list_scenarios",
    "read_scenario",
    "scenario_path",
    "write_scenario",
]
