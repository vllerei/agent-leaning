"use client";

import { useMemo } from "react";

import { advancedOverrides, fieldViews, type ConfigMode } from "@/lib/config/schema";
import type { JsonSchema } from "@/lib/types.generated";
import { cn } from "@/lib/utils/cn";

/**
 * 简单 / 高级切换（Q12 §2.2，R3）。
 *
 * 切换**不清覆盖**：切回简单模式时那些高级参数照样生效，只是不再显示——
 * 所以这里必须把"仍在生效 N 个"说出来，否则用户以为切回去就把参数丢了。
 */
export interface ModeSwitchProps {
  mode: ConfigMode;
  schema: JsonSchema | null | undefined;
  config: Record<string, unknown>;
  /** D146：文档载入时的 config 快照，用来把"模板/包预填"从计数里排除掉。 */
  prefilled?: Record<string, unknown>;
  onModeChange: (mode: ConfigMode) => void;
}

export function ModeSwitch({
  mode,
  schema,
  config,
  prefilled = {},
  onModeChange,
}: ModeSwitchProps) {
  const overridden = useMemo(
    () => advancedOverrides(fieldViews(schema, config), config, prefilled),
    [schema, config, prefilled],
  );
  const hidden = mode === "simple" ? overridden.length : 0;

  return (
    <div className="flex flex-wrap items-center gap-2" data-testid="config-mode-switch">
      {(["simple", "advanced"] as ConfigMode[]).map((option) => (
        <button
          key={option}
          type="button"
          aria-pressed={mode === option}
          data-testid={`config-mode-${option}`}
          onClick={() => onModeChange(option)}
          className={cn(
            "rounded px-2 py-0.5 text-[11px]",
            mode === option ? "bg-slate-900 text-white" : "bg-white text-slate-600 border border-slate-200",
          )}
        >
          {option === "simple" ? "简单" : "高级"}
        </button>
      ))}
      <span className="text-[10px] text-slate-500" data-testid="config-advanced-count">
        {hidden > 0
          ? `有 ${hidden} 个高级参数仍在生效（${overridden.map((field) => field.name).join("、")}）`
          : ""}
      </span>
    </div>
  );
}
