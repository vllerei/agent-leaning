"""零件目录与图 CRUD DTO（Q1 D9 + Q2 §2.5/§2.7 + Q3 §3.5 + Q4 §2.1）。

投影层纪律（Q2 §2.1）：本模块只把源对象的同名字段搬到 DTO，**不允许造语义**——
`title` / `description` 来自 `RouterSpec` 自身（Q2-2），`config_schema` 是强类型
`JsonSchema`（D47），`versions` 只对 `{node, router}` 有意义（Q2-3）。
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.channels import STANDARD_CHANNELS
from app.contracts.diagnostics import Diagnostic
from app.contracts.graph_document import (
    CORE_CHANNEL_SPECS,
    ChannelSpec,
    GraphDocument,
    StateTypeName,
)
from app.contracts.json_schema import JsonSchema
from app.contracts.mocks import MockScript
from app.contracts.parts import UIProjection
from app.contracts.rules import RuleDef
from app.contracts.runs import RunMode

if TYPE_CHECKING:
    from app.parts.registry import Registry

NodeRunStatus = Literal["idle", "running", "awaiting_input", "ok", "error", "skipped", "retrying"]


class NodeSummary(BaseModel):
    """节点零件目录项。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    version: int
    kind: Literal["node"] = "node"
    title: str
    description: str
    inputs: dict[str, StateTypeName]
    outputs: dict[str, StateTypeName]
    optional_inputs: dict[str, StateTypeName]
    capabilities: list[str]
    emits: list[UIProjection]
    side_effects: list[str]
    config_schema: JsonSchema


class RouterSummary(BaseModel):
    """条件边函数目录项。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    version: int
    kind: Literal["router"] = "router"
    title: str
    description: str
    labels: list[str]
    config_schema: JsonSchema | None


class ReducerSummary(BaseModel):
    """reducer 白名单目录项；无版本维度（Q2-3）。"""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["reducer"] = "reducer"
    id: str
    accepts: list[StateTypeName]


class ToolSummary(BaseModel):
    """`GET /api/tools` 的一项：前端工具绑定与风险提示用。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    version: int = 1
    title: str = ""
    description: str = ""
    hints: dict[str, str] = Field(default_factory=dict)
    input_schema: dict[str, Any] = Field(default_factory=dict)
    side_effect: bool = False
    idempotent: bool = True
    timeout_s: int = 20
    auth_required: bool = False
    implemented: bool = True


class ToolList(BaseModel):
    """`GET /api/tools` 响应体。"""

    model_config = ConfigDict(extra="forbid")

    tools: list[ToolSummary]


class ToolDetail(ToolSummary):
    """`GET /api/tools/{id}`：给工具测试/表单用的完整 manifest。"""

    output_schema: dict[str, Any] | None = None
    auth_name: str | None = None
    network: list[str] = Field(default_factory=list)
    methods: list[str] = Field(default_factory=list)
    fixtures: list[str] = Field(default_factory=list)
    health_check: str | None = None


class ToolTestRequest(BaseModel):
    """`POST /api/tools/{id}/test`：显式测试一次工具实现。"""

    model_config = ConfigDict(extra="forbid")

    args: dict[str, Any] = Field(default_factory=dict)
    timeout_s: int | None = Field(default=None, ge=1, le=60)


class ToolTestResult(BaseModel):
    """工具测试结果；`result` 原样返回，不包裹业务语义。"""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    result: Any = None
    error: str | None = None
    error_type: str | None = None
    duration_ms: int = 0
    side_effect: bool = False


