"""图 CRUD 端点（Q4 §2.2 + Q5 §3/§5）。

- `POST /api/graphs`：从模板创建 revision 1（S3/S4 都只接受 template，空白图=blank 模板，D64）。
- `PUT /api/graphs/{id}`：`{document, base_revision}` 乐观锁（D61/D62/D63）。
- `POST /api/graphs/validate`：L0 校验；**不阻塞 PUT**（Q1 §10.4 草稿自由）。
- `GET /api/graphs/{id}` / `GET /api/graphs`：读 graph 文件（O1 真相源）。
"""

from __future__ import annotations

import shutil
import sqlite3
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.concurrency import run_in_threadpool

from app.api.deps import get_container
from app.compiler.readiness import build_readiness
from app.contracts.api import (
    CoverageResult,
    CreateGraphRequest,
    ExportResult,
    GraphDetail,
    GraphDiff,
    GraphList,
    GraphSummary,
    GraphVersionList,
    ReadinessReport,
    UpdateGraphRequest,
    ValidateGraphRequest,
    ValidateResult,
)
from app.contracts.diagnostics import Diagnostic
from app.contracts.graph_document import GraphDocument
from app.core.config import CATALOG_VERSION
from app.core.errors import AppError, ErrorCode
from app.core.ids import new_graph_id
from app.generators.export import export_graph_package
from app.generators.project import export_runnable_project
from app.generators.template import TemplateError, instantiate, template_by_id
from app.packs.installed import load_installed
from app.runtime.runner import RunnerError
from app.storage.repositories.graphs import (
    GraphConflictError,
    GraphFileMissingError,
    detail_from_row,
    diff_documents,
    get_graph_row,
    get_latest_revision,
    graph_list_payload,
    list_graphs,
    list_versions,
    read_graph_document,
    save_graph,
)
from app.storage.repositories.runs import list_runs

router = APIRouter(tags=["graphs"])

CONFLICT_ACTIONS = "前端可选：基于最新重试（重取 latest 再 PUT）或放弃本地修改（Q5 D63，无 force）"


def _diagnostics(compiler: Any, doc: Any, result: list[Diagnostic]) -> ValidateResult:
    """按 level 拆 errors/warnings 并给出 ok；S13 顺手算出每个节点的生效配置与来源。"""
    errors = [item for item in result if item.level == "error"]
    warnings = [item for item in result if item.level != "error"]
    return ValidateResult(
        ok=not errors,
        errors=errors,
        warnings=warnings,
        effective_configs=compiler.effective_configs(doc),
    )


@router.post("/graphs/validate", response_model=ValidateResult)
def validate_graph(request: Request, body: ValidateGraphRequest) -> ValidateResult:
    """`fast`=L0；`full`=L0–L4（Q9 §2：L5 有运行副作用，不在这里做）。

    异常：结构不合法在请求体模型阶段就 422（Q1 §12.4）。
    """
    container = get_container(request)
    # 用容器里那份 Compiler：它带着"读已装包"的回调（D130）。临时 new 一个会把挂包图永远判成坏图。
    compiler = container.runner.compiler
    return _diagnostics(compiler, body.document, compiler.validate(body.document, level=body.level))


def _graph_references(container: Any, graph_id: str) -> list[dict[str, str]]:
    """输出：其他图里指向 graph_id 的子图引用。"""
    references: list[dict[str, str]] = []
    rows = container.connection.execute(
        "SELECT graph_id, MAX(revision) AS revision FROM graphs GROUP BY graph_id"
    ).fetchall()
    for row in rows:
        other = str(row["graph_id"])
        if other == graph_id:
            continue
        try:
            doc = read_graph_document(container.settings.graphs_dir, other, int(row["revision"]))
        except Exception:  # noqa: BLE001 - 旧图/坏图不能阻断删除信息
            continue
        for node in doc.nodes:
            config = node.config or {}
            if (
                node.part in {"subagent", "goal_loop"}
                and str(config.get("graph_id") or "") == graph_id
            ):
                references.append({"graph_id": other, "node_id": node.id, "kind": node.part})
            if node.part == "agent_team":
                for member in config.get("graph_ids") or []:
                    if str(member) == graph_id:
                        references.append(
                            {"graph_id": other, "node_id": node.id, "kind": node.part}
                        )
    return references


