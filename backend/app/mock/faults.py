"""故障注入的运行期实现（Q9 D102）。

Q1 §5.7 早就声明了 `MockScript.faults`，但直到 S7 都没有任何运行期代码读它
（`grep faults app/` 只命中 contracts）——所以重试/超时/降级这一族行为从未被真实
运行验证过。这一模块把它接上：

- **命中规则**：`target`（节点 id 或工具名）+ `at_call`（1-based 第几次调用该目标）；
  同目标多条故障按列表顺序取第一条 `at_call` 相符的；
- **七种 mode 全部生效**（Q15 D167）：`raise / timeout / empty / malformed / partial` 改产出，
  `slow` 在事件之间插入延迟（复用 pacing，不测真实耗时），`resume` 在**唤醒那一次**注入错误，
  让审批之后的重试/降级路径被真实走到；
- **只在 mode=mock 生效**：real 模式忽略全部故障并出 warning（Q1 §10.5）；
- **不睡墙钟**：`timeout` 走超时异常分支，而不是 `sleep(timeout_s)`（Mock 无墙钟，D84）。

故障优先于 `mock_script.nodes` 脚本与 schema 生成：注入的就是"这次调用要出事"。
`slow` 是例外——它不出事，只让这次调用**晚一点**，provider 拿到命中后仍走正常产出。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.contracts.errors import RunErrorCode
from app.contracts.mocks import FaultSpec, MockScript
from app.parts.providers.chat import ModelOutput
from app.parts.providers.tools import ToolResult
from app.runtime import node_context

ACTIVE_MODES: tuple[str, ...] = ("raise", "timeout", "empty", "malformed", "partial")
# D167：这两个从"S14 前不生效"变成真实现——slow 不改产出，resume 不在调用时改
DELAY_MODES: tuple[str, ...] = ("slow",)
RESUME_MODES: tuple[str, ...] = ("resume",)


class FaultInjectedError(RuntimeError):
    """注入的失败（`mode=raise`）；交给 `error_policy` 与 `RetryPolicy` 真实重试。"""

    code = RunErrorCode.MOCK_MISSING


class FaultTimeoutError(TimeoutError):
    """注入的超时（`mode=timeout`）：只走超时分支，不消耗真实时间。"""

    code = RunErrorCode.NODE_TIMEOUT


@dataclass(frozen=True)
class FaultHit:
    """一次命中的故障 + 该目标的调用序号 + 循环取用的 answer。"""

    spec: FaultSpec
    call_index: int
    answer: Any = None

    @property
    def mode(self) -> str:
        return str(self.spec.mode)

    @property
    def is_delay(self) -> bool:
        """输出：这条命中只是"晚一点"（mode=slow），不改产出。"""
        return self.spec.mode in DELAY_MODES

    @property
    def delay_ms(self) -> int:
        """输出：slow 的延迟毫秒；其它 mode 给 0（调用方按 0 处理就是不处理）。"""
        return int(self.spec.delay_ms or 0) if self.is_delay else 0

    def message(self, prefix: str) -> str:
        detail = self.spec.error or f"mode={self.spec.mode}"
        return f"{prefix}（target={self.spec.target} at_call={self.call_index}）：{detail}"


class FaultBoard:
    """一次运行的故障面板：provider 在产出前查它，runner 在唤醒时武装它。"""

    def __init__(self, script: MockScript | None, *, mock: bool = True) -> None:
        self.mock = mock
        self._by_target: dict[str, list[FaultSpec]] = {}
        self._calls: dict[str, int] = {}
        self._resume_calls: dict[str, int] = {}
        self._armed: dict[str, FaultHit] = {}
        self._notices: list[str] = []
        for spec in list(script.faults) if script else []:
            self._by_target.setdefault(spec.target, []).append(spec)
        if not mock and self._by_target:
            self._notices.append(
                f"real 模式忽略注入故障（Q1 §10.5）：{', '.join(sorted(self._by_target))}"
            )

    @property
    def targets(self) -> list[str]:
        """输出：已登记故障的目标名（测试与诊断用）。"""
        return sorted(self._by_target)

    def add_notice(self, message: str) -> None:
        """登记一条要在运行 trace 里说的话（如"Mock 模式忽略了 run 预算"）。"""
        self._notices.append(message)

    def take_notices(self) -> list[str]:
        """输出：待上报的 warning 文案并清空（provider 在首次调用时发一条 log 事件）。"""
        notices, self._notices = self._notices, []
        return notices

    def match(self, *targets: str | None) -> FaultHit | None:
        """按第一个登记过故障的 target 记一次调用并判定命中。

        `mode=resume` 不在这里命中：它属于"唤醒那一次"，由 `arm_resume` 走（D167）。
        """
        key = next((item for item in targets if item and item in self._by_target), None)
        if key is None:
            return None
        calls = self._calls.get(key, 0) + 1
        self._calls[key] = calls
        if not self.mock:
            return None
        for spec in self._by_target[key]:
            if spec.mode in RESUME_MODES or spec.at_call != calls:
                continue
            return FaultHit(spec=spec, call_index=calls, answer=_answer_at(spec, calls))
        return None

    def arm_resume(self, node_id: str) -> FaultHit | None:
        """武装"这次唤醒要出事"：输出命中的 resume 故障（第 N 次唤醒对应 `at_call=N`）。

        计数**独立于调用次数**（`_resume_calls`）：`at_call` 在这里说的是"第几次唤醒"，
        与同一个目标被模型/工具调用过多少次无关——共用一个计数会让人写不出"第二次审批才炸"。

        异常注入点不在这里，在节点执行的那一刻（`raise_armed`）——只有这样注入的失败才走
        既有的 `error_policy` 与 `RetryPolicy`，"注入→真实重试"才是真的（Q9 D102 的老口径）。
        """
        if not self.mock:
            return None
        calls = self._resume_calls.get(node_id, 0) + 1
        self._resume_calls[node_id] = calls
        for spec in self._by_target.get(node_id, []):
            if spec.mode not in RESUME_MODES or spec.at_call != calls:
                continue
            hit = FaultHit(spec=spec, call_index=calls, answer=_answer_at(spec, calls))
            self._armed[node_id] = hit
            return hit
        return None

    def take_armed(self, node_id: str) -> FaultHit | None:
        """输出并清掉该节点待注入的那一次（一次性，不会连着炸两次）。"""
        return self._armed.pop(node_id, None)

    def raise_armed(self, node_id: str) -> None:
        """该节点被 `mode=resume` 武装过时抛 ``FaultInjectedError``；否则什么都不做。

        异常在**节点执行的那一刻**抛出（而不是 runner 里），注入的失败因此与真实失败
        走同一条 `error_policy` / `RetryPolicy` 路径——这是 Q9 D102 立"注入要能触发真重试"
        时的老口径，包装器不需要认识故障板的具体形状。
        """
        hit = self.take_armed(node_id)
        if hit is not None:
            raise FaultInjectedError(hit.message("注入 resume"))


def _answer_at(spec: FaultSpec, call_index: int) -> Any:
    """`partial` 的 answers 按调用序号循环取用。"""
    answers = spec.answers or []
    if not answers:
        return None
    return answers[(call_index - 1) % len(answers)]


async def apply_slow(hit: FaultHit, ctx: Any) -> None:
    """`slow`：让这次调用**晚一点**（D167，Q16 D178 收口为"只推事件时钟"），不改产出。

    D178 去掉了原先的 `asyncio.sleep`：Mock 的纪律是**不测也不睡墙钟**（D84），
    真睡会把测试拖慢、还让"Mock 没有真实计时"这句话自己打自己。延迟感落在两个地方：
    - 推进冻结时钟 → trace 里相邻事件的 `ts` 间隔真的变宽（回放/时间线看得见）；
    - live 呈现的节奏由前端的 `pacing_ms` 渲染间隔负责，那才是"看起来慢"的正确落点。
    注入这件事本身进 trace 留痕，不静默（D102）。
    """
    delay_ms = hit.delay_ms
    if delay_ms <= 0:
        return
    ctx.clock.tick(delay_ms)
    context = node_context.current()
    ctx.events.publish(
        "log",
        node_id=context.node_id,
        part_id=context.part_id,
        part_version=context.part_version,
        attempt=context.attempt,
        status="warning",
        payload={
            "level": "warning",
            "message": (
                f"注入 slow 生效：{hit.spec.target} 第 {hit.call_index} 次调用把事件时钟推进 "
                f"{delay_ms}ms（不睡墙钟、耗时仍不报）"
            ),
        },
    )


def model_output_for(hit: FaultHit) -> ModelOutput:
    """输出：`empty / malformed / partial` 三种降级输出；异常：`raise / timeout` 抛注入异常。"""
    spec = hit.spec
    if spec.mode == "raise":
        raise FaultInjectedError(hit.message("注入故障"))
    if spec.mode == "timeout":
        raise FaultTimeoutError(hit.message("注入超时"))
    if spec.mode == "empty":
        return ModelOutput(structured={}, text=None)
    if spec.mode == "malformed":
        return ModelOutput(structured={"action": "not_a_valid_action"}, text=None)
    answer = hit.answer
    if isinstance(answer, dict):
        return ModelOutput(
            structured=answer,
            text=str(answer.get("text")) if answer.get("text") is not None else None,
        )
    text = "" if answer is None else str(answer)
    return ModelOutput(
        structured={"action": "final", "tool": None, "args": {}, "text": text}, text=text
    )


def tool_result_for(hit: FaultHit) -> ToolResult:
    """输出：工具侧的降级结果（provider 契约是"错误进结果，不抛异常"）。"""
    spec = hit.spec
    if spec.mode in ("raise", "timeout"):
        code = (
            RunErrorCode.MOCK_MISSING if spec.mode == "raise" else RunErrorCode.NODE_TIMEOUT
        )
        return ToolResult(
            ok=False, error=hit.message(f"注入{spec.mode}"), extra={"code": code.value}
        )
    if spec.mode == "empty":
        return ToolResult(ok=True, result=None)
    if spec.mode == "malformed":
        return ToolResult(ok=True, result={"unexpected": ["shape"]})
    return ToolResult(ok=True, result=hit.answer)


__all__ = [
    "ACTIVE_MODES",
    "DELAY_MODES",
    "RESUME_MODES",
    "FaultBoard",
    "FaultHit",
    "FaultInjectedError",
    "FaultTimeoutError",
    "apply_slow",
    "model_output_for",
    "tool_result_for",
]
