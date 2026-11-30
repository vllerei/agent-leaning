"""StateGraph 组装与节点包装器（Q1 §7.11 / Q6 §4.8 / Q7 §3.1-§3.2）。

`wrap_node` 负责：事件发射、超时、`error_policy` 与 `RetryPolicy`、`state_delta`、
`attempt` 递增。**不做 run reset**——`scope=run` 通道由 `Runner.start` 统一重置一次（D36）。

S6 起支持两类非静态边：
- **条件边**（`router` + `routes`）：装配成 `add_conditional_edges`，路由函数包一层
  `route_decision` 事件（router/label/reason/alternatives）；`routes` 与 router labels
  不齐在**装配期**就 `AssembleError`（Q7 §3.1，D48 的后端权威校验仍属 S8）。
- **循环边**（`target` + `loop`）：计数递增写在 source 节点的返回里（LangGraph 的边函数
  不能写 state），`state_delta.changes.budget.writer = "compiler:loop"`；达到
  `max_iterations` 改走该 source 的非循环出边，没有可收口目标则 `node_error` + 运行失败，
  绝不静默死循环（Q7 §3.2 / D87）。

preview 与脱敏（Q1 §5.5 / Q2 D28）：只有 `public=true` 的通道能进预览与 `state_delta`；
单字段超过 `PREVIEW_LIMIT_BYTES` 时截断并置 `truncated`。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable, Hashable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, cast

from langgraph.errors import GraphInterrupt

from app.compiler.state_schema import StateSchemaBuild
from app.compiler.validate.l2_edges import edge_shape_issues
from app.contracts.channels import IMPLICIT_PRODUCERS
from app.contracts.errors import RunErrorCode
from app.contracts.events import PREVIEW_LIMIT_BYTES
from app.contracts.graph_document import EdgeSpec, GraphDocument, NodeInstance, RunLimits
from app.contracts.parts import NodeFn, NodeSpec, RouterSpec
from app.parts.policies.errors import apply_error_policy
from app.parts.policies.limits import (
    LoopLimitExceeded,
    StepLimitExceeded,
    budget_value,
    bump_counter,
    split_counter,
)
from app.parts.registry import Registry
from app.parts.runtime import Runtime
from app.runtime import node_context

logger = logging.getLogger("app.compiler.assembler")

START = "__start__"
END = "__end__"
LOOP_KEY = "__loop__"
BOUNDARY_KEY = "__boundary__"

NodeCallable = Callable[[dict[str, Any], Any], Any]
PathCallable = Callable[[dict[str, Any]], str]


class AssembleError(RuntimeError):
    """图无法组装（零件缺失、边形状不合法、缺入口、routes 与 labels 不齐等）。"""


class RunFailedError(RuntimeError):
    """节点在 `error_policy=raise` 下失败（或重试用尽），整次运行失败。"""

    def __init__(self, node_id: str, exc: BaseException) -> None:
        super().__init__(f"节点 {node_id} 失败：{type(exc).__name__}: {exc}")
        self.node_id = node_id
        self.cause = exc


class _Steps:
    """per-run 步数计数（Q1 §8.8 max_steps 的执行点）。"""

    def __init__(self, limits: RunLimits) -> None:
        self.limits = limits
        self.total = 0

    def tick(self) -> None:
        """自增一步；异常：超 `max_steps` 抛 ``StepLimitExceeded``。"""
        self.total += 1
        if self.total > self.limits.max_steps:
            raise StepLimitExceeded(self.limits.max_steps)


def preview_value(value: Any) -> tuple[Any, bool]:
    """输出：`(可发预览值, 是否截断)`；超过 2KB 降为截断字符串。"""
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        text = str(value)
    if len(text.encode("utf-8")) <= PREVIEW_LIMIT_BYTES:
        return value, False
    return text[:PREVIEW_LIMIT_BYTES] + "…[截断]", True


def _previews(values: Mapping[str, Any], public: set[str]) -> dict[str, Any]:
    return {
        channel: preview_value(value)[0]
        for channel, value in values.items()
        if channel in public
    }


def _delta_changes(
    update: Mapping[str, Any], before: Mapping[str, Any], node_id: str, public: set[str]
) -> tuple[dict[str, Any], bool]:
    changes: dict[str, Any] = {}
    truncated_any = False
    for channel, value in update.items():
        if channel not in public:
            continue
        after, truncated = preview_value(value)
        previous, previous_truncated = preview_value(before.get(channel))
        changes[channel] = {"before": previous, "after": after, "writer": node_id}
        truncated_any = truncated_any or truncated or previous_truncated
    return changes, truncated_any


def resolve_specs(doc: GraphDocument, registry: Registry) -> dict[str, NodeSpec]:
    """输出：`node_id -> NodeSpec`；异常：零件缺失抛 ``AssembleError``。"""
    resolved: dict[str, NodeSpec] = {}
    for instance in doc.nodes:
        try:
            resolved[instance.id] = registry.node(instance.part, instance.version)
        except LookupError as exc:
            raise AssembleError(
                f"零件未注册：{instance.part}@{instance.version}（节点 {instance.id}）"
            ) from exc
    return resolved


@dataclass(frozen=True)
class RouterEdge:
    """一条条件边：`routes` 的 key 在装配期校验为恰好覆盖 router 的 labels。"""

    edge_id: str
    source: str
    router_id: str
    routes: dict[str, str]


@dataclass(frozen=True)
class LoopEdge:
    """一条循环边：`counter` 指向 `budget.<key>`，边界在 `max_iterations`。"""

    edge_id: str
    source: str
    target: str
    counter: str
    max_iterations: int


@dataclass(frozen=True)
class GraphShape:
    """图的可装配形状（Q7 §3.1/§3.2）。"""

    entry: str
    static: list[tuple[str, str]]
    terminals: list[str]
    routers: dict[str, RouterEdge] = field(default_factory=dict)
    loops: dict[str, LoopEdge] = field(default_factory=dict)
    fallbacks: dict[str, list[str]] = field(default_factory=dict)

    @property
    def routed(self) -> set[str]:
        """输出：出边由路由/循环函数决定的节点（这些节点的静态边不能再单独装）。"""
        return set(self.routers) | set(self.loops)


def graph_shape(doc: GraphDocument, registry: Registry) -> GraphShape:
    """输出：``GraphShape``；异常：形状不合法抛 ``AssembleError``。

    形状规则只有一处定义：`compiler.validate.l2_edges.edge_shape_issues`（Q8 D95）。
    """
    entries = [edge.target for edge in doc.edges if edge.source == START and edge.target]
    if len(entries) != 1:
        raise AssembleError("__start__ 必须恰好有一条出边（S5/S6 只支持单入口）")

    issues = edge_shape_issues(doc, registry)
    if issues:
        raise AssembleError("；".join(f"{item.code}：{item.message}" for item in issues))

    static: list[tuple[str, str]] = []
    terminals: list[str] = []
    routers: dict[str, RouterEdge] = {}
    loops: dict[str, LoopEdge] = {}
    others: dict[str, list[str]] = {}

    for edge in doc.edges:
        if edge.source == START:
            continue
        if edge.router or edge.routes:
            _add_router(edge, routers, others)
            continue
        if edge.loop:
            _add_loop(edge, loops, others)
            continue
        if not edge.target:
            raise AssembleError(f"边 {edge.id} 没有 target")
        if edge.target == END:
            terminals.append(edge.source)
        else:
            static.append((edge.source, edge.target))
        others.setdefault(edge.source, []).append(edge.target)

    if not terminals:
        raise AssembleError("没有指向 __end__ 的边，运行无法收口")

    return GraphShape(
        entry=str(entries[0]),
        static=static,
        terminals=terminals,
        routers=routers,
        loops=loops,
        fallbacks={
            source: sorted({item for item in others.get(source, []) if item != loop.target})
            for source, loop in loops.items()
        },
    )


def _add_router(
    edge: EdgeSpec, routers: dict[str, RouterEdge], others: dict[str, list[str]]
) -> None:
    """收集一条条件边（合法性已由 ``edge_shape_issues`` 把关）。"""
    routes = dict(edge.routes or {})
    routers[edge.source] = RouterEdge(
        edge_id=edge.id, source=edge.source, router_id=str(edge.router), routes=routes
    )
    others.setdefault(edge.source, []).extend(routes.values())


def _add_loop(edge: EdgeSpec, loops: dict[str, LoopEdge], others: dict[str, list[str]]) -> None:
    """收集一条循环边；异常：同节点多条循环边或 target 不是回环节点时抛 ``AssembleError``。"""
    if edge.source in loops:
        raise AssembleError(f"节点 {edge.source} 有多条循环边，S6/S7 只支持每节点一个环")
    if not edge.target or edge.target == END:
        raise AssembleError(f"循环边 {edge.id} 的 target 必须是回环节点")
    loop = edge.loop
    assert loop is not None
    try:
        split_counter(loop.counter)
    except ValueError as exc:
        raise AssembleError(f"循环边 {edge.id}：{exc}") from exc
    loops[edge.source] = LoopEdge(
        edge_id=edge.id,
        source=edge.source,
        target=edge.target,
        counter=loop.counter,
        max_iterations=loop.max_iterations,
    )
    others.setdefault(edge.source, []).append(edge.target)


def wrap_node(
    instance: NodeInstance,
    spec: NodeSpec,
    fn: NodeFn,
    runtime: Runtime,
    doc: GraphDocument,
    steps: _Steps,
    *,
    loops_in: list[LoopEdge] | None = None,
    iterations: dict[str, int] | None = None,
    pacing_ms: int = 0,
) -> NodeCallable:
    """把零件工厂产物包成带事件/超时/错误策略/重试的 LangGraph 节点函数。"""
    public = {name for name, channel in doc.state.channels.items() if channel.public}
    node_id = instance.id
    override = doc.reliability.node_overrides.get(node_id)
    retry = (override.retry if override and override.retry else None) or doc.reliability.retry
    timeout_s = (
        override.timeout_s
        if override and override.timeout_s is not None
        else doc.limits.node_timeout_s
    )
    max_attempts = retry.max_attempts if retry else spec.retry_policy.max_attempts
    backoff_ms = retry.backoff_ms if retry else spec.retry_policy.backoff_ms
    seen = iterations if iterations is not None else {}
    loops_in = loops_in if loops_in is not None else []

    def count_entries(
        update: dict[str, Any], state: Mapping[str, Any], index: int
    ) -> dict[str, Any]:
        """D91：本节点是循环目标时，把「已成功走环的次数」记在自己名下。

        traversals = 执行序号 − 1（首次进入不是走环进来的，所以不写）；被边界拦下的那次
        不会进入本节点，因此 `budget` 永远不会超过 `max_iterations`。边函数不能写 state，
        只有节点返回能进 reducer。
        """
        for item in loops_in:
            if index > 1:
                update = _record_traversals(item, state, update, index - 1, runtime, public)
        return update

    loop_channels = {split_counter(item.counter)[0] for item in loops_in}

    def node_visible(update: Mapping[str, Any]) -> dict[str, Any]:
        """节点自己的写入：循环通道由 `compiler:loop` 记账，这里再记一次就成了双写。"""
        return {name: value for name, value in update.items() if name not in loop_channels}

    async def node_fn(state: dict[str, Any], config: Any = None) -> dict[str, Any]:
        steps.tick()
        if pacing_ms:
            await asyncio.sleep(pacing_ms / 1000)
        iteration = int(seen.get(node_id, 0)) + 1
        seen[node_id] = iteration
        # D94：只读视图，供拿不到 state 的 provider 接口（ChatProvider.complete 签名冻结）读 budget
        runtime.state_snapshot = MappingProxyType(dict(state))
        last_error: BaseException | None = None

        for attempt in range(1, max_attempts + 1):
            with node_context.use(
                node_id,
                spec.id,
                spec.version,
                attempt=attempt,
                iteration=iteration,
                revision_round=1,
            ):
                started = time.perf_counter()
                runtime.events.publish(
                    "node_start",
                    node_id=node_id,
                    part_id=spec.id,
                    part_version=spec.version,
                    attempt=attempt,
                    iteration=iteration,
                    status="running",
                    payload={
                        "inputs": _previews(
                            {channel: state.get(channel) for channel in spec.inputs}, public
                        )
                    },
                )
                if runtime.node_hook is not None:
                    await runtime.node_hook("node_start", node_id, "running")
                try:
                    # D167：这次唤醒被 `mode=resume` 武装过就在这里炸，注入因此走真实重试/降级
                    if runtime.faults is not None:
                        runtime.faults.raise_armed(node_id)
                    update = count_entries(
                        dict(await asyncio.wait_for(fn(state, config), timeout=timeout_s)),
                        state,
                        iteration,
                    )
                except GraphInterrupt:
                    # S12：interrupt() 靠抛 GraphInterrupt 暂停整张图，
                    # 它不是节点失败——不能被 error_policy 折算，也不能触发重试。
                    raise
                except StepLimitExceeded:
                    raise
                except Exception as exc:  # noqa: BLE001 - 交给 error_policy 分派，不吞异常
                    last_error = exc
                    outcome = apply_error_policy(spec.error_policy, node_id=node_id, exc=exc)
                    runtime.events.publish(
                        "node_error",
                        node_id=node_id,
                        part_id=spec.id,
                        part_version=spec.version,
                        attempt=attempt,
                        iteration=iteration,
                        status=outcome.status,
                        payload={
                            "error_code": _error_code(exc),
                            "error_type": type(exc).__name__,
                            "message": str(exc),
                            "error_policy": outcome.kind,
                        },
                    )
                    if outcome.run_failed:
                        if attempt < max_attempts:
                            await asyncio.sleep(backoff_ms / 1000)
                            continue
                        raise RunFailedError(node_id, exc) from exc
                    payload = count_entries(dict(outcome.payload), state, iteration)
                    if outcome.warning:
                        payload["warnings"] = [outcome.warning]
                        runtime.events.publish(
                            "log",
                            node_id=node_id,
                            status="warning",
                            payload={"level": "warning", "message": outcome.warning},
                        )
                    visible = node_visible(payload)
                    changes, truncated = _delta_changes(visible, state, node_id, public)
                    if changes:
                        runtime.events.publish(
                            "state_delta",
                            node_id=node_id,
                            payload={"changes": changes, "truncated": truncated},
                        )
                    runtime.events.publish(
                        "node_end",
                        node_id=node_id,
                        part_id=spec.id,
                        part_version=spec.version,
                        attempt=attempt,
                        iteration=iteration,
                        status=outcome.status,
                        payload={
                            "duration_ms": _duration_ms(runtime, started),
                            "outputs": _previews(node_visible(payload), public),
                        },
                    )
                    if runtime.node_hook is not None:
                        await runtime.node_hook("node_end", node_id, outcome.status)
                    return payload

                changes, truncated = _delta_changes(node_visible(update), state, node_id, public)
                if changes:
                    runtime.events.publish(
                        "state_delta",
                        node_id=node_id,
                        payload={"changes": changes, "truncated": truncated},
                    )
                runtime.events.publish(
                    "node_end",
                    node_id=node_id,
                    part_id=spec.id,
                    part_version=spec.version,
                    attempt=attempt,
                    iteration=iteration,
                    status="ok",
                    payload={
                        "duration_ms": None if runtime.mode == "mock" else 0,
                        "outputs": _previews(node_visible(update), public),
                    },
                )
                if runtime.node_hook is not None:
                    await runtime.node_hook("node_end", node_id, "ok")
                return update

        assert last_error is not None  # 循环必然至少失败一次才走到这里
        raise RunFailedError(node_id, last_error)

    return node_fn


def _duration_ms(runtime: Runtime, started: float) -> int | None:
    """输出：节点这次执行的墙钟毫秒（D163：real 报真数）。

    Mock 仍然是 None（D84）：Mock 的时间戳由事件序号推导，量出来的墙钟既不可复现也不代表
    模型耗时，写进 trace 只会让"这条 trace 能复现"变成假话。
    """
    if runtime.mode == "mock":
        return None
    return int((time.perf_counter() - started) * 1000)


def _error_code(exc: BaseException) -> str:
    """把异常折算成运行期错误码（Q1 §8.9.1）；自带 `code` 的异常（注入故障、超限）优先。"""
    code = getattr(exc, "code", None)
    if isinstance(code, RunErrorCode):
        return code.value
    if isinstance(exc, TimeoutError):
        return RunErrorCode.NODE_TIMEOUT.value
    return RunErrorCode.INTERNAL.value


def _record_traversals(
    loop: LoopEdge,
    state: Mapping[str, Any],
    update: dict[str, Any],
    traversals: int,
    runtime: Runtime,
    public: set[str],
) -> dict[str, Any]:
    """输出：把「已成功的走环次数」并进循环目标节点的返回，并补一条 compiler:loop 的 state_delta。

    缺失 key 视为 0（Q6 §4.2）；`budget` 是 `merge` reducer，所以载荷只带被改的那个 key（D91）。
    """
    channel, key = split_counter(loop.counter)
    bucket = state.get(channel)
    before_bucket = dict(bucket) if isinstance(bucket, Mapping) else {}
    after_bucket = {**before_bucket, key: traversals}
    if channel in public:
        before_preview, before_truncated = preview_value(before_bucket)
        after_preview, after_truncated = preview_value(after_bucket)
        runtime.events.publish(
            "state_delta",
            node_id=loop.target,
            payload={
                "changes": {
                    channel: {
                        "before": before_preview,
                        "after": after_preview,
                        "writer": IMPLICIT_PRODUCERS.get(channel, "compiler:loop"),
                    }
                },
                "truncated": before_truncated or after_truncated,
            },
        )
    return {**update, **bump_counter(loop.counter, traversals)}


def router_specs_for(shape: GraphShape, registry: Registry) -> dict[str, RouterSpec]:
    """输出：`source -> RouterSpec`；异常：router 未注册抛 ``AssembleError``。

    routes 与 labels 的覆盖检查在 ``edge_shape_issues``（validate 与装配共用同一口径）。
    """
    found: dict[str, RouterSpec] = {}
    for source, plan in shape.routers.items():
        try:
            found[source] = registry.router(plan.router_id)
        except LookupError as exc:
            raise AssembleError(
                f"路由零件未注册：{plan.router_id}（条件边 {plan.edge_id}）"
            ) from exc
    return found


def wrap_router(
    plan: RouterEdge,
    spec: RouterSpec,
    source_spec: NodeSpec,
    runtime: Runtime,
) -> PathCallable:
    """条件边路由函数：调 `RouterSpec.fn` → 发 `route_decision` → 返回 label（Q7 §3.1）。"""
    labels = sorted(spec.labels)

    def path_fn(state: dict[str, Any]) -> str:
        try:
            label = spec.fn(state, None)
        except Exception as exc:  # noqa: BLE001 - 路由输入不合法按运行期 node_error 暴露（D77）
            runtime.events.publish(
                "node_error",
                node_id=plan.source,
                part_id=source_spec.id,
                part_version=source_spec.version,
                status="error",
                payload={
                    "error_code": _error_code(exc),
                    "error_type": type(exc).__name__,
                    "message": f"条件边 {plan.edge_id} 路由失败：{exc}",
                    "error_policy": "raise",
                },
            )
            raise
        if label not in plan.routes:
            raise AssembleError(
                f"路由 {spec.id} 返回了 routes 里没有的 label：{label!r}（{plan.edge_id}）"
            )
        runtime.events.publish(
            "route_decision",
            node_id=plan.source,
            part_id=source_spec.id,
            part_version=source_spec.version,
            status=label,
            payload={
                "router": f"{spec.id}@{spec.version}",
                "label": label,
                "reason": _route_reason(state, spec.id, label),
                # D96：装配器知道文档里的边 id，前端不再靠 节点|label 推导
                "edge_id": plan.edge_id,
                "alternatives": [
                    {"label": item, "score": None} for item in labels if item != label
                ],
            },
        )
        return label

    return path_fn


def wrap_loop(
    loop: LoopEdge,
    fallback: str | None,
    source_spec: NodeSpec,
    runtime: Runtime,
) -> PathCallable:
    """循环边路由函数：未达边界走环，达边界改走非循环出边，无出边则失败（Q7 §3.2 / Q8 D91）。"""

    def path_fn(state: dict[str, Any]) -> str:
        count = budget_value(state, loop.counter)
        if count < loop.max_iterations:
            return LOOP_KEY

        detail = (
            "该节点没有非循环出边可收口" if fallback is None else f"改走 {fallback}"
        )
        runtime.events.publish(
            "log",
            node_id=loop.source,
            status="warning",
            payload={
                "level": "warning",
                "message": (
                    f"循环边 {loop.edge_id} 已达 max_iterations={loop.max_iterations}，"
                    f"{detail}（counter={loop.counter}={count}）"
                ),
            },
        )
        if fallback is None:
            runtime.events.publish(
                "node_error",
                node_id=loop.source,
                part_id=source_spec.id,
                part_version=source_spec.version,
                status="error",
                payload={
                    "error_code": LoopLimitExceeded.code.value,
                    "error_type": LoopLimitExceeded.__name__,
                    "message": f"循环边 {loop.edge_id} 到达边界且无替代出边",
                    "error_policy": "raise",
                },
            )
            raise LoopLimitExceeded(loop.edge_id, loop.source, loop.max_iterations, detail=detail)
        return BOUNDARY_KEY

    return path_fn


def _route_reason(state: Mapping[str, Any], router_id: str, label: str) -> str:
    """S6 的可读理由由包装器生成（Q7 §3.1）；`pending_action.action` 是唯一口径。"""
    action = state.get("pending_action")
    if isinstance(action, Mapping) and action.get("action") == label:
        return f"pending_action.action={label}"
    return f"{router_id} -> {label}"


def _bound_config(doc: GraphDocument, instance: Any, spec: Any) -> Any:
    """绑定节点配置；审批零件的 schema 名以 **graph 级 InterruptSpec 为权威**（Q11 §2.1）。

    为什么必须在这儿覆盖一次：`document.interrupts[node]` 与 human 零件自己的
    `request_schema/decision_schema` 是两个入口。各说各话时后果很难看——路由层按 A 校验并
    放过 422，节点里再按 B 判一次，于是"校验通过的回执"在运行期被自己的零件打死。
    D154 让包里的 schema 也能被引用，这条缝第一次露出来（单测就是这么抓到的）。
    """
    declared = (doc.interrupts or {}).get(instance.id)
    if declared is not None and spec.id == "human" and spec.config_model is not None:
        merged = {
            **instance.config,
            "request_schema": declared.payload_schema,
            "decision_schema": declared.resume_schema,
        }
        return spec.config_model.model_validate(merged)
    if spec.config_model is None:
        return None
    return spec.config_model.model_validate(instance.config)


def assemble(
    doc: GraphDocument,
    *,
    registry: Registry,
    runtime: Runtime,
    state_schema: StateSchemaBuild,
    pacing_ms: int = 0,
    checkpointer: Any = None,
) -> Any:
    """组装并编译 LangGraph 图。

    `checkpointer` 是 S12 的硬前置：没有它 `interrupt()` 直接报错，审批暂停无从恢复。
    异常：图形状不合规抛 ``AssembleError``。
    """
    from langgraph.graph import StateGraph

    shape = graph_shape(doc, registry)
    specs = resolve_specs(doc, registry)
    routers = router_specs_for(shape, registry)
    steps = _Steps(doc.limits)
    iterations: dict[str, int] = {}

    builder = StateGraph(state_schema.schema)
    for instance in doc.nodes:
        spec = specs[instance.id]
        config = _bound_config(doc, instance, spec)
        fn = spec.factory(config, runtime)
        # 存根只声明了单参回调；契约里的 NodeFn 是 (state, config)，config 有默认值可直接单参调用
        builder.add_node(
            instance.id,
            cast(
                Any,
                wrap_node(
                    instance,
                    spec,
                    fn,
                    runtime,
                    doc,
                    steps,
                    loops_in=[
                        item for item in shape.loops.values() if item.target == instance.id
                    ],
                    iterations=iterations,
                    pacing_ms=pacing_ms,
                ),
            ),
        )

    builder.add_edge(START, shape.entry)
    for source, target in shape.static:
        # 路由/循环节点的出边由 path_map 给出，再单独 add_edge 会扇出成并行分支
        if source not in shape.routed:
            builder.add_edge(source, target)
    for source, plan in shape.routers.items():
        routes_map: dict[Hashable, str] = {}
        routes_map.update(plan.routes)
        builder.add_conditional_edges(
            source,
            wrap_router(plan, routers[source], specs[source], runtime),
            routes_map,
        )
    for source, loop in shape.loops.items():
        alternatives = [item for item in shape.fallbacks.get(source, []) if item != loop.target]
        fallback = alternatives[0] if alternatives else None
        path_map: dict[Hashable, str] = {}
        path_map[LOOP_KEY] = loop.target
        if fallback is not None:
            path_map[BOUNDARY_KEY] = fallback
        builder.add_conditional_edges(
            source,
            wrap_loop(loop, fallback, specs[source], runtime),
            path_map,
        )
    for source in set(shape.terminals):
        if source not in shape.routed:
            builder.add_edge(source, END)

    if checkpointer is None:
        return builder.compile()
    return builder.compile(checkpointer=checkpointer)
