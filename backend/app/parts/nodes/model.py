"""`model` 零件（Q3 §3.1 配置面 + Q6 §3.3/§3.4 执行）。

零件只通过 `Runtime.chat` 接触模型：Mock 与真实模式共用同一份代码路径，
候选工具集在没有能力包时传空列表，由 provider 按 D75 回退到内置工具 ∩ allowlist。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.parts import ErrorPolicy, NodeFn, NodeSpec, RetryPolicy, UIProjection
from app.core.config import Settings
from app.parts.runtime import Runtime
from app.parts.spec import register_node
from app.parts.tiers import PriceTable, resolve_tier

MAX_TEMPERATURE = 2
MAX_OUTPUT_TOKENS = 8192

_GREETING = re.compile(
    r"^(hi|hello|hey|你好|您好|嗨|在吗|早上好|下午好|晚上好|哈喽)[!！,.，。?\s]*$",
    re.IGNORECASE,
)

# 没有显式 prompt_ref 时的系统提示。能力包里的 prompts 一旦被 prompt_ref 引用，
# 就会替换它；Provider 自己仍会再拼一条“只输出 JSON”的系统消息（协议所需）。
DEFAULT_SYSTEM_PROMPT = "你是由可视化工作流驱动的 Agent。根据用户任务和工具结果决定下一步：调用工具或给出最终回答。"


def _pack_for(config: ModelConfig, runtime: Runtime) -> Any | None:
    """输出：这次模型节点该用的能力包；显式 pack 优先，否则第一个已装包。"""
    if config.pack:
        return runtime.packs.get(config.pack) if runtime.packs.has(config.pack) else None
    installed = runtime.packs.list()
    return installed[0] if installed else None


def _pack_container_entry(
    ref: str,
    config: ModelConfig,
    runtime: Runtime,
    *,
    container: str,
) -> Any | None:
    """按 prompt_ref / output_schema_ref 的两种写法取包内对象。

    - `<slug>.<name>`：只在该 slug 的包里找；
    - 裸名：先看 config.pack 指向的包，再在已装包里找唯一匹配；多个包同名时视为歧义。
    """
    packs = runtime.packs
    if "." in ref:
        slug, name = ref.split(".", 1)
        if not slug or not name or not packs.has(slug):
            return None
        pack = packs.get(slug)
    elif config.pack and packs.has(config.pack):
        pack = packs.get(config.pack)
        name = ref
    else:
        matches = [item for item in packs.list() if ref in getattr(item, container, {})]
        if len(matches) != 1:
            return None
        pack = matches[0]
        name = ref
    bucket = getattr(pack, container, {}) or {}
    return bucket.get(name)


def _system_prompt(config: ModelConfig, runtime: Runtime) -> str:
    """输出：本次模型调用的系统提示（节点 prompt > 能力包 prompt_ref > 内置默认）。"""
    if isinstance(config.prompt, str) and config.prompt.strip():
        return config.prompt.strip()
    if not config.prompt_ref:
        return DEFAULT_SYSTEM_PROMPT
    prompt = _pack_container_entry(config.prompt_ref, config, runtime, container="prompts")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError(f"prompt_ref 无法解析：{config.prompt_ref}")
    return prompt


def _model_messages(state: Mapping[str, Any], config: ModelConfig, runtime: Runtime) -> list[Any]:
    """输出：这次调用真实模型的上下文（不写回 state）。

    修复 G1/G2：真实模型此前只拿到空的 messages，看不到 task，也看不到上一轮工具结果。
    这里把 system prompt、thread messages、task、tool_results 组装成一次调用的上下文；
    Mock 仍走自己的脚本/策略，不依赖这段消息。
    """
    rendered: list[Any] = [{"role": "system", "content": _system_prompt(config, runtime)}]
    summary = str(getattr(runtime, "graph_summary", "") or "").strip()
    if summary:
        rendered.append({"role": "system", "content": summary})
    messages = list(state.get("messages") or [])
    rendered.extend(messages)
    task = state.get("task")
    if isinstance(task, str) and task.strip():
        seen = any(
            isinstance(item, Mapping)
            and item.get("role") == "user"
            and str(item.get("content") or "").strip() == task.strip()
            for item in messages
        )
        if not seen:
            rendered.append({"role": "user", "content": task})
    answer = state.get("answer")
    if isinstance(answer, str) and answer.strip():
        # 多阶段 agent：规划节点写下的 answer 要能被执行/汇总节点看到，
        # 否则第二、第三轮模型只能看到原任务，阶段之间等于断开。
        rendered.append({"role": "assistant", "content": answer})
    tool_results = state.get("tool_results") or []
    if isinstance(tool_results, list) and tool_results:
        rendered.append(
            {
                "role": "user",
                "content": "工具结果（observation）：\n"
                + json.dumps(tool_results, ensure_ascii=False, default=str),
            }
        )
    # 上下文压缩：system 永远保留；其余按条数和字符上限保留最近内容。
    if len(rendered) > config.max_context_messages:
        rendered = [rendered[0], *rendered[-(config.max_context_messages - 1):]]

    def size(item: Any) -> int:
        return len(str(item.get("content") if isinstance(item, Mapping) else item))

    total = sum(size(item) for item in rendered)
    while total > config.max_context_chars and len(rendered) > 2:
        total -= size(rendered[1])
        del rendered[1]
    return rendered


SPECS: list[NodeSpec] = []

def _fallback_answer(state: Any) -> str:
    """模型 final 但 text 为空时，用最近一次工具结果兜底。

    DeepSeek 等供应商在工具调用后偶发返回空 content；有可用 observation 时，
    不能让一次成功的计算/读取被 guard 判成空回答。
    """
    if not isinstance(state, Mapping):
        return ""
    results = state.get("tool_results") or []
    if not isinstance(results, list) or not results:
        return ""
    last = results[-1]
    if not isinstance(last, Mapping):
        return ""
    if last.get("ok") is False:
        return f"工具执行失败：{last.get('error') or '未知错误'}"
    result = last.get("result")
    if isinstance(result, Mapping):
        if "expression" in result and "value" in result:
            return f"{result['expression']} = {result['value']}"
        if "value" in result:
            return str(result["value"])
        if isinstance(result.get("items"), list):
            names = ", ".join(str(item) for item in result["items"][:20])
            return f"目录内容：{names}" if names else "目录为空"
        if "path" in result:
            return f"已处理 {result['path']}"
        return json.dumps(result, ensure_ascii=False, default=str)[:2000]
    if result is not None:
        return str(result)[:2000]
    return ""


def _consecutive_tool_failure(state: Any) -> tuple[str, str] | None:
    """同一工具连续失败两次就收口，避免模型无限重复同一个坏调用。"""
    if not isinstance(state, Mapping):
        return None
    results = state.get("tool_results") or []
    if not isinstance(results, list) or len(results) < 2:
        return None
    last, previous = results[-1], results[-2]
    if not isinstance(last, Mapping) or not isinstance(previous, Mapping):
        return None
    if last.get("ok") is not False or previous.get("ok") is not False:
        return None
    tool = str(last.get("tool") or "")
    if not tool or tool != str(previous.get("tool") or ""):
        return None
    return tool, str(last.get("error") or previous.get("error") or "工具执行失败")




class ModelConfig(BaseModel):
    """模型决策零件的配置；prompt / schema / 档位全部引用能力包（Q3 §3.1）。"""

    model_config = ConfigDict(extra="forbid")

    fast_path_enabled: bool = Field(
        default=True,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "switch",
                "order": 1,
                "group": "basic",
                "help": "寒暄输入直接回答，不调用模型；工具节点仍然保留在图中",
            }
        },
    )
    greeting_reply: str = Field(
        default="你好，我在。直接说任务即可。",
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "textarea",
                "order": 2,
                "group": "basic",
                "help": "寒暄快路径的确定性回复",
            }
        },
    )
    pack: str | None = Field(
        default=None,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 10,
                "group": "basic",
                "help": "能力包 slug；留空则用图的第一个包",
            }
        },
    )
    prompt_ref: str | None = Field(
        default=None,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 20,
                "group": "basic",
                "help": "提示词在能力包中的名字；留空用内置默认",
            }
        },
    )
    prompt: str | None = Field(
        default=None,
        max_length=8000,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "textarea",
                "order": 25,
                "group": "basic",
                "help": "节点级系统提示；写在这里的优先于能力包 prompt_ref。用于规划/执行/汇总等角色化节点",
            }
        },
    )
    output_schema_ref: str | None = Field(
        default=None,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 30,
                "group": "schema",
                "help": "留空则用内置 react_step（action=tool|final）",
            }
        },
    )
    model_profile: str | None = Field(
        default=None,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 40,
                "group": "model",
                "help": "模型档位；Mock 模式下不生效",
            }
        },
    )
    temperature: float = Field(
        default=0.7,
        ge=0,
        le=MAX_TEMPERATURE,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "slider",
                "order": 50,
                "group": "model",
                "help": "Mock 模式下不生效",
            }
        },
    )
    max_context_messages: int = Field(
        default=24,
        ge=1,
        le=100,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 55,
                "group": "model",
                "help": "每次模型调用最多带多少条历史消息；超出时保留 system + 最近消息",
            }
        },
    )
    max_context_chars: int = Field(
        default=24000,
        ge=1000,
        le=200_000,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 56,
                "group": "model",
                "help": "上下文总字符上限；超出时从最旧的非 system 消息开始丢",
            }
        },
    )
    max_tokens: int = Field(
        default=1024,
        ge=1,
        le=MAX_OUTPUT_TOKENS,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "slider",
                "order": 60,
                "group": "model",
                "help": "Mock 模式下不生效",
            }
        },
    )


def _unbound_factory(config: Any, runtime: Runtime) -> Any:
    """构造期占位工厂；真正的 factory 由 `@register_node` 装饰器绑定（Q1 §6.1）。"""
    raise NotImplementedError("_unbound_factory 不应被调用")


def _default_price(settings: Settings) -> PriceTable | None:
    """输出：Settings 兜底价表（D172）；两项不齐就是**没有价**，不拿 0 补——假价判超比没价更骗人。"""
    pin = settings.llm_input_usd_per_1k
    pout = settings.llm_output_usd_per_1k
    if pin is None or pout is None:
        return None
    return PriceTable(pin, pout)


@register_node(
    NodeSpec(
        id="model",
        version=1,
        title="模型决策",
        description=(
            "调用模型产出结构化动作（调用工具 / 直接回答）；"
            "Mock 模式下按脚本或 react_step schema 生成"
        ),
        inputs={"messages": "messages", "task": "string"},
        outputs={"pending_action": "object", "answer": "string"},
        optional_inputs={"tool_results": "list"},
        config_model=ModelConfig,
        capabilities=frozenset({"generation"}),
        emits=(
            UIProjection(event="mock_generated", fields=(), mode="replace"),
            UIProjection(event="token", fields=(), mode="append"),
            UIProjection(
                event="node_end", fields=("pending_action", "answer"), mode="replace"
            ),
        ),
        side_effects=frozenset({"llm"}),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=2, backoff_ms=500),
        factory=_unbound_factory,
    )
)
def make_model(config: ModelConfig, runtime: Runtime) -> NodeFn:
    """实例化模型节点；异常：provider 无法给出样例时由其抛 ``MockMissingError``。

    档位由零件这边算（D170），provider 只消费结果：pack 的 `model_profiles[profile]`
    merge 节点自己的 `temperature/max_tokens`，节点显式写过的赢。让 provider 自己去理解包结构
    的话，两个 provider 会各算一遍——G35 那条教训就是这么来的。

    解析**延迟到第一次执行**并缓存：`test_part_specs` 那条护栏是拿 `runtime=None` 直接造节点的，
    在工厂里就读 `runtime.packs` 会把那道护栏撞坏；而档位对一个节点是恒定的，算一次就够。
    """
    resolved: dict[str, Any] | None = None

    def tier() -> dict[str, Any]:
        nonlocal resolved
        if resolved is None:
            resolved = resolve_tier(
                config, packs=runtime.packs, default_price=_default_price(runtime.settings)
            ).as_mapping()
        return resolved

    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        task = str(state.get("task") or "").strip() if isinstance(state, Mapping) else ""
        failed_tool = _consecutive_tool_failure(state)
        if failed_tool is not None:
            tool, error = failed_tool
            answer = f"工具「{tool}」连续失败两次，已停止重试。最后一次错误：{error}"
            return {
                "pending_action": {
                    "thought": f"{tool} 连续失败，停止重复调用。",
                    "action": "final",
                    "tool": None,
                    "args": {},
                    "text": answer,
                },
                "answer": answer,
            }
        if config.fast_path_enabled and _GREETING.fullmatch(task):
            reply = config.greeting_reply.strip() or "你好，直接告诉我任务即可。"
            return {
                "pending_action": {
                    "thought": "寒暄快路径，不调用模型。",
                    "action": "final",
                    "tool": None,
                    "args": {},
                    "text": reply,
                },
                "answer": reply,
            }
        candidates: list[dict[str, Any]] = []
        output_schema: dict[str, Any] | None = None
        pack = _pack_for(config, runtime)
        if pack is not None:
            candidates = [{"name": tool.id} for tool in pack.tools]
        if config.output_schema_ref:
            definition = _pack_container_entry(
                config.output_schema_ref, config, runtime, container="schemas"
            )
            if definition is None:
                raise ValueError(f"output_schema_ref 无法解析：{config.output_schema_ref}")
            # D180 的另一半：这里以前塞的是 `{"$ref": "#/schemas/<name>"}`，而没人解析它——
            # Mock 生成器与供应商都只会看到一个自己看不懂的引用对象，运行照样炸。
            # 包体就在手上，把**本体**交出去才是"引用被运行期认"这句话的证据。
            output_schema = (
                definition
                if isinstance(definition, dict)
                else definition.model_dump(mode="json", by_alias=True, exclude_none=True)
            )

        output = await runtime.chat.complete(
            messages=_model_messages(state, config, runtime),
            tools=candidates,
            output_schema=output_schema,
            config=tier(),
            ctx=runtime,
        )
        structured = dict(output.structured or {})
        update: dict[str, Any] = {"pending_action": structured}
        if structured.get("action") == "final":
            answer = str(structured.get("text") or output.text or "").strip()
            if not answer:
                answer = _fallback_answer(state)
                if answer:
                    structured["text"] = answer
                    update["pending_action"] = structured
            update["answer"] = answer
        return update

    return node_fn
