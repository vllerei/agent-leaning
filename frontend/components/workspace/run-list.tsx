"use client";

/**
 * 工作区「最近运行」列表（Q10 §3.2，S11）：真数据 + 过滤 + 行内操作。
 *
 * 之前这里是一块写死的空态面板，等于在骗人；现在数据来自 `GET /api/runs`，
 * 空态只在 `total === 0` 时出现。pin 影响回收（Q1 D20），删除仅对非 pinned 开放。
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { ApiClientError, api } from "@/lib/api";
import type { RunListItem } from "@/lib/types.generated";

type Filter = "all" | "mock" | "real" | "pinned";

const FILTERS: { id: Filter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "mock", label: "Mock" },
  { id: "real", label: "Real" },
  { id: "pinned", label: "pinned" },
];

const STATUS_STYLE: Record<string, string> = {
  completed: "bg-green-50 text-green-800",
  failed: "bg-red-50 text-red-800",
  cancelled: "bg-slate-100 text-slate-600",
  interrupted: "bg-amber-50 text-amber-900",
  running: "bg-blue-50 text-blue-800",
  awaiting_input: "bg-violet-50 text-violet-800",
};

export function RunList() {
  const [filter, setFilter] = useState<Filter>("all");
  const [pendingDelete, setPendingDelete] = useState<string | null>(null);
  const queryClient = useQueryClient();

  const runs = useQuery({
    queryKey: ["runs", filter],
    queryFn: () =>
      api.listRuns({
        limit: 50,
        mode: filter === "mock" || filter === "real" ? filter : undefined,
        pinned: filter === "pinned",
      }),
  });

  const pin = useMutation({
    mutationFn: (input: { runId: string; pinned: boolean }) => api.pinRun(input.runId, input.pinned),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["runs"] });
    },
  });

  const remove = useMutation({
    mutationFn: (runId: string) => api.deleteRun(runId),
    onSuccess: async () => {
      setPendingDelete(null);
      await queryClient.invalidateQueries({ queryKey: ["runs"] });
    },
  });

  const message =
    pin.error instanceof ApiClientError
      ? `${pin.error.code}：${pin.error.message}`
      : remove.error instanceof ApiClientError
        ? `${remove.error.code}：${remove.error.message}`
        : null;

  return (
    <section aria-labelledby="runs-heading" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="runs-heading" className="text-sm font-semibold text-slate-700">
          最近运行
        </h2>
        <div className="flex items-center gap-1" role="group" aria-label="运行列表过滤">
          {FILTERS.map((item) => (
            <button
              key={item.id}
              type="button"
              data-testid={`run-filter-${item.id}`}
              aria-pressed={filter === item.id}
              onClick={() => setFilter(item.id)}
              className={
                filter === item.id
                  ? "rounded bg-slate-900 px-2 py-1 text-[11px] text-white"
                  : "rounded bg-white px-2 py-1 text-[11px] text-slate-600 ring-1 ring-slate-200"
              }
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      {message ? (
        <p className="rounded bg-red-50 px-2 py-1 text-[11px] text-red-900" data-testid="run-list-error">
          {message}
        </p>
      ) : null}

      {runs.isError ? (
        <div className="rounded-md border border-error/40 bg-red-50 px-3 py-2 text-sm text-red-900">
          <p>
            {runs.error instanceof ApiClientError ? runs.error.message : "运行列表加载失败"}
          </p>
          <Button variant="outline" size="sm" className="mt-2" onClick={() => runs.refetch()}>
            重试
          </Button>
        </div>
      ) : null}

      {runs.isSuccess && runs.data.total === 0 ? (
        <div className="rounded-md border border-dashed border-slate-300 px-4 py-10 text-center">
          <p className="text-sm text-slate-600">还没有符合条件的运行</p>
          <p className="mt-1 text-xs text-slate-500">打开一张图，先跑一次 Mock</p>
        </div>
      ) : null}

      {runs.isSuccess && runs.data.runs.length > 0 ? (
        <ul className="divide-y divide-slate-200 rounded-md border border-slate-200 bg-white">
          {runs.data.runs.map((item) => (
            <RunRow
              key={item.run_id}
              item={item}
              busy={pin.isPending || remove.isPending}
              confirmingDelete={pendingDelete === item.run_id}
              onAskDelete={() => setPendingDelete(item.run_id)}
              onCancelDelete={() => setPendingDelete(null)}
              onConfirmDelete={() => remove.mutate(item.run_id)}
              onTogglePin={() =>
                pin.mutate({ runId: item.run_id, pinned: !item.pinned })
              }
            />
          ))}
        </ul>
      ) : null}

      {runs.isSuccess ? (
        <p className="text-[11px] text-slate-500" data-testid="run-list-total">
          共 {runs.data.total} 条运行，显示 {runs.data.runs.length} 条
        </p>
      ) : null}
    </section>
  );
}

function RunRow({
  item,
  busy,
  confirmingDelete,
  onAskDelete,
  onCancelDelete,
  onConfirmDelete,
  onTogglePin,
}: {
  item: RunListItem;
  busy: boolean;
  confirmingDelete: boolean;
  onAskDelete: () => void;
  onCancelDelete: () => void;
  onConfirmDelete: () => void;
  onTogglePin: () => void;
}) {
  return (
    <li className="flex items-center gap-3 px-3 py-2.5" data-testid={`run-row-${item.run_id}`}>
      <span
        className={cnStatus(item.status)}
        data-testid={`run-row-status-${item.run_id}`}
      >
        {item.status}
      </span>
      <span className="min-w-0 flex-1">
        <Link
          href={`/runs/${item.run_id}`}
          className="block truncate font-mono text-xs text-slate-800 hover:underline"
        >
          {item.graph_id} · r{item.revision} · {item.mode}
        </Link>
        <span className="mt-0.5 block truncate text-[11px] text-slate-500">
          {new Date(item.created_at).toLocaleString()}
          {item.trace_hash ? ` · trace ${item.trace_hash.slice(0, 8)}` : " · 无 trace"}
          {item.trace_deleted ? " · trace 已回收" : ""}
          {item.checkpoint_deleted ? " · checkpoint 已回收" : ""}
        </span>
      </span>
      <Button variant="outline" size="sm" onClick={onTogglePin} disabled={busy}>
        {item.pinned ? "取消 pin" : "pin"}
      </Button>
      {item.pinned ? (
        <Button variant="outline" size="sm" disabled title="pinned 的运行不能删除">
          删除
        </Button>
      ) : confirmingDelete ? (
        <>
          <Button variant="outline" size="sm" onClick={onConfirmDelete} disabled={busy}>
            确认删除
          </Button>
          <Button variant="outline" size="sm" onClick={onCancelDelete}>
            取消
          </Button>
        </>
      ) : (
        <Button variant="outline" size="sm" onClick={onAskDelete}>
          删除
        </Button>
      )}
    </li>
  );
}

function cnStatus(status: string): string {
  return [
    "rounded px-1.5 py-0.5 font-mono text-[10px]",
    STATUS_STYLE[status] ?? "bg-slate-100 text-slate-600",
  ].join(" ");
}
