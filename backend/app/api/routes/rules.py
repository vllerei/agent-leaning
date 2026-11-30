"""规则目录与规则测试端点（M5）。

规则正文是白名单 AST；测试端点只做求值，不执行节点、不写 state。
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.api.deps import get_container
from app.contracts.api import RuleList, RuleSummary, RuleTestRequest, RuleTestResult
from app.contracts.rules import RuleDef
from app.core.errors import AppError, ErrorCode
from app.parts.rule_library import builtin_rules
from app.parts.rules import evaluate, evaluate_rule
from app.storage.repositories.packs import list_packs, read_pack

router = APIRouter(tags=["rules"])


def _installed_rules(request: Request) -> dict[str, RuleDef]:
    container = get_container(request)
    rules: dict[str, RuleDef] = {}
    for summary in list_packs(container.connection, container.settings.blobs_dir):
        pack = read_pack(container.connection, container.settings.blobs_dir, summary.slug)
        if pack is not None:
            rules.update(pack.rules)
    return rules


@router.get("/rules", response_model=RuleList)
def read_rules(request: Request) -> RuleList:
    """输出：内置规则 + 已装能力包里的规则。"""
    builtins = builtin_rules()
    packed = _installed_rules(request)
    merged: list[RuleSummary] = []
    for rule in builtins.values():
        merged.append(
            RuleSummary(
                id=rule.id,
                version=rule.version,
                kind=rule.kind,
                title=rule.title,
                description=rule.description,
                on_fail=rule.on_fail,
                message=rule.message,
                fixtures=[fixture.name for fixture in rule.fixtures],
                source="builtin",
            )
        )
    for rule in packed.values():
        merged.append(
            RuleSummary(
                id=rule.id,
                version=rule.version,
                kind=rule.kind,
                title=rule.title,
                description=rule.description,
                on_fail=rule.on_fail,
                message=rule.message,
                fixtures=[fixture.name for fixture in rule.fixtures],
                source="pack",
            )
        )
    merged.sort(key=lambda item: (item.source != "builtin", item.id))
    return RuleList(rules=merged)


@router.get("/rules/{rule_id}", response_model=RuleDef)
def read_rule(request: Request, rule_id: str) -> RuleDef:
    """输出：单条规则正文（含 fixtures）；异常：不存在 404。"""
    catalog = builtin_rules()
    catalog.update(_installed_rules(request))
    rule = catalog.get(rule_id)
    if rule is None:
        raise AppError(ErrorCode.NOT_FOUND, "规则不存在", {"rule_id": rule_id})
    return rule


@router.post("/rules/test", response_model=RuleTestResult)
def test_rule(request: Request, body: RuleTestRequest) -> RuleTestResult:
    """执行一条规则；异常：既没给 rule 也没给 rule_id 时 422，未知 id 404。"""
    rule = body.rule
    if rule is None:
        if not body.rule_id:
            raise AppError(ErrorCode.VALIDATION_FAILED, "需要 rule 或 rule_id")
        catalog = builtin_rules()
        catalog.update(_installed_rules(request))
        rule = catalog.get(body.rule_id)
        if rule is None:
            raise AppError(ErrorCode.NOT_FOUND, "规则不存在", {"rule_id": body.rule_id})
    check = evaluate_rule(rule, dict(body.state))
    value = None
    if not check.error:
        try:
            value = evaluate(rule.expr, dict(body.state))
        except Exception:  # noqa: BLE001 - 测试端点只调试，不把求值细节当契约
            value = None
    return RuleTestResult(
        ok=check.ok,
        rule_id=check.rule_id,
        reason=check.reason,
        error=check.error,
        value=value,
    )
