"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";

import { Button } from "@/components/ui/button";
import { useToast } from "@/components/ui/toaster";
import { ApiClientError, api } from "@/lib/api";

/**
 * 模板卡片与「空白图」都来自 `GET /api/templates` + `POST /api/graphs {template}`
 * （Q5 §4：空白图是第三个模板 blank，不是编译器注入）。
 */
export function TemplatePicker() {
  const query = useQuery({ queryKey: ["templates"], queryFn: api.getTemplates });
  const client = useQueryClient();
  const router = useRouter();
  const { toast } = useToast();

  const create = useMutation({
    mutationFn: (template: string) => api.createGraph({ template }),
    onSuccess: (summary) => {
      void client.invalidateQueries({ queryKey: ["graphs"] });
      toast(`已创建 ${summary.label}（rev ${summary.revision}）`);
      router.push(`/graphs/${summary.graph_id}`);
    },
    onError: (error: unknown) => {
      const message =
        error instanceof ApiClientError ? `${error.code}：${error.message}` : "创建失败，请重试";
      toast(message, "error");
    },
  });

  if (query.isPending) {
    return (
      <ul aria-label="模板加载中" className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {[0, 1, 2].map((key) => (
          <li key={key} className="h-28 animate-pulse rounded-md bg-slate-200/70" />
        ))}
      </ul>
    );
  }

  if (query.isError) {
    return (
      <div className="rounded-md border border-error/40 bg-red-50 px-3 py-2 text-sm text-red-900">
        <p>{query.error instanceof ApiClientError ? query.error.message : "模板加载失败"}</p>
        <Button variant="outline" size="sm" className="mt-2" onClick={() => query.refetch()}>
          重试
        </Button>
      </div>
    );
  }

  return (
    <section aria-labelledby="templates-heading" className="flex flex-col gap-3">
      <h2 id="templates-heading" className="text-sm font-semibold text-slate-700">
        从模板新建
      </h2>
      <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {query.data.templates.map((template) => (
          <li
            key={template.id}
            className="flex flex-col justify-between rounded-md border border-slate-200 bg-white px-3 py-4"
            data-testid={`template-${template.id}`}
          >
            <div>
              <span className="block text-sm font-medium text-slate-900">{template.label}</span>
              <span className="mt-1 block text-xs text-slate-500">{template.description}</span>
              <span className="mt-2 block font-mono text-[11px] text-slate-400">
                {template.pattern} ·{" "}
                {template.requires_output_guard ? "需要输出 Guard" : "无 Guard 要求"}
              </span>
            </div>
            <Button
              variant="outline"
              size="sm"
              className="mt-3 w-full"
              disabled={create.isPending}
              onClick={() => create.mutate(template.id)}
            >
              {create.isPending ? "创建中" : "使用模板"}
            </Button>
          </li>
        ))}
      </ul>
    </section>
  );
}
