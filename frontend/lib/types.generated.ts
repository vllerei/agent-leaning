// 自动生成：backend/app/generators/schemas.py（Q1 D11 / Q2 §2 / Q3 §2）— 请勿手改。

export type DiagnosticCode = "DOC_UNKNOWN_FIELD" | "DOC_UNSUPPORTED_VERSION" | "DOC_DUPLICATE_NODE" | "DOC_DUPLICATE_EDGE_ID" | "STATE_TYPE_UNSUPPORTED" | "STATE_REDUCER_UNSUPPORTED" | "STATE_CORE_CHANNEL_MISSING" | "STATE_CORE_CHANNEL_INVALID" | "PART_NOT_FOUND" | "PART_VERSION_UNSUPPORTED" | "ROUTER_NOT_FOUND" | "IMPL_REF_INVALID" | "PACK_REF_ESCAPE" | "REF_NOT_FOUND" | "EDGE_DANGLING" | "EDGE_MULTIPLE_ROUTER" | "EDGE_LOOP_ROUTER_CONFLICT" | "LOOP_MULTIPLE_FALLBACK" | "EDGE_MULTIPLE_LOOP" | "ROUTE_INCOMPLETE" | "ROUTE_EXTRA_LABEL" | "UNREACHABLE_NODE" | "NO_TERMINAL" | "UNBOUNDED_LOOP" | "LOOP_COUNTER_MISSING" | "MISSING_INPUT_PRODUCER" | "TYPE_MISMATCH" | "REDUCER_MISMATCH" | "EMITS_UNKNOWN_EVENT" | "PRIVATE_FIELD_LEAKED" | "GUARD_REQUIRED" | "SIDE_EFFECT_APPROVAL_REQUIRED" | "LIMIT_EXCEEDS_PLATFORM" | "SECRET_IN_CONFIG" | "SMOKE_FAILED" | "MOCK_MISSING";

export type ErrorPolicyName = "raise" | "fallback" | "degrade" | "skip";

export type EventType = "run_start" | "run_end" | "node_start" | "node_end" | "node_error" | "token" | "tool_call" | "tool_result" | "route_decision" | "state_delta" | "guard_result" | "interrupt" | "resume" | "mock_generated" | "log";

export type JsonSchemaType = "object" | "array" | "string" | "number" | "integer" | "boolean" | "null";

export type NodeRunStatus = "idle" | "running" | "awaiting_input" | "ok" | "error" | "skipped" | "retrying";

export type ReducerId = "replace" | "append" | "add_messages" | "merge" | "max" | "min" | "sum" | "last_non_none";

export type RunErrorCode = "CASSETTE_MISS" | "MOCK_MISSING" | "NODE_TIMEOUT" | "TOOL_DENIED" | "RESUME_SCHEMA_INVALID" | "BUDGET_EXCEEDED" | "TOOL_NOT_IMPLEMENTED" | "REDUCER_TYPE_MISMATCH" | "INTERNAL";

export type RunMode = "mock" | "real";

export type RunStatus = "pending" | "running" | "awaiting_input" | "completed" | "failed" | "cancelled" | "interrupted" | "incompatible";

export type Severity = "error" | "warning" | "info";

export type StateTypeName = "string" | "number" | "boolean" | "object" | "list" | "messages";

export interface GraphDocument {
  schema_version?: 1;
  graph_id: string;
  revision: number;
  label: string;
  state: StateSpec;
  context?: Record<string, ContextPolicy>;
  nodes: NodeInstance[];
  edges: EdgeSpec[];
  interrupts?: Record<string, InterruptSpec>;
  packs?: string[];
  requires_output_guard?: boolean;
  ui?: UISpec;
  limits?: RunLimits;
  reliability?: ReliabilityProfile;
}

export interface MockScript {
  nodes?: Record<string, MockNodeAction>;
  tools?: Record<string, Record<string, unknown>[]>;
  faults?: FaultSpec[];
  context_overrides?: Record<string, unknown>;
  pacing_ms?: number;
}

export interface CapabilityPack {
  slug: string;
  label: string;
  description?: string;
  tools?: ToolDef[];
  prompts?: Record<string, string>;
  schemas?: Record<string, JsonSchema>;
  node_defaults?: Record<string, Record<string, unknown>>;
  context_policies?: Record<string, ContextPolicy>;
  rules?: Record<string, RuleDef>;
  guards?: string[];
  model_profiles?: Record<string, ModelProfile>;
  retrieval?: Record<string, unknown>;
  evaluation?: Record<string, unknown>;
}

