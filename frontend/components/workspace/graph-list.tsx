"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { ApiClientError, api } from "@/lib/api";

/** 工作区图列表：数据来自 `GET /api/graphs`（Q4 §4.2；S11 再补过滤与操作）。 */
export function GraphList() {
  const query = useQuery({ queryKey: ["graphs"], queryFn: () => api.listGraphs() });

  return (
    <section aria-labelledby="graphs-heading" className="flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <h2 id="graphs-heading" className="text-sm font-semibold text-slate-700">
          我的图
        </h2>
        {query.data ? (
          <span className="text-xs text-slate-500">共 {query.data.total} 张</span>
        ) : null}
      </div>

      {query.isPending ? (
        <ul aria-label="图列表加载中" className="flex flex-col gap-2">
          {[0, 1].map((key) => (
            <li key={key} className="h-12 animate-pulse rounded-md bg-slate-200/70" />
          ))}
        </ul>
      ) : null}

      {query.isError ? (
        <div className="rounded-md border border-error/40 bg-red-50 px-3 py-2 text-sm text-red-900">
          <p>{query.error instanceof ApiClientError ? query.error.message : "图列表加载失败"}</p>
          <Button variant="outline" size="sm" className="mt-2" onClick={() => query.refetch()}>
            重试
          </Button>
        </div>
      ) : null}

      {query.isSuccess && query.data.total === 0 ? (
        <div className="rounded-md border border-dashed border-slate-300 px-4 py-10 text-center">
          <p className="text-sm text-slate-600">还没有图</p>
          <p className="mt-1 text-xs text-slate-500">从上面的模板开始，创建后会自动出现在这里</p>
        </div>
      ) : null}

      {query.isSuccess && query.data.graphs.length > 0 ? (
        <ul className="divide-y divide-slate-200 rounded-md border border-slate-200 bg-white">
          {query.data.graphs.map((item) => (
            <li key={item.graph_id} data-testid={`graph-row-${item.graph_id}`}>
              <Link
                href={`/graphs/${item.graph_id}`}
                className="flex items-center justify-between gap-4 px-3 py-2.5 hover:bg-slate-50"
              >
                <span className="min-w-0">
                  <span className="block truncate text-sm font-medium text-slate-900">
                    {item.label}
                  </span>
                  <span className="mt-0.5 block truncate font-mono text-[11px] text-slate-500">
                    {item.graph_id}
                  </span>
                  {/* S11 扩展字段：最近一次运行状态与引用的能力包（空就不占位，不编造） */}
                  <span className="mt-1 flex flex-wrap items-center gap-1 text-[10px]">
                    {item.last_run_status ? (
                      <span
                        className="rounded bg-slate-100 px-1 font-mono text-slate-600"
                        data-testid={`graph-last-run-${item.graph_id}`}
                      >
                        最近运行 {item.last_run_status}
                      </span>
                    ) : null}
                    {item.pack_slugs.map((slug) => (
                      <span
                        key={slug}
                        className="rounded bg-violet-50 px-1 font-mono text-violet-800"
                        data-testid={`graph-pack-${item.graph_id}-${slug}`}
                      >
                        {slug}
                      </span>
                    ))}
                  </span>
                </span>
                <span className="shrink-0 text-right text-[11px] text-slate-500">
                  <span className="block">rev {item.latest_revision}</span>
                  <span className="block">{new Date(item.updated_at).toLocaleString("zh-CN")}</span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
