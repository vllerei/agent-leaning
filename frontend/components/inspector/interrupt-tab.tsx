"use client";

/**
 * 中断视图（Q11 §2.2，S12）：待审载荷 + 照 resume_schema 生成的审批表单。
 *
 * 表单不是照 approval 模板写死的：字段、必填、枚举、长度上限全读 `schema_definition`，
 * 可选决定项读载荷里的 `decision_options`（human 零件按 `allow_reject` 裁剪过，比 schema
 * 枚举更窄）。后端 422 的字段级错误原样贴回来——现场没被吃掉，改对了再交一次即可。
 */

import { useState } from "react";

import { JsonTree } from "@/components/inspector/json-tree";
import { Button } from "@/components/ui/button";
import { ApiClientError, api } from "@/lib/api";
import { useRunStore, type PendingInterrupt } from "@/lib/store/run";
import { cn } from "@/lib/utils/cn";

interface FieldSpec {
  name: string;
  required: boolean;
  options: string[] | null;
  maxLength: number | null;
}

/** 输出：resume_schema 声明的字段，顺序按 schema（不按谁手快先填哪个）。 */
function schemaFields(definition: Record<string, unknown>): FieldSpec[] {
  const properties = (definition.properties ?? {}) as Record<string, Record<string, unknown>>;
  const required = new Set((definition.required ?? []) as string[]);
  return Object.entries(properties).map(([name, node]) => ({
    name,
    required: required.has(name),
    options: Array.isArray(node.enum) ? (node.enum as unknown[]).map(String) : null,
    maxLength: typeof node.maxLength === "number" ? node.maxLength : null,
  }));
}

function errorLines(error: unknown): string[] {
  if (error instanceof ApiClientError) {
    const details = error.details as { errors?: string[] } | undefined;
    if (details?.errors?.length) return details.errors;
    return [`${error.code}：${error.message}`];
  }
  return [error instanceof Error ? error.message : "提交失败"];
}

export interface InterruptTabProps {
  runId: string;
  interrupt: PendingInterrupt;
  /** 回放页只读时禁用提交（快照不兼容时后端也会 409，但按钮先说清楚）。 */
  disabled?: boolean;
}

export function InterruptTab({ runId, interrupt, disabled = false }: InterruptTabProps) {
  const [values, setValues] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<string[]>([]);
  const [sending, setSending] = useState(false);

  const fields = schemaFields(interrupt.schema_definition);
  const allowed = Array.isArray(interrupt.payload.decision_options)
    ? (interrupt.payload.decision_options as unknown[]).map(String)
    : null;
  const question =
    typeof interrupt.payload.question === "string" ? interrupt.payload.question : "等待人工审批";
  const missingRequired = fields.filter(
    (field) => field.required && !(values[field.name] ?? "").trim(),
  );

  async function submit() {
    const body: Record<string, unknown> = { interrupt_id: interrupt.interrupt_id };
    for (const field of fields) {
      const raw = (values[field.name] ?? "").trim();
      if (raw !== "") body[field.name] = raw;
    }
    setSending(true);
    setErrors([]);
    try {
      await api.resumeRun(runId, body);
      // SSE 一直开着：resume 与后续事件由同一条流补进来，这里只把状态说回 running
      useRunStore.getState().setStatus("running");
      setValues({});
    } catch (error) {
      setErrors(errorLines(error));
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="flex flex-col gap-3 text-xs" data-testid="interrupt-tab">
      <p className="rounded-md border border-mock/40 bg-violet-50 px-3 py-2 text-violet-900" data-testid="interrupt-question">
        {question}
      </p>

      <div className="flex flex-col gap-1">
        <span className="font-medium text-slate-700">待审动作（interrupt payload）</span>
        <div data-testid="interrupt-payload">
          <JsonTree value={interrupt.payload} name="payload" />
        </div>
      </div>

      <form
        className="flex flex-col gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <span className="font-medium text-slate-700">
          审批回执 · schema「{interrupt.schema}」
        </span>

        {fields.map((field) => {
          // schema 的 enum 是权威；载荷里的 decision_options 只能收窄（allow_reject=false 时不给拒绝按钮）
          const options = field.options
            ? allowed
              ? field.options.filter((option) => allowed.includes(option))
              : field.options
            : null;
          const invalid = errors.some((message) => message.startsWith(`${field.name} `));
          return (
            <label key={field.name} className="flex flex-col gap-1" htmlFor={`interrupt-${field.name}`}>
              <span className={cn("text-[11px] text-slate-600", invalid && "text-red-700")}>
                {field.name}
                {field.required ? "（必填）" : "（可留空）"}
              </span>
              {options?.length ? (
                <span className="flex flex-wrap gap-2" data-testid={`approval-options-${field.name}`}>
                  {options.map((option) => (
                    <label key={option} className="flex items-center gap-1">
                      <input
                        type="radio"
                        name={`interrupt-${field.name}`}
                        value={option}
                        checked={values[field.name] === option}
                        disabled={disabled || sending}
                        data-testid={`approval-option-${option}`}
                        onChange={() => setValues((prev) => ({ ...prev, [field.name]: option }))}
                      />
                      <span>{option}</span>
                    </label>
                  ))}
                </span>
              ) : (
                <input
                  id={`interrupt-${field.name}`}
                  className="rounded border border-slate-200 px-2 py-1 text-xs"
                  maxLength={field.maxLength ?? undefined}
                  value={values[field.name] ?? ""}
                  disabled={disabled || sending}
                  data-testid={`approval-field-${field.name}`}
                  onChange={(event) =>
                    setValues((prev) => ({ ...prev, [field.name]: event.target.value }))
                  }
                />
              )}
            </label>
          );
        })}

        {errors.length > 0 ? (
          <ul className="flex flex-col gap-1" data-testid="approval-errors">
            {errors.map((message) => (
              <li key={message} className="rounded bg-red-50 px-2 py-1 text-[11px] text-red-800">
                {message}
              </li>
            ))}
          </ul>
        ) : null}

        <div className="flex items-center gap-2">
          <Button
            type="submit"
            size="sm"
            disabled={disabled || sending || missingRequired.length > 0}
            data-testid="approval-submit"
          >
            {sending ? "提交中…" : "提交审批"}
          </Button>
          <span role="status" aria-live="polite" data-testid="approval-status">
            {missingRequired.length > 0
              ? `还缺：${missingRequired.map((field) => field.name).join("、")}`
              : ""}
          </span>
        </div>
      </form>
    </div>
  );
}
