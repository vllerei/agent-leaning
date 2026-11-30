"use client";

/**
 * 条件边编辑（Q9 D103）：MVP 的 react 拓扑必须能在 UI 里建出来，
 * 不能只靠模板/API。选中一条边 → 选 router → 逐个 label 指目标。
 *
 * 删掉某个 label 的分支是**允许**的：保存草稿自由（Q1 §10.4），
 * 但 `validate(full)` 会回 `ROUTE_INCOMPLETE`，问题面板能点回这条边（D107 坐标是 docId）。
 */

import { END } from "@/lib/graph/edit";
import type { EdgePatch } from "@/lib/graph/edit";
import type { EdgeSpec, GraphDocument, RouterSummary } from "@/lib/types.generated";

export interface EdgeTabProps {
  edge: EdgeSpec | null;
  document?: GraphDocument | null;
  routers: RouterSummary[];
  onPatch: (edgeId: string, patch: EdgePatch) => void;
  onMakeConditional: (edgeId: string, routerId: string, labels: string[]) => void;
  onMakeStatic: (edgeId: string) => void;
}

export function EdgeTab({
  edge,
  document,
  routers,
  onPatch,
  onMakeConditional,
  onMakeStatic,
}: EdgeTabProps) {
  if (!edge || !document) {
    return (
      <p className="rounded-md border border-dashed border-slate-300 px-3 py-6 text-center text-xs text-slate-500">
        在画布上选中一条边，就能把它转成条件边（选路由、给每个分支指目标）。
      </p>
    );
  }

  const nodeIds = document.nodes.map((node) => node.id);
  const targets = [...nodeIds, END];
  const isConditional = Boolean(edge.router || edge.routes);
  const selectedRouter = routers.find((item) => item.id === edge.router);
  const routes = Object.entries(edge.routes ?? {});
  const missing = (selectedRouter?.labels ?? []).filter((label) => !(label in (edge.routes ?? {})));
  const kind = edge.loop ? "循环边" : isConditional ? "条件边" : "静态边";

  return (
    <div className="flex flex-col gap-3 text-[11px]" data-testid="edge-tab">
      <div className="flex items-center justify-between">
        <span className="font-mono text-slate-800">{edge.id}</span>
        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-600" data-testid="edge-kind">
          {kind}
        </span>
      </div>

      <label className="flex flex-col gap-1">
        <span className="text-slate-500">路由（条件边函数）</span>
        <select
          data-testid="edge-router-select"
          className="rounded border border-slate-200 bg-white px-1 py-1 font-mono"
          value={edge.router ?? ""}
          onChange={(event) => {
            const value = event.target.value;
            if (!value) {
              onMakeStatic(edge.id);
              return;
            }
            const router = routers.find((item) => item.id === value);
            onMakeConditional(edge.id, value, router?.labels ?? []);
          }}
        >
          <option value="">（不用路由 · 静态边）</option>
          {routers.map((router) => (
            <option key={`${router.id}@${router.version}`} value={router.id}>
              {router.title}（{router.id}@{router.version} · labels: {router.labels.join("/")}）
            </option>
          ))}
        </select>
      </label>

      {isConditional ? (
        <div className="flex flex-col gap-1" data-testid="edge-routes">
          <span className="text-slate-500">分支 → 目标（label 必须恰好等于路由 labels）</span>
          {routes.map(([label, target]) => (
            <div key={label} className="flex items-center gap-1" data-testid={`edge-route-${label}`}>
              <span className="w-16 shrink-0 truncate font-mono text-slate-700" title={label}>
                {label}
              </span>
              <select
                data-testid={`edge-route-target-${label}`}
                className="min-w-0 flex-1 rounded border border-slate-200 bg-white px-1 py-1 font-mono"
                value={target}
                onChange={(event) =>
                  onPatch(edge.id, { routes: { ...(edge.routes ?? {}), [label]: event.target.value } })
                }
              >
                {targets.map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
              <button
                type="button"
                data-testid={`edge-route-remove-${label}`}
                className="rounded border border-slate-200 bg-white px-1.5 py-1 text-slate-600"
                onClick={() => {
                  const next = { ...(edge.routes ?? {}) };
                  delete next[label];
                  onPatch(edge.id, { routes: next });
                }}
              >
                删
              </button>
            </div>
          ))}
          {missing.length > 0 ? (
            <div className="flex items-center gap-1">
              <select
                data-testid="edge-route-add-select"
                className="min-w-0 flex-1 rounded border border-dashed border-amber-300 bg-amber-50 px-1 py-1 font-mono text-amber-900"
                defaultValue=""
                onChange={(event) => {
                  const label = event.target.value;
                  if (!label) return;
                  onPatch(edge.id, {
                    routes: { ...(edge.routes ?? {}), [label]: nodeIds[0] ?? END },
                  });
                  event.target.value = "";
                }}
              >
                <option value="">补一个缺失分支…</option>
                {missing.map((label) => (
                  <option key={label} value={label}>
                    {label}
                  </option>
                ))}
              </select>
            </div>
          ) : null}
          {missing.length > 0 ? (
            <p className="text-amber-800" data-testid="edge-routes-missing">
              缺 label：{missing.join("/")} —— 保存草稿可以，但运行会被拒（ROUTE_INCOMPLETE）
            </p>
          ) : null}
        </div>
      ) : (
        <label className="flex flex-col gap-1">
          <span className="text-slate-500">目标节点</span>
          <select
            data-testid="edge-target-select"
            className="rounded border border-slate-200 bg-white px-1 py-1 font-mono"
            value={edge.target ?? ""}
            onChange={(event) => onPatch(edge.id, { target: event.target.value })}
          >
            {[...targets, ""].map((option) => (
              <option key={option || "__none__"} value={option}>
                {option || "（未指定）"}
              </option>
            ))}
          </select>
        </label>
      )}

      {edge.loop ? (
        <p className="rounded bg-amber-50 px-2 py-1 text-amber-900" data-testid="edge-loop-info">
          环上界 {edge.loop.max_iterations} 次，计数写 {edge.loop.counter}
          （上限拦截见 Q9 D91；loop 参数编辑属后续薄片）
        </p>
      ) : null}
    </div>
  );
}
