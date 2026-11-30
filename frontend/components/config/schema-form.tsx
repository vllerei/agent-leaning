"use client";

import { useMemo, useState } from "react";

import { EffectiveValue } from "@/components/config/effective-value";
import {
  advancedSummaryFields,
  fieldViews,
  localFieldErrors,
  schemaType,
  sourceOf,
  valueOf,
  visibleFields,
  type ConfigMode,
} from "@/lib/config/schema";
import type { JsonSchema } from "@/lib/types.generated";

/**
 * 配置表单（Q12 §2.2，S13 的核心一件）：控件全从 `config_schema` + `x-ui` 推导。
 *
 * 三条口径决定了它长这样：
 * - 值只写"覆盖"：没写过的字段不塞进 JSON，显示成「未设置（默认 X）」；
 * - 恢复默认 = 删键（写了默认值就永远算 node 覆盖）；
 * - 本地只做类型级提醒，权威校验在后端——草稿能存、运行才拦（R4）。
 */

export interface SchemaFormProps {
  schema: JsonSchema | null | undefined;
  /** 本节点显式写的配置（document.nodes[].config）。 */
  config: Record<string, unknown>;
  /** validate 响应里的 effective_configs（三级算完的生效值与来源）。 */
  effective?: Record<string, Record<string, unknown>>;
  nodeId: string;
  mode: ConfigMode;
  onChange: (key: string, value: unknown) => void;
  onReset: (key: string) => void;
  /**
   * D159（G34 的后续）：**权威在别处**的字段镜像。审批零件的两个 schema 名以
   * `document.interrupts[node]` 为准，装配期会覆盖进零件配置，所以这里显示但不给编辑——
   * 两处都能填、又只有一处说话算数，是最容易让人误解成"我改的那处生效了"的形状。
   */
  mirror?: Record<string, unknown>;
}