export interface CreateGraphRequest {
  template: string;
  graph_id?: string | null;
  label?: string | null;
}

export interface UpdateGraphRequest {
  document: GraphDocument;
  base_revision: number;
}

export interface ValidateGraphRequest {
  document: GraphDocument;
  level?: "fast" | "full";
}

export interface RunRequest {
  mode?: RunMode;
  input?: Record<string, unknown>;
  scenario_id?: string | null;
  mock_script?: MockScript | null;
  budget?: RunBudget | null;
  document?: GraphDocument | null;
}

export interface PinRequest {
  pinned?: boolean;
}

export interface ScenarioRequest {
  input?: Record<string, unknown>;
  mock_script?: MockScript | null;
}

export interface RunEvent {
  run_id: string;
  seq: number;
  ts: string;
  span_id: string | null;
  node_id: string | null;
  part_id: string | null;
  part_version: number | null;
  attempt: number;
  iteration: number;
  revision_round: number;
  parent_span_id: string | null;
  event: EventType;
  status: string | null;
  mock: boolean;
  payload: Record<string, unknown>;
}

export interface RunRecord {
  run_id: string;
  graph_id: string;
  revision: number;
  config_hash: string;
  state_schema_hash: string;
  parts_versions: Record<string, string>;
  mode: RunMode;
  scenario_hash: string;
  trace_hash: string | null;
  status: RunStatus;
  pinned: boolean;
  created_at: string;
  updated_at: string;
}

export interface SnapshotMeta {
  run_id: string;
  config_hash: string;
  state_schema_hash: string;
  parts_versions: Record<string, string>;
  mode: RunMode;
  scenario_hash: string;
  trace_hash: string;
  pinned: boolean;
  created_at: string;
}

export interface RetentionPolicy {
  max_runs_per_graph: number;
  ttl_days: number;
  trace_ttl_days: number;
  max_pins: number;
}

export interface Diagnostic {
  code: DiagnosticCode;
  level: Severity;
  message: string;
  node: string | null;
  edge: string | null;
  field: string | null;
  hint: string | null;
}

export interface PartsCatalog {
  nodes: NodeSummary[];
  routers: RouterSummary[];
  reducers: ReducerSummary[];
  standard_channels: Record<string, ChannelSpec>;
  core_channels: Record<string, ChannelSpec>;
}

export interface PartVersions {
  kind: "node" | "router";
  id: string;
  versions: number[];
}

export interface TemplateList {
  templates: TemplateSummary[];
}

export interface JsonSchema {
  type?: JsonSchemaType | JsonSchemaType[] | null;
  properties?: Record<string, JsonSchema> | null;
  required?: string[] | null;
  additionalProperties?: boolean | JsonSchema | null;
  items?: JsonSchema | null;
  prefixItems?: JsonSchema[] | null;
  $ref?: string | null;
  $defs?: Record<string, JsonSchema> | null;
  $schema?: string | null;
  oneOf?: JsonSchema[] | null;
  anyOf?: JsonSchema[] | null;
  allOf?: JsonSchema[] | null;
  not?: JsonSchema | null;
  enum?: unknown[] | null;
  const?: unknown;
  default?: unknown;
  title?: string | null;
  description?: string | null;
  examples?: unknown[] | null;
  deprecated?: boolean | null;
  readOnly?: boolean | null;
  writeOnly?: boolean | null;
  format?: string | null;
  minimum?: number | null;
  maximum?: number | null;
  exclusiveMinimum?: number | null;
  exclusiveMaximum?: number | null;
  multipleOf?: number | null;
  minLength?: number | null;
  maxLength?: number | null;
  pattern?: string | null;
  minItems?: number | null;
  maxItems?: number | null;
  uniqueItems?: boolean | null;
  minProperties?: number | null;
  maxProperties?: number | null;
  "x-ui"?: XUi | null;
  "x-unresolved"?: boolean | null;
}

export interface UIProjection {
  event: EventType;
  fields: string[];
  mode: "replace" | "append" | "delta";
}

export interface ErrorPolicy {
  policy: ErrorPolicyName;
  fallback_node: string | null;
  fallback_value: unknown;
}

