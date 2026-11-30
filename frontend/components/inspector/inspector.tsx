"use client";

/**
 * 检查器（Q1 §12，Q6 §4.9，Q7 §3.4）。
 *
 * 有数据支撑才给 Tab：Overview / State / Tools（S5）+ Route（S6，条件边走过什么）。
 * Guard 与 Attempts（S9/自我修整）**不放空 Tab**，等各自薄片再出现。
 * 选中态与当前 Tab 存在 `useSelectionStore`，画布点边即可切到 Route（Q7 §3.4）。
 */

import { useEffect, useMemo, useRef, useState } from "react";

import { AdvancedForm } from "@/components/config/advanced-form";
import { JsonEditor } from "@/components/config/json-editor";
import { ModeSwitch } from "@/components/config/mode-switch";
import { SimpleForm } from "@/components/config/simple-form";
import { BranchPicker } from "@/components/mock/branch-picker";
import { CoveragePanel } from "@/components/mock/coverage-panel";
import { FaultsForm } from "@/components/mock/faults-form";
import { MockScriptEditor } from "@/components/mock/mock-script-editor";
import { ScenarioPanel } from "@/components/mock/scenario-panel";
import { TokenStream } from "@/components/mock/token-stream";
import { EdgeTab } from "@/components/inspector/edge-tab";
import { InterruptTab } from "@/components/inspector/interrupt-tab";
import { RouteTab } from "@/components/inspector/route-tab";
import { StateDiff } from "@/components/inspector/state-diff";
import { ToolsTab } from "@/components/inspector/tools-tab";
import { useEditorStore } from "@/lib/store/editor";
import { useRunStore } from "@/lib/store/run";
import { useSelectionStore, type InspectorTab } from "@/lib/store/selection";
import { cn } from "@/lib/utils/cn";
import type { RunView } from "@/lib/run/reducer";
import type { EdgeSpec, GraphDocument, NodeSummary, RouterSummary } from "@/lib/types.generated";
import type { EdgePatch } from "@/lib/graph/edit";

const TABS: { id: InspectorTab; label: string }[] = [
  { id: "overview", label: "概览" },
  { id: "state", label: "State" },
  { id: "tools", label: "工具" },
];

export interface InspectorProps {
  nodeId: string | null;
  view: RunView;
  part?: NodeSummary;
  /** 选中的边（含条件边）；选中条件边时自动切到 Route tab。 */
  edge?: EdgeSpec | null;
  /** 条件边编辑（Q9 D103）：需要整张图的目标候选与可用路由清单。 */
  document?: GraphDocument | null;
  routers?: RouterSummary[];
  /** D128：可选的能力包目录与"挂包"写入（document.packs）。 */
  packs?: { slug: string; label: string }[];
  onPacksChange?: (packs: string[]) => void;
  /** D161：场景存/取要连运行输入一起换，所以 task 由页面穿进来。 */
  task?: string;
  onTaskChange?: (task: string) => void;
  onPatchEdge?: (edgeId: string, patch: EdgePatch) => void;
  onMakeConditional?: (edgeId: string, routerId: string, labels: string[]) => void;
  onMakeStatic?: (edgeId: string) => void;
  onClose?: () => void;
}

