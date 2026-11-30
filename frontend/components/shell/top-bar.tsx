"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";

import { useToast } from "@/components/ui/toaster";
import { api } from "@/lib/api";
import { runStatusLabel } from "@/lib/run/labels";
import { cn } from "@/lib/utils/cn";
import type { ConnectionState } from "@/lib/store/run";

export interface TopBarProps {
  label: string;
  revision: number;
  dirty: boolean;
  saving: boolean;
  connection: ConnectionState;
  runStatus: string | null;
  mode: "mock" | "real";
  onModeChange: (mode: "mock" | "real") => void;
  onLabelChange: (label: string) => void;
  onSave: () => void;
  onExport: () => void;
  exporting?: boolean;
  onValidate: () => void;
  validating?: boolean;
  onReload: () => void;
}

const CONNECTION_LABEL: Record<ConnectionState, string> = {
  idle: "未连接",
  connecting: "连接中",
  live: "事件流已连接",
  closed: "事件流已结束",
  error: "事件流异常",
};

const CONNECTION_DOT: Record<ConnectionState, string> = {
  idle: "bg-slate-300",
  connecting: "bg-amber-400 animate-pulse",
  live: "bg-ok shadow-[0_0_0_3px_rgba(22,163,74,.12)]",
  closed: "bg-slate-400",
  error: "bg-error shadow-[0_0_0_3px_rgba(220,38,38,.12)]",
};

function IconButton({
  label,
  onClick,
  disabled,
  children,
  testId,
  className,
}: {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  children: ReactNode;
  testId?: string;
  className?: string;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      disabled={disabled}
      data-testid={testId}
      className={cn(
        "grid h-8 w-8 place-items-center rounded-lg text-muted transition hover:-translate-y-px hover:bg-slate-100 hover:text-ink disabled:cursor-not-allowed disabled:opacity-40",
        className,
      )}
    >
      {children}
    </button>
  );
}

