"""``/api`` 路由聚合（Q1 §12.2）。"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import (
    channel_patterns,
    domain_blueprints,
    domain_packs,
    events,
    graphs,
    health,
    hooks,
    mcp,
    memory,
    packs,
    parts,
    retention,
    rules,
    runs,
    scenarios,
    schedules,
    settings,
    skills,
    studio,
    system,
    templates,
    tools,
    workspace,
)

api_router = APIRouter(prefix="/api")
api_router.include_router(health.router)
api_router.include_router(parts.router)
api_router.include_router(hooks.router)
api_router.include_router(schedules.router)
api_router.include_router(memory.router)
api_router.include_router(mcp.router)
api_router.include_router(skills.router)
api_router.include_router(workspace.router)
api_router.include_router(templates.router)
api_router.include_router(graphs.router)
api_router.include_router(runs.router)
api_router.include_router(events.router)
api_router.include_router(packs.router)
api_router.include_router(scenarios.router)
api_router.include_router(retention.router)
api_router.include_router(settings.router)
api_router.include_router(tools.router)
api_router.include_router(channel_patterns.router)
api_router.include_router(rules.router)
api_router.include_router(domain_packs.router)
api_router.include_router(domain_blueprints.router)
api_router.include_router(system.router)
api_router.include_router(studio.router)