export interface RetryPolicy {
  max_attempts: number;
  backoff_ms: number;
}

export interface GraphSummary {
  graph_id: string;
  revision: number;
  label: string;
  config_hash: string;
  updated_at: string;
}

export interface GraphDetail {
  document: GraphDocument;
  revision: number;
  latest_revision: number;
  config_hash: string;
  state_schema_hash: string;
  document_hash: string;
  updated_at: string;
}

export interface GraphList {
  graphs: GraphListItem[];
  total: number;
}

export interface ValidateResult {
  ok: boolean;
  errors: Diagnostic[];
  warnings: Diagnostic[];
  effective_configs: Record<string, Record<string, unknown>>;
}

export interface RunList {
  runs: RunListItem[];
  total: number;
}

export interface RunDetail {
  run_id: string;
  graph_id: string;
  revision: number;
  mode: RunMode;
  status: string;
  pinned: boolean;
  created_at: string;
  updated_at: string;
  trace_hash: string | null;
  checkpoint_deleted: boolean;
  trace_deleted: boolean;
  config_hash: string;
  state_schema_hash: string;
  parts_versions: Record<string, string>;
  scenario_hash: string;
  snapshot_identity: string | null;
  compatible: boolean;
  incompatible_reason: string | null;
  pending_interrupt: Record<string, unknown> | null;
}

export interface RunRestore {
  run_id: string;
  graph_id: string;
  revision: number;
  document: GraphDocument;
  snapshot_identity: string;
  compatible: boolean;
  incompatible_reason: string | null;
  config_hash: string;
  state_schema_hash: string;
  parts_versions: Record<string, string>;
}

export interface PinResult {
  run_id: string;
  pinned: boolean;
  pinned_count: number;
  limit: number;
}

export interface RetentionReport {
  checkpoints_deleted: number;
  traces_deleted: number;
  runs_expired: number;
  blobs_deleted: number;
  skipped_pinned: number;
  dry_run: boolean;
}

export interface PackList {
  packs: PackSummary[];
  total: number;
}

export interface GraphVersionList {
  graph_id: string;
  versions: GraphVersion[];
  latest_revision: number;
}

export interface GraphDiff {
  graph_id: string;
  from_revision: number;
  to_revision: number;
  changed: boolean;
  entries: GraphDiffEntry[];
}

export interface ExportResult {
  graph_id: string;
  revision: number;
  path: string;
  config_hash: string;
  includes: string[];
  manifest: Record<string, unknown>;
}

export interface CoverageResult {
  declared: CoverageBranch[];
  covered: CoverageBranch[];
  uncovered: CoverageBranch[];
  ratio: number;
  run_id: string | null;
}

export interface ScenarioResult {
  scenario_id: string;
  input: Record<string, unknown>;
  mock_script: MockScript | null;
  updated_at: string;
}

export interface ScenarioList {
  scenarios: ScenarioSummary[];
  total: number;
}

export interface StateSpec {
  channels: Record<string, ChannelSpec>;
}

export interface ContextPolicy {
  pack_ref?: string | null;
  max_chars?: number | null;
  note?: string | null;
}

export interface NodeInstance {
  id: string;
  part: string;
  version?: number | null;
  config?: Record<string, unknown>;
  title?: string | null;
}

export interface EdgeSpec {
  id: string;
  source: string;
  target?: string | null;
  router?: string | null;
  routes?: Record<string, string> | null;
  loop?: LoopSpec | null;
}

export interface InterruptSpec {
  payload_schema: string;
  resume_schema: string;
}

export interface UISpec {
  layout?: Record<string, [number, number]>;
  template_id?: string | null;
}

export interface RunLimits {
  max_steps?: number;
  node_timeout_s?: number;
  max_nodes?: number;
  max_parallel?: number;
  max_tool_calls?: number;
}

export interface ReliabilityProfile {
  profile?: "dev" | "standard" | "ops_high_risk" | "batch";
  retry?: RetrySpec | null;
  idempotency?: "off" | "preferred" | "required";
  approval_required_for?: string[];
  redact?: string[];
  node_overrides?: Record<string, NodeReliability>;
}

export interface MockNodeAction {
  action: "tool" | "final" | "text";
  tool?: string | null;
  args?: Record<string, unknown>;
  text?: string | null;
}

