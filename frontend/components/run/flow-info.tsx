"use client";

import { useMemo } from "react";

import { runStatusLabel } from "@/lib/run/labels";
import { cn } from "@/lib/utils/cn";
import type { RunView } from "@/lib/run/reducer";
import type { GraphDocument, RunEvent } from "@/lib/types.generated";

export interface FlowInfoProps {
  document: GraphDocument;
  view: RunView;
  events: RunEvent[];
  playhead: number;
  status: string | null;
}

function lastModelText(events: RunEvent[], limit: number): string {
  const chunks: string[] = [];
  for (const event of events) {
    if (event.seq > limit) break;
    if (event.event === "token" && event.payload) {
      chunks.push(String((event.payload as { text?: unknown }).text ?? ""));
    }
    if (event.event === "node_end" && event.part_id === "model") {
      const outputs = (event.payload as { outputs?: { pending_action?: { text?: unknown } } }).outputs;
      const text = outputs?.pending_action?.text;
      if (typeof text === "string" && text.trim()) return text.trim();
    }
  }
  return chunks.join("").trim();
}

/** 画布上方的实时状态条：当前节点、最近一次模型输出、工具/路由计数。 */
export function FlowInfo({ document, view, events, playhead, status }: FlowInfoProps) {
  const current = useMemo(() => {
    const entries = Object.entries(view.nodes);
    const running = entries.find(([, node]) => node.status === "running" || node.status === "retrying");
    const awaiting = entries.find(([, node]) => node.status === "awaiting_input");
    const last = entries.sort((a, b) => b[1].lastSeq - a[1].lastSeq)[0];
    return running ?? awaiting ?? last ?? null;
  }, [view.nodes]);

  const nodeId = current?.[0] ?? null;
  const node = nodeId ? document.nodes.find((item) => item.id === nodeId) : null;
  const text = useMemo(() => lastModelText(events, Math.max(playhead, 0)), [events, playhead]);
  const tone =
    status === "failed" || current?.[1]?.status === "error"
      ? "border-red-200 bg-red-50/90 text-red-900"
      : current?.[1]?.status === "awaiting_input"
        ? "border-violet-200 bg-violet-50/90 text-violet-900"
        : status === "running"
          ? "border-brand-line bg-brand-soft/90 text-brand-ink"
          : "border-line bg-white/90 text-slate-700";

  return (
    <div
      className={cn(
        "absolute left-1/2 top-3 z-20 w-[320px] max-w-[calc(100%-2rem)] -translate-x-1/2 rounded-xl border px-2.5 py-2 shadow-card backdrop-blur",
        tone,
      )}
      data-testid="flow-info"
    >
      <div className="flex items-center gap-1.5">
        <span
          className={cn(
            "h-1.5 w-1.5 rounded-full",
            status === "running" ? "animate-pulse bg-brand" : status ? "bg-ok" : "bg-slate-300",
          )}
        />
        <span className="text-[9px] font-semibold">
          {status === "running" ? "正在工作中" : runStatusLabel(status)}
        </span>
        <span className="ml-auto font-mono text-[8px] opacity-60">
          {String(view.tools.length)} tools · {String(view.routeDecisions.length)} routes
        </span>
      </div>
      <div className="mt-1 flex items-baseline gap-1.5">
        <span className="text-[10px] font-medium">
          {node?.title ?? node?.part ?? (nodeId ? nodeId : "选择节点开始")}
        </span>
        {nodeId ? <span className="font-mono text-[8px] opacity-60">{nodeId}</span> : null}
      </div>
      <p className="mt-0.5 line-clamp-2 whitespace-pre-wrap break-words text-[9px] leading-relaxed opacity-75">
        {text || (nodeId ? "等待模型输出…" : "拖动节点、连线，然后在右侧运行")}
      </p>
    </div>
  );
}
