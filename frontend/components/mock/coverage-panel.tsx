"use client";

import { useQuery } from "@tanstack/react-query";

import { ApiClientError, api } from "@/lib/api";
import { cn } from "@/lib/utils/cn";

/**
 * 覆盖率面板（Q14 §1.3，F6）：声明的分支 vs 这条 run 真走到的分支。
 *
 * **没有补跑按钮**（D156 延续 D32）：跑一遍没走的分支只会制造一条不是用户跑出来的 trace。
 * 没有已完成运行时后端给 404，这里如实显示"还没跑过"，不画成 0%。
 */
export interface CoveragePanelProps {
  graphId: string;
  runId: string | null;
}

export function CoveragePanel({ graphId, runId }: CoveragePanelProps) {
  const query = useQuery({
    queryKey: ["coverage", graphId, runId],
    queryFn: () => api.getCoverage(graphId, runId ?? undefined),
    enabled: Boolean(runId),
    retry: false,
  });

  if (!runId) {
    return (
      <p className="text-[11px] text-slate-500" data-testid="coverage-idle">
        跑一次之后这里才有覆盖率：分母是图里声明的每条分支（含静态边）。
      </p>
    );
  }
  if (query.isPending) {
    return <p className="text-[11px] text-slate-500">覆盖率计算中…</p>;
  }
  if (query.isError) {
    const message =
      query.error instanceof ApiClientError && query.error.status === 404
        ? "这条运行没有可读的 trace（可能已被回收），谈不上覆盖率。"
        : `覆盖率读取失败：${String(query.error)}`;
    return (
      <p className="text-[11px] text-slate-500" data-testid="coverage-missing">
        {message}
      </p>
    );
  }

  const body = query.data;
  const percent = Math.round(body.ratio * 100);

  return (
    <div className="flex flex-col gap-2 text-[11px]" data-testid="coverage-panel">
      <div className="flex items-center gap-2">
        <span className="font-medium text-slate-700">分支覆盖 {percent}%</span>
        <span className="text-slate-500">
          （{body.covered.length}/{body.declared.length} 条，运行 {body.run_id}）
        </span>
      </div>
      <ul className="flex flex-col gap-1">
        {body.declared.map((branch) => {
          const covered = body.covered.some((item) => item.key === branch.key);
          return (
            <li
              key={branch.key}
              data-testid={`coverage-row-${branch.key}`}
              className={cn(
                "flex items-center gap-2 rounded border px-2 py-1",
                covered
                  ? "border-slate-300 bg-white text-slate-700"
                  : "border-dashed border-slate-300 bg-slate-50 text-slate-500",
              )}
            >
              <span className="font-mono">{covered ? "━" : "┄"}</span>
              <span>
                {branch.source}
                {branch.label ? ` —[${branch.label}]→ ` : " → "}
                {branch.target}
              </span>
              <span className="ml-auto text-[10px]">{covered ? "已覆盖" : "未覆盖"}</span>
            </li>
          );
        })}
      </ul>
      <p className="text-[10px] text-slate-500">
        这里只报告，不补跑：没走到的分支要真去走，得改图或改脚本再跑一次，而不是让面板替你造 trace（D156）。
      </p>
    </div>
  );
}
