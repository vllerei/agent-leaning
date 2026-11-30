"""Mock 场景端点（Q15 §1.1 D161 + Q16 §1.4 D175）。

场景 = 运行输入 + MockScript 的配方（`data/mocks/<id>.json`，D177 追认文件存储）。
四个动作：列表、读、整体覆盖写、删。**命名空间是全局的**（D175）——场景跨图复用正是它的用途，
按图隔离会把这份复用杀掉，代价比"同名互相覆盖"大；所以覆盖在前端要二次确认。
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool

from app.api.deps import get_container
from app.contracts.api import ScenarioList, ScenarioRequest, ScenarioResult
from app.core.errors import AppError, ErrorCode
from app.storage.scenarios import (
    ScenarioError,
    delete_scenario,
    list_scenarios,
    read_scenario,
    write_scenario,
)

router = APIRouter(tags=["scenarios"])


def _mapped(exc: ScenarioError, scenario_id: str) -> AppError:
    return AppError(ErrorCode.VALIDATION_FAILED, str(exc), {"scenario_id": scenario_id})


@router.get("/scenarios", response_model=ScenarioList)
def read_scenarios(request: Request) -> ScenarioList:
    """`GET /api/scenarios`：场景目录（按 id 升序）。"""
    container = get_container(request)
    items = list_scenarios(container.settings.mocks_dir)
    return ScenarioList(scenarios=items, total=len(items))


@router.get("/scenarios/{scenario_id}", response_model=ScenarioResult)
def read_one_scenario(request: Request, scenario_id: str) -> ScenarioResult:
    """`GET /api/scenarios/{id}`：回显配方；不存在 404，坏文件 422（不装作是空场景）。"""
    container = get_container(request)
    try:
        scenario = read_scenario(container.settings.mocks_dir, scenario_id)
    except ScenarioError as exc:
        raise _mapped(exc, scenario_id) from exc
    if scenario is None:
        raise AppError(ErrorCode.NOT_FOUND, "Mock 场景不存在", {"scenario_id": scenario_id})
    return scenario


@router.put("/scenarios/{scenario_id}", response_model=ScenarioResult)
async def write_one_scenario(
    request: Request, scenario_id: str, body: ScenarioRequest
) -> ScenarioResult:
    """`PUT /api/scenarios/{id}`：整体覆盖；id 非法（含路径穿越形状）422。"""
    container = get_container(request)
    try:
        return await run_in_threadpool(
            write_scenario,
            container.settings.mocks_dir,
            scenario_id,
            input=dict(body.input or {}),
            mock_script=body.mock_script,
        )
    except ScenarioError as exc:
        raise _mapped(exc, scenario_id) from exc


@router.delete("/scenarios/{scenario_id}")
async def remove_scenario(request: Request, scenario_id: str) -> dict[str, str]:
    """`DELETE /api/scenarios/{id}`（D175）：删掉配方文件；不存在 404。

    只删场景，不动任何 run：run 记录里的 `scenario_hash` 是当时的事实，
    配方删掉之后那条 run 照样能回放——回放读 trace，不读场景文件。
    """
    container = get_container(request)
    try:
        removed = await run_in_threadpool(
            delete_scenario, container.settings.mocks_dir, scenario_id
        )
    except ScenarioError as exc:
        raise _mapped(exc, scenario_id) from exc
    if not removed:
        raise AppError(ErrorCode.NOT_FOUND, "Mock 场景不存在", {"scenario_id": scenario_id})
    return {"scenario_id": scenario_id, "status": "deleted"}
