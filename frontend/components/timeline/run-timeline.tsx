"use client";

/**
 * 时间线容器（Q8 §2.2/§2.3）：spans 瀑布 + 循环折叠 + 重试嵌套 + 播放头。
 *
 * - 播放头只改 `playhead`，画布/检查器由页面 selector 同步回滚（V6）；
 * - Mock 的刻度按 seq 等距并标"模拟节奏"，不编造耗时（V5）；
 * - 行数超过 `VIRTUAL_THRESHOLD` 时只渲染视口内的行（V8）。
 */

import { useMemo, useRef, useState, type ReactNode } from "react";

import { GroupHead, LoopFold } from "@/components/timeline/attempt-group";
import { ReplayControls } from "@/components/timeline/replay-controls";
import { SpanRow } from "@/components/timeline/span";
import { TimelineRuler } from "@/components/timeline/timeline-ruler";
import { CLOSURE_LABELS, isMockRun } from "@/lib/run/reducer";
import { awaitGaps, buildSpans, groupSpans, loopRuns, type SpanGroup } from "@/lib/run/spans";
import { useRunStore } from "@/lib/store/run";
import { cn } from "@/lib/utils/cn";

export const VIRTUAL_THRESHOLD = 2000;
export const ROW_HEIGHT = 30;
/** 画布最小可用高度（Q1 §15.2）；展开时间线会让画布低于它就默认折叠（Q9 D110）。 */
export const MIN_CANVAS_HEIGHT = 480;
const TOPBAR_HEIGHT = 60;
export const TIMELINE_HEIGHT = 212;

/** 输出：S7 时间线是否应默认折叠（纯函数，便于单测）。 */
export function shouldCollapseByDefault(viewportHeight: number): boolean {
  return viewportHeight < 900 || viewportHeight - TOPBAR_HEIGHT - TIMELINE_HEIGHT < MIN_CANVAS_HEIGHT;
}

interface Line {
  key: string;
  node: ReactNode;
}

/** 输出：`[start, end)` 行窗口；未超阈值时返回全量（V8 的判定口径，纯函数可单测）。 */
export function visibleWindow(
  rowCount: number,
  scrollTop: number,
  viewportHeight: number,
  rowHeight = ROW_HEIGHT,
  threshold = VIRTUAL_THRESHOLD,
): [number, number] {
  if (rowCount <= threshold) return [0, rowCount];
  const start = Math.max(0, Math.floor(scrollTop / rowHeight) - 10);
  const end = Math.min(rowCount, start + Math.ceil(viewportHeight / rowHeight) + 20);
  return [start, end];
}

/** 输出：时间线的成本说法（D163：mock 无成本口径，real 按 token/USD）。 */
export function describeCost(
  events: { event: string; status?: string | null; payload: Record<string, unknown> }[],
  mock: boolean,
): { text: string; exceeded: boolean } {
  const exceeded = events.some(
    (item) =>
      item.event === "log" &&
      item.status === "error" &&
      (item.payload as { error_code?: string }).error_code === "BUDGET_EXCEEDED",
  );
  if (mock) return { text: "Mock · 不计成本", exceeded: false };
  const end = [...events].reverse().find((item) => item.event === "run_end");
  const usage = end?.payload?.usage as
    | { total_tokens?: number; cost_usd?: number; calls?: number }
    | undefined;
  if (!usage) return { text: exceeded ? "预算超限终止" : "real · 尚无 usage", exceeded };
  const cost = `real · ${usage.total_tokens ?? 0} tokens / $${(usage.cost_usd ?? 0).toFixed(6)} / ${
    usage.calls ?? 0
  } 次调用`;
  return { text: exceeded ? `${cost} · 预算超限终止` : cost, exceeded };
}

export interface RunTimelineProps {
  onSelectNode: (nodeId: string) => void;
  closure?: import("@/lib/run/reducer").ClosureView | null;
}