class RuleSummary(BaseModel):
    """`GET /api/rules` 的一项；fixtures 只回名字，正文留给详情/测试。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    version: int = 1
    kind: str
    title: str = ""
    description: str = ""
    on_fail: str = "block"
    message: str = ""
    fixtures: list[str] = Field(default_factory=list)
    source: Literal["builtin", "pack"] = "builtin"


class RuleList(BaseModel):
    """`GET /api/rules` 响应体。"""

    model_config = ConfigDict(extra="forbid")

    rules: list[RuleSummary]


class RuleTestRequest(BaseModel):
    """`POST /api/rules/test`：可以直接传临时规则，也可以引用已有规则 id。"""

    model_config = ConfigDict(extra="forbid")

    rule: RuleDef | None = None
    rule_id: str | None = None
    state: dict[str, Any] = Field(default_factory=dict)


class RuleTestResult(BaseModel):
    """规则测试结果；`ok` 表示是否通过。"""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    rule_id: str = ""
    reason: str = ""
    error: bool = False
    value: Any = None


class ChannelPatternSummary(BaseModel):
    """`GET /api/channel-patterns` 的一项。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    description: str
    channels: dict[str, ChannelSpec]
    recommended_inputs: list[str] = Field(default_factory=list)
    recommended_outputs: list[str] = Field(default_factory=list)


class ChannelPatternList(BaseModel):
    """`GET /api/channel-patterns` 响应体。"""

    model_config = ConfigDict(extra="forbid")

    patterns: list[ChannelPatternSummary]


class PartsCatalog(BaseModel):
    """`GET /api/parts` 响应体；两个通道字典让前端连线校验与「一键插入核心通道」
    都只依赖 API（Q5 D66；`core_channels` 是 Q5 §4 该按钮的运行时数据源）。
    """

    model_config = ConfigDict(extra="forbid")

    nodes: list[NodeSummary]
    routers: list[RouterSummary]
    reducers: list[ReducerSummary]
    standard_channels: dict[str, ChannelSpec]
    core_channels: dict[str, ChannelSpec]


class PartVersions(BaseModel):
    """`GET /api/parts/{kind}/{id}/versions` 响应体（Q2 §2.7 冻结）。"""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["node", "router"]
    id: str
    versions: list[int]