export function Inspector({
  nodeId,
  view,
  part,
  edge,
  document,
  routers = [],
  packs = [],
  onPacksChange,
  task = "",
  onTaskChange,
  onPatchEdge,
  onMakeConditional,
  onMakeStatic,
}: InspectorProps) {
  const tab = useSelectionStore((state) => state.inspectorTab);
  const setTab = useSelectionStore((state) => state.setInspectorTab);
  const run = nodeId ? view.nodes[nodeId] : undefined;
  const deltas = view.stateDeltas.filter((delta) => !nodeId || delta.nodeId === nodeId);
  const tools = view.tools.filter((tool) => !nodeId || tool.nodeId === nodeId);
  const hasRoutes = view.routeDecisions.length > 0 || Boolean(edge?.router);
  const lastSelectedEdge = useRef<string | null>(null);
  // S12：停在审批时才有中断视图；现场一换（新的 interrupt_id）就把面板翻过去，
  // 不然用户得先猜到哪一格才能点同意。
  const pendingInterrupt = useRunStore((state) => state.pendingInterrupt);
  const runId = useRunStore((state) => state.runId);
  const lastInterrupt = useRef<string | null>(null);
  // S13 配置面板直接读编辑器 store：这里的动作全是文档级编辑（写/删一个 config 键），
  // 走 props 要把三个回调一路从页面穿到窄屏抽屉，反而更容易漂。
  const simpleMode = useEditorStore((state) => state.simpleMode);
  const toggleSimpleMode = useEditorStore((state) => state.toggleSimpleMode);
  const patchNodeConfig = useEditorStore((state) => state.patchNodeConfig);
  const deleteNodeConfigKey = useEditorStore((state) => state.deleteNodeConfigKey);
  const setNodeConfig = useEditorStore((state) => state.setNodeConfig);
  const [jsonOpen, setJsonOpen] = useState(false);
  const effectiveConfigs = useEditorStore((state) => state.effectiveConfigs);
  const configBaseline = useEditorStore((state) => state.configBaseline);
  const nodeConfig = useMemo(() => {
    const instance = (document?.nodes ?? []).find((item) => item.id === nodeId);
    return instance ? { ...instance.config } : {};
  }, [document, nodeId]);
  // D159：审批零件的两个 schema 名以 document.interrupts 为权威，面板只给镜像不给编辑
  const schemaMirror = useMemo<Record<string, unknown>>(() => {
    const spec = nodeId ? (document?.interrupts?.[nodeId] ?? null) : null;
    if (!spec || part?.id !== "human") return {};
    return { request_schema: spec.payload_schema, decision_schema: spec.resume_schema };
  }, [document, nodeId, part]);

  useEffect(() => {
    const id = edge?.id ?? null;
    if (id === lastSelectedEdge.current) return;
    lastSelectedEdge.current = id;
    if (id && edge?.router) setTab("route");
    else if (id === null && (tab === "route" || tab === "edge")) setTab("overview");
  }, [edge, setTab, tab]);

  useEffect(() => {
    const id = pendingInterrupt?.interrupt_id ?? null;
    if (id === lastInterrupt.current) return;
    lastInterrupt.current = id;
    if (id) setTab("interrupt");
    else if (tab === "interrupt") setTab("overview");
  }, [pendingInterrupt, setTab, tab]);

  const tabs = [...TABS];
  if (hasRoutes) tabs.push({ id: "route", label: "Route" });
  if (edge) tabs.push({ id: "edge", label: "边" });
  if (pendingInterrupt) tabs.push({ id: "interrupt", label: "中断" });
  // 有 config_schema 才有配置 tab（没参数的零件不放空 tab，同 D82 的纪律）
  const hasConfig = Boolean(nodeId && part?.config_schema);
  if (hasConfig) tabs.push({ id: "config", label: "配置" });
  // S14：Mock 面板（分支指定 + 故障注入 + 覆盖率）。它属于"这次怎么跑"，不属于图定义。
  if (document) tabs.push({ id: "mock", label: "Mock" });

  return (
    <section aria-labelledby="inspector-heading" className="flex min-h-0 flex-1 flex-col gap-2">
      <div className="flex items-center justify-between">
        <h2 id="inspector-heading" className="text-sm font-semibold text-slate-700">
          检查器{nodeId ? ` · ${nodeId}` : " · 全部节点"}
        </h2>
        <span className="text-[10px] text-slate-500">
          {view.mock ? "Mock 运行" : view.status ? "真实运行" : "未运行"}
        </span>
      </div>

      <div role="tablist" className="flex gap-1">
        {tabs.map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={tab === item.id}
            onClick={() => setTab(item.id)}
            className={cn(
              "rounded px-2 py-1 text-[11px]",
              tab === item.id ? "bg-slate-900 text-white" : "bg-white text-slate-600",
            )}
          >
            {item.label}
          </button>
        ))}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {tab === "overview" ? (
          <dl className="grid grid-cols-2 gap-x-2 gap-y-1 text-[11px]" data-testid="inspector-overview">
            <dt className="text-slate-500">节点</dt>
            <dd className="font-mono text-slate-800">{nodeId ?? "未选中"}</dd>
            <dt className="text-slate-500">零件</dt>
            <dd className="font-mono text-slate-800">
              {part ? `${part.id}@${part.version}` : "—"}
            </dd>
            <dt className="text-slate-500">运行状态</dt>
            <dd className="text-slate-800">{run?.status ?? "idle"}</dd>
            <dt className="text-slate-500">attempt</dt>
            <dd className="font-mono text-slate-800">{run?.attempt ?? 1}</dd>
            <dt className="text-slate-500">工具调用</dt>
            <dd className="font-mono text-slate-800">{run?.toolCalls ?? 0}</dd>
            <dt className="text-slate-500">耗时</dt>
            <dd className="text-slate-800">
              {run?.durationMs == null ? "模拟节奏（Mock 不报耗时）" : `${run.durationMs} ms`}
            </dd>
            {run?.error ? (
              <>
                <dt className="text-slate-500">错误</dt>
                <dd className="text-error">{run.error}</dd>
              </>
            ) : null}
          </dl>
        ) : null}

        {/* D165：real 运行的 token 在检查器逐字流出来（时间线仍按节点聚合，不逐 token 成 span） */}
        {tab === "overview" ? <TokenStream nodeId={nodeId} /> : null}

        {tab === "overview" && !nodeId ? (
          /* D128：给图挂包的最小入口——勾选即写 document.packs，保存后 /api/graphs 的
             pack_slugs 才有值。包体装载与生效属 S14，这里不伪装成"已经用上包里的工具"。 */
          <div className="flex flex-col gap-1" data-testid="pack-picker">
            <span className="text-[11px] font-medium text-slate-700">给图挂包</span>
            {packs && packs.length > 0 ? (
              <div className="flex flex-wrap gap-2">
                {packs.map((pack) => {
                  const checked = (document?.packs ?? []).includes(pack.slug);
                  return (
                    <label
                      key={pack.slug}
                      className="flex items-center gap-1 rounded border border-slate-200 px-1.5 py-0.5 text-[11px]"
                      data-testid={`pack-option-${pack.slug}`}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(event) =>
                          onPacksChange?.(
                            event.target.checked
                              ? [...(document?.packs ?? []), pack.slug]
                              : (document?.packs ?? []).filter((slug) => slug !== pack.slug),
                          )
                        }
                      />
                      <span>{pack.label}</span>
                      <span className="font-mono text-slate-500">{pack.slug}</span>
                    </label>
                  );
                })}
              </div>
            ) : (
              <p className="text-[11px] text-slate-500">
                还没有能力包：先用 PUT /api/packs/&lt;slug&gt; 写入（包目录来自 GET /api/packs）。
              </p>
            )}
          </div>
        ) : null}

        {tab === "state" ? (
          <div className="h-full overflow-y-auto">
            <StateDiff deltas={deltas} />
          </div>
        ) : null}

        {tab === "tools" ? <ToolsTab tools={tools} /> : null}

        {tab === "route" ? <RouteTab decisions={view.routeDecisions} edge={edge} /> : null}

        {tab === "interrupt" && pendingInterrupt && runId ? (
          <InterruptTab runId={runId} interrupt={pendingInterrupt} />
        ) : null}

        {tab === "config" && nodeId && part ? (
          <div className="flex flex-col gap-3" data-testid="config-tab">
            <ModeSwitch
              mode={simpleMode ? "simple" : "advanced"}
              schema={part.config_schema}
              config={nodeConfig}
              prefilled={nodeId ? (configBaseline[nodeId] ?? {}) : {}}
              onModeChange={(mode) => {
                if ((mode === "simple") !== simpleMode) toggleSimpleMode();
              }}
            />
            {simpleMode ? (
              <SimpleForm
                schema={part.config_schema}
                config={nodeConfig}
                effective={effectiveConfigs}
                nodeId={nodeId}
                mirror={schemaMirror}
                onChange={(key, value) => patchNodeConfig(nodeId, { [key]: value })}
                onReset={(key) => deleteNodeConfigKey(nodeId, key)}
              />
            ) : (
              <AdvancedForm
                schema={part.config_schema}
                config={nodeConfig}
                effective={effectiveConfigs}
                nodeId={nodeId}
                mirror={schemaMirror}
                onChange={(key, value) => patchNodeConfig(nodeId, { [key]: value })}
                onReset={(key) => deleteNodeConfigKey(nodeId, key)}
              />
            )}

            {/* D142：整段配置的 JSON 视图（本地 JsonSchema 校验 + 行列映射 + 禁表达式） */}
            {jsonOpen ? (
              <JsonEditor
                schema={part.config_schema}
                value={JSON.stringify(nodeConfig, null, 2)}
                onApply={(next) => setNodeConfig(nodeId, next)}
              />
            ) : (
              <button
                type="button"
                onClick={() => setJsonOpen(true)}
                data-testid="config-json-open"
                className="self-start rounded border border-slate-200 bg-white px-2 py-0.5 text-[11px] text-slate-600"
              >
                用 JSON 编辑本节点配置
              </button>
            )}
          </div>
        ) : null}

        {tab === "mock" && document ? (
          <div className="flex flex-col gap-3" data-testid="mock-tab">
            <BranchPicker document={document} nodeId={nodeId} />
            <FaultsForm />
            {/* D161：脚本编辑器（与上面两件双向同步）+ 场景存/取 */}
            <MockScriptEditor />
            <ScenarioPanel task={task} onTaskChange={(next) => onTaskChange?.(next)} />
            <CoveragePanel graphId={document.graph_id} runId={runId} />
          </div>
        ) : null}

        {tab === "edge" ? (
          <EdgeTab
            edge={edge ?? null}
            document={document ?? null}
            routers={routers}
            onPatch={(edgeId, patch) => onPatchEdge?.(edgeId, patch)}
            onMakeConditional={(edgeId, routerId, labels) =>
              onMakeConditional?.(edgeId, routerId, labels)
            }
            onMakeStatic={(edgeId) => onMakeStatic?.(edgeId)}
          />
        ) : null}
      </div>
    </section>
  );
}
