"""Mock chat / tool provider（Q1 §9、Q6 §3.2/§3.4/§4.4）。

确定性纪律（Z4/Z5 的地基）：
- 随机性只来自 `seed = sha256(scenario_hash:node_id:input_hash:attempt)` 派生的 `random.Random`；
- 不使用 `hash()`、`id()`、时间戳等跨进程不稳定值；`call_id` 用 per-run 计数器；
- Mock 的耗时在**源**就是 None（Q7 D84）：只有 payload 契约声明了 `duration_ms` 的事件才写
  该键且值为 null（Q6 D78 / Q7 D80），node 与 event 层一律透传。

身份分配（D75）：`available = (pack.tools 若 pack 否则 ToolRegistry 全部) ∩ tool_allowlist`。
S5 不带 pack，`tool_allowlist` 由 Runner 从图的 `tool_executor` 节点配置汇总后注入，
因为 `ChatProvider.complete` 的签名里没有图上下文（Q1 §6.4 冻结）。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from typing import Any

from app.contracts.channels import REACT_STEP_SCHEMA
from app.contracts.errors import RunErrorCode
from app.contracts.mocks import MockNodeAction, MockScript
from app.mock.faults import FaultBoard, apply_slow, model_output_for, tool_result_for
from app.mock.generate import MockMissingError, generate, rng_for
from app.parts.policies.limits import budget_value
from app.parts.providers.chat import ModelOutput, resolve_available_tools
from app.parts.providers.tools import ToolResult
from app.parts.runtime import Runtime
from app.parts.tools_registry import (
    ToolRegistry,
    reset_run_workspace,
    set_run_workspace,
)
from app.runtime import node_context

DEFAULT_MAX_TOOL_CALLS = 8
BUDGET_TOOL_CALLS = "budget.tool_calls"


def _warn(ctx: Runtime, message: str) -> None:
    """降级类故障要留痕：不能只在 state 里悄悄体现（Q9 D102）。"""
    ctx.events.publish("log", status="warning", payload={"level": "warning", "message": message})


class MockBudget:
    """一次运行的 Mock 工具调用计数（S7 后由 `budget` 通道权威化）。"""

    def __init__(self, *, max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS) -> None:
        self.max_tool_calls = max_tool_calls
        self.tool_calls_used = 0
        self.call_seq = 0

    def next_call_id(self) -> str:
        """输出：确定性 call id（per-run 递增，不用 hash/uuid）。"""
        self.call_seq += 1
        return f"call_{self.call_seq:08d}"

    def can_call_tool(self, used: int | None = None) -> bool:
        """判断是否还能选工具（上限来自 `RunLimits.max_tool_calls`）。"""
        return (self.tool_calls_used if used is None else used) < self.max_tool_calls

    def record_tool_call(self) -> None:
        """记一次工具调用。"""
        self.tool_calls_used += 1


class MockChatProvider:
    """确定性模型输出：注入故障 > 脚本 > react_step 策略 > 按 schema 生成。"""

    def __init__(
        self,
        *,
        scenario_hash: str,
        input_hash: str,
        tools: ToolRegistry,
        budget: MockBudget,
        tool_allowlist: list[str] | None = None,
        mock_script: MockScript | None = None,
        faults: FaultBoard | None = None,
    ) -> None:
        self._scenario_hash = scenario_hash
        self._input_hash = input_hash
        self._tools = tools
        self._budget = budget
        self._allowlist = [name for name in (tool_allowlist or [])]
        self._script = mock_script or MockScript()
        self._faults = faults

    def available_tools(self, candidates: list[dict[str, Any]] | None = None) -> list[str]:
        """D75 的交集：候选工具（来自零件传入或 ToolRegistry）∩ allowlist ∩ 已注册。

        口径在 `resolve_available_tools`（一份实现），real provider 走同一条规则，
        免得"这次能选哪些工具"在两种模式下长出不一致的答案。
        """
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
        """输出：ModelOutput；异常：无法生成样例时抛 ``MockMissingError``（绝不静默调真实模型）。

        `config`（D170 的档位）在这里**刻意不使用**：Mock 不产生 token 账单、也不受温度影响，
        用它反而会把"这是 Mock"这件事演成"档位生效了"的假象。参数收下是为了与
        `ChatProvider` 协议同形，real/mock 走同一条零件代码路径。
        """
        del config
        context = node_context.current()
        available = self.available_tools(tools)

        hit = self._faults.match(context.node_id) if self._faults else None
        if hit is not None and hit.is_delay:
            # D167：slow 只让这一次晚一点，产出仍按脚本/策略正常给——注入的是节奏不是结果
            await apply_slow(hit, ctx)
        elif hit is not None:
            # raise / timeout 直接抛，交给 wrap_node 的 error_policy 与 RetryPolicy（D102）
            output = model_output_for(hit)
            _warn(ctx, f"注入 {hit.mode} 生效：{hit.spec.target} 第 {hit.call_index} 次调用")
            return output

        scripted = self._script.nodes.get(context.node_id)
        if scripted is not None:
            output = self._from_script(scripted, available=available)
            self._emit(ctx, source="scripted", node_id=context.node_id, seed="script")
            return output

        schema = output_schema or REACT_STEP_SCHEMA
        if _is_react_step(schema):
            return self._react_step(ctx, available=available, context_node=context.node_id)

        rng = self._rng(node_id=context.node_id, attempt=context.attempt)
        sample = generate(schema, rng)
        self._emit(ctx, source="generated", node_id=context.node_id, seed="schema")
        return ModelOutput(
            structured=sample if isinstance(sample, dict) else {"value": sample},
            text=sample.get("text") if isinstance(sample, dict) else None,
        )

    async def aclose(self) -> int:
        """Mock 没有外部流可关（D174 协议位）；输出：0。

        留着这个方法是为了让 `Runner.cancel` 不写 `if real`——取消的编排在两种模式里同一条路。
        """
        return 0

    def _tool_calls_used(self, ctx: Runtime) -> int:
        """D94：`budget.tool_calls` 由循环权威写入，但 `complete` 签名冻结拿不到 state，
        所以经 `Runtime.state_snapshot` 只读视图取；取不到时退回 provider 自有计数。"""
        snapshot = getattr(ctx, "state_snapshot", None)
        if not snapshot:
            return self._budget.tool_calls_used
        return max(self._budget.tool_calls_used, budget_value(snapshot, BUDGET_TOOL_CALLS))

    def _react_step(
        self, ctx: Runtime, *, available: list[str], context_node: str
    ) -> ModelOutput:
        """有可用工具且未超上限 → 调第一个工具；否则收口（Q3 §3.1 / Q8 D94）。"""
        used = self._tool_calls_used(ctx)
        # 把“第几次工具调用”拌进 seed：同一次 run 里连续循环不会每次都拿到同一个 9+12。
        rng = self._rng(
            node_id=context_node,
            attempt=node_context.current().attempt + used,
        )
        if available and self._budget.can_call_tool(used):
            tool = available[0]
            if tool == "calc":
                args = {"expression": f"{rng.randint(1, 20)} + {rng.randint(1, 20)}"}
            else:
                args = {"query": generate(_query_schema(), rng)}
            self._emit(ctx, source="generated", node_id=context_node, seed="react_step")
            return ModelOutput(
                structured={
                    "thought": f"可用工具 {available}，先调用 {tool} 获取观察结果。",
                    "action": "tool",
                    "tool": tool,
                    "args": args,
                    "text": None,
                },
                tool_calls=[{"name": tool, "args": args}],
            )
        text = generate({"type": "string", "maxLength": 10}, rng)
        self._emit(ctx, source="generated", node_id=context_node, seed="react_step_final")
        return ModelOutput(
            structured={
                "thought": "没有更多可用工具或已达到调用上限，收口给出最终回答。",
                "action": "final",
                "tool": None,
                "args": {},
                "text": text,
            },
            text=text,
        )

    def _from_script(self, action: MockNodeAction, *, available: list[str]) -> ModelOutput:
        if action.action in ("final", "text"):
            text = action.text or ("done" if action.action == "final" else "")
            return ModelOutput(
                structured={
                    "thought": "按 Mock 脚本收口。",
                    "action": "final",
                    "tool": None,
                    "args": {},
                    "text": text,
                },
                text=text,
            )
        tool = action.tool or (available[0] if available else None)
        if tool is None:
            raise MockMissingError("mock_script 指定 action=tool，但当前没有可用工具")
        args = dict(action.args or {})
        return ModelOutput(
            structured={
                "thought": f"按 Mock 脚本调用 {tool}。",
                "action": "tool",
                "tool": tool,
                "args": args,
                "text": None,
            },
            tool_calls=[{"name": tool, "args": args}],
        )

    def _rng(self, *, node_id: str, attempt: int) -> Any:
        return rng_for(
            scenario_hash=self._scenario_hash,
            node_id=node_id,
            input_hash=self._input_hash,
            attempt=attempt,
        )

    def _emit(self, ctx: Runtime, *, source: str, node_id: str, seed: str) -> None:
        context = node_context.current()
        ctx.events.publish(
            "mock_generated",
            node_id=context.node_id,
            part_id=context.part_id,
            part_version=context.part_version,
            attempt=context.attempt,
            mock=True,
            status=source,
            payload={
                "source": source,
                "node_id": node_id,
                "seed": f"{self._scenario_hash[:12]}:{seed}",
            },
        )


class FixtureToolProvider:
    """Mock 工具执行：allowlist 为空 = 拒绝全部；未注册 = TOOL_NOT_IMPLEMENTED。"""

    def __init__(
        self,
        *,
        tools: ToolRegistry,
        budget: MockBudget,
        mode: str = "mock",
        faults: FaultBoard | None = None,
    ) -> None:
        self._tools = tools
        self._budget = budget
        self._mode = mode
        self._faults = faults

    async def execute(
        self,
        *,
        tool: str,
        args: dict,
        allowlist: set[str],
        timeout_s: int,
        ctx: Runtime,
    ) -> ToolResult:
        """输出：ToolResult（错误进结果，不抛异常，由 error_policy 决定后续）。"""
        context = node_context.current()
        call_id = self._budget.next_call_id()
        mock_flag = self._mode == "mock"
        ctx.events.publish(
            "tool_call",
            node_id=context.node_id,
            part_id=context.part_id,
            part_version=context.part_version,
            attempt=context.attempt,
            mock=mock_flag,
            payload={"call_id": call_id, "tool": tool, "args": dict(args)},
        )

        result = await self._run(tool, args, allowlist, timeout_s=timeout_s, ctx=ctx)
        if result.ok:
            self._budget.record_tool_call()

        ctx.events.publish(
            "tool_result",
            node_id=context.node_id,
            part_id=context.part_id,
            part_version=context.part_version,
            attempt=context.attempt,
            mock=mock_flag,
            status="ok" if result.ok else "error",
            payload={
                "call_id": call_id,
                "tool": tool,
                "ok": result.ok,
                "result": result.result,
                "error": result.error,
                "duration_ms": result.duration_ms,
            },
        )
        return result

    async def _run(
        self,
        tool: str,
        args: dict[str, Any],
        allowlist: set[str],
        *,
        timeout_s: int,
        ctx: Runtime,
    ) -> ToolResult:
        if not allowlist:
            return ToolResult(
                ok=False,
                error=f"{RunErrorCode.TOOL_DENIED.value}：tool_allowlist 为空，拒绝全部工具",
                extra={"code": RunErrorCode.TOOL_DENIED.value},
            )
        if tool not in allowlist:
            return ToolResult(
                ok=False,
                error=f"{RunErrorCode.TOOL_DENIED.value}：工具不在 allowlist：{tool}",
                extra={"code": RunErrorCode.TOOL_DENIED.value},
            )
        if not self._tools.has(tool):
            return ToolResult(
                ok=False,
                error=f"{RunErrorCode.TOOL_NOT_IMPLEMENTED.value}：工具未注册：{tool}",
                extra={"code": RunErrorCode.TOOL_NOT_IMPLEMENTED.value},
            )
        # D102：allowlist 与注册检查之后才是"真的调用工具"，注入故障发生在这一刻
        hit = self._faults.match(tool) if self._faults else None
        if hit is not None and hit.is_delay:
            # D167：slow 对工具同样只是"晚一点"，真调用照常发生、结果照常返回
            await apply_slow(hit, ctx)
        elif hit is not None:
            return tool_result_for(hit)
        started = time.perf_counter()
        run_root = ctx.settings.workspace_dir.resolve() / "runs" / ctx.run_id
        token = set_run_workspace(run_root)
        try:
            try:
                payload = await asyncio.wait_for(
                    self._tools.execute(tool, dict(args)), timeout=timeout_s
                )
            except TimeoutError:
                return ToolResult(
                    ok=False,
                    error=f"{RunErrorCode.NODE_TIMEOUT.value}：工具超时 {timeout_s}s：{tool}",
                    extra={"code": RunErrorCode.NODE_TIMEOUT.value},
                )
            except Exception as exc:  # 工具失败必须可见
                return ToolResult(
                    ok=False,
                    error=f"{type(exc).__name__}: {exc}",
                    extra={"code": RunErrorCode.INTERNAL.value},
                )
            # D84：Mock 的耗时在源就是 None（node/event 层只透传）；real 才测墙钟（Q15 D163）
            return ToolResult(ok=True, result=payload, duration_ms=self._duration_ms(started))
        finally:
            reset_run_workspace(token)

    def _duration_ms(self, started: float) -> int | None:
        """输出：真实模式的墙钟毫秒；Mock 一律 None——Mock 的时间是推导出来的，不是量出来的。"""
        if self._mode == "mock":
            return None
        return int((time.perf_counter() - started) * 1000)


def _query_schema() -> dict[str, Any]:
    return {"type": "string", "maxLength": 8}


def _is_react_step(schema: dict[str, Any]) -> bool:
    properties = schema.get("properties") or {}
    return schema.get("required") == ["action"] and "action" in properties