class TemplateSummary(BaseModel):
    """拓扑模板元数据（Q1 §17.5 D35）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    description: str
    pattern: str
    requires_output_guard: bool


class TemplateList(BaseModel):
    """`GET /api/templates` 响应体。"""

    model_config = ConfigDict(extra="forbid")

    templates: list[TemplateSummary]


class GraphSummary(BaseModel):
    """`POST /api/graphs` 与 `PUT`（S4）的响应；不回显 document（Q4 §2.1）。"""

    model_config = ConfigDict(extra="forbid")

    graph_id: str
    revision: int
    label: str
    config_hash: str
    updated_at: datetime


class GraphDetail(BaseModel):
    """`GET /api/graphs/{graph_id}` 的响应；三个 hash 读时计算（Q4 §2.2）。"""

    model_config = ConfigDict(extra="forbid")

    document: GraphDocument
    revision: int
    latest_revision: int
    config_hash: str
    state_schema_hash: str
    document_hash: str
    updated_at: datetime


# 运行终态/在途态的名字集合：列表要用它做「最近一次运行」的着色依据
RunStatusName = Literal[
    "completed", "failed", "cancelled", "interrupted", "running", "awaiting_input"
]


class GraphListItem(BaseModel):
    """`GET /api/graphs` 的列表项；S11 扩展 pack_slugs / last_run_status（Q10 §3.1，破坏性）。"""

    model_config = ConfigDict(extra="forbid")

    graph_id: str
    label: str
    latest_revision: int
    updated_at: datetime
    pack_slugs: list[str] = Field(default_factory=list)
    last_run_status: RunStatusName | None = None


class GraphList(BaseModel):
    """`GET /api/graphs` 响应体。"""

    model_config = ConfigDict(extra="forbid")

    graphs: list[GraphListItem]
    total: int


class RunListItem(BaseModel):
    """`GET /api/runs` 的列表项（S11：工作区运行列表的真数据源）。"""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    graph_id: str
    revision: int
    mode: RunMode
    status: str
    pinned: bool
    created_at: datetime
    updated_at: datetime
    trace_hash: str | None = None
    checkpoint_deleted: bool = False
    trace_deleted: bool = False


class RunList(BaseModel):
    """`GET /api/runs` 响应体。"""

    model_config = ConfigDict(extra="forbid")

    runs: list[RunListItem]
    total: int


class RunDetail(RunListItem):
    """`GET /api/runs/{run_id}`：记录 + 快照身份与回收标志（Q10 §2.1）。"""

    model_config = ConfigDict(extra="forbid")

    config_hash: str
    state_schema_hash: str
    parts_versions: dict[str, str] = Field(default_factory=dict)
    scenario_hash: str
    snapshot_identity: str | None = None
    compatible: bool = True
    incompatible_reason: str | None = None
    pending_interrupt: dict[str, Any] | None = None


class RunRestore(BaseModel):
    """`POST /api/runs/{run_id}/restore`：返回**快照自己的图**，不是当前草稿。"""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    graph_id: str
    revision: int
    document: GraphDocument
    snapshot_identity: str
    compatible: bool
    incompatible_reason: str | None = None
    config_hash: str
    state_schema_hash: str
    parts_versions: dict[str, str] = Field(default_factory=dict)


class PinResult(BaseModel):
    """`POST /api/runs/{run_id}/pin` 响应。"""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    pinned: bool
    pinned_count: int
    limit: int


class ExportResult(BaseModel):
    """`POST /api/graphs/{graph_id}/export` 响应体（Q13 §2.1，S16 L1 定义包）。

    `includes` 是包内产物的相对路径清单——七类少一类就不算导出完成，别用布尔糊过去。
    """

    model_config = ConfigDict(extra="forbid")

    graph_id: str
    revision: int
    path: str
    config_hash: str
    includes: list[str] = Field(default_factory=list)
    manifest: dict[str, Any] = Field(default_factory=dict)


class CoverageBranch(BaseModel):
    """一条分支：条件边的一个 label，或一条静态边（`label` 为 None）。"""

    model_config = ConfigDict(extra="forbid")

    edge_id: str
    source: str
    target: str
    label: str | None = None
    key: str


class CoverageResult(BaseModel):
    """`GET /api/graphs/{graph_id}/coverage` 响应体（Q14 §1.3，F6）。

    只报告，不补跑（D156）：所以这里**没有** `rerun`/`补跑` 之类的字段可以给按钮用。
    """

    model_config = ConfigDict(extra="forbid")

    declared: list[CoverageBranch] = Field(default_factory=list)
    covered: list[CoverageBranch] = Field(default_factory=list)
    uncovered: list[CoverageBranch] = Field(default_factory=list)
    ratio: float = 0.0
    run_id: str | None = None


class ScenarioRequest(BaseModel):
    """`PUT /api/scenarios/{scenario_id}` 请求体（D161）：一份可复用的"这次怎么跑"配方。

    两样东西就够：运行输入与 `MockScript`。场景不参与图定义，所以不带 graph_id——
    同一个场景可以在任何图上跑，能不能跑通由那张图自己负责。
    """

    model_config = ConfigDict(extra="forbid")

    input: dict[str, Any] = Field(default_factory=dict)
    mock_script: MockScript | None = None


class ScenarioResult(BaseModel):
    """`GET/PUT /api/scenarios/{scenario_id}` 响应体。"""

    model_config = ConfigDict(extra="forbid")

    scenario_id: str
    input: dict[str, Any] = Field(default_factory=dict)
    mock_script: MockScript | None = None
    updated_at: datetime


class ScenarioSummary(BaseModel):
    """`GET /api/scenarios` 的一项：够面板列出"有哪些场景、各自钉了什么"。"""

    model_config = ConfigDict(extra="forbid")

    scenario_id: str
    updated_at: datetime
    node_count: int = 0
    fault_count: int = 0
    pacing_ms: int = 0


class ScenarioList(BaseModel):
    """`GET /api/scenarios` 响应体。"""

    model_config = ConfigDict(extra="forbid")

    scenarios: list[ScenarioSummary] = Field(default_factory=list)
    total: int


class ResumeRequest(BaseModel):
    """`POST /api/runs/{run_id}/resume` 的请求体（Q11 D37）。

    路由只声明 `interrupt_id` 用来对号；审批字段一律**原样**交给该 run 的 resume_schema 校验，
    所以这里必须 `extra="allow"`——写成 forbid 会让未声明字段被 Pydantic 静默丢掉，
    "拒绝未声明字段 → 422"就没机会发生了。
    """

    model_config = ConfigDict(extra="allow")

    interrupt_id: str | None = None

    def decision_payload(self) -> dict[str, Any]:
        """输出：送去 schema 校验的审批回执（去掉对号用的 interrupt_id）。"""
        data = self.model_dump(mode="json")
        data.pop("interrupt_id", None)
        return data


class PinRequest(BaseModel):
    """`POST /api/runs/{run_id}/pin` 请求体（True=pin，False=取消 pin）。"""

    model_config = ConfigDict(extra="forbid")

    pinned: bool = True


class RetentionReport(BaseModel):
    """`POST /api/retention/run` 响应（Q10 §3.1 两阶段回收的计数）。"""

    model_config = ConfigDict(extra="forbid")

    checkpoints_deleted: int = 0
    traces_deleted: int = 0
    # Q11 D121：不真删 runs 行，只置 trace_deleted 标志；`runs_expired` 是被标记的行数，
    # `traces_deleted` 是真正删掉的 trace 文件数（文件早已不在时两者可以不相等）。
    runs_expired: int = 0
    blobs_deleted: int = 0
    skipped_pinned: int = 0
    dry_run: bool = False


class GraphVersion(BaseModel):
    """`GET /api/graphs/{graph_id}/versions` 的一项。"""

    model_config = ConfigDict(extra="forbid")

    revision: int
    label: str
    config_hash: str
    created_at: datetime
    updated_at: datetime


class GraphVersionList(BaseModel):
    """`GET /api/graphs/{graph_id}/versions` 响应体。"""

    model_config = ConfigDict(extra="forbid")

    graph_id: str
    versions: list[GraphVersion]
    latest_revision: int


class GraphDiffEntry(BaseModel):
    """单个通道的变更（Q10 §3.1 `/diff`）。"""

    model_config = ConfigDict(extra="forbid")

    path: str
    change: Literal["added", "removed", "changed"]
    before: Any = None
    after: Any = None


class GraphDiff(BaseModel):
    """`GET /api/graphs/{graph_id}/diff?from=&to=` 响应体。"""

    model_config = ConfigDict(extra="forbid")

    graph_id: str
    from_revision: int
    to_revision: int
    changed: bool
    entries: list[GraphDiffEntry]


class DomainPackSummary(BaseModel):
    """`GET /api/domain-packs`：内置领域包概览。"""

    model_config = ConfigDict(extra="forbid")

    slug: str
    label: str
    description: str = ""
    tool_count: int = 0
    rule_count: int = 0
    guard_rules: list[str] = Field(default_factory=list)
    parts: list[str] = Field(default_factory=list)
    prompts: list[str] = Field(default_factory=list)


class DomainPackList(BaseModel):
    """`GET /api/domain-packs` 响应体。"""

    model_config = ConfigDict(extra="forbid")

    packs: list[DomainPackSummary]


class PackSummary(BaseModel):
    """`GET /api/packs` 的一项（S11 只存不用，装载推 S14）。"""

    model_config = ConfigDict(extra="forbid")

    slug: str
    label: str
    config_hash: str
    updated_at: datetime
    tool_count: int = 0


class PackList(BaseModel):
    """`GET /api/packs` 响应体。"""

    model_config = ConfigDict(extra="forbid")

    packs: list[PackSummary]
    total: int


class CreateGraphRequest(BaseModel):
    """S3 只接受 template；document 直传（空白图）属 S4（Q4 A4）。"""

    model_config = ConfigDict(extra="forbid")

    template: str
    graph_id: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]{0,63}$")
    label: str | None = Field(default=None, min_length=1, max_length=120)


class UpdateGraphRequest(BaseModel):
    """`PUT /api/graphs/{id}` 请求体（Q5 D61）：label 取 `document.label`，不设独立字段。"""

    model_config = ConfigDict(extra="forbid")

    document: GraphDocument
    base_revision: int = Field(ge=1)


class ValidateGraphRequest(BaseModel):
    """`POST /api/graphs/validate` 请求体（Q1 §12.3）。"""

    model_config = ConfigDict(extra="forbid")

    document: GraphDocument
    level: Literal["fast", "full"] = "full"


class RealSettingsUpdate(BaseModel):
    """`PUT /api/settings/real`：前端“模型连接”面板写入的本地配置。"""

    model_config = ConfigDict(extra="forbid")

    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    # 空字符串/None = 保持现有 key；显式清除走这个开关
    clear_api_key: bool = False


class RealSettingsStatus(BaseModel):
    """`GET /api/settings/real`：只回显是否配置，绝不回显 key。"""

    model_config = ConfigDict(extra="forbid")

    base_url: str
    model: str
    api_key_set: bool
    configured: bool
    missing: list[str] = Field(default_factory=list)


class RealSettingsTestRequest(BaseModel):
    """`POST /api/settings/real/test` 的可选请求体。

    前端切换 API 后还没保存时，用表单里的 base_url / key 直接测；
    两项都可省略，省略就测已保存的配置。永远不会把 key 回显。
    """

    model_config = ConfigDict(extra="forbid")

    base_url: str | None = None
    api_key: str | None = None
    model: str | None = None
    probe: bool = False


class RealSettingsTestResult(BaseModel):
    """`POST /api/settings/real/test`：模型服务可达性检查。"""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    status: int | None = None
    message: str
    models: list[str] = Field(default_factory=list)


class RunBudget(BaseModel):
    """run 级成本预算（D166）。

    只放**成本**这一类：步数/工具数/节点超时是图的结构约束，留在 `document.limits`；
    token 与钱是"这一次愿意花多少"，属于运行请求。`mode="mock"` 不产生成本，
    收到预算时忽略并留一条 warning（不静默），real 下超限即终止运行。
    """

    model_config = ConfigDict(extra="forbid")

    max_tokens: int | None = Field(default=None, ge=1)
    max_cost_usd: float | None = Field(default=None, ge=0)


class RunRequest(BaseModel):
    """`POST /api/graphs/{graph_id}/run` 请求体（Q6 §4.5，与 Q1 §11.3 一致）。"""

    model_config = ConfigDict(extra="forbid")

    mode: RunMode = "mock"
    input: dict[str, Any] = Field(default_factory=dict)
    scenario_id: str | None = None
    mock_script: MockScript | None = None
    # D166：additive——不加这一条，real 的预算就只能写进图，切换成本要改图重新保存
    budget: RunBudget | None = None
    # 公开演示的草稿运行：不保存图，只运行这一次提交的 document。
    document: GraphDocument | None = None


class StorageUsage(BaseModel):
    """一个数据目录的占用。"""

    model_config = ConfigDict(extra="forbid")

    name: str
    path: str
    exists: bool
    file_count: int = 0
    bytes: int = 0


class RunStatusCounts(BaseModel):
    """运行状态计数。"""

    model_config = ConfigDict(extra="forbid")

    total: int = 0
    running: int = 0
    awaiting_input: int = 0
    completed: int = 0
    failed: int = 0
    cancelled: int = 0
    interrupted: int = 0


class ModelStatus(BaseModel):
    """模型连接状态；绝不包含 key 值。"""

    model_config = ConfigDict(extra="forbid")

    base_url: str = ""
    model: str = ""
    api_key_set: bool = False
    configured: bool = False
    missing: list[str] = Field(default_factory=list)


class RetentionInfo(BaseModel):
    """保留期设置。"""

    model_config = ConfigDict(extra="forbid")

    snapshot_limit: int
    snapshot_ttl_days: int
    trace_ttl_days: int
    pin_limit: int


class RecentFailure(BaseModel):
    """最近失败的运行（诊断用）。"""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    graph_id: str
    mode: str
    status: str
    updated_at: datetime


class SystemStatus(BaseModel):
    """`GET /api/system/status`：平台自检与运维状态。"""

    model_config = ConfigDict(extra="forbid")

    app_version: str
    catalog_version: str
    app_env: str
    default_mode: str
    parts: dict[str, int]
    tools: list[str]
    builtin_packs: list[str]
    installed_packs: list[str]
    model: ModelStatus
    storage: list[StorageUsage]
    runs: RunStatusCounts
    pending_approvals: int = 0
    recent_failures: list[RecentFailure] = Field(default_factory=list)
    retention: RetentionInfo
    time: datetime


class ReadinessCheck(BaseModel):
    """发布前检查的一项。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    status: Literal["pass", "warn", "fail"]
    message: str
    node: str | None = None
    edge: str | None = None