@router.get("/graphs/{graph_id}/delete-info")
def delete_graph_info(request: Request, graph_id: str) -> dict[str, Any]:
    """删除前的依赖与数据量：版本、运行、通知、定时任务、被引用情况。"""
    container = get_container(request)
    row = get_graph_row(container.connection, graph_id, None)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "图不存在", {"graph_id": graph_id})
    runs = container.connection.execute(
        "SELECT run_id, status, pinned FROM runs WHERE graph_id = ?", (graph_id,)
    ).fetchall()
    versions = int(
        container.connection.execute(
            "SELECT COUNT(*) AS n FROM graphs WHERE graph_id = ?", (graph_id,)
        ).fetchone()["n"]
    )
    hooks = int(
        container.connection.execute(
            "SELECT COUNT(*) AS n FROM hooks WHERE graph_id = ?", (graph_id,)
        ).fetchone()["n"]
    )
    schedules = int(
        container.connection.execute(
            "SELECT COUNT(*) AS n FROM schedules WHERE graph_id = ?", (graph_id,)
        ).fetchone()["n"]
    )
    return {
        "graph_id": graph_id,
        "label": str(row["label"] or graph_id),
        "versions": versions,
        "runs": len(runs),
        "pinned_runs": [str(item["run_id"]) for item in runs if bool(item["pinned"])],
        "active_runs": [
            str(item["run_id"])
            for item in runs
            if str(item["status"]) in {"running", "awaiting_input"}
        ],
        "hooks": hooks,
        "schedules": schedules,
        "references": _graph_references(container, graph_id),
    }


@router.delete("/graphs/{graph_id}")
def delete_graph(
    request: Request, graph_id: str, delete_runs: bool = Query(default=False)
) -> dict[str, Any]:
    """删除工作流；默认保留运行记录作为证据，引用/活动运行会阻止删除。"""
    container = get_container(request)
    row = get_graph_row(container.connection, graph_id, None)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "图不存在", {"graph_id": graph_id})
    references = _graph_references(container, graph_id)
    if references:
        raise AppError(
            ErrorCode.VALIDATION_FAILED,
            "这个工作流仍被其他图的子 Agent / Team 引用，先改掉引用再删除",
            {"graph_id": graph_id, "references": references},
        )
    runs = container.connection.execute(
        "SELECT run_id, status, pinned FROM runs WHERE graph_id = ?", (graph_id,)
    ).fetchall()
    active = [
        str(item["run_id"])
        for item in runs
        if str(item["status"]) in {"running", "awaiting_input"}
    ]
    if active:
        raise AppError(
            ErrorCode.VALIDATION_FAILED,
            "还有运行中的任务，先取消或处理完再删除工作流",
            {"graph_id": graph_id, "active_runs": active},
        )
    pinned = [str(item["run_id"]) for item in runs if bool(item["pinned"])]
    if delete_runs and pinned:
        raise AppError(
            ErrorCode.VALIDATION_FAILED,
            "有 pinned 运行，先取消 pin 再连同运行记录删除",
            {"graph_id": graph_id, "pinned_runs": pinned},
        )
    run_ids = [str(item["run_id"]) for item in runs]
    with container.write_lock:
        with container.connection:
            container.connection.execute("DELETE FROM hooks WHERE graph_id = ?", (graph_id,))
            container.connection.execute("DELETE FROM schedules WHERE graph_id = ?", (graph_id,))
            if delete_runs:
                container.connection.execute("DELETE FROM runs WHERE graph_id = ?", (graph_id,))
            container.connection.execute("DELETE FROM graphs WHERE graph_id = ?", (graph_id,))
    shutil.rmtree(container.settings.graphs_dir / graph_id, ignore_errors=True)
    if delete_runs:
        for run_id in run_ids:
            trace = container.settings.traces_dir / f"{run_id}.jsonl"
            if trace.exists():
                trace.unlink(missing_ok=True)
            shutil.rmtree(container.settings.runs_dir / run_id, ignore_errors=True)
        # checkpoint 是独立的 sqlite；删除失败不把已删的图回滚，但会留下孤儿行。
        try:
            checkpoint_db = sqlite3.connect(container.settings.data_dir / "checkpoints.sqlite")
            try:
                with checkpoint_db:
                    for run_id in run_ids:
                        checkpoint_db.execute("DELETE FROM writes WHERE thread_id = ?", (run_id,))
                        checkpoint_db.execute(
                            "DELETE FROM checkpoints WHERE thread_id = ?", (run_id,)
                        )
            finally:
                checkpoint_db.close()
        except sqlite3.Error:
            pass
    return {
        "graph_id": graph_id,
        "status": "deleted",
        "runs_deleted": len(run_ids) if delete_runs else 0,
        "runs_kept": 0 if delete_runs else len(run_ids),
        "versions_deleted": int(row["revision"] or 0),
    }


