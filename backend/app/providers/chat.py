"""真实模型 provider（Q15 §2.1，S15）：OpenAI 兼容的 `/chat/completions`。

四条纪律：

- **缺配置就拒绝运行并点名缺哪一项**（D164，Q1 §10.6 的安全底线）。宁可 422，也不
  "降级到 Mock 继续跑"——静默降级会让人把 Mock 证据当成真实模型行为。
- **token 逐条进事件**（D165）：信封 15 字段不变，`token` 本来就在契约里，S15 只是第一次
  真的发它。时间线不逐 token 成 span（聚合进节点 span），所以这里不发新事件类型。
- **usage → 成本 → 预算**（D166）：每调一次就 `check`，超限当次终止，不跑完再算总账。
- 凭据只从 `Settings`（env / `.env.local`，D162）读，**绝不写进 trace、导出包或日志**。
  这也是 `_render` 里不带 Authorization、错误消息不回显请求头的原因。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, TypeGuard

import httpx

from app.contracts.api import RunBudget
from app.contracts.channels import REACT_STEP_SCHEMA
from app.contracts.errors import RunErrorCode
from app.core.config import Settings
from app.parts.providers.chat import ModelOutput, resolve_available_tools
from app.parts.runtime import Runtime
from app.parts.tiers import PriceTable
from app.parts.tools_registry import ToolRegistry
from app.providers.usage import UsageMeter
from app.runtime import node_context

# (环境变量名, Settings 属性)：缺哪一项就点名哪一项，两个名字都给——用户既能对着 env 查，
# 也能对着 .env.local 的那一行查。
REQUIRED_CONFIG: tuple[tuple[str, str], ...] = (
    ("LLM_BASE_URL", "llm_base_url"),
    ("LLM_MODEL", "llm_model"),
    ("LLM_API_KEY", "llm_api_key"),
)

# 非流式响应也要出 token 事件（D165 的逐字呈现不取决于供应商是否支持流式）。
TOKEN_CHUNK = 16


class RealConfigMissingError(RuntimeError):
    """real 模式缺配置；API 映射 422 并点名缺项（D164）。

    没有运行期错误码：这条路径**根本不启动运行**，所以不该出现在 trace 里
    （Q15 §0.2 的冻结计数也没给新增码留位置）。
    """

    def __init__(self, missing: Sequence[str]) -> None:
        self.missing = list(missing)
        super().__init__(
            "real 模式缺配置：" + "、".join(self.missing)
            + "（用环境变量或 backend/.env.local 提供；沙箱不会静默退回 Mock）"
        )


class RealResponseError(RuntimeError):
    """供应商返回的形状无法当作结构化输出。

    运行期折算成 `node_error(INTERNAL)`（G41）：`INTERNAL` 是现有码里唯一诚实的落点——
    Q15 §3 的冻结计数只放行 `RunRequest.budget` 与新端点，不新开一个 `RESPONSE_UNPARSEABLE`。
    """

    code = RunErrorCode.INTERNAL


def missing_real_config(settings: Settings) -> list[str]:
    """输出：缺失的配置项环境变量名，顺序稳定（`REQUIRED_CONFIG` 的顺序）。"""
    return [env for env, attr in REQUIRED_CONFIG if not str(getattr(settings, attr) or "")]


def require_real_config(settings: Settings) -> None:
    """异常：real 缺任一项时抛 ``RealConfigMissingError``，点名全部缺项（不挤牙膏）。"""
    missing = missing_real_config(settings)
    if missing:
        raise RealConfigMissingError(missing)


class HTTPChatProvider:
    """真实模型调用：把 state 消息发给 OpenAI 兼容端点，拿回结构化动作。"""

    def __init__(
        self,
        *,
        settings: Settings,
        tools: ToolRegistry,
        usage: UsageMeter,
        tool_allowlist: list[str] | None = None,
        budget: RunBudget | None = None,
    ) -> None:
        self._settings = settings
        self._tools = tools
        self._usage = usage
        self._allowlist = list(tool_allowlist or [])
        self._budget = budget
        # D174：在飞的流式响应。取消运行时先关掉它们，再 cancel task——
        # 只 cancel 的话 LangGraph 那层断了，httpx 的连接与服务端的流还挂着。
        self._streams: set[Any] = set()
        self._warned_unpriced = False

    @property
    def usage(self) -> UsageMeter:
        """输出：本次运行的用量表（runner 在终态取它写进 run_end payload）。"""
        return self._usage

    @property
    def open_streams(self) -> int:
        """输出：此刻还挂着的流式响应数（J5 用它证明取消真的把流放下了）。"""
        return len(self._streams)

    def available_tools(self, candidates: list[dict] | None = None) -> list[str]:
        """D75 交集，与 Mock 同一份实现（见 `resolve_available_tools`）。"""
        return resolve_available_tools(candidates, self._tools.names(), self._allowlist)

    async def complete(
        self,
        *,
        messages: list[Any],
        tools: list[dict],
        output_schema: dict | None,
        config: Mapping[str, Any] | None = None,
        ctx: Runtime,
    ) -> ModelOutput:
        """输入：state 消息 + 候选工具 + 输出 schema + **装配期档位**；输出：ModelOutput。

        档位（D170）真的发出去了：`model` 有档位值就用档位值、否则回落到 `Settings.llm_model`，
        `temperature` / `max_tokens` 非 None 才带（不带 ≠ 带 0，供应商默认值不该由我们伪造）。

        异常：``RealResponseError``（返回不是合法 JSON）/ ``BudgetExceededError``（超限当次终止）/
        httpx 的网络与状态码错误原样抛出（不伪装成"模型说这话"）。
        """
        require_real_config(self._settings)
        tier: dict[str, Any] = dict(config or {})
        schema = output_schema if _is_plain_object(output_schema) else REACT_STEP_SCHEMA
        available = self.available_tools(tools)
        native_tools = bool(available)
        payload: dict[str, Any] = {
            "model": tier.get("model") or self._settings.llm_model,
            "messages": self._render(
                messages, schema=schema, available=available, native=native_tools
            ),
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if native_tools:
            payload["tools"] = self._tool_payload(available)
            payload["tool_choice"] = "auto"
        for key, field in (("temperature", "temperature"), ("max_tokens", "max_tokens")):
            if tier.get(field) is not None:
                payload[key] = tier[field]
        price = _price_from_tier(tier)
        self._warn_if_unpriced(price, ctx)

        try:
            text, usage, tool_calls = await self._post(payload, ctx)
        except RealResponseError as exc:
            # 一些 OpenAI 兼容端点不支持 tools；只在明确像参数错误时退回 JSON 协议。
            if not native_tools or not _tools_unsupported(exc):
                raise
            payload.pop("tools", None)
            payload.pop("tool_choice", None)
            payload["messages"] = self._render(
                messages, schema=schema, available=available, native=False
            )
            text, usage, tool_calls = await self._post(payload, ctx)
            native_tools = False
        self._usage.add(
            prompt_tokens=usage.get("prompt_tokens", 0),
            completion_tokens=usage.get("completion_tokens", 0),
            price=price,
        )
        self._usage.check(self._budget)
        return self._to_output(
            text,
            schema=schema,
            available=available,
            tool_calls=tool_calls,
            native=native_tools,
        )

    def _warn_if_unpriced(self, price: PriceTable | None, ctx: Runtime) -> None:
        """D172：配了 `max_cost_usd` 却算不出成本——说一句话，不静默放宽成"永不超支"。"""
        if price is not None or self._warned_unpriced:
            return
        if self._budget is None or self._budget.max_cost_usd is None:
            return
        self._warned_unpriced = True
        ctx.events.publish(
            "log",
            status="warning",
            payload={
                "level": "warning",
                "message": (
                    "配了 max_cost_usd 但这一档没有价表（pack.model_profiles 与 Settings 都没给），"
                    "成本预算本次不生效；max_tokens 预算照常生效"
                ),
            },
        )

    async def aclose(self) -> int:
        """关闭在飞的流式响应（D174）；输出：关掉了几个。

        取消运行不能只 cancel task：LangGraph 那一层断了，httpx 的连接与服务端的流还挂着。
        取消要真的把流断掉，"取消"才不是只改了 run 的状态字段。
        """
        closed = 0
        for stream in list(self._streams):
            try:
                await stream.aclose()
                closed += 1
            except Exception:  # noqa: BLE001 - 断流失败不该把取消流程带崩
                continue
        self._streams.clear()
        return closed

    # ------------------------------------------------------------------ 请求与流式
    def _url(self) -> str:
        base = str(self._settings.llm_base_url).rstrip("/")
        return base if base.endswith("/chat/completions") else f"{base}/chat/completions"

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._settings.llm_api_key}"}

    def _client(self) -> httpx.AsyncClient:
        """输出：本次调用的客户端。

        `trust_env=False` + 显式 `LLM_PROXY`（D171）：环境里的 HTTP_PROXY 不该左右一次模型调用
        ——实测本机注入的代理与 `NO_PROXY=[::1]` 形状会让 httpx 构造阶段就抛
        `InvalidURL: Invalid port`，而代理 URL 自带凭据，进了异常文本就顺着 trace 变成第二个泄漏面。
        真要经代理的人显式配 `LLM_PROXY`，这条路是 opt-in 的。
        """
        kwargs: dict[str, Any] = {
            "timeout": float(self._settings.llm_timeout_s),
            "trust_env": False,
        }
        proxy = str(self._settings.llm_proxy or "").strip()
        if proxy:
            kwargs["proxy"] = proxy
        return httpx.AsyncClient(**kwargs)

    async def _post(
        self, payload: dict[str, Any], ctx: Runtime
    ) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
        """输出：(完整文本, usage, native tool_calls)；异常：非 2xx 时抛 RealResponseError。

        错误体只带状态码与供应商的 message 摘要，**不带请求头**——凭据在头里，
        trace 与运行日志都会原样收下这条消息。
        """
        chunks: list[str] = []
        usage: dict[str, Any] = {}
        calls: dict[int, dict[str, Any]] = {}
        async with self._client() as client:
            async with client.stream(
                "POST", self._url(), json=payload, headers=self._headers()
            ) as response:
                self._streams.add(response)
                try:
                    if response.status_code >= 400:
                        detail = (await response.aread()).decode("utf-8", "replace")[:500]
                        raise RealResponseError(f"模型服务返回 {response.status_code}：{detail}")
                    content_type = response.headers.get("content-type", "")
                    if "event-stream" in content_type:
                        seen: dict[str, Any] | None = None
                        async for line in response.aiter_lines():
                            piece, chunk_usage, deltas = _read_stream_line(line)
                            if piece is not None:
                                chunks.append(piece)
                                self._emit_token(ctx, piece)
                            if chunk_usage:
                                seen = chunk_usage
                            _merge_tool_calls(calls, deltas)
                        if seen:
                            usage = seen
                    else:
                        body = json.loads((await response.aread()).decode("utf-8"))
                        text, raw_calls = _text_of_completion(body)
                        usage = dict(body.get("usage") or {})
                        for index, item in enumerate(raw_calls):
                            calls[index] = item
                        for start in range(0, len(text), TOKEN_CHUNK):
                            piece = text[start : start + TOKEN_CHUNK]
                            chunks.append(piece)
                            self._emit_token(ctx, piece)
                finally:
                    # 飞流表只在该请求活着的时候有它：正常读完要摘掉，
                    # 否则 cancel 时会去关一批早就结束的响应
                    self._streams.discard(response)
        return "".join(chunks), usage, [calls[index] for index in sorted(calls)]

    def _emit_token(self, ctx: Runtime, text: str) -> None:
        """逐条 token 事件（D165）：信封字段与 Mock 同源，不新增事件语义。"""
        context = node_context.current()
        ctx.events.publish(
            "token",
            node_id=context.node_id,
            part_id=context.part_id,
            part_version=context.part_version,
            attempt=context.attempt,
            iteration=context.iteration,
            mock=False,
            payload={"text": text},
        )

    # ------------------------------------------------------------------ 提示与解析
    def _tool_payload(self, available: list[str]) -> list[dict[str, Any]]:
        """输出：OpenAI tools 声明；参数用工具注册表里的 input_schema。"""
        tools: list[dict[str, Any]] = []
        for name in available:
            item = self._tools.get(name)
            if item is None:
                continue
            tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": name,
                        "description": item.description or item.title or name,
                        "parameters": item.input_schema
                        or {"type": "object", "properties": {}},
                    },
                }
            )
        return tools

    def _render(
        self,
        messages: list[Any],
        *,
        schema: dict,
        available: list[str],
        native: bool = False,
    ) -> list[dict]:
        """输出：OpenAI 形状的消息列表。

        有原生工具时不再要求模型用 JSON 描述动作：直接 tool call，最终答复用自然语言。
        没有工具时保留 JSON 协议（规划/汇总/结构化节点需要）。
        """
        hints = self._tools.hints(available)
        hint_text = (
            f"工具参数提示：{json.dumps(hints, ensure_ascii=False, sort_keys=True)}。"
            if hints
            else ""
        )
        if native:
            instruction = (
                "你可以直接调用提供的工具。需要外部信息或执行动作时发起 tool call；"
                "拿到工具结果后继续判断。完成时直接用自然语言给出最终答复，不要再输出 JSON。"
                "不要把工具名当作普通文本输出。"
                f"{hint_text}"
            )
        else:
            instruction = (
                "只输出一个 JSON 对象，符合这个 schema："
                f"{json.dumps(schema, ensure_ascii=False, sort_keys=True)}。"
                f"可选工具：{json.dumps(available, ensure_ascii=False)}。"
                f"{hint_text}"
                "输出里加一个 thought 字段：用 1–2 句中文写清这一步的判断依据或下一步计划，"
                "它会展示在 agent 的执行过程里；thought 不是最终答复。"
                "action=tool 时 tool 必须放在顶层，args 只放参数，不要把工具名当作 args 的键；"
                "只输出一个 JSON 对象，不要追加第二个对象或解释。"
            )
        rendered: list[dict[str, Any]] = [
            {"role": "system", "content": instruction}
        ]
        for item in messages:
            if isinstance(item, dict):
                role = str(item.get("role") or "user")
                content = item.get("content")
                rendered.append(
                    {"role": role, "content": content if isinstance(content, str) else str(content)}
                )
            elif isinstance(item, str):
                rendered.append({"role": "user", "content": item})
            else:
                rendered.append({"role": "user", "content": str(item)})
        return rendered

    def _to_output(
        self,
        text: str,
        *,
        schema: dict,
        available: list[str],
        tool_calls: list[dict[str, Any]] | None = None,
        native: bool = False,
    ) -> ModelOutput:
        """输出：ModelOutput；异常：非 native 且文本不是合法 JSON 时抛 ``RealResponseError``。

        空文本也判错：那通常是被安全策略拦下或截断，静默当成"模型想收口"会把故障洗成结论。
        """
        if tool_calls:
            calls: list[dict[str, Any]] = []
            for item in tool_calls:
                fn = item.get("function") or {}
                name = str(fn.get("name") or "")
                raw = fn.get("arguments")
                args: dict[str, Any] = {}
                if isinstance(raw, str) and raw.strip():
                    try:
                        parsed_args = json.loads(raw)
                        args = parsed_args if isinstance(parsed_args, dict) else {}
                    except json.JSONDecodeError:
                        args = {}
                elif isinstance(raw, dict):
                    args = dict(raw)
                if name:
                    calls.append({"name": name, "args": args, "id": item.get("id")})
            if calls:
                first = calls[0]
                return ModelOutput(
                    structured={
                        "thought": None,
                        "action": "tool",
                        "tool": first["name"],
                        "args": first["args"],
                        "text": None,
                    },
                    tool_calls=calls,
                    text=None,
                )
        if native and text.strip():
            # 兼容不支持原生 tools 的端点：模型仍可能按旧的 JSON 协议回答。
            try:
                parsed = _parse_json_object(text)
            except RealResponseError:
                parsed = {}
            if parsed:
                if schema is REACT_STEP_SCHEMA:
                    return self._react_output(parsed, available=available)
                return ModelOutput(structured=parsed, text=parsed.get("text"))
            return ModelOutput(
                structured={
                    "thought": None,
                    "action": "final",
                    "tool": None,
                    "args": {},
                    "text": text.strip(),
                },
                text=text.strip(),
            )
        parsed = _parse_json_object(text)
        if schema is REACT_STEP_SCHEMA:
            return self._react_output(parsed, available=available)
        return ModelOutput(structured=parsed, text=parsed.get("text"))

    def _react_output(self, parsed: dict[str, Any], *, available: list[str]) -> ModelOutput:
        """react_step 形状：`action=tool` 时补 `tool_calls`，与 Mock 的产出形状一致。"""
        action = parsed.get("action")
        if action == "tool":
            tool = str(parsed.get("tool") or "")
            args = dict(parsed.get("args") or {})
            if not tool:
                # 真实模型偶尔把工具名塞进 args：
                #   {"action":"tool","args":{"tool":"calc"}}
                #   {"action":"tool","args":{"calc":"123*456"}}
                # schema 要求顶层 tool，这里做一次收敛，而不是把它当成“选了空工具”拒掉。
                nested = args.pop("tool", None) or args.pop("name", None)
                tool = str(nested or "")
                if not tool and self is not None:
                    for candidate in available:
                        if candidate not in args:
                            continue
                        tool = candidate
                        value = args.pop(candidate)
                        hints = self._tools.hints([candidate]).get(candidate, {})
                        if isinstance(value, dict):
                            args = dict(value)
                        elif hints:
                            args = {next(iter(hints)): value}
                        else:
                            args = {"value": value}
                        break
            if tool == "calc" and not (args.get("expression") or args.get("expr")):
                for key in ("text", "input"):
                    value = args.get(key)
                    if isinstance(value, str) and value.strip():
                        args["expression"] = args.pop(key)
                        break
            if tool not in available:
                raise RealResponseError(
                    f"模型选了不可用的工具：{tool or '(空)'}；可用：{available}"
                )
            structured = {
                "thought": parsed.get("thought"),
                "action": "tool",
                "tool": tool,
                "args": args,
                "text": parsed.get("text"),
            }
            return ModelOutput(
                structured=structured,
                tool_calls=[{"name": tool, "args": args}],
                text=parsed.get("text"),
            )
        text = _final_text(parsed)
        return ModelOutput(
            structured={
                "thought": parsed.get("thought"),
                "action": "final",
                "tool": None,
                "args": {},
                "text": text,
            },
            text=text,
        )


def _final_text(parsed: dict[str, Any]) -> str:
    """输出：final 动作要展示给用户的文本。

    schema 把 `text` 放在顶层，但真实模型常把长答案塞进 `args`（尤其是
    `{"code": ..., "description": ...}`）。只要顶层没有内容就从 args 里取：
    先取 text/answer/content，再拼 description/summary + code，最后兜底 JSON。
    不这么做，用户会看到“给出最终回答”，而模型生成的代码只躺在 trace 里。
    """
    top = parsed.get("text")
    if isinstance(top, str) and top.strip():
        return top
    args = parsed.get("args")
    if not isinstance(args, dict) or not args:
        return ""
    for key in ("text", "answer", "content"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return value
    parts: list[str] = []
    for key in ("description", "summary"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
            break
    code = args.get("code")
    if isinstance(code, str) and code.strip():
        body = code.strip()
        parts.append(body if body.startswith("```") else f"```\n{body}\n```")
    if parts:
        return "\n\n".join(parts)
    return json.dumps(args, ensure_ascii=False, indent=2)


def _read_stream_line(
    line: str,
) -> tuple[str | None, dict[str, Any] | None, list[dict[str, Any]]]:
    """输出一行 SSE 的 `(增量文本, usage, tool_call 增量)`。"""
    trimmed = line.strip()
    if not trimmed.startswith("data:"):
        return None, None, []
    body = trimmed[len("data:") :].strip()
    if not body or body == "[DONE]":
        return None, None, []
    try:
        chunk = json.loads(body)
    except json.JSONDecodeError:
        return None, None, []
    usage = chunk.get("usage") if isinstance(chunk.get("usage"), dict) else None
    choices = chunk.get("choices") or []
    if not choices:
        return None, usage or {}, []
    delta = choices[0].get("delta") or {}
    piece = delta.get("content")
    tool_deltas = delta.get("tool_calls")
    return (
        piece if isinstance(piece, str) and piece else None,
        usage or {},
        tool_deltas if isinstance(tool_deltas, list) else [],
    )


def _merge_tool_calls(
    accumulator: dict[int, dict[str, Any]], deltas: list[dict[str, Any]]
) -> None:
    """把流式 tool_call 分片按 index 拼起来；name 只取一次，arguments 追加。"""
    for item in deltas:
        if not isinstance(item, dict):
            continue
        index = int(item.get("index") or 0)
        entry = accumulator.setdefault(
            index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
        )
        if item.get("id"):
            entry["id"] = str(item["id"])
        function = item.get("function") or {}
        if function.get("name"):
            entry["function"]["name"] = str(function["name"])
        piece = function.get("arguments")
        if isinstance(piece, str):
            entry["function"]["arguments"] += piece


def _text_of_completion(body: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """输出：非流式响应的首个候选 `(文本, tool_calls)`。"""
    choices = body.get("choices") or []
    if not choices:
        raise RealResponseError("模型响应没有 choices")
    message = choices[0].get("message") or {}
    content = message.get("content")
    text = content if isinstance(content, str) else str(content or "")
    calls = message.get("tool_calls")
    return text, calls if isinstance(calls, list) else []


def _strip_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        first = stripped.find("\n")
        if first >= 0:
            stripped = stripped[first + 1 :]
        if stripped.rstrip().endswith("```"):
            stripped = stripped.rstrip()[:-3]
    return stripped.strip()


def _parse_json_object(text: str) -> dict[str, Any]:
    """输出：模型文本里的第一个 JSON 对象；异常：没有对象或不是对象时 ``RealResponseError``。

    真实模型有时在合法对象后面又写第二段 JSON（先 tool 再 final），或者补一句解释。
    `json.loads` 会因此报 "Extra data"；这里只取第一个完整对象，后续交给动作校验。
    """
    stripped = _strip_fences(text)
    if not stripped:
        raise RealResponseError("模型返回空文本，无法当作结构化输出")
    start = stripped.find("{")
    if start < 0:
        raise RealResponseError("模型返回里没有 JSON 对象")
    try:
        parsed, _ = json.JSONDecoder().raw_decode(stripped[start:])
    except json.JSONDecodeError as exc:
        raise RealResponseError(f"模型返回不是合法 JSON：{exc.msg}（位置 {exc.pos}）") from exc
    if not isinstance(parsed, dict):
        raise RealResponseError(f"模型返回应为对象，实际是 {type(parsed).__name__}")
    return parsed


def _tools_unsupported(exc: RealResponseError) -> bool:
    """端点明确拒绝 tools 参数时，才退回 JSON 协议；其它 4xx/5xx 原样抛出。"""
    message = str(exc).lower()
    return any(code in message for code in ("400", "404", "422")) and "tool" in message


def _is_plain_object(schema: dict | None) -> TypeGuard[dict[str, Any]]:
    """输出：这是"模型要输出 JSON 对象"的 schema？（$ref 之类引用形不算，退回 react_step）"""
    return isinstance(schema, dict) and schema.get("type") == "object"


def _price_from_tier(tier: Mapping[str, Any]) -> PriceTable | None:
    """输出：档位里的价表；两项不齐按**没有价**处理（D172，与 `parts.tiers` 同一判据）。"""
    pin = tier.get("input_usd_per_1k")
    pout = tier.get("output_usd_per_1k")
    if pin is None or pout is None:
        return None
    return PriceTable(float(pin), float(pout))


__all__ = [
    "REQUIRED_CONFIG",
    "HTTPChatProvider",
    "RealConfigMissingError",
    "RealResponseError",
    "missing_real_config",
    "require_real_config",
]
