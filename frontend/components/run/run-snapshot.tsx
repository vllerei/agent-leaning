"use client";

import Link from "next/link";
import { useMemo, useState } from "react";

import { NODE_STATUS_STYLES } from "@/components/canvas/run-overlay";
import { runStatusLabel } from "@/lib/run/labels";
import { cn } from "@/lib/utils/cn";
import type { ConnectionState, PendingInterrupt } from "@/lib/store/run";
import type { RunView } from "@/lib/run/reducer";
import type { GraphDocument, RunEvent, RunRecord } from "@/lib/types.generated";

export interface RunSnapshotProps {
  document: GraphDocument;
  view: RunView;
  events: RunEvent[];
  playhead: number;
  record: RunRecord | null;
  connection: ConnectionState;
  runId: string | null;
  status: string | null;
  pendingInterrupt: PendingInterrupt | null;
  onSelectNode: (nodeId: string) => void;
}

function nodeTitle(document: GraphDocument, nodeId: string): string {
  const node = document.nodes.find((item) => item.id === nodeId);
  return node?.title ?? node?.part ?? nodeId;
}

function RawJson({ value }: { value: unknown }) {
  return (
    <pre className="mt-1 max-h-56 overflow-auto rounded-md bg-slate-950 px-2 py-1.5 font-mono text-[9px] leading-relaxed text-slate-100">
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

/**
 * Bottom-left run snapshot.
 *
 * This is a view over the existing RunEvent stream and reduced RunView — it does not add
 * runtime semantics. Every section is backed by a real event/payload (node, tool, route,
 * state_delta, interrupt, raw event); summaries are derived, details stay available.
 */
export function RunSnapshot({
  document,
  view,
  events,
  playhead,
  record,
  connection,
  runId,
  status,
  pendingInterrupt,
  onSelectNode,
}: RunSnapshotProps) {
  const [open, setOpen] = useState(false);
  const visibleEvents = useMemo(
    () => events.filter((event) => event.seq <= Math.max(playhead, 0)),
    [events, playhead],
  );

  const chain = useMemo(() => {
    const labels: { key: string; label: string; kind: "node" | "route" | "end"; nodeId?: string }[] = [];
    for (const event of visibleEvents) {
      if (event.event === "node_start" && event.node_id) {
        labels.push({
          key: `n-${event.seq}`,
          label: nodeTitle(document, event.node_id),
          kind: "node",
          nodeId: event.node_id,
        });
      } else if (event.event === "route_decision") {
        const payload = event.payload as { label?: string };
        labels.push({ key: `r-${event.seq}`, label: payload.label ?? "route", kind: "route" });
      } else if (event.event === "run_end") {
        labels.push({ key: "end", label: "结束", kind: "end" });
      }
    }
    return labels;
  }, [document, visibleEvents]);

  const nodeRows = useMemo(
    () =>
      Object.entries(view.nodes)
        .map(([id, node]) => ({ id, node, title: nodeTitle(document, id) }))
        .sort((a, b) => a.id.localeCompare(b.id)),
    [document, view.nodes],
  );

  const interactive = Boolean(runId);
  const tone = status === "failed" || status === "cancelled"
    ? "text-red-700"
    : status === "completed"
      ? "text-ok"
      : status === "awaiting_input"
        ? "text-mock"
        : "text-brand-ink";

  return (
    <div className="absolute bottom-3 left-3 z-20 max-w-[calc(100%_-_1.5rem)]" data-testid="run-snapshot">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className={cn(
          "flex items-center gap-2 rounded-lg border border-line bg-white/95 px-2.5 py-1.5 text-[10px] shadow-card backdrop-blur",
          interactive ? "text-slate-700" : "text-faint",
        )}
        aria-expanded={open}
        data-testid="snapshot-toggle"
      >
        <span className={cn("h-1.5 w-1.5 rounded-full", interactive ? "bg-brand" : "bg-slate-300")} />
        <span className="font-semibold">快照</span>
        <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[8px] text-slate-600">
          {visibleEvents.length}
        </span>
        <span className={cn("max-w-[150px] truncate", tone)}>{runStatusLabel(status)}</span>
      </button>

      {open ? (
        <section
          aria-label="运行快照详情"
          className="absolute bottom-9 left-0 flex max-h-[430px] w-[430px] max-w-[calc(100vw_-_2rem)] flex-col overflow-hidden rounded-xl border border-line bg-white/95 shadow-float backdrop-blur"
          data-testid="run-snapshot-panel"
        >
          <header className="flex items-start justify-between gap-2 border-b border-line/70 px-3 py-2">
            <div className="min-w-0">
              <h2 className="text-[11px] font-semibold text-ink">运行快照</h2>
              <p className="mt-0.5 truncate font-mono text-[8px] text-faint">
                {runId ? `${runId} · seq ${Math.min(playhead, view.lastSeq)}/${view.lastSeq}` : "还没有运行"}
              </p>
            </div>
            <div className="flex shrink-0 items-center gap-1">
              {runId ? (
                <Link href={`/runs/${runId}`} className="rounded border border-line bg-white px-1.5 py-0.5 text-[8.5px] text-slate-600 hover:bg-slate-50">
                  回放
                </Link>
              ) : null}
              <button type="button" onClick={() => setOpen(false)} className="rounded px-1.5 py-0.5 text-sm leading-none text-faint hover:bg-slate-100" aria-label="收起快照">
                ×
              </button>
            </div>
          </header>

          <div className="min-h-0 flex-1 overflow-y-auto px-3 py-2">
            <div className="flex flex-wrap gap-x-3 gap-y-1 text-[8.5px] text-faint">
              <span>状态 <b className={cn("font-mono", tone)}>{runStatusLabel(status)}</b></span>
              <span>模式 <b className="text-slate-700">{view.mock ? "Mock" : "真实"}</b></span>
              <span>连接 <b className="text-slate-700">{connection}</b></span>
              <span>节点 <b className="text-slate-700">{nodeRows.length}</b></span>
              <span>工具 <b className="text-slate-700">{view.tools.length}</b></span>
              <span>路由 <b className="text-slate-700">{view.routeDecisions.length}</b></span>
              <span>状态变化 <b className="text-slate-700">{view.stateDeltas.length}</b></span>
              {record ? <span>rev <b className="text-slate-700">{record.revision}</b></span> : null}
            </div>

            <h3 className="mb-1 mt-3 text-[8px] font-semibold uppercase tracking-[0.12em] text-faint">Agent 链</h3>
            <div className="flex flex-wrap items-center gap-1 rounded-lg border border-brand-line/50 bg-brand-soft/40 px-2 py-1.5">
              {chain.length === 0 ? (
                <span className="text-[8.5px] text-faint">运行后显示节点与路由传递</span>
              ) : (
                chain.slice(0, 32).map((item, index) => (
                  <span key={item.key} className="contents">
                    {index > 0 ? <span className="text-[8px] text-faint">→</span> : null}
                    <button
                      type="button"
                      onClick={() => {
                        if (item.kind === "node" && item.nodeId) onSelectNode(item.nodeId);
                      }}
                      className={cn(
                        "rounded-full border px-1.5 py-0.5 text-[8px]",
                        item.kind === "node"
                          ? "border-line bg-white text-slate-600"
                          : item.kind === "route"
                            ? "border-violet-100 bg-violet-50 text-violet-700"
                            : "border-green-100 bg-green-50 text-green-700",
                      )}
                    >
                      {item.label}
                    </button>
                  </span>
                ))
              )}
              {chain.length > 32 ? <span className="text-[8px] text-faint">…</span> : null}
            </div>

            <h3 className="mb-1 mt-3 text-[8px] font-semibold uppercase tracking-[0.12em] text-faint">节点状态</h3>
            {nodeRows.length === 0 ? (
              <p className="text-[8.5px] text-faint">还没有节点运行</p>
            ) : (
              <ul className="flex flex-col gap-1">
                {nodeRows.map(({ id, node, title }) => {
                  const style = NODE_STATUS_STYLES[node.status];
                  return (
                    <li key={id} className="rounded-md border border-line bg-white px-2 py-1">
                      <button type="button" onClick={() => onSelectNode(id)} className="flex w-full items-center gap-1.5 text-left">
                        <span className={cn("rounded px-1 py-0.5 text-[8px]", style.chip)}>{style.glyph} {style.label}</span>
                        <span className="min-w-0 flex-1 truncate text-[9px] text-slate-700">{title}</span>
                        <span className="shrink-0 font-mono text-[8px] text-faint">{id}</span>
                      </button>
                      {node.error ? (
                        <div className="mt-0.5 text-[8px] text-red-700">{node.error}</div>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            )}

            {pendingInterrupt ? (
              <>
                <h3 className="mb-1 mt-3 text-[8px] font-semibold uppercase tracking-[0.12em] text-faint">等待审批</h3>
                <div className="rounded-lg border border-violet-200 bg-violet-50/60 px-2 py-1.5 text-[8.5px] text-violet-900">
                  <div className="font-mono">{pendingInterrupt.node_id} · {pendingInterrupt.schema}</div>
                  <RawJson value={pendingInterrupt.payload} />
                </div>
              </>
            ) : null}

            {view.routeDecisions.length > 0 ? (
              <>
                <h3 className="mb-1 mt-3 text-[8px] font-semibold uppercase tracking-[0.12em] text-faint">路由决策</h3>
                <ul className="flex flex-col gap-1">
                  {view.routeDecisions.slice(-8).map((route) => (
                    <li key={route.seq} className="rounded-md border border-line bg-white px-2 py-1 text-[8.5px]">
                      <div className="flex flex-wrap items-center gap-1">
                        <span className="font-mono text-faint">#{route.seq}</span>
                        <span className="font-mono text-violet-700">{route.router}</span>
                        <span className="text-slate-700">→ {route.label}</span>
                        {route.scripted ? <span className="rounded bg-violet-50 px-1 text-[7.5px] text-violet-700">scripted</span> : null}
                      </div>
                      {route.reason ? <p className="mt-0.5 text-faint">{route.reason}</p> : null}
                      {route.alternatives.length > 0 ? (
                        <p className="mt-0.5 font-mono text-[8px] text-faint">未走：{route.alternatives.map((item) => item.label).join(" / ")}</p>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </>
            ) : null}

            {view.tools.length > 0 ? (
              <>
                <h3 className="mb-1 mt-3 text-[8px] font-semibold uppercase tracking-[0.12em] text-faint">工具调用</h3>
                <ul className="flex flex-col gap-1">
                  {view.tools.slice(-8).map((tool) => (
                    <li key={tool.callId} className="rounded-md border border-line bg-white px-2 py-1">
                      <div className="flex flex-wrap items-center gap-1 text-[8.5px]">
                        <span className="font-mono text-amber-700">{tool.tool}</span>
                        <span className="font-mono text-faint">{tool.callId}</span>
                        <span className={cn("ml-auto", tool.ok === false ? "text-red-700" : tool.ok ? "text-ok" : "text-faint")}>
                          {tool.ok === false ? "错误" : tool.ok ? "完成" : "调用中"}
                        </span>
                      </div>
                      <details className="mt-0.5">
                        <summary className="cursor-pointer text-[8px] text-faint">参数{Object.keys(tool.args ?? {}).length ? "" : "（空）"}</summary>
                        <RawJson value={tool.args ?? {}} />
                      </details>
                      {tool.error ? <p className="mt-0.5 text-[8px] text-red-700">{tool.error}</p> : null}
                      {tool.result !== undefined ? (
                        <details className="mt-0.5">
                          <summary className="cursor-pointer text-[8px] text-faint">结果</summary>
                          <RawJson value={tool.result} />
                        </details>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </>
            ) : null}

            {view.stateDeltas.length > 0 ? (
              <>
                <h3 className="mb-1 mt-3 text-[8px] font-semibold uppercase tracking-[0.12em] text-faint">状态变化</h3>
                <ul className="flex flex-col gap-1">
                  {view.stateDeltas.slice(-8).map((delta) => (
                    <li key={`${delta.seq}-${delta.channel}`} className="rounded-md border border-line bg-white px-2 py-1 text-[8px]">
                      <div className="flex flex-wrap items-center gap-1">
                        <span className="font-mono text-faint">#{delta.seq}</span>
                        <span className="font-mono text-slate-700">{delta.channel}</span>
                        <span className="text-faint">writer {delta.writer ?? "—"}</span>
                      </div>
                      <details className="mt-0.5">
                        <summary className="cursor-pointer text-faint">before → after{delta.truncated ? " · truncated" : ""}</summary>
                        <RawJson value={{ before: delta.before, after: delta.after }} />
                      </details>
                    </li>
                  ))}
                </ul>
              </>
            ) : null}

            {view.warnings.length > 0 ? (
              <>
                <h3 className="mb-1 mt-3 text-[8px] font-semibold uppercase tracking-[0.12em] text-faint">Warnings</h3>
                <ul className="flex flex-col gap-0.5 text-[8.5px] text-amber-800">
                  {view.warnings.map((warning, index) => <li key={index}>{warning}</li>)}
                </ul>
              </>
            ) : null}

            <h3 className="mb-1 mt-3 text-[8px] font-semibold uppercase tracking-[0.12em] text-faint">原始事件</h3>
            {visibleEvents.length === 0 ? (
              <p className="text-[8.5px] text-faint">还没有事件。</p>
            ) : (
              <ul className="flex flex-col gap-0.5">
                {visibleEvents.slice(-60).map((event) => (
                  <li key={event.seq}>
                    <details>
                      <summary className="cursor-pointer rounded px-1 py-0.5 font-mono text-[8px] text-faint hover:bg-slate-50">
                        #{event.seq} {event.event}{event.node_id ? ` @${event.node_id}` : ""}{event.status ? ` · ${event.status}` : ""}
                      </summary>
                      <RawJson value={event} />
                    </details>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      ) : null}
    </div>
  );
}