@router.post("/graphs/{graph_id}/smoke", response_model=ValidateResult)
async def smoke_graph(request: Request, graph_id: str) -> ValidateResult:
    """L5 冒烟：用 Mock 装配真跑一遍样例输入，失败只出 `SMOKE_FAILED` 诊断。

    不写 run 记录、不落 `data/traces/`（临时目录跑完即删）；图或版本不存在 404。
    """
    from app.compiler.smoke import smoke_async
    from app.storage.repositories.graphs import get_graph_row, read_graph_document

    container = get_container(request)
    row = await run_in_threadpool(get_graph_row, container.connection, graph_id, None)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "图不存在", {"graph_id": graph_id})
    revision = int(row["revision"])
    try:
        document = await run_in_threadpool(
            read_graph_document, container.settings.graphs_dir, graph_id, revision
        )
    except LookupError as exc:
        raise AppError(ErrorCode.NOT_FOUND, f"图文件缺失：{exc}", {"graph_id": graph_id}) from exc

    outcome = await smoke_async(
        document,
        registry=container.registry,
        tool_registry=container.tool_registry,
        pack_loader=container.runner.compiler.pack_loader,
    )
    return _diagnostics(container.runner.compiler, document, list(outcome.diagnostics))


@router.post("/graphs", response_model=GraphSummary)
def create_graph(request: Request, body: CreateGraphRequest) -> GraphSummary:
    """从模板创建 revision 1。

    `graph_id` 省略时用 `new_graph_id(template.pattern)`（A3）；`label` 省略时用模板标签。
    异常：模板不存在 404、非法 id 422、显式 id 已存在 409 `ALREADY_EXISTS`。
    """
    container = get_container(request)
    try:
        template = template_by_id(body.template)
    except TemplateError as exc:
        raise AppError(
            ErrorCode.NOT_FOUND, f"模板不可用：{exc}", {"template": body.template}
        ) from exc

    graph_id = body.graph_id or new_graph_id(prefix=template.pattern)
    label = body.label or template.label
    document = instantiate(template.id, graph_id=graph_id, label=label)

    if get_graph_row(container.connection, graph_id) is not None:
        raise AppError(
            ErrorCode.ALREADY_EXISTS,
            f"图已存在：{graph_id}",
            {"graph_id": graph_id, "hint": "换一个 graph_id，或直接打开已有图"},
        )

    try:
        return save_graph(
            container.connection,
            container.write_lock,
            doc=document,
            graphs_dir=container.settings.graphs_dir,
            registry=container.registry,
            pack_hashes=container.runner.compiler.pack_hashes(document),
        )
    except GraphConflictError as exc:
        raise AppError(
            ErrorCode.ALREADY_EXISTS,
            str(exc),
            {
                "graph_id": graph_id,
                "revision": document.revision,
                "hint": CONFLICT_ACTIONS,
            },
        ) from exc