class ReadinessReport(BaseModel):
    """`GET /api/graphs/{id}/readiness`：只读检查，不改图。"""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    blockers: list[ReadinessCheck] = Field(default_factory=list)
    warnings: list[ReadinessCheck] = Field(default_factory=list)
    checks: list[ReadinessCheck] = Field(default_factory=list)


class ValidateResult(BaseModel):
    """校验结果（Q5 D65：S4 只交付 L0；Q12 S13 交付 effective_configs）。"""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    errors: list[Diagnostic]
    warnings: list[Diagnostic]
    # 形状冻结在 Q1 §13.7：`{node_id: {"config": {...}, "sources": {...}}}`。
    # 用嵌套 dict 而不是嵌套模型，是为了让生成器原样输出这个 JSON 形状（sources 枚举由前端收窄）。
    effective_configs: dict[str, dict[str, Any]] = Field(default_factory=dict)


def node_summary(spec: Any) -> NodeSummary:
    """把 NodeSpec 投影成目录项；输入：已绑定 factory 的 NodeSpec。"""
    return NodeSummary(
        id=spec.id,
        version=spec.version,
        title=spec.title,
        description=spec.description,
        inputs=dict(spec.inputs),
        outputs=dict(spec.outputs),
        optional_inputs=dict(spec.optional_inputs),
        capabilities=sorted(spec.capabilities),
        emits=list(spec.emits),
        side_effects=sorted(spec.side_effects),
        config_schema=JsonSchema.model_validate(spec.config_model.model_json_schema()),
    )


