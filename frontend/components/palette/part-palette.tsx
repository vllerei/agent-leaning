"use client";

import { useQuery } from "@tanstack/react-query";

import { PartItem } from "@/components/palette/part-item";
import { Button } from "@/components/ui/button";
import { api, ApiClientError } from "@/lib/api";

export function PartPalette() {
  const query = useQuery({ queryKey: ["parts"], queryFn: api.getParts });

  return (
    <section aria-labelledby="parts-heading" className="flex flex-col gap-4">
      <div className="flex items-center justify-between">
        <h2 id="parts-heading" className="text-sm font-semibold text-slate-700">
          零件目录
        </h2>
        <span className="text-xs text-slate-500">
          {query.data
            ? `节点 ${query.data.nodes.length} · 路由 ${query.data.routers.length} · reducer ${query.data.reducers.length}`
            : ""}
          {query.isError ? "加载失败" : ""}
        </span>
      </div>

      {query.isPending ? (
        <ul aria-label="零件加载中" className="flex flex-col gap-2">
          {[0, 1, 2].map((key) => (
            <li key={key} className="h-16 animate-pulse rounded-md bg-slate-200/70" />
          ))}
        </ul>
      ) : null}

      {query.isError ? (
        <div className="rounded-md border border-error/40 bg-red-50 px-3 py-2 text-sm text-red-900">
          <p>{query.error instanceof ApiClientError ? query.error.message : "零件目录加载失败"}</p>
          <Button variant="outline" size="sm" className="mt-2" onClick={() => query.refetch()}>
            重试
          </Button>
        </div>
      ) : null}

      {query.isSuccess ? (
        <>
          {query.data.nodes.length > 0 ? (
            <ul className="flex flex-col gap-2">
              {query.data.nodes.map((part) => (
                <PartItem key={`${part.id}@${part.version}`} part={part} />
              ))}
            </ul>
          ) : null}

          {query.data.routers.length > 0 ? (
            <ul className="flex flex-col gap-2" aria-label="条件边函数">
              {query.data.routers.map((router) => (
                <li
                  key={`${router.id}@${router.version}`}
                  className="rounded-md border border-slate-200 bg-white px-3 py-2"
                  data-testid={`router-${router.id}`}
                >
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="text-sm font-medium text-slate-900">{router.title}</span>
                    <span className="font-mono text-xs text-slate-500">
                      {router.id}@{router.version}
                    </span>
                  </div>
                  <p className="mt-1 line-clamp-2 text-xs text-slate-500">{router.description}</p>
                  <div className="mt-2 flex flex-wrap gap-1">
                    {router.labels.map((label) => (
                      <span
                        key={label}
                        className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600"
                      >
                        {label}
                      </span>
                    ))}
                  </div>
                </li>
              ))}
            </ul>
          ) : null}

          {query.data.reducers.length > 0 ? (
            <ul className="flex flex-wrap gap-2" aria-label="状态合并器白名单">
              {query.data.reducers.map((reducer) => (
                <li
                  key={reducer.id}
                  className="rounded border border-slate-200 bg-white px-2 py-1 text-[11px] text-slate-600"
                  title={reducer.accepts.join(" / ")}
                >
                  <span className="font-mono">{reducer.id}</span>
                  <span className="ml-1 text-slate-400">{reducer.accepts.join("/")}</span>
                </li>
              ))}
            </ul>
          ) : null}

          {query.data.nodes.length === 0 &&
          query.data.routers.length === 0 &&
          query.data.reducers.length === 0 ? (
            <p className="rounded-md border border-dashed border-slate-300 px-3 py-6 text-center text-sm text-slate-500">
              零件目录为空
            </p>
          ) : null}
        </>
      ) : null}
    </section>
  );
}