@router.put("/graphs/{graph_id}", response_model=GraphSummary)
def update_graph(request: Request, graph_id: str, body: UpdateGraphRequest) -> GraphSummary:
    """保存新 revision（D61/D62）。

    异常：`document.graph_id` 与路径不一致 422；图不存在 404；
    `base_revision != latest` → 409 `REVISION_CONFLICT`（details 带 `current_revision`）。
    """
    container = get_container(request)
    if body.document.graph_id != graph_id:
        raise AppError(
            ErrorCode.VALIDATION_FAILED,
            f"document.graph_id={body.document.graph_id} 与路径 graph_id={graph_id} 不一致",
            {"path_graph_id": graph_id, "document_graph_id": body.document.graph_id},
        )

    latest = get_latest_revision(container.connection, graph_id)
    if latest is None:
        raise AppError(ErrorCode.NOT_FOUND, "图不存在", {"graph_id": graph_id})

    if body.base_revision != latest:
        raise AppError(
            ErrorCode.REVISION_CONFLICT,
            f"版本冲突：base_revision={body.base_revision}，当前最新 v{latest}",
            {
                "graph_id": graph_id,
                "base_revision": body.base_revision,
                "current_revision": latest,
                "hint": CONFLICT_ACTIONS,
            },
        )

    document = body.document.model_copy(update={"revision": latest + 1})
    try:
        return save_graph(
            container.connection,
            container.write_lock,
            doc=document,
            graphs_dir=container.settings.graphs_dir,
            registry=container.registry,
            pack_hashes=container.runner.compiler.pack_hashes(document),
        )
    except GraphConflictError as exc:
        raise AppError(
            ErrorCode.REVISION_CONFLICT,
            str(exc),
            {"graph_id": graph_id, "current_revision": latest, "hint": CONFLICT_ACTIONS},
        ) from exc


@router.get("/graphs/{graph_id}", response_model=GraphDetail)
def get_graph(
    request: Request, graph_id: str, revision: int | None = Query(default=None, ge=1)
) -> GraphDetail:
    """读取指定版本或最新版本；异常：图/版本/文件缺失一律 404。"""
    container = get_container(request)
    row = get_graph_row(container.connection, graph_id, revision)
    if row is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            "图不存在",
            (
                {"graph_id": graph_id, "revision": revision}
                if revision is not None
                else {"graph_id": graph_id}
            ),
        )
    latest = get_latest_revision(container.connection, graph_id)
    if latest is None:
        raise AppError(ErrorCode.NOT_FOUND, "图不存在", {"graph_id": graph_id})
    try:
        document = read_graph_document(
            container.settings.graphs_dir, graph_id, int(row["revision"])
        )
    except GraphFileMissingError as exc:
        raise AppError(
            ErrorCode.NOT_FOUND,
            str(exc),
            {"graph_id": graph_id, "revision": int(row["revision"])},
        ) from exc
    return detail_from_row(
        row,
        document=document,
        latest_revision=latest,
        registry=container.registry,
        pack_hashes=container.runner.compiler.pack_hashes(document),
    )


