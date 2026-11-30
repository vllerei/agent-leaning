"""规则表达式求值器（M5）。

只认固定算子，不 `eval`、不导入、不访问网络/文件。表达式是 JSON AST：
- `{"var": "answer"}` / `{"len": {...}}` / `{"gt": [a, b]}` 等；
- 未知算子、非法参数、过深表达式一律 fail closed（抛 `RuleEvalError`）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.contracts.rules import RuleDef

_MAX_DEPTH = 24
_MAX_LIST = 200
_MAX_TEXT = 8000
_MAX_REGEX = 120


class RuleEvalError(ValueError):
    """规则表达式不合法或求值失败。"""


@dataclass(frozen=True)
class RuleCheck:
    """一条规则的执行结果。"""

    rule_id: str
    ok: bool
    reason: str = ""
    error: bool = False


def _resolve(state: Mapping[str, Any], path: Any) -> Any:
    if not isinstance(path, str) or not path:
        raise RuleEvalError("var 需要非空路径字符串")
    current: Any = state
    for part in path.split("."):
        if isinstance(current, Mapping):
            current = current.get(part)
        elif isinstance(current, Sequence) and not isinstance(current, (str, bytes)):
            if not part.isdigit():
                return None
            index = int(part)
            current = current[index] if 0 <= index < len(current) else None
        else:
            return None
    return current


def _check_text(value: Any) -> str:
    text = value if isinstance(value, str) else str(value or "")
    if len(text) > _MAX_TEXT:
        raise RuleEvalError(f"文本超过 {_MAX_TEXT} 字符")
    return text


def evaluate(expr: Any, state: Mapping[str, Any], *, depth: int = 0) -> Any:
    """输出：表达式的 Python 值；异常：非法表达式抛 ``RuleEvalError``。"""
    if depth > _MAX_DEPTH:
        raise RuleEvalError("表达式嵌套过深")
    if expr is None or isinstance(expr, (bool, int, float, str)):
        return expr
    if isinstance(expr, list):
        if len(expr) > _MAX_LIST:
            raise RuleEvalError("列表过长")
        return [evaluate(item, state, depth=depth + 1) for item in expr]
    if not isinstance(expr, Mapping):
        raise RuleEvalError(f"不支持的表达式类型：{type(expr).__name__}")
    if len(expr) != 1:
        raise RuleEvalError("表达式对象必须只有一个算子键")
    op, arg = next(iter(expr.items()))
    args = arg if isinstance(arg, list) else [arg]

    if op == "var":
        return _resolve(state, arg)
    if op == "exists":
        return _resolve(state, arg) is not None
    if op == "len":
        if len(args) != 1:
            raise RuleEvalError("len 只接受 1 个参数")
        value = evaluate(args[0], state, depth=depth + 1)
        if isinstance(value, (str, list, dict, tuple)):
            return len(value)
        raise RuleEvalError("len 的参数必须是字符串/列表/对象")
    if op == "not":
        if len(args) != 1:
            raise RuleEvalError("not 只接受 1 个参数")
        return not bool(evaluate(args[0], state, depth=depth + 1))
    if op in {"and", "or"}:
        if not isinstance(arg, list) or not arg:
            raise RuleEvalError(f"{op} 需要非空数组")
        values = [evaluate(item, state, depth=depth + 1) for item in arg]
        return all(values) if op == "and" else any(values)

    if op in {"eq", "ne", "gt", "gte", "lt", "lte"}:
        if len(args) != 2:
            raise RuleEvalError(f"{op} 需要 2 个参数")
        left = evaluate(args[0], state, depth=depth + 1)
        right = evaluate(args[1], state, depth=depth + 1)
        if op == "eq":
            return left == right
        if op == "ne":
            return left != right
        try:
            if op == "gt":
                return left > right
            if op == "gte":
                return left >= right
            if op == "lt":
                return left < right
            return left <= right
        except TypeError as exc:
            raise RuleEvalError(f"{op} 的参数不可比较：{exc}") from exc

    if op == "in":
        if len(args) != 2:
            raise RuleEvalError("in 需要 2 个参数")
        value = evaluate(args[0], state, depth=depth + 1)
        container = evaluate(args[1], state, depth=depth + 1)
        if not isinstance(container, (list, tuple, set, dict, str)):
            raise RuleEvalError("in 的第二个参数必须是列表/对象/字符串")
        return value in container

    if op in {"contains", "contains_any"}:
        if len(args) != 2:
            raise RuleEvalError(f"{op} 需要 2 个参数")
        text = _check_text(evaluate(args[0], state, depth=depth + 1))
        needle = evaluate(args[1], state, depth=depth + 1)
        if op == "contains":
            return _check_text(needle) in text
        if not isinstance(needle, list) or not needle:
            raise RuleEvalError("contains_any 的第二个参数必须是非空数组")
        return any(_check_text(item) in text for item in needle)

    if op == "matches":
        if len(args) != 2:
            raise RuleEvalError("matches 需要 2 个参数")
        text = _check_text(evaluate(args[0], state, depth=depth + 1))
        pattern = _check_text(evaluate(args[1], state, depth=depth + 1))
        if len(pattern) > _MAX_REGEX:
            raise RuleEvalError("正则过长")
        try:
            return re.search(pattern, text) is not None
        except re.error as exc:
            raise RuleEvalError(f"正则非法：{exc}") from exc

    if op == "truthy":
        if len(args) != 1:
            raise RuleEvalError("truthy 只接受 1 个参数")
        return bool(evaluate(args[0], state, depth=depth + 1))

    raise RuleEvalError(f"未知规则算子：{op}")


def evaluate_rule(rule: RuleDef, state: Mapping[str, Any]) -> RuleCheck:
    """执行一条规则；异常：不抛，表达式错误折算成 `ok=False, error=True`。"""
    try:
        value = evaluate(rule.expr, state)
    except RuleEvalError as exc:
        return RuleCheck(
            rule_id=rule.id,
            ok=False,
            reason=f"规则求值失败：{exc}",
            error=True,
        )
    ok = bool(value)
    return RuleCheck(
        rule_id=rule.id,
        ok=ok,
        reason="" if ok else (rule.message or f"规则 {rule.id} 未通过"),
    )


def evaluate_rules(
    rules: Sequence[RuleDef], state: Mapping[str, Any]
) -> list[RuleCheck]:
    """输出：按顺序执行全部规则的结果（不短路，便于一次看全）。"""
    return [evaluate_rule(rule, state) for rule in rules]
