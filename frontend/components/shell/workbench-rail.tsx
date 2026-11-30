"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { PartItem } from "@/components/palette/part-item";
import { cn } from "@/lib/utils/cn";
import type {
  GraphDocument,
  NodeSummary,
  ReducerSummary,
  RouterSummary,
} from "@/lib/types.generated";

type WorkbenchMode = "design" | "demo";
type Category = "agent" | "library" | "budget" | "state" | "settings" | "fault" | "run";

const CATEGORY_META: Record<
  Exclude<Category, "run">,
  { label: string; hint: string; icon: string }
> = {
  agent: { label: "Agent 编排", hint: "节点与端口", icon: "M4 7h16M4 12h10M4 17h7" },
  library: { label: "节点库", hint: "路由 / reducer", icon: "M4 5h6v6H4zM14 5h6v6h-6zM4 13h6v6H4zM14 13h6v6h-6z" },
  budget: { label: "运行预算", hint: "步数 / 工具", icon: "M4 19V9m5 10V5m5 14v-7m5 7V8" },
  state: { label: "状态与记忆", hint: "channels", icon: "M5 5h14v5H5zM5 14h14v5H5z" },
  fault: { label: "异常演示", hint: "待接入", icon: "M12 3l9 16H3zM12 9v4M12 16h.01" },
  settings: { label: "设置", hint: "保存 / 导出", icon: "M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4" },
};

const STATE_TYPE_LABEL: Record<string, string> = {
  string: "str",
  number: "num",
  boolean: "bool",
  object: "obj",
  list: "list",
  messages: "msgs",
};

function RailIcon({ path }: { path: string }) {
  return (
    <svg viewBox="0 0 24 24" className="h-[15px] w-[15px]" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={path} />
    </svg>
  );
}

function SectionTitle({ children }: { children: ReactNode }) {
  return (
    <h3 className="mb-2 mt-3 first:mt-0 text-[9px] font-semibold uppercase tracking-[0.12em] text-faint">
      {children}
    </h3>
  );
}

export interface WorkbenchRailProps {
  document: GraphDocument;
  nodes: NodeSummary[];
  routers: RouterSummary[];
  reducers: ReducerSummary[];
  packs: { slug: string; label: string }[];
  onPacksChange: (packs: string[]) => void;
  dirty: boolean;
  saving: boolean;
  exporting: boolean;
  onSave: () => void;
  onExport: () => void;
  runId: string | null;
  runStatus: string | null;
  connection: string;
  eventCount: number;
  running: boolean;
  onCancelRun: () => void;
  /** 选中节点/边时收起浮层，避免盖住画布上的空白点击和预算 HUD。 */
  selectionKey: string;
}

/**
 * Blender 式左侧工作台：76px 图标栏 + 绝对定位的分类浮层。
 * 浮层盖在画布上，不再永久占用第二列；内容全部来自真实 document / catalog。
 */