@router.get("/graphs/{graph_id}/readiness", response_model=ReadinessReport)
def read_readiness(
    request: Request, graph_id: str, revision: int | None = Query(default=None, ge=1)
) -> ReadinessReport:
    """发布前检查；异常：图/版本/文件缺失一律 404。"""
    container = get_container(request)
    row = get_graph_row(container.connection, graph_id, revision)
    if row is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            "图不存在",
            {"graph_id": graph_id, "revision": revision},
        )
    try:
        document = read_graph_document(
            container.settings.graphs_dir, graph_id, int(row["revision"])
        )
    except GraphFileMissingError as exc:
        raise AppError(
            ErrorCode.NOT_FOUND,
            str(exc),
            {"graph_id": graph_id, "revision": int(row["revision"])},
        ) from exc
    packs = load_installed(
        container.connection,
        container.settings.blobs_dir,
        document.packs,
    )
    return build_readiness(
        document,
        container.registry,
        container.tool_registry,
        packs,
    )


@router.post("/graphs/{graph_id}/export", response_model=ExportResult)
async def export_graph(request: Request, graph_id: str) -> ExportResult:
    """导出 L1 定义包（Q13 §2.1，S16 = MVP 最后一块）。

    流程：读当前 revision → 先过一遍 L0–L4（坏图不导出）→ 当场跑一份黄金 Mock trace →
    落 `graph.json / packs / schemas / mocks / traces / report.md / manifest.json`
    与 `requirements.txt`。
    异常：图或文件不存在 404；图不合法 400 `COMPILE_FAILED`；写盘失败原样抛出。
    """
    container = get_container(request)
    row = await run_in_threadpool(get_graph_row, container.connection, graph_id, None)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "图不存在", {"graph_id": graph_id})
    revision = int(row["revision"])
    try:
        document = await run_in_threadpool(
            read_graph_document, container.settings.graphs_dir, graph_id, revision
        )
    except LookupError as exc:
        raise AppError(ErrorCode.NOT_FOUND, f"图文件缺失：{exc}", {"graph_id": graph_id}) from exc

    compiler = container.runner.compiler
    errors = [item for item in compiler.validate(document, level="full") if item.level == "error"]
    if errors:
        raise AppError(
            ErrorCode.COMPILE_FAILED,
            "图还有 error 级诊断，不导出定义包",
            {"graph_id": graph_id, "diagnostics": [i.model_dump(mode="json") for i in errors]},
        )

    outcome = await export_graph_package(
        document,
        registry=container.registry,
        tool_registry=container.tool_registry,
        packs=dict(compiler.packs_for(document)),
        pack_hashes=compiler.pack_hashes(document),
        out_root=container.settings.exports_dir,
        app_version=container.settings.app_version,
        catalog_version=CATALOG_VERSION,
    )
    return ExportResult(
        graph_id=outcome.graph_id,
        revision=outcome.revision,
        path=outcome.path,
        config_hash=outcome.config_hash,
        includes=outcome.includes,
        manifest=outcome.manifest,
    )


@router.post("/graphs/{graph_id}/export/project", response_model=ExportResult)
async def export_project(request: Request, graph_id: str) -> ExportResult:
    """导出可独立运行的 Python Agent 项目（不是平台定义包）。"""
    container = get_container(request)
    row = await run_in_threadpool(get_graph_row, container.connection, graph_id, None)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "图不存在", {"graph_id": graph_id})
    revision = int(row["revision"])
    try:
        document = await run_in_threadpool(
            read_graph_document, container.settings.graphs_dir, graph_id, revision
        )
    except LookupError as exc:
        raise AppError(ErrorCode.NOT_FOUND, f"图文件缺失：{exc}", {"graph_id": graph_id}) from exc
    errors = [
        item
        for item in container.runner.compiler.validate(document, level="full")
        if item.level == "error"
    ]
    if errors:
        raise AppError(
            ErrorCode.COMPILE_FAILED,
            "图还有 error 级诊断，不能导出项目",
            {"graph_id": graph_id, "diagnostics": [i.model_dump(mode="json") for i in errors]},
        )
    outcome = await run_in_threadpool(
        export_runnable_project,
        document,
        out_root=container.settings.workspace_dir / "projects",
        app_version=container.settings.app_version,
    )
    return ExportResult(
        graph_id=outcome.graph_id,
        revision=outcome.revision,
        path=outcome.path,
        config_hash=str(row["config_hash"] or ""),
        includes=outcome.includes,
        manifest={"kind": "runnable-project"},
    )


