"use client";

import type { ConfigSource, ConfigValue } from "@/lib/config/schema";
import { cn } from "@/lib/utils/cn";

/**
 * 生效值与来源（Q12 §2.2，S13；口径来自 Q1 §13.7 / D29）。
 *
 * 三条硬规则都在这一个组件里，别的层不去猜：
 * - 没写 = 「未设置（默认 X）」，X 是 pack 默认或 schema 默认；
 * - 写了 = 值 + 来源徽标；徽标只可能是 `node | pack | default` 三种；
 * - 「恢复默认」= **删键**，不是把默认值写进 JSON（写了就永远算 node 覆盖）。
 */

const SOURCE_LABEL: Record<ConfigSource, string> = {
  node: "本节点",
  pack: "能力包",
  default: "默认",
};

const SOURCE_STYLE: Record<ConfigSource, string> = {
  node: "bg-sky-100 text-sky-900",
  pack: "bg-violet-50 text-violet-800",
  default: "bg-slate-100 text-slate-600",
};

function display(value: ConfigValue | undefined): string {
  if (value === undefined || value === null) return "—";
  if (Array.isArray(value)) return value.length > 0 ? value.map(String).join("、") : "（空）";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export interface EffectiveValueProps {
  /** 三级算完的生效值（后端 `effective_configs[node].config`）。 */
  value: ConfigValue | undefined;
  /** 这个值是谁给的（`sources`）。 */
  source: ConfigSource | null;
  /** 本节点是否显式写了这个键——决定要不要给「恢复默认」。 */
  overridden: boolean;
  onReset?: () => void;
  /** 表单里每个字段各有一个恢复默认按钮，测试与焦点都要能指名道姓。 */
  resetTestId?: string;
}

export function EffectiveValue({
  value,
  source,
  overridden,
  onReset,
  resetTestId = "config-reset",
}: EffectiveValueProps) {
  const shown = display(value);
  return (
    <span className="flex flex-wrap items-center gap-1.5 text-[11px]" data-testid="config-effective">
      {overridden ? (
        <span className="font-mono text-slate-800" data-testid="config-value">
          {shown}
        </span>
      ) : (
        <span className="text-slate-500" data-testid="config-unset">
          未设置（默认 {shown}）
        </span>
      )}
      {source ? (
        <span
          className={cn("rounded px-1.5 py-0.5 text-[10px]", SOURCE_STYLE[source])}
          data-testid={`config-source-${source}`}
        >
          {SOURCE_LABEL[source]}
        </span>
      ) : null}
      {overridden && onReset ? (
        <button
          type="button"
          onClick={onReset}
          data-testid={resetTestId}
          className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[10px] text-slate-600 hover:border-slate-400"
          title="删掉这个键，让它回到包/默认值"
        >
          恢复默认
        </button>
      ) : null}
    </span>
  );
}