/** 独立原型的顶栏：品牌 / 连接 / Mock·真实 / 模板 / 校验·重载·保存·导出。 */
export function TopBar({
  label,
  revision,
  dirty,
  saving,
  connection,
  runStatus,
  mode,
  onModeChange,
  onLabelChange,
  onSave,
  onExport,
  exporting = false,
  onValidate,
  validating = false,
  onReload,
}: TopBarProps) {
  const templates = useQuery({ queryKey: ["templates"], queryFn: api.getTemplates });
  const client = useQueryClient();
  const router = useRouter();
  const { toast } = useToast();
  const [templatePick, setTemplatePick] = useState("");
  const createFromTemplate = useMutation({
    mutationFn: (template: string) => api.createGraph({ template }),
    onSuccess: (summary) => {
      void client.invalidateQueries({ queryKey: ["graphs"] });
      toast(`已创建 ${summary.label}（rev ${summary.revision}）`);
      router.push(`/graphs/${summary.graph_id}`);
    },
    onError: () => toast("从模板新建失败", "error"),
    onSettled: () => setTemplatePick(""),
  });

  return (
    <header
      data-testid="top-bar"
      className="flex min-h-topbar items-center gap-3 border-b border-line bg-white/90 px-4 backdrop-blur"
    >
      <div className="flex items-center gap-2">
        <span
          className="grid h-8 w-8 place-items-center rounded-[10px] bg-gradient-to-br from-[#7c9bff] via-brand to-[#7c3aed] text-[11px] font-bold text-white shadow-[0_8px_18px_-10px_rgba(59,110,246,.85)]"
          aria-hidden="true"
        >
          AB
        </span>
        <span className="text-[13px] font-semibold tracking-tight text-ink">Agent Builder</span>
        <span className="rounded-full border border-line px-1.5 py-0.5 text-[8.5px] text-faint">
          工作流
        </span>
      </div>

      <span className="mx-1 h-5 w-px bg-line" />

      <div className="flex min-w-0 items-center gap-1.5">
        <input
          aria-label="图名称"
          data-testid="graph-label-input"
          className="min-w-32 max-w-56 rounded-lg border border-transparent bg-transparent px-1.5 py-1 text-[12px] font-medium text-slate-700 transition hover:border-line focus:border-brand-line focus:bg-white focus:outline-none"
          value={label}
          onChange={(event) => onLabelChange(event.target.value)}
        />
        <span className="font-mono text-[8.5px] text-faint">v{revision}</span>
      </div>

      <span
        className="flex items-center gap-1.5 text-[8.5px] text-faint"
        data-testid="run-connection"
      >
        <span className={cn("h-1.5 w-1.5 rounded-full", CONNECTION_DOT[connection])} />
        {CONNECTION_LABEL[connection]}
        {runStatus ? <span className="text-slate-400">· {runStatusLabel(runStatus)}</span> : null}
      </span>

      <div className="ml-auto flex items-center gap-1.5">
        <span className="flex items-center gap-1 rounded-full bg-slate-100/80 p-0.5" role="group" aria-label="运行模式">
          <button
            type="button"
            onClick={() => onModeChange("mock")}
            aria-pressed={mode === "mock"}
            data-testid="run-mode-mock"
            className={cn(
              "rounded-full px-2 py-1 text-[9px] font-semibold transition",
              mode === "mock" ? "bg-white text-ink shadow-sm" : "text-muted hover:text-ink",
            )}
            title="只演示流程图与动效，不调用模型"
          >
            Mock
          </button>
          <button
            type="button"
            onClick={() => onModeChange("real")}
            aria-pressed={mode === "real"}
            data-testid="run-mode-real"
            className={cn(
              "rounded-full px-2 py-1 text-[9px] font-semibold transition",
              mode === "real" ? "bg-white text-real shadow-sm" : "text-muted hover:text-ink",
            )}
            title="调用已配置的真实模型"
          >
            真实
          </button>
        </span>

        <label className="hidden items-center gap-1 text-[8.5px] text-faint xl:flex">
          模板
          <select
            aria-label="从模板新建"
            value={templatePick}
            onChange={(event) => {
              const value = event.target.value;
              setTemplatePick(value);
              if (value) createFromTemplate.mutate(value);
            }}
            disabled={createFromTemplate.isPending || templates.isPending}
            className="rounded-lg border border-line bg-white px-1.5 py-1 text-[9px] text-slate-600 outline-none"
          >
            <option value="">新建…</option>
            {(templates.data?.templates ?? []).map((template) => (
              <option key={template.id} value={template.id}>
                {template.label}
              </option>
            ))}
          </select>
        </label>

        <IconButton label="运行 L5 冒烟" onClick={onValidate} disabled={validating}>
          <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M4 12l5 5L20 6" />
          </svg>
        </IconButton>

        <IconButton label="重新加载已保存版本" onClick={onReload}>
          <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M21 12a9 9 0 1 1-2.6-6.4" />
            <path d="M21 3v5h-5" />
          </svg>
        </IconButton>

        <IconButton
          label={dirty ? "保存（有未保存修改）" : "保存"}
          onClick={onSave}
          disabled={saving}
          testId="save-graph-button"
          className="relative"
        >
          <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M5 4h11l3 3v13H5z" />
            <path d="M8 4v6h8V4M8 20v-6h8v6" />
          </svg>
          {dirty ? (
            <span className="absolute right-1.5 top-1.5 h-1.5 w-1.5 rounded-full bg-amber-500" />
          ) : null}
        </IconButton>

        <IconButton
          label="导出 L1 定义包"
          onClick={onExport}
          disabled={exporting}
          testId="export-graph-button"
        >
          <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M12 3v12m0 0 4-4m-4 4-4-4" />
            <path d="M5 17v3h14v-3" />
          </svg>
        </IconButton>
      </div>
    </header>
  );
}