@router.get("/graphs/{graph_id}/coverage", response_model=CoverageResult)
async def read_coverage(
    request: Request, graph_id: str, run_id: str | None = None
) -> CoverageResult:
    """分支覆盖率（Q14 §1.3，F6）：声明的分支 vs 这条 run 真走到的分支。

    `run_id` 省略时取该图最近一条**已完成**的运行；一条都没有就报 404——
    "0% 覆盖"要说是因为没跑过，不能和"跑过但都没走到"混成同一个数字。
    响应是面板用的读模型（同 `GET /api/packs/{slug}` 的先例），不新增跨端契约。
    """
    from app.compiler.coverage import coverage

    container = get_container(request)
    row = await run_in_threadpool(get_graph_row, container.connection, graph_id, None)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "图不存在", {"graph_id": graph_id})
    try:
        document = await run_in_threadpool(
            read_graph_document, container.settings.graphs_dir, graph_id, int(row["revision"])
        )
    except LookupError as exc:
        raise AppError(ErrorCode.NOT_FOUND, f"图文件缺失：{exc}", {"graph_id": graph_id}) from exc

    target = run_id
    if target is None:
        items, _total = await run_in_threadpool(
            list_runs,
            container.connection,
            graph_id=graph_id,
            status="completed",
            limit=1,
        )
        if not items:
            raise AppError(
                ErrorCode.NOT_FOUND,
                "这张图还没有已完成的运行，谈不上覆盖率",
                {"graph_id": graph_id},
            )
        target = items[0].run_id

    try:
        events = [event.model_dump(mode="json") for event in await container.runner.replay(target)]
    except RunnerError as exc:
        raise AppError(ErrorCode.NOT_FOUND, str(exc), {"run_id": target}) from exc
    report = coverage(document, events, run_id=target)
    return CoverageResult(**report.as_payload())


@router.get("/graphs/{graph_id}/versions", response_model=GraphVersionList)
def read_versions(request: Request, graph_id: str) -> GraphVersionList:
    """`GET /api/graphs/{id}/versions`：全部 revision（新的在前，Q10 §3.1）。"""
    container = get_container(request)
    versions = list_versions(container.connection, graph_id)
    if not versions:
        raise AppError(ErrorCode.NOT_FOUND, "图不存在", {"graph_id": graph_id})
    return GraphVersionList(
        graph_id=graph_id,
        versions=versions,
        latest_revision=max(item.revision for item in versions),
    )


@router.get("/graphs/{graph_id}/diff", response_model=GraphDiff)
def read_diff(
    request: Request,
    graph_id: str,
    from_revision: int = Query(ge=1),
    to_revision: int = Query(ge=1),
) -> GraphDiff:
    """`GET /api/graphs/{id}/diff?from=&to=`：结构化差异（节点/边/通道/limits，不含 ui 布局）。"""
    container = get_container(request)

    def load(revision: int) -> GraphDocument:
        if get_graph_row(container.connection, graph_id, revision) is None:
            raise AppError(
                ErrorCode.NOT_FOUND,
                f"版本不存在：{graph_id} r{revision}",
                {"graph_id": graph_id, "revision": revision},
            )
        return read_graph_document(container.settings.graphs_dir, graph_id, revision)

    before, after = load(from_revision), load(to_revision)
    return diff_documents(
        graph_id=graph_id,
        from_revision=from_revision,
        to_revision=to_revision,
        before=before,
        after=after,
    )


@router.get("/graphs", response_model=GraphList)
def list_graphs_endpoint(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> GraphList:
    """输出：`{graphs, total}`，按 `updated_at desc`；异常：limit/offset 非法 422。"""
    container = get_container(request)
    items, total = list_graphs(container.connection, limit, offset)
    return graph_list_payload(items, total)