export function WorkbenchRail({
  document,
  nodes,
  routers,
  reducers,
  packs,
  onPacksChange,
  dirty,
  saving,
  exporting,
  onSave,
  onExport,
  runId,
  runStatus,
  connection,
  eventCount,
  running,
  onCancelRun,
  selectionKey,
}: WorkbenchRailProps) {
  const [mode, setMode] = useState<WorkbenchMode>("design");
  const [category, setCategory] = useState<Category>("agent");
  const [open, setOpen] = useState(true);
  const lastSelection = useRef(selectionKey);

  useEffect(() => {
    if (selectionKey === lastSelection.current) return;
    lastSelection.current = selectionKey;
    setOpen(false);
  }, [selectionKey]);

  const channels = Object.entries(document.state.channels).sort(([a], [b]) => a.localeCompare(b));
  const limits = document.limits;

  const switchMode = (next: WorkbenchMode) => {
    setMode(next);
    setCategory(next === "demo" ? "run" : "agent");
    setOpen(true);
  };

  const choose = (next: Category) => {
    if (category === next && open) {
      setOpen(false);
      return;
    }
    setCategory(next);
    setOpen(true);
  };

  const designCategories = Object.keys(CATEGORY_META) as Exclude<Category, "run">[];
  const panelTitle =
    category === "run"
      ? "运行监视"
      : CATEGORY_META[category as Exclude<Category, "run">]?.label ?? "工作台";

  return (
    <aside
      className="relative z-30 hidden w-[76px] shrink-0 flex-col items-center border-r border-line bg-white/85 py-2 lg:flex"
      data-testid="workbench-rail"
      aria-label="工作台"
    >
      <div className="flex w-[62px] flex-col gap-1 border-b border-line/70 pb-2">
        <button
          type="button"
          onClick={() => switchMode("design")}
          className={cn(
            "flex flex-col items-center gap-0.5 rounded-lg border px-1 py-1.5 text-[8px] transition",
            mode === "design"
              ? "border-brand-line bg-brand-soft font-semibold text-brand-ink"
              : "border-line bg-white text-muted hover:text-ink",
          )}
          aria-pressed={mode === "design"}
          title="设计模式：编排节点与端口"
        >
          <RailIcon path="M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4" />
          设计
        </button>
        <button
          type="button"
          onClick={() => switchMode("demo")}
          className={cn(
            "flex flex-col items-center gap-0.5 rounded-lg border px-1 py-1.5 text-[8px] transition",
            mode === "demo"
              ? "border-brand-line bg-brand-soft font-semibold text-brand-ink"
              : "border-line bg-white text-muted hover:text-ink",
          )}
          aria-pressed={mode === "demo"}
          title="演示模式：查看运行与诊断"
        >
          <RailIcon path="M8 5l11 7-11 7z" />
          演示
        </button>
      </div>

      <nav className="mt-1 flex min-h-0 w-full flex-1 flex-col items-center gap-0.5 overflow-y-auto" aria-label="工作台分类">
        {(mode === "design" ? designCategories : (["run"] as Category[])).map((key) => {
          const meta = key === "run"
            ? { label: "运行", hint: "监视", icon: "M8 5l11 7-11 7z" }
            : CATEGORY_META[key as Exclude<Category, "run">];
          return (
            <button
              key={key}
              type="button"
              onClick={() => choose(key)}
              className={cn(
                "flex w-[62px] flex-col items-center gap-0.5 rounded-lg px-0.5 py-1.5 text-[7.5px] leading-tight transition",
                open && category === key
                  ? "bg-brand-soft font-semibold text-brand-ink shadow-[inset_0_0_0_1px_#dbe7ff]"
                  : "text-muted hover:bg-slate-50 hover:text-ink",
              )}
              aria-pressed={open && category === key}
              title={`${meta.label} · ${meta.hint}`}
            >
              <RailIcon path={meta.icon} />
              {meta.label}
            </button>
          );
        })}
      </nav>

      <Link
        href="/"
        className="mt-1 flex w-[62px] flex-col items-center gap-0.5 rounded-lg px-0.5 py-1.5 text-[7.5px] text-faint hover:bg-slate-50 hover:text-ink"
        title="返回工作区"
      >
        <RailIcon path="M10 5L4 11l6 6M4 11h16" />
        返回
      </Link>

      {open ? (
        <section className="workbench-flyout-enter absolute left-[76px] top-0 z-30 flex h-full w-[236px] flex-col border-r border-line bg-white/95 shadow-float backdrop-blur">
          <header className="flex items-start justify-between gap-2 border-b border-line/70 px-3 pb-2 pt-2.5">
            <div className="min-w-0">
              <h2 className="truncate text-[11px] font-semibold text-ink">{panelTitle}</h2>
              <p className="mt-0.5 text-[8px] text-faint">
                {category === "run"
                  ? "当前运行与事件，输入/运行在右侧"
                  : "拖节点到画布；点画布节点看检查器"}
              </p>
            </div>
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="rounded-md px-1.5 py-0.5 text-sm leading-none text-faint hover:bg-slate-100 hover:text-ink"
              aria-label="收起工作台"
            >
              ×
            </button>
          </header>

          <div className="min-h-0 flex-1 overflow-y-auto p-2.5">
            {category === "agent" ? (
              <>
                <div className="mb-2 flex items-center justify-between text-[9px] text-faint">
                  <span>{nodes.length} 个节点零件</span>
                  <span>拖入画布</span>
                </div>
                {nodes.length > 0 ? (
                  <ul className="flex flex-col gap-1.5">
                    {nodes.map((part) => (
                      <PartItem key={`${part.id}@${part.version}`} part={part} />
                    ))}
                  </ul>
                ) : (
                  <p className="rounded-lg border border-dashed border-line px-2 py-5 text-center text-[10px] text-faint">
                    零件目录为空
                  </p>
                )}
                <p className="mt-2 text-[8.5px] leading-relaxed text-faint">
                  端口类型与配置 schema 来自后端零件目录。新增节点后记得保存 revision。
                </p>
                <SectionTitle>给图挂包</SectionTitle>
                <div className="flex flex-col gap-1" data-testid="pack-picker">
                  {packs.length > 0 ? (
                    packs.map((pack) => {
                      const checked = (document.packs ?? []).includes(pack.slug);
                      return (
                        <label
                          key={pack.slug}
                          className="flex items-center gap-1.5 rounded-lg border border-line bg-white px-2 py-1 text-[9px]"
                          data-testid={`pack-option-${pack.slug}`}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={(event) =>
                              onPacksChange(
                                event.target.checked
                                  ? [...(document.packs ?? []), pack.slug]
                                  : (document.packs ?? []).filter((slug) => slug !== pack.slug),
                              )
                            }
                          />
                          <span className="min-w-0 flex-1 truncate text-slate-700">{pack.label}</span>
                          <span className="font-mono text-[8px] text-faint">{pack.slug}</span>
                        </label>
                      );
                    })
                  ) : (
                    <p className="text-[8.5px] leading-relaxed text-faint">
                      还没有能力包：先用 PUT /api/packs/&lt;slug&gt; 写入。
                    </p>
                  )}
                </div>
              </>
            ) : null}

            {category === "library" ? (
              <>
                <SectionTitle>条件路由</SectionTitle>
                {routers.length > 0 ? (
                  <ul className="flex flex-col gap-1.5">
                    {routers.map((router) => (
                      <li key={`${router.id}@${router.version}`} className="rounded-lg border border-line bg-white px-2 py-1.5" data-testid={`router-${router.id}`}>
                        <div className="flex items-baseline justify-between gap-1">
                          <span className="truncate text-[10px] font-medium text-ink">{router.title}</span>
                          <span className="shrink-0 font-mono text-[8px] text-faint">{router.id}@{router.version}</span>
                        </div>
                        <p className="mt-0.5 line-clamp-2 text-[8.5px] leading-relaxed text-faint">{router.description}</p>
                        <div className="mt-1 flex flex-wrap gap-1">
                          {router.labels.map((label) => (
                            <span key={label} className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[8px] text-slate-600">{label}</span>
                          ))}
                        </div>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-[9px] text-faint">未注册路由</p>
                )}
                <SectionTitle>Reducer 白名单</SectionTitle>
                <div className="flex flex-wrap gap-1">
                  {reducers.map((reducer) => (
                    <span key={reducer.id} className="rounded border border-line bg-white px-1.5 py-0.5 font-mono text-[8px] text-slate-600" title={reducer.accepts.join(" / ")}>
                      {reducer.id}<span className="ml-1 text-faint">{reducer.accepts.join("/")}</span>
                    </span>
                  ))}
                </div>
                <p className="mt-2 text-[8.5px] leading-relaxed text-faint">
                  节点仍从「Agent 编排」拖入；这里只展开后端路由与 reducer 契约。
                </p>
              </>
            ) : null}

            {category === "budget" ? (
              <>
                <SectionTitle>图级运行上限</SectionTitle>
                <dl className="grid grid-cols-[1fr_auto] gap-x-2 gap-y-1.5 text-[9px]">
                  {[
                    ["max_steps", limits?.max_steps],
                    ["max_nodes", limits?.max_nodes],
                    ["node_timeout_s", limits?.node_timeout_s],
                    ["max_parallel", limits?.max_parallel],
                    ["max_tool_calls", limits?.max_tool_calls],
                  ].map(([label, value]) => (
                    <div key={String(label)} className="contents">
                      <dt className="text-faint">{label}</dt>
                      <dd className="text-right font-mono text-slate-700">{value ?? "—"}</dd>
                    </div>
                  ))}
                </dl>
                <div className="mt-3 rounded-lg border border-brand-line/60 bg-brand-soft/60 px-2 py-1.5 text-[8.5px] leading-relaxed text-slate-600">
                  运行级 <span className="font-mono">max_tokens</span> / <span className="font-mono">max_cost_usd</span> 在右侧 composer 切到真实模式后填写；Mock 不计成本。
                </div>
              </>
            ) : null}

            {category === "state" ? (
              <>
                <div className="mb-2 flex items-center justify-between text-[9px] text-faint">
                  <span>{channels.length} 个通道</span>
                  <span>run / thread</span>
                </div>
                <ul className="flex flex-col gap-1">
                  {channels.map(([name, spec]) => (
                    <li key={name} className="rounded-lg border border-line bg-white px-2 py-1.5">
                      <div className="flex items-baseline justify-between gap-1">
                        <span className="truncate font-mono text-[9.5px] text-slate-800">{name}</span>
                        <span className="shrink-0 rounded bg-slate-100 px-1 py-0.5 font-mono text-[8px] text-slate-600" title={spec.type}>
                          {STATE_TYPE_LABEL[spec.type] ?? spec.type}
                        </span>
                      </div>
                      <div className="mt-0.5 flex items-center justify-between text-[8px] text-faint">
                        <span>reducer {spec.reducer}</span>
                        <span>{spec.scope ?? "run"}{spec.public ? " · public" : ""}</span>
                      </div>
                    </li>
                  ))}
                </ul>
                <p className="mt-2 text-[8.5px] leading-relaxed text-faint">
                  运行后的 before/after 与 writer 在右侧「检查」或快照里看，不在画布上猜。
                </p>
              </>
            ) : null}

            {category === "fault" ? (
              <div className="flex flex-col items-center gap-2 rounded-xl border border-dashed border-line bg-surface/50 px-3 py-8 text-center">
                <span className="grid h-9 w-9 place-items-center rounded-xl bg-amber-50 text-[14px] text-amber-600">!</span>
                <p className="text-[10px] font-medium text-slate-600">异常演示待接入</p>
                <p className="text-[8.5px] leading-relaxed text-faint">
                  后续在这里放限流、断流、阻断与离谱审查；现在不展示旧前端的注入面板。
                </p>
              </div>
            ) : null}

            {category === "settings" ? (
              <>
                <SectionTitle>图</SectionTitle>
                <button
                  type="button"
                  onClick={onSave}
                  disabled={saving}
                  className="mb-1 w-full rounded-lg bg-brand px-2 py-1.5 text-[9.5px] font-semibold text-white shadow-[0_8px_16px_-12px_rgba(59,110,246,.9)] disabled:opacity-50"
                >
                  {saving ? "保存中…" : "保存 revision（Ctrl+S）"}
                </button>
                <button
                  type="button"
                  onClick={onExport}
                  disabled={exporting}
                  className="mb-1 w-full rounded-lg border border-line bg-white px-2 py-1.5 text-[9px] text-slate-600 hover:bg-slate-50 disabled:opacity-50"
                >
                  {exporting ? "导出中…" : "导出 L1 定义包"}
                </button>
                <p className="mb-2 text-[8.5px] leading-relaxed text-faint">
                  {dirty ? "有未保存修改；运行使用已保存的 revision。" : "已保存。"}
                </p>
                <SectionTitle>资源</SectionTitle>
                <Link href="/packs" className="block rounded-lg border border-line bg-white px-2 py-1.5 text-[9px] text-slate-600 hover:bg-slate-50">
                  能力包目录
                </Link>
                <Link href="/" className="mt-1 block rounded-lg border border-line bg-white px-2 py-1.5 text-[9px] text-slate-600 hover:bg-slate-50">
                  工作区 / 运行记录
                </Link>
              </>
            ) : null}

            {category === "run" ? (
              <>
                <div className="flex items-center gap-2 rounded-lg border border-line bg-white px-2 py-1.5">
                  <span
                    className={cn(
                      "h-1.5 w-1.5 rounded-full",
                      running ? "animate-pulse bg-brand" : runStatus ? "bg-ok" : "bg-slate-300",
                    )}
                  />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[10px] font-medium text-ink">
                      {runStatus ?? "未运行"}
                    </div>
                    <div className="truncate font-mono text-[8px] text-faint">
                      {runId ? runId.slice(0, 18) : "还没有 run"} · {connection}
                    </div>
                  </div>
                </div>
                <dl className="mt-2 grid grid-cols-[1fr_auto] gap-x-2 gap-y-1.5 text-[9px]">
                  <dt className="text-faint">事件</dt>
                  <dd className="text-right font-mono text-slate-700">{eventCount}</dd>
                  <dt className="text-faint">模式</dt>
                  <dd className="text-right text-slate-700">由右侧 composer 决定</dd>
                  <dt className="text-faint">快照</dt>
                  <dd className="text-right text-slate-700">画布左下角</dd>
                </dl>
                <div className="mt-2 flex flex-col gap-1">
                  <button
                    type="button"
                    onClick={onCancelRun}
                    disabled={!running}
                    className="w-full rounded-lg border border-red-200 bg-red-50 px-2 py-1.5 text-[9px] text-red-800 hover:bg-red-100 disabled:opacity-40"
                  >
                    取消当前运行
                  </button>
                  {runId ? (
                    <Link href={`/runs/${runId}`} className="w-full rounded-lg border border-line bg-white px-2 py-1.5 text-center text-[9px] text-slate-600 hover:bg-slate-50">
                      打开运行回放
                    </Link>
                  ) : null}
                </div>
                <p className="mt-2 text-[8.5px] leading-relaxed text-faint">
                  运行输入、Mock/真实、预算和 pacing 在右侧 composer；这里只看当前状态与事件。
                </p>
              </>
            ) : null}
          </div>
        </section>
      ) : null}
    </aside>
  );
}