export function SchemaForm({
  schema,
  config,
  effective,
  nodeId,
  mode,
  onChange,
  onReset,
  mirror,
}: SchemaFormProps) {
  const [textDrafts, setTextDrafts] = useState<Record<string, string>>({});
  const fields = useMemo(() => fieldViews(schema, config), [schema, config]);
  const visible = visibleFields(fields, mode);
  // 简单模式下的只读摘要：高级字段里有值的才露，值取后端算好的生效值（不在前端重算三级）
  const nodeEffective = (effective?.[nodeId]?.config ?? {}) as Record<string, unknown>;
  const summary = advancedSummaryFields(fields, nodeEffective);
  const valuesOf: Record<string, unknown> = { ...nodeEffective, ...config };

  if (visible.length === 0) {
    return (
      <p className="rounded-md border border-dashed border-slate-300 px-3 py-4 text-center text-[11px] text-slate-500">
        {fields.length === 0
          ? "这个零件没有可配置参数。"
          : `简单模式下这个零件没有要填的参数（${fields.length} 项都是高级参数，切到高级看）。`}
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-3" data-testid="schema-form" data-config-mode={mode}>
      {mode === "simple" && summary.length > 0 ? (
        /* D146：高级参数不给输入框，但"这张图允许哪些工具"这类事实必须看得见——只读 chip。 */
        <div className="flex flex-wrap gap-1" data-testid="config-summary-chips">
          {summary.map((field) => (
            <span
              key={field.name}
              className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600"
              data-testid={`config-chip-${field.name}`}
              title="高级参数（切到高级模式编辑）"
            >
              {field.name}: {String(valuesOf[field.name] ?? "—")}
            </span>
          ))}
        </div>
      ) : null}

      {visible.map((field) => {
        const mirrored = mirror !== undefined &&
          Object.prototype.hasOwnProperty.call(mirror, field.name);
        if (mirrored) {
          // D159 只读镜像：值来自图的中断声明（装配期覆盖进零件），这里给看不给改
          const authoritative = String(mirror?.[field.name] ?? "—");
          const stray = config[field.name];
          const disagrees = stray !== undefined && String(stray) !== authoritative;
          return (
            <div
              key={field.name}
              className="flex flex-col gap-1"
              data-testid={`config-mirror-row-${field.name}`}
            >
              <div className="flex items-baseline justify-between gap-2">
                <label className="text-[11px] font-medium text-slate-700" htmlFor={`config-mirror-${field.name}`}>
                  {field.name}
                </label>
                <span className="text-[10px] text-slate-500" data-testid={`config-mirror-source-${field.name}`}>
                  图的中断声明（权威）
                </span>
              </div>
              <input
                id={`config-mirror-${field.name}`}
                className="rounded border border-slate-200 bg-slate-50 px-2 py-1 text-xs"
                data-testid={`config-mirror-${field.name}`}
                value={authoritative}
                readOnly
                disabled
              />
              <p className="text-[10px] text-slate-500">
                {disagrees
                  ? `节点里写的是 ${String(stray)}，装配时会被这份声明覆盖（Q14 G34：只有一处说话算数）`
                  : "这里只读：改它请到「中断」那格里改 schema 名。"}
              </p>
            </div>
          );
        }
        const written = Object.prototype.hasOwnProperty.call(config, field.name);
        const value = written ? config[field.name] : undefined;
        const shown = written ? value : valueOf(effective, nodeId, field.name);
        const source = sourceOf(effective, nodeId, field.name);
        const errors = written ? localFieldErrors(field, value) : [];
        const type = schemaType(field.active);
        const options = field.active.enum?.map(String) ?? null;
        const draft = textDrafts[field.name];

        function setDraft(raw: string) {
          setTextDrafts((prev) => ({ ...prev, [field.name]: raw }));
        }

        function commitText(raw: string) {
          setDraft(raw);
          if (type === "number" || type === "integer") {
            const numeric = Number(raw);
            if (raw.trim() !== "" && Number.isFinite(numeric)) onChange(field.name, numeric);
            return;
          }
          if (type === "array") {
            onChange(
              field.name,
              raw
                .split(",")
                .map((item) => item.trim())
                .filter(Boolean),
            );
            return;
          }
          if (type === "object" || field.widget === "json") {
            try {
              onChange(field.name, JSON.parse(raw) as Record<string, unknown>);
            } catch {
              // 还没成形的 JSON 先留在输入框里，别把半成品写进文档（本地错误已经标出来了）
            }
            return;
          }
          onChange(field.name, raw);
        }

        const initial =
          draft ??
          (Array.isArray(value)
            ? value.map(String).join(", ")
            : typeof value === "object" && value !== null
              ? JSON.stringify(value)
              : value === undefined
                ? ""
                : String(value));

        return (
          <div key={field.name} className="flex flex-col gap-1" data-testid={`config-field-row-${field.name}`}>
            <div className="flex items-baseline justify-between gap-2">
              <label
                htmlFor={`config-input-${field.name}`}
                className="text-[11px] font-medium text-slate-700"
              >
                {field.name}
                {field.required ? "（必填）" : ""}
              </label>
              <EffectiveValue
                value={shown as never}
                source={source}
                overridden={written}
                resetTestId={`config-reset-${field.name}`}
                onReset={() => {
                  setDraft("");
                  onReset(field.name);
                }}
              />
            </div>

            {options ? (
              <select
                id={`config-input-${field.name}`}
                className="rounded border border-slate-200 bg-white px-2 py-1 text-xs"
                value={value === undefined ? "" : String(value)}
                data-testid={`config-field-${field.name}`}
                onChange={(event) => onChange(field.name, event.target.value)}
              >
                <option value="">（未设置）</option>
                {options.map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
            ) : type === "boolean" || field.widget === "switch" ? (
              <label className="flex items-center gap-2 text-[11px] text-slate-600">
                <input
                  id={`config-input-${field.name}`}
                  type="checkbox"
                  checked={value === true}
                  data-testid={`config-field-${field.name}`}
                  onChange={(event) => onChange(field.name, event.target.checked)}
                />
                {value === true ? "开" : value === false ? "关" : "未设置"}
              </label>
            ) : field.widget === "slider" && (type === "number" || type === "integer") ? (
              <input
                id={`config-input-${field.name}`}
                type="range"
                min={field.active.minimum ?? 1}
                max={field.active.maximum ?? 100}
                // 整数才走 1 一档；浮点按 multipleOf（没有就 0.1）。写死 step=1 会把
                // temperature=0.9 悄悄吸成 1——用户填的是 0.9，文档里存的却是别的数。
                step={field.active.multipleOf ?? (type === "integer" ? 1 : 0.1)}
                value={typeof value === "number" ? value : (field.active.minimum ?? 1)}
                className="w-full"
                data-testid={`config-field-${field.name}`}
                onChange={(event) => onChange(field.name, Number(event.target.value))}
              />
            ) : field.widget === "textarea" ? (
              <textarea
                id={`config-input-${field.name}`}
                className="min-h-16 rounded border border-slate-200 px-2 py-1 font-mono text-[11px]"
                value={initial}
                data-testid={`config-field-${field.name}`}
                onChange={(event) => commitText(event.target.value)}
              />
            ) : (
              <input
                id={`config-input-${field.name}`}
                type={type === "number" || type === "integer" ? "number" : "text"}
                className="rounded border border-slate-200 px-2 py-1 text-xs"
                value={initial}
                placeholder={written ? "" : `默认 ${String(shown ?? "—")}`}
                data-testid={`config-field-${field.name}`}
                onChange={(event) => commitText(event.target.value)}
              />
            )}

            {field.help ? <p className="text-[10px] text-slate-500">{field.help}</p> : null}
            {errors.length > 0 ? (
              <ul className="flex flex-col gap-0.5" data-testid={`config-errors-${field.name}`}>
                {errors.map((message) => (
                  <li key={message} className="text-[10px] text-red-700">
                    {message}
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}