def router_summary(spec: Any) -> RouterSummary:
    """把 RouterSpec 投影成目录项；`title` / `description` 取 spec 同名字段（Q2-2）。"""
    return RouterSummary(
        id=spec.id,
        version=spec.version,
        title=spec.title,
        description=spec.description,
        labels=sorted(spec.labels),
        config_schema=(
            None
            if spec.config_model is None
            else JsonSchema.model_validate(spec.config_model.model_json_schema())
        ),
    )


def reducer_summary(spec: Any) -> ReducerSummary:
    """把 ReducerSpec 投影成目录项。"""
    return ReducerSummary(id=spec.id, accepts=sorted(spec.accepts))


def build_catalog(registry: Registry) -> PartsCatalog:
    """输出：注册表当前内容的目录快照 + 标准通道（前端连线校验唯一来源，Q5 D66）。"""
    return PartsCatalog(
        nodes=[node_summary(spec) for spec in registry.list_nodes()],
        routers=[router_summary(spec) for spec in registry.list_routers()],
        reducers=[reducer_summary(spec) for spec in registry.list_reducers()],
        standard_channels={
            name: STANDARD_CHANNELS[name] for name in sorted(STANDARD_CHANNELS)
        },
        core_channels={name: CORE_CHANNEL_SPECS[name] for name in sorted(CORE_CHANNEL_SPECS)},
    )