export function RunTimeline({ onSelectNode, closure }: RunTimelineProps) {
  const events = useRunStore((state) => state.events);
  const playhead = useRunStore((state) => state.playhead);
  const lastSeq = useRunStore((state) => state.lastSeq);
  const runId = useRunStore((state) => state.runId);
  const setPlayhead = useRunStore((state) => state.setPlayhead);
  // D110：矮屏默认折叠，保证画布至少 480px 高
  const [collapsed, setCollapsed] = useState(() =>
    typeof window === "undefined" ? false : shouldCollapseByDefault(window.innerHeight),
  );
  const [openLoops, setOpenLoops] = useState<Set<string>>(new Set());
  const scroller = useRef<HTMLDivElement | null>(null);
  const [scrollTop, setScrollTop] = useState(0);

  const groups = useMemo(() => groupSpans(buildSpans(events)), [events]);
  const gaps = useMemo(() => awaitGaps(events), [events]);
  const mock = useMemo(() => isMockRun(events), [events]);

  const lines = useMemo<Line[]>(() => {
    const runs = loopRuns(groups);
    const runOfGroup = new Map<string, (typeof runs)[number]>();
    for (const run of runs) {
      for (const group of run.groups) runOfGroup.set(group.key, run);
    }
    const emitted = new Set<string>();

    const out: Line[] = [];
    const pushGroup = (group: SpanGroup, lap?: number) => {
      out.push({ key: `gh-${group.key}`, node: <GroupHead group={group} lap={lap} /> });
      for (const [index, span] of group.spans.entries()) {
        out.push({
          key: `span-${span.id}`,
          node: (
            <div className={cn("border-l-2", index > 0 ? "border-amber-200" : "border-transparent")}>
              <SpanRow
                span={span}
                totalSeq={Math.max(lastSeq, 1)}
                depth={index}
                playhead={playhead}
                onSelect={onSelectNode}
              />
            </div>
          ),
        });
      }
    };

    for (const group of groups) {
      const run = runOfGroup.get(group.key);
      if (!run) {
        pushGroup(group);
        continue;
      }
      if (emitted.has(run.key)) continue;
      emitted.add(run.key);
      const open = openLoops.has(run.key);
      out.push({
        key: `loop-${run.key}`,
        node: (
          <LoopFold
            run={run}
            open={open}
            onToggle={() =>
              setOpenLoops((current) => {
                const next = new Set(current);
                if (next.has(run.key)) next.delete(run.key);
                else next.add(run.key);
                return next;
              })
            }
          />
        ),
      });
      if (open) run.groups.forEach((item, index) => pushGroup(item, index + 1));
    }

    for (const gap of gaps) {
      out.push({
        key: `gap-${gap.afterSeq}`,
        node: (
          <div
            className="flex items-center gap-2 border-y border-dashed border-mock/50 bg-violet-50/40 px-2 py-1 text-[11px] text-violet-900"
            data-testid={`await-gap-${gap.afterSeq}`}
          >
            <span className="font-mono">⧖</span>
            等待审批（{gap.nodeId}）：seq {gap.afterSeq} → {gap.beforeSeq}，此段不计入节点耗时
          </div>
        ),
      });
    }
    return out;
  }, [groups, gaps, lastSeq, onSelectNode, openLoops, playhead]);

  const [start, end] = visibleWindow(lines.length, scrollTop, 200);
  const total = lines.length * ROW_HEIGHT;
  const empty = !runId || events.length === 0;
  const cost = useMemo(() => describeCost(events, mock), [events, mock]);

  return (
    <section
      aria-labelledby="timeline-heading"
      className={cn(
        "flex shrink-0 flex-col gap-1 border-t border-slate-200 bg-white px-3 py-2",
        collapsed ? "" : "h-[212px]",
      )}
      data-testid="run-timeline"
    >
      <div className="flex items-center gap-3">
        <h2 id="timeline-heading" className="text-sm font-semibold text-slate-700">
          时间线
        </h2>
        <span className="text-[11px] text-slate-500">
          {empty ? "未运行" : `${groups.length} 组 / ${lines.length} 行 · ${lastSeq} 事件`}
        </span>
        {/* D163：成本口径按模式分叉——Mock 明说"不计成本"，real 报 token/USD/调用数 */}
        {!empty ? (
          <span
            className={cn(
              "rounded px-1.5 py-0.5 text-[10px]",
              cost.exceeded ? "bg-amber-50 text-amber-900" : "bg-slate-100 text-slate-600",
            )}
            data-testid="timeline-cost"
          >
            {cost.text}
          </span>
        ) : null}
        {closure ? (
          <span
            className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-700"
            data-testid="run-closure"
            title={closure.detail}
          >
            收口：{CLOSURE_LABELS[closure.kind]}
          </span>
        ) : null}
        <ReplayControls />
        <button
          type="button"
          data-testid="timeline-toggle"
          aria-expanded={!collapsed}
          onClick={() => setCollapsed((value) => !value)}
          className="ml-auto rounded border border-slate-200 bg-white px-2 py-1 text-[11px] text-slate-600"
        >
          {collapsed ? "展开时间线" : "折叠时间线"}
        </button>
      </div>

      {collapsed ? null : (
        <>
          <TimelineRuler totalSeq={Math.max(lastSeq, 1)} mock={mock} />
          <input
            type="range"
            min={0}
            max={Math.max(lastSeq, 1)}
            step={1}
            value={Math.min(playhead, Math.max(lastSeq, 1))}
            onChange={(event) => setPlayhead(Number(event.target.value))}
            aria-label="播放头（拖动回滚画布与检查器到该 seq）"
            data-testid="timeline-scrubber"
            className="h-2 w-full"
          />
          <div
            ref={scroller}
            onScroll={(event) => setScrollTop(event.currentTarget.scrollTop)}
            className="relative min-h-0 flex-1 overflow-y-auto border border-slate-100"
            data-testid="timeline-rows"
          >
            <div
              className="pointer-events-none absolute top-0 h-full w-px bg-blue-600"
              data-testid="timeline-playhead"
              style={{ left: `calc(14rem + ${(playhead / Math.max(lastSeq, 1)) * 60}%)` }}
            />
            {empty ? (
              <p className="px-3 py-6 text-center text-xs text-slate-500">
                运行后这里显示 span 瀑布：循环按 iteration 折叠、重试按 attempt 嵌套。
              </p>
            ) : (
              <div style={{ height: total }} className="relative" data-testid="timeline-canvas">
                {lines.slice(start, end).map((line, index) => (
                  <div
                    key={line.key}
                    className="absolute left-0 right-0 overflow-hidden"
                    style={{ top: (start + index) * ROW_HEIGHT, height: ROW_HEIGHT }}
                    data-testid="timeline-line"
                  >
                    {line.node}
                  </div>
                ))}
              </div>
            )}
          </div>
        </>
      )}
    </section>
  );
}