export interface FaultSpec {
  target: string;
  mode: "raise" | "timeout" | "empty" | "malformed" | "partial" | "slow" | "resume";
  at_call?: number;
  error?: string | null;
  answers?: unknown[] | null;
  delay_ms?: number | null;
}

export interface ToolDef {
  id: string;
  schema_ref: string;
  impl_ref: string;
  side_effect?: boolean;
  idempotency?: string | null;
  timeout_s?: number;
  version?: number;
  title?: string;
  description?: string;
  output_schema_ref?: string | null;
  auth?: ToolAuth;
  policy?: ToolPolicy;
  fixtures?: string[];
  health_check?: string | null;
}

export interface RuleDef {
  id: string;
  version?: number;
  kind?: "input" | "route" | "tool" | "output" | "approval" | "budget";
  title?: string;
  description?: string;
  expr?: Record<string, unknown>;
  on_fail?: "route" | "revise" | "block" | "warn";
  message?: string;
  fixtures?: RuleFixture[];
}

export interface ModelProfile {
  model?: string | null;
  input_usd_per_1k?: number | null;
  output_usd_per_1k?: number | null;
  max_tokens?: number | null;
}

export interface RunBudget {
  max_tokens?: number | null;
  max_cost_usd?: number | null;
}

export interface NodeSummary {
  id: string;
  version: number;
  kind: "node";
  title: string;
  description: string;
  inputs: Record<string, StateTypeName>;
  outputs: Record<string, StateTypeName>;
  optional_inputs: Record<string, StateTypeName>;
  capabilities: string[];
  emits: UIProjection[];
  side_effects: string[];
  config_schema: JsonSchema;
}

export interface RouterSummary {
  id: string;
  version: number;
  kind: "router";
  title: string;
  description: string;
  labels: string[];
  config_schema: JsonSchema | null;
}

export interface ReducerSummary {
  kind: "reducer";
  id: string;
  accepts: StateTypeName[];
}

export interface ChannelSpec {
  type: StateTypeName;
  reducer: ReducerId;
  scope?: "run" | "thread";
  public?: boolean;
  default?: unknown;
}

export interface TemplateSummary {
  id: string;
  label: string;
  description: string;
  pattern: string;
  requires_output_guard: boolean;
}

export interface XUi {
  mode: "simple" | "advanced";
  widget: "input" | "select" | "switch" | "slider" | "textarea" | "json";
  order: number;
  group?: string | null;
  help?: string | null;
}

export interface GraphListItem {
  graph_id: string;
  label: string;
  latest_revision: number;
  updated_at: string;
  pack_slugs: string[];
  last_run_status: "completed" | "failed" | "cancelled" | "interrupted" | "running" | "awaiting_input" | null;
}

export interface RunListItem {
  run_id: string;
  graph_id: string;
  revision: number;
  mode: RunMode;
  status: string;
  pinned: boolean;
  created_at: string;
  updated_at: string;
  trace_hash: string | null;
  checkpoint_deleted: boolean;
  trace_deleted: boolean;
}

export interface PackSummary {
  slug: string;
  label: string;
  config_hash: string;
  updated_at: string;
  tool_count: number;
}

export interface GraphVersion {
  revision: number;
  label: string;
  config_hash: string;
  created_at: string;
  updated_at: string;
}

export interface GraphDiffEntry {
  path: string;
  change: "added" | "removed" | "changed";
  before: unknown;
  after: unknown;
}

export interface CoverageBranch {
  edge_id: string;
  source: string;
  target: string;
  label: string | null;
  key: string;
}

export interface ScenarioSummary {
  scenario_id: string;
  updated_at: string;
  node_count: number;
  fault_count: number;
  pacing_ms: number;
}

export interface LoopSpec {
  max_iterations: number;
  counter: string;
}

export interface RetrySpec {
  max_attempts?: number;
  backoff_ms?: number;
}

export interface NodeReliability {
  timeout_s?: number | null;
  retry?: RetrySpec | null;
}

export interface ToolAuth {
  kind?: "none" | "secret";
  name?: string | null;
}

export interface ToolPolicy {
  network?: string[];
  methods?: string[];
  filesystem?: "none" | "read" | "workspace";
}

export interface RuleFixture {
  name: string;
  state?: Record<string, unknown>;
  expect?: "pass" | "fail" | string;
  note?: string;
}
