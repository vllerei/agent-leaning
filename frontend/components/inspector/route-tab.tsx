"use client";

/**
 * Route tab（Q7 §3.4）：这次运行在条件边上的实际选择。
 *
 * 数据全部来自 `route_decision` 归约结果（payload 只有 router/label/reason/alternatives，
 * 契约冻结）；边 id 由 `routeIndex(document)` 按 `节点|label` 对齐，未走分支即
 * `alternatives`。Mock 脚本指定的分支标 `scripted`（来源：同节点的 `mock_generated`）。
 */

import type { RouteDecisionView } from "@/lib/run/reducer";
import type { EdgeSpec } from "@/lib/types.generated";

import { cn } from "@/lib/utils/cn";

export interface RouteTabProps {
  decisions: RouteDecisionView[];
  /** 选中的边（点条件边分支时传入）；未选中则展示整张图的全部路由。 */
  edge?: EdgeSpec | null;
}

export function RouteTab({ decisions, edge }: RouteTabProps) {
  const scoped = edge ? decisions.filter((item) => item.nodeId === edge.source) : decisions;

  if (scoped.length === 0) {
    return (
      <p className="rounded-md border border-dashed border-slate-300 px-3 py-6 text-center text-xs text-slate-500">
        这次运行还没有路由决策。运行后这里显示每条条件边走过哪个 label、为什么、以及未走的分支。
      </p>
    );
  }

  const labels = edge?.routes ? Object.keys(edge.routes) : null;
  const taken = new Set(scoped.map((item) => item.label));

  return (
    <div className="flex flex-col gap-2 text-[11px]" data-testid="route-tab">
      {labels ? (
        <ul className="flex flex-wrap gap-1" data-testid="route-branches">
          {labels.map((label) => (
            <li
              key={label}
              className={cn(
                "rounded px-1.5 py-0.5 font-mono",
                taken.has(label) ? "bg-green-50 text-green-800" : "bg-slate-100 text-slate-500",
              )}
              data-testid={`route-branch-${label}`}
            >
              {taken.has(label) ? "✓" : "·"} {label}
              {taken.has(label) ? "" : "（未走）"}
            </li>
          ))}
        </ul>
      ) : null}

      <ol className="flex flex-col gap-2">
        {scoped.map((item) => (
          <li
            key={item.seq}
            className="rounded border border-slate-200 bg-white p-2"
            data-testid={`route-decision-${item.seq}`}
          >
            <div className="flex items-center justify-between">
              <span className="font-mono text-slate-800">
                seq {item.seq} · {item.nodeId} → {item.label}
              </span>
              {item.scripted ? (
                <span className="rounded bg-violet-50 px-1 text-violet-800" title="由 Mock 脚本指定">
                  scripted
                </span>
              ) : null}
            </div>
            <p className="mt-1 text-slate-600">理由：{item.reason ?? "（事件未给出）"}</p>
            <p className="text-slate-500">
              路由：{item.router || "—"} · 未走分支：
              {item.alternatives.length
                ? item.alternatives
                    .map((alt) => `${alt.label}${alt.score == null ? "" : `(${alt.score})`}`)
                    .join("、")
                : "无"}
            </p>
          </li>
        ))}
      </ol>
    </div>
  );
}
