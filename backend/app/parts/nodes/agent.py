"""`agent` 零件：带步骤迭代的最小 Agent 运行时（Slice 1）。

它不再只是“调用一次模型再路由”，而是在一个节点内完成：

1. 规划：模型产出结构化步骤；
2. 迭代：每一步单独调用模型；
3. 工具循环：步骤内按 allowlist 执行工具、回传 observation；
4. 汇总：把步骤结果整理成最终答复。

边界仍然遵守现有契约：不新增 RunEvent 类型，步骤过程用 `log` 事件；
工具调用复用 `Runtime.tools`（因此 tool_call/tool_result 与既有工具执行同一条路径）。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.channels import REACT_STEP_SCHEMA
from app.contracts.parts import ErrorPolicy, NodeFn, NodeSpec, RetryPolicy, UIProjection
from app.parts.runtime import Runtime
from app.parts.spec import register_node
from app.runtime import node_context

DEFAULT_PLAN_PROMPT = (
    "你是规划器。把用户任务拆成 1–5 个可执行步骤；简单任务 1–2 步即可，复杂任务再拆细。"
    "只输出计划，不执行，不调用工具；每一步要足够具体，能单独交给执行器完成。"
)
DEFAULT_STEP_PROMPT = (
    "你是执行器。只完成当前步骤，不要重复其他步骤。"
    "需要工具时调用可用工具；不要重复相同的工具调用；拿到结果后用 final 给出这一步的结果。"
)
DEFAULT_REACT_PROMPT = (
    "你是通用 Agent。先理解任务和已有工具结果，再决定下一步：需要外部信息就调用工具，"
    "不需要就立即给出最终答复。不要为了展示步骤而拆解任务；复杂任务可以连续多次调用工具，"
    "每次只根据已知信息决定下一步。写文件或建目录时用相对路径，工具会自动放进本次运行目录。"
    "完成时直接给出可交付的最终答复，说明实际做了什么、结果如何。"
)
DEFAULT_SUMMARY_PROMPT = (
    "你是汇总器。根据任务、计划和每一步结果，给出最终可交付答复；"
    "保留具体细节，不要只写“已完成”，不要调用工具。"
)
DEFAULT_REPAIR_PROMPT = (
    "你是修订器。上一版答案没有通过输出守卫；请根据任务、计划和步骤结果补全答案，"
    "保留已有正确事实，直接给出完整可交付版本。"
)
META_ONLY_ANSWERS = {"已完成", "完成", "好的", "done", "ok", "success"}

# 规划/汇总用对象 schema；真实与 Mock provider 都走同一条结构化解码路径。
PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["steps"],
    "properties": {
        "thought": {"type": ["string", "null"]},
        "steps": {
            "type": "array",
            "minItems": 1,
            "maxItems": 12,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["goal"],
                "properties": {"goal": {"type": "string"}},
            },
        },
    },
}
SUMMARY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["text"],
    "properties": {
        "thought": {"type": ["string", "null"]},
        "text": {"type": "string"},
    },
}
NO_TOOL_CANDIDATE = [{"name": "__no_tools__"}]


class AgentConfig(BaseModel):
    """低代码 Agent 运行时配置；只放 agent 语义字段，不放 JSON 脚本。"""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["plan", "react"] = Field(
        default="plan",
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 5,
                "group": "basic",
                "help": "plan=先规划再逐步执行；react=模型动态决定工具/回答（少一次规划调用）",
            }
        },
    )
    react_prompt: str = Field(
        default=DEFAULT_REACT_PROMPT,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "textarea",
                "order": 6,
                "group": "prompt",
                "help": "react 模式的系统提示：模型每轮自行决定调用工具或给出最终答复",
            }
        },
    )
    plan_prompt: str = Field(
        default=DEFAULT_PLAN_PROMPT,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "textarea",
                "order": 10,
                "group": "prompt",
                "help": "规划器系统提示；要求模型输出 steps 数组",
            }
        },
    )
    step_prompt: str = Field(
        default=DEFAULT_STEP_PROMPT,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "textarea",
                "order": 20,
                "group": "prompt",
                "help": "每一步执行器的系统提示",
            }
        },
    )
    summary_prompt: str = Field(
        default=DEFAULT_SUMMARY_PROMPT,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "textarea",
                "order": 30,
                "group": "prompt",
                "help": "汇总器系统提示",
            }
        },
    )
    temperature: float = Field(
        default=0.3,
        ge=0,
        le=2,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 35,
                "group": "model",
                "help": "Agent 内部模型调用温度",
            }
        },
    )
    max_tokens: int = Field(
        default=1024,
        ge=1,
        le=8192,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 36,
                "group": "model",
                "help": "每次模型调用最多生成多少 token；本地模型可调低以提速",
            }
        },
    )
    tool_allowlist: list[str] = Field(
        default_factory=list,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "json",
                "order": 40,
                "group": "policy",
                "help": "每一步允许调用的工具 id；空表示不使用工具",
            }
        },
    )
    max_steps: int = Field(
        default=5,
        ge=1,
        le=32,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 50,
                "group": "limits",
                "help": "最多执行多少个计划步骤",
            }
        },
    )
    max_tool_calls: int = Field(
        default=4,
        ge=0,
        le=32,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 60,
                "group": "limits",
                "help": "每个步骤最多执行多少次工具",
            }
        },
    )
    tool_timeout_s: int = Field(
        default=20,
        ge=1,
        le=60,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 70,
                "group": "limits",
                "help": "单次工具超时",
            }
        },
    )
    fast_path_enabled: bool = Field(
        default=True,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "switch",
                "order": 72,
                "group": "fast_path",
                "help": "寒暄和短问答走快路径，不进入规划/步骤循环",
            }
        },
    )
    fast_path_max_chars: int = Field(
        default=80,
        ge=1,
        le=500,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 73,
                "group": "fast_path",
                "help": "短问答快路径的最大字符数",
            }
        },
    )
    greeting_reply: str = Field(
        default="你好，我是这个工作流里的 Agent。直接告诉我你的任务即可。",
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "textarea",
                "order": 74,
                "group": "fast_path",
                "help": "寒暄输入的确定性回复，不调用模型",
            }
        },
    )
    direct_prompt: str = Field(
        default="你是由可视化工作流驱动的 Agent。直接回答用户问题；不要拆步骤，不要调用工具，除非用户明确要求。",
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "textarea",
                "order": 75,
                "group": "fast_path",
                "help": "短问答快路径的模型提示",
            }
        },
    )
    context_messages: int = Field(
        default=8,
        ge=0,
        le=50,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 75,
                "group": "context",
                "help": "带入最近多少条 thread messages；0 表示不带",
            }
        },
    )
    context_tool_results: int = Field(
        default=6,
        ge=0,
        le=50,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 76,
                "group": "context",
                "help": "带入最近多少条历史工具结果；0 表示不带",
            }
        },
    )
    context_chars: int = Field(
        default=24000,
        ge=2000,
        le=200000,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 78,
                "group": "context",
                "help": "工具观察文本的字符上限；超出时保留最近内容，避免上下文爆炸",
            }
        },
    )
    context_step_results: int = Field(
        default=8,
        ge=0,
        le=50,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 77,
                "group": "context",
                "help": "每一步带入最近多少个已完成步骤；0 表示不带",
            }
        },
    )
    guard_min_chars: int = Field(
        default=0,
        ge=0,
        le=10000,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 80,
                "group": "guard",
                "help": "最终答案最少字符数；0 表示不限制",
            }
        },
    )
    guard_required_terms: list[str] = Field(
        default_factory=list,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "json",
                "order": 90,
                "group": "guard",
                "help": "最终答案必须包含的关键词/字段",
            }
        },
    )
    guard_forbidden_terms: list[str] = Field(
        default_factory=list,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "json",
                "order": 100,
                "group": "guard",
                "help": "最终答案不能包含的内容",
            }
        },
    )
    max_revisions: int = Field(
        default=1,
        ge=0,
        le=3,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 110,
                "group": "guard",
                "help": "输出守卫失败后最多自动修订几次",
            }
        },
    )
    repair_prompt: str = Field(
        default=DEFAULT_REPAIR_PROMPT,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "textarea",
                "order": 120,
                "group": "guard",
                "help": "守卫失败后的修订提示",
            }
        },
    )


def _unbound_factory(config: Any, runtime: Runtime) -> Any:
    raise NotImplementedError("_unbound_factory 不应被调用")


def _tier(config: AgentConfig) -> dict[str, Any]:
    return {"temperature": config.temperature, "max_tokens": config.max_tokens}


def _no_tools() -> list[dict[str, str]]:
    """阻止 provider 在“无候选”时回退到全部已注册工具。"""
    return list(NO_TOOL_CANDIDATE)


def _tool_candidates(names: list[str]) -> list[dict[str, str]]:
    return [{"name": name} for name in names] if names else _no_tools()


def _step_goals(structured: Any, task: str, max_steps: int) -> tuple[list[str], str]:
    """输出：(步骤文本列表, 规划 thought)；解析失败退化为单步。"""
    thought = ""
    steps: list[str] = []
    if isinstance(structured, dict):
        thought = str(structured.get("thought") or "").strip()
        raw = structured.get("steps")
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict):
                    goal = str(item.get("goal") or "").strip()
                else:
                    goal = str(item or "").strip()
                if goal:
                    steps.append(goal)
    if not steps:
        steps = [task.strip() or "完成用户任务"]
    if not thought:
        thought = "先拆解任务，再逐步执行并汇总。"
    return steps[:max_steps], thought


def _log(runtime: Runtime, phase: str, **payload: Any) -> None:
    context = node_context.current()
    runtime.events.publish(
        "log",
        node_id=context.node_id,
        part_id=context.part_id,
        part_version=context.part_version,
        attempt=context.attempt,
        iteration=context.iteration,
        payload={"level": "info", "phase": phase, **payload},
    )


def _message_text(item: Any) -> tuple[str, str]:
    if isinstance(item, Mapping):
        role = str(item.get("role") or item.get("type") or "user")
        content = item.get("content")
    else:
        role = "user"
        content = item
    return role, str(content or "").strip()


def _context_messages(state: Any, limit: int) -> list[dict[str, str]]:
    if limit <= 0 or not isinstance(state, Mapping):
        return []
    raw = state.get("messages") or []
    if not isinstance(raw, list):
        return []
    out: list[dict[str, str]] = []
    for item in raw[-limit:]:
        role, content = _message_text(item)
        if content:
            out.append({"role": role, "content": content})
    return out


def _context_tools(state: Any, limit: int) -> list[dict[str, Any]]:
    if limit <= 0 or not isinstance(state, Mapping):
        return []
    raw = state.get("tool_results") or []
    return list(raw[-limit:]) if isinstance(raw, list) else []


_GREETING = re.compile(
    r"^(hi|hello|hey|你好|您好|嗨|在吗|早上好|下午好|晚上好|哈喽)[!！,.，。?\s]*$",
    re.IGNORECASE,
)
_COMPLEX_HINTS = (
    "计划",
    "步骤",
    "拆解",
    "分析",
    "设计",
    "实现",
    "代码",
    "项目",
    "方案",
    "报告",
    "论文",
    "研究",
    "对比",
    "总结",
    "多步",
    "文件",
    "文件夹",
    "目录",
    "创建",
    "新建",
    "写入",
    "读取",
    "修改",
    "删除",
    "运行",
    "执行",
    "安装",
    "下载",
    "命令",
    "脚本",
    "表格",
    "整理",
    "生成",
)
_CALC_CANDIDATE = re.compile(r"[0-9][0-9()+\-*/%. ]*[0-9)%]")


def _extract_expression(task: str) -> str:
    if len(task) > 200:
        return ""
    match = _CALC_CANDIDATE.search(task)
    if not match:
        return ""
    expression = match.group(0).strip()
    if not re.fullmatch(r"[0-9()+\-*/%. ]+", expression):
        return ""
    if not any(op in expression for op in "+-*/%"):
        return ""
    return expression


def _triage(task: str, config: AgentConfig) -> dict[str, str]:
    """输出：`{route: greeting|tool|direct|agent, reason, expression?}`。"""
    if not config.fast_path_enabled:
        return {"route": "agent", "reason": "fast path disabled"}
    text = task.strip()
    if not text or _GREETING.fullmatch(text):
        return {"route": "greeting", "reason": "寒暄/空输入"}
    if any(hint in text for hint in _COMPLEX_HINTS):
        return {"route": "agent", "reason": "包含复杂任务关键词"}
    expression = _extract_expression(text)
    if expression and "calc" in config.tool_allowlist:
        return {"route": "tool", "reason": "纯算术", "expression": expression}
    if len(text) <= config.fast_path_max_chars and not any(
        hint in text for hint in _COMPLEX_HINTS
    ):
        return {"route": "direct", "reason": "短问答"}
    return {"route": "agent", "reason": "需要规划"}


def _step_messages(
    task: str,
    plan: list[str],
    index: int,
    step: str,
    prior: list[dict[str, Any]],
    observations: list[dict[str, Any]],
    prompt: str,
    *,
    history: list[dict[str, str]] | None = None,
    history_tools: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    plan_text = "\n".join(f"{i + 1}. {goal}" for i, goal in enumerate(plan))
    prior_text = "\n".join(
        f"{item['index'] + 1}. {item.get('result') or item.get('error') or ''}" for item in prior
    ) or "（还没有）"
    observation_text = "\n".join(
        f"- {item.get('tool')}: {item.get('result') or item.get('error')}" for item in observations
    ) or "（无）"
    history_tools_text = "\n".join(
        f"- {item.get('tool')}: {item.get('result') or item.get('error')}"
        for item in (history_tools or [])
    ) or "（无）"
    return [
        {"role": "system", "content": prompt},
        *list(history or []),
        {
            "role": "user",
            "content": (
                f"原始任务：\n{task}\n\n计划：\n{plan_text}\n\n"
                f"当前步骤 {index + 1}/{len(plan)}：\n{step}\n\n"
                f"已完成步骤：\n{prior_text}\n\n"
                f"历史工具结果：\n{history_tools_text}\n\n"
                f"本步骤工具结果：\n{observation_text}\n\n"
            ),
        },
    ]


def _check_answer(answer: str, config: AgentConfig) -> dict[str, Any]:
    """输出：确定性 guard 结果 `{ok, issues, checked_chars}`。"""
    text = answer.strip()
    issues: list[dict[str, str]] = []
    if not text:
        issues.append({"code": "EMPTY", "message": "答案为空"})
    elif text.lower() in META_ONLY_ANSWERS:
        issues.append({"code": "META_ONLY", "message": "答案只是“已完成”之类的元描述"})
    if config.guard_min_chars > 0 and len(text) < config.guard_min_chars:
        issues.append(
            {
                "code": "TOO_SHORT",
                "message": f"答案长度 {len(text)} 少于下限 {config.guard_min_chars}",
            }
        )
    lowered = text.lower()
    for term in config.guard_required_terms:
        if str(term).strip() and str(term).lower() not in lowered:
            issues.append({"code": "MISSING_TERM", "message": f"缺少必需内容：{term}"})
    for term in config.guard_forbidden_terms:
        if str(term).strip() and str(term).lower() in lowered:
            issues.append({"code": "FORBIDDEN_TERM", "message": f"包含禁止内容：{term}"})
    return {"ok": not issues, "issues": issues, "checked_chars": len(text)}


def _publish_guard(
    runtime: Runtime, result: dict[str, Any], revision: int, config: AgentConfig
) -> None:
    context = node_context.current()
    runtime.events.publish(
        "guard_result",
        node_id=context.node_id,
        part_id=context.part_id,
        part_version=context.part_version,
        attempt=context.attempt,
        iteration=context.iteration,
        payload={
            "ok": bool(result.get("ok")),
            "issues": list(result.get("issues") or []),
            "revision": revision,
            "max_revisions": config.max_revisions,
            "checked_chars": result.get("checked_chars", 0),
        },
    )


def _repair_messages(
    task: str,
    plan: list[str],
    results: list[dict[str, Any]],
    previous: str,
    issues: list[dict[str, str]],
    prompt: str,
) -> list[dict[str, str]]:
    plan_text = "\n".join(f"{i + 1}. {goal}" for i, goal in enumerate(plan))
    result_text = "\n".join(
        f"{item['index'] + 1}. {item.get('result') or item.get('error') or '（无输出）'}"
        for item in results
    )
    issue_text = "\n".join(f"- {item.get('message') or item.get('code')}" for item in issues)
    return [
        {"role": "system", "content": prompt},
        {
            "role": "user",
            "content": (
                f"原始任务：\n{task}\n\n计划：\n{plan_text}\n\n"
                f"步骤结果：\n{result_text}\n\n上一版答案：\n{previous}\n\n"
                f"守卫问题：\n{issue_text or '（无）'}"
            ),
        },
    ]


def _answer_from_output(output: Any) -> str:
    structured = output.structured if isinstance(output.structured, dict) else {}
    return str(structured.get("text") or output.text or "").strip()


async def _finalize_answer(
    runtime: Runtime,
    config: AgentConfig,
    task: str,
    plan: list[str],
    results: list[dict[str, Any]],
    answer: str,
) -> dict[str, Any]:
    revision = 0
    answer_check = _check_answer(answer, config)
    while True:
        _publish_guard(runtime, answer_check, revision, config)
        if answer_check["ok"] or revision >= config.max_revisions:
            break
        repair_output = await runtime.chat.complete(
            messages=_repair_messages(
                task,
                plan,
                results,
                answer,
                list(answer_check.get("issues") or []),
                config.repair_prompt,
            ),
            tools=_no_tools(),
            output_schema=SUMMARY_SCHEMA,
            config=_tier(config),
            ctx=runtime,
        )
        repaired = _answer_from_output(repair_output)
        if repaired:
            answer = repaired
        revision += 1
        answer_check = _check_answer(answer, config)
        _log(
            runtime,
            "agent_revise",
            revision=revision,
            content=answer,
            issues=list(answer_check.get("issues") or []),
        )

    if not answer_check["ok"]:
        details = "；".join(
            str(item.get("message") or item.get("code"))
            for item in answer_check.get("issues") or []
        )
        raise ValueError(f"输出守卫未通过（已修订 {revision} 次）：{details}")

    return {
        "answer": answer,
        "plan_steps": plan,
        "step_results": results,
        "answer_check": answer_check,
    }


def _react_messages(
    task: str,
    history: list[dict[str, str]],
    observations: list[dict[str, Any]],
    prompt: str,
    *,
    limit: int,
    max_chars: int = 24000,
) -> list[dict[str, str]]:
    recent = observations[-limit:] if limit > 0 else []
    lines: list[str] = []
    for item in recent:
        value = item.get("result") if item.get("ok") else item.get("error")
        text = str(value)
        if len(text) > 4000:
            text = text[:4000] + "…（已截断）"
        lines.append(f"- {item.get('tool')}: {text}")
    observation_text = "\n".join(lines) or "（还没有）"
    if max_chars > 0 and len(observation_text) > max_chars:
        observation_text = "…（更早观察已压缩）\n" + observation_text[-max_chars:]
    return [
        {"role": "system", "content": prompt},
        *history,
        {
            "role": "user",
            "content": (
                f"任务：\n{task}\n\n"
                f"已有工具结果：\n{observation_text}\n\n"
                "现在决定下一步：需要工具就调用；不需要就直接给出最终答复。"
            ),
        },
    ]


def _normalized_tool_calls(output: Any) -> list[dict[str, Any]]:
    """把 native tool_calls / react_step 统一成 `[{name,args,id}]`。"""
    calls: list[dict[str, Any]] = []
    for item in getattr(output, "tool_calls", None) or []:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("function"), dict):
            fn = item["function"]
            name = str(fn.get("name") or "")
            raw_args = fn.get("arguments")
        else:
            name = str(item.get("name") or "")
            raw_args = item.get("args")
        args: dict[str, Any] = {}
        if isinstance(raw_args, str) and raw_args.strip():
            try:
                parsed = json.loads(raw_args)
                args = parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                args = {}
        elif isinstance(raw_args, dict):
            args = dict(raw_args)
        if name:
            calls.append({"name": name, "args": args, "id": item.get("id")})
    structured = getattr(output, "structured", None)
    if not calls and isinstance(structured, dict) and structured.get("action") == "tool":
        name = str(structured.get("tool") or "")
        if name:
            calls.append(
                {
                    "name": name,
                    "args": dict(structured.get("args") or {}),
                    "id": None,
                }
            )
    return calls


async def _run_react(
    runtime: Runtime,
    config: AgentConfig,
    task: str,
    history: list[dict[str, str]],
    context_tools: list[dict[str, Any]],
) -> dict[str, Any]:
    """单循环 ReAct：模型每轮自行决定工具或最终答复，没有固定 plan/summary 阶段。"""
    observations: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    used_calls = 0
    seen: set[str] = set()
    prompt = config.react_prompt.strip() or DEFAULT_REACT_PROMPT

    for turn in range(config.max_steps):
        output = await runtime.chat.complete(
            messages=_react_messages(
                task,
                [
                    *history,
                    *[
                        {
                            "role": "user",
                            "content": f"历史工具结果：{json.dumps(item, ensure_ascii=False, default=str)}",
                        }
                        for item in context_tools
                    ],
                ],
                observations,
                prompt,
                limit=config.context_tool_results,
                max_chars=config.context_chars,
            ),
            tools=_tool_candidates(config.tool_allowlist),
            output_schema=REACT_STEP_SCHEMA,
            config=_tier(config),
            ctx=runtime,
        )
        structured = dict(output.structured or {})
        thought = str(structured.get("thought") or "").strip()
        calls = _normalized_tool_calls(output)
        if calls:
            if not thought:
                thought = "需要调用工具：" + "、".join(str(item["name"]) for item in calls)
            _log(
                runtime,
                "agent_step",
                step_index=turn,
                step_total=config.max_steps,
                goal=f"第 {turn + 1} 轮",
                thought=thought,
                action="tool",
                content=", ".join(item["name"] for item in calls),
                tool_calls=len(calls),
            )
            turn_observations: list[dict[str, Any]] = []
            for call in calls:
                name = str(call["name"])
                args = dict(call["args"])
                key = f"{name}:{json.dumps(args, ensure_ascii=False, sort_keys=True)}"
                if key in seen:
                    turn_observations.append(
                        {"tool": name, "ok": False, "error": "重复相同的工具调用，已跳过"}
                    )
                    continue
                seen.add(key)
                if used_calls >= config.max_tool_calls:
                    turn_observations.append(
                        {
                            "tool": name,
                            "ok": False,
                            "error": f"工具调用达到上限 {config.max_tool_calls}",
                        }
                    )
                    break
                used_calls += 1
                result = await runtime.tools.execute(
                    tool=name,
                    args=args,
                    allowlist=set(config.tool_allowlist),
                    timeout_s=config.tool_timeout_s,
                    ctx=runtime,
                )
                turn_observations.append(
                    {
                        "tool": name,
                        "ok": result.ok,
                        "result": result.result,
                        "error": result.error,
                    }
                )
            observations.extend(turn_observations)
            results.append(
                {
                    "index": turn,
                    "goal": f"第 {turn + 1} 轮",
                    "ok": any(item.get("ok") for item in turn_observations),
                    "result": "",
                    "thought": thought,
                    "tool_calls": len(turn_observations),
                    "observations": turn_observations,
                }
            )
            if used_calls >= config.max_tool_calls:
                break
            continue

        answer = str(structured.get("text") or output.text or "").strip()
        if answer:
            _log(
                runtime,
                "agent_step",
                step_index=turn,
                step_total=config.max_steps,
                goal=f"第 {turn + 1} 轮",
                thought=thought,
                action="final",
                content=answer,
                tool_calls=0,
            )
            results.append(
                {
                    "index": turn,
                    "goal": f"第 {turn + 1} 轮",
                    "ok": True,
                    "result": answer,
                    "thought": thought,
                    "tool_calls": 0,
                    "observations": [],
                }
            )
            return await _finalize_answer(runtime, config, task, [], results, answer)
        break

    # 轮次/工具预算用尽：用最后一次工具结果收口，至少把事实交还用户。
    fallback = ""
    for item in reversed(observations):
        value = item.get("result") if item.get("ok") else item.get("error")
        if value:
            fallback = str(value)
            break
    if not fallback:
        fallback = "本次运行没有生成有效答复。"
    _log(
        runtime,
        "agent_summary",
        thought="工具/轮次预算用尽，使用最后一次结果收口。",
        content=fallback,
        step_count=len(results),
    )
    return await _finalize_answer(runtime, config, task, [], results, fallback)


@register_node(
    NodeSpec(
        id="agent",
        version=1,
        title="Agent 运行时",
        description="规划 → 逐步执行（含工具循环）→ 汇总；步骤过程写入 log 事件",
        inputs={"task": "string", "messages": "messages"},
        outputs={
            "answer": "string",
            "plan_steps": "list",
            "step_results": "list",
            "answer_check": "object",
        },
        optional_inputs={"tool_results": "list"},
        config_model=AgentConfig,
        capabilities=frozenset({"agent", "generation", "tool_call"}),
        emits=(
            UIProjection(event="token", fields=(), mode="append"),
            UIProjection(event="log", fields=(), mode="append"),
            UIProjection(event="tool_call", fields=(), mode="append"),
            UIProjection(event="tool_result", fields=(), mode="append"),
            UIProjection(
                event="node_end",
                fields=("answer", "plan_steps", "step_results", "answer_check"),
                mode="replace",
            ),
        ),
        side_effects=frozenset({"llm", "http"}),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=1, backoff_ms=0),
        factory=_unbound_factory,
    )
)
def make_agent(config: AgentConfig, runtime: Runtime) -> NodeFn:
    """实例化 Agent 运行时；配置只来自节点 config，不读环境变量。"""

    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        task = str(state.get("task") or "").strip() if isinstance(state, Mapping) else ""
        if not task:
            task = "完成用户任务"
        context_history = _context_messages(state, config.context_messages)
        summary = str(getattr(runtime, "graph_summary", "") or "").strip()
        if summary:
            context_history = [{"role": "system", "content": summary}, *context_history]
        context_tools = _context_tools(state, config.context_tool_results)
        triage = _triage(task, config)
        if config.mode == "react" and triage["route"] != "greeting":
            triage = {"route": "react", "reason": "模型动态决定工具/回答"}
        _log(
            runtime,
            "agent_triage",
            route=triage["route"],
            reason=triage["reason"],
            content=f"{triage['route']} · {triage['reason']}",
        )
        if triage["route"] == "greeting":
            answer = config.greeting_reply.strip() or "你好，直接告诉我你的任务即可。"
            _log(runtime, "agent_greeting", thought=triage["reason"], content=answer)
            return await _finalize_answer(runtime, config, task, [], [], answer)
        if config.mode == "react":
            return await _run_react(
                runtime, config, task, context_history, context_tools
            )

        if triage["route"] == "tool":
            expression = triage.get("expression", "")
            result = await runtime.tools.execute(
                tool="calc",
                args={"expression": expression},
                allowlist=set(config.tool_allowlist),
                timeout_s=config.tool_timeout_s,
                ctx=runtime,
            )
            if result.ok:
                payload = result.result if isinstance(result.result, dict) else {}
                value = payload.get("value")
                answer = (
                    f"{expression} = {value}"
                    if value is not None
                    else f"{expression} 的结果：{result.result}"
                )
                _log(runtime, "agent_tool", thought="纯算术直接交给 calc。", content=answer)
                return await _finalize_answer(runtime, config, task, [], [], answer)
            _log(
                runtime,
                "agent_triage",
                route="direct",
                reason="工具快路径失败，转直接回答",
                content="工具快路径失败，转直接回答",
            )

        if triage["route"] in ("direct", "tool"):
            direct_output = await runtime.chat.complete(
                messages=[
                    {"role": "system", "content": config.direct_prompt},
                    *context_history,
                    {"role": "user", "content": task},
                ],
                tools=_no_tools(),
                output_schema=SUMMARY_SCHEMA,
                config=_tier(config),
                ctx=runtime,
            )
            direct = direct_output.structured if isinstance(direct_output.structured, dict) else {}
            answer = str(direct.get("text") or direct_output.text or "").strip()
            if not answer:
                answer = "我暂时没有生成有效回答。"
            _log(
                runtime,
                "agent_direct",
                thought=str(direct.get("thought") or "短问答快路径。").strip(),
                content=answer,
            )
            return await _finalize_answer(runtime, config, task, [], [], answer)

        plan_output = await runtime.chat.complete(
            messages=[
                {"role": "system", "content": config.plan_prompt},
                *context_history,
                {"role": "user", "content": task},
            ],
            tools=_no_tools(),
            output_schema=PLAN_SCHEMA,
            config=_tier(config),
            ctx=runtime,
        )
        plan, plan_thought = _step_goals(
            plan_output.structured,
            task,
            config.max_steps,
        )
        _log(
            runtime,
            "agent_plan",
            thought=plan_thought,
            content="\n".join(f"{i + 1}. {goal}" for i, goal in enumerate(plan)),
            step_count=len(plan),
        )

        results: list[dict[str, Any]] = []
        for index, step in enumerate(plan):
            observations: list[dict[str, Any]] = []
            thought = ""
            step_text = ""
            step_tools = 0
            seen_calls: set[str] = set()
            _log(
                runtime,
                "agent_step_start",
                step_index=index,
                step_total=len(plan),
                goal=step,
                content=step,
            )
            while True:
                output = await runtime.chat.complete(
                    messages=_step_messages(
                        task,
                        plan,
                        index,
                        step,
                        results[-config.context_step_results :]
                        if config.context_step_results > 0
                        else [],
                        observations,
                        config.step_prompt,
                        history=context_history,
                        history_tools=context_tools,
                    ),
                    tools=_tool_candidates(config.tool_allowlist),
                    output_schema=REACT_STEP_SCHEMA,
                    config=_tier(config),
                    ctx=runtime,
                )
                structured = dict(output.structured or {})
                thought = str(structured.get("thought") or thought or "").strip()
                action = str(structured.get("action") or "")
                if action == "tool":
                    tool = str(structured.get("tool") or "")
                    args = dict(structured.get("args") or {})
                    call_key = f"{tool}:{json.dumps(args, ensure_ascii=False, sort_keys=True)}"
                    if call_key in seen_calls:
                        _log(
                            runtime,
                            "agent_step",
                            step_index=index,
                            step_total=len(plan),
                            goal=step,
                            thought=thought,
                            action="tool_duplicate",
                            content="重复相同的工具调用，停止该步骤的工具循环",
                        )
                        break
                    seen_calls.add(call_key)
                    if step_tools >= config.max_tool_calls:
                        observations.append(
                            {
                                "tool": tool or "tool",
                                "ok": False,
                                "error": f"本步骤工具调用达到上限 {config.max_tool_calls}",
                            }
                        )
                        _log(
                            runtime,
                            "agent_step",
                            step_index=index,
                            step_total=len(plan),
                            goal=step,
                            thought=thought,
                            action="tool_limit",
                            content="本步骤工具调用达到上限，停止该步骤的工具循环",
                        )
                        break
                    result = await runtime.tools.execute(
                        tool=tool,
                        args=args,
                        allowlist=set(config.tool_allowlist),
                        timeout_s=config.tool_timeout_s,
                        ctx=runtime,
                    )
                    step_tools += 1
                    observations.append(
                        {
                            "tool": tool,
                            "ok": result.ok,
                            "result": result.result,
                            "error": result.error,
                            "duration_ms": result.duration_ms,
                        }
                    )
                    continue
                step_text = str(structured.get("text") or output.text or "").strip()
                _log(
                    runtime,
                    "agent_step",
                    step_index=index,
                    step_total=len(plan),
                    goal=step,
                    thought=thought,
                    action="final",
                    content=step_text,
                    tool_calls=step_tools,
                )
                break
            if not step_text and observations:
                last = observations[-1]
                step_text = str(last.get("result") or last.get("error") or "").strip()
            results.append(
                {
                    "index": index,
                    "goal": step,
                    "ok": bool(step_text) or bool(observations),
                    "result": step_text,
                    "thought": thought,
                    "tool_calls": step_tools,
                    "observations": observations,
                }
            )

        single_answer = (
            str(results[0].get("result") or "").strip()
            if len(results) == 1
            else ""
        )
        if single_answer and _check_answer(single_answer, config)["ok"]:
            # 单步且已满足本地守卫时，不再多调一次模型：执行结果就是最终交付内容。
            answer = single_answer
            _log(
                runtime,
                "agent_summary",
                thought="单步任务，直接使用执行结果收口。",
                content=answer,
                step_count=1,
            )
        else:
            summary_prompt = "原始任务：\n" f"{task}\n\n计划：\n" + "\n".join(
                f"{i + 1}. {goal}" for i, goal in enumerate(plan)
            ) + "\n\n每一步结果：\n" + "\n".join(
                f"{item['index'] + 1}. {item.get('result') or item.get('error') or '（无输出）'}"
                for item in results
            )
            summary_output = await runtime.chat.complete(
                messages=[
                    {"role": "system", "content": config.summary_prompt},
                    *context_history,
                    {"role": "user", "content": summary_prompt},
                ],
                tools=_no_tools(),
                output_schema=SUMMARY_SCHEMA,
                config=_tier(config),
                ctx=runtime,
            )
            summary_data: dict[str, Any] = (
                summary_output.structured
                if isinstance(summary_output.structured, dict)
                else {}
            )
            answer = str(summary_data.get("text") or summary_output.text or "").strip()
            if not answer:
                answer = "\n\n".join(
                    str(item.get("result") or "").strip()
                    for item in results
                    if str(item.get("result") or "").strip()
                )
            _log(
                runtime,
                "agent_summary",
                thought=str(summary_data.get("thought") or "").strip()
                or "根据步骤结果整理最终答复。",
                content=answer,
                step_count=len(results),
            )

        return await _finalize_answer(runtime, config, task, plan, results, answer)

    return node_fn


__all__ = ["AgentConfig", "PLAN_SCHEMA", "SUMMARY_SCHEMA", "make_agent"]
