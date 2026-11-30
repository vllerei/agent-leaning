"""工作台启动聚合端点（性能）。

前端打开图时原来要并发 13 个请求；Next dev 的同源代理每个请求有固定开销，
在本地也会把首屏拖到 2 秒以上。这里把首屏所需数据合成一次返回。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from app.api.deps import get_container
from app.api.routes import (
    channel_patterns,
    domain_blueprints,
    domain_packs,
    graphs,
    packs,
    parts,
    rules,
    runs,
    scenarios,
    settings,
    templates,
    tools,
)

router = APIRouter(tags=["studio"])


@router.get("/graphs/{graph_id}/bootstrap")
def studio_bootstrap(request: Request, graph_id: str) -> dict[str, Any]:
    """输出：首屏所需的图、目录、模板、场景、运行、模型、规则与校验结果。"""
    container = get_container(request)
    graph = graphs.get_graph(request, graph_id, None)
    document = graph.document
    diagnostics = container.runner.compiler.validate(document, level="full")
    errors = [item.model_dump(mode="json") for item in diagnostics if item.level == "error"]
    warnings = [item.model_dump(mode="json") for item in diagnostics if item.level != "error"]
    validation = {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "effective_configs": container.runner.compiler.effective_configs(document),
    }
    return {
        "demo": {
            "enabled": bool(container.settings.demo_mode),
            "can_run": bool(container.settings.demo_allow_run),
        },
        "graph": graph.model_dump(mode="json"),
        "parts": parts.list_parts(request).model_dump(mode="json", by_alias=True),
        "packs": packs.read_packs(request).model_dump(mode="json"),
        "templates": templates.list_templates().model_dump(mode="json"),
        "scenarios": scenarios.read_scenarios(request).model_dump(mode="json"),
        "versions": graphs.read_versions(request, graph_id).model_dump(mode="json"),
        "runs": (
            {"runs": [], "total": 0}
            if container.settings.demo_mode
            else runs.read_runs(
                request,
                graph_id=graph_id,
                mode=None,
                status=None,
                pinned=False,
                limit=50,
                offset=0,
            ).model_dump(mode="json")
        ),
        "real": settings.read_real_settings(request).model_dump(mode="json"),
        "tools": tools.list_tools(request),
        "channel_patterns": channel_patterns.read_channel_patterns().model_dump(
            mode="json"
        ),
        "rules": rules.read_rules(request).model_dump(mode="json"),
        "domain_packs": domain_packs.list_domain_packs().model_dump(mode="json"),
        "domain_blueprints": domain_blueprints.list_domain_blueprints().model_dump(
            mode="json"
        ),
        "validation": validation,
    }
