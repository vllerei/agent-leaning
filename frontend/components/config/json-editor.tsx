"use client";

import { EditorView, basicSetup } from "codemirror";
import { json } from "@codemirror/lang-json";
import { linter, type Diagnostic } from "@codemirror/lint";
import { useEffect, useRef, useState } from "react";

import { fieldViews, localFieldErrors } from "@/lib/config/schema";
import type { JsonSchema } from "@/lib/types.generated";

/**
 * JSON 编辑器（Q13 D142，S13 顺延项）：CodeMirror 6 + 本地 JsonSchema 校验。
 *
 * 三条纪律：
 * - **禁表达式**：值里出现 `{{ }}` / `=>` / `eval(` / `__proto__` 直接判错。导出与运行都只认
 *   纯数据（Q1 §19.5 明确不做"运行时生成并执行 Python"，前端也不该给表达式开门）；
 * - 错误定位到**行列 ↔ 字段**：JSON 语法错按 offset 换算行/列，字段级错误定位到那个键所在行；
 * - 这里只做本地体验，权威校验仍在后端——草稿照样能存，运行才被闸门拦（R4）。
 */

const EXPRESSION_MARKERS = ["{{", "}}", "=>", "eval(", "__proto__"];

/** 输出：[行, 列]（都 1-based，CodeMirror 的 from 用文档 offset，所以也给出 offset）。 */
function positionAt(text: string, offset: number): { line: number; column: number } {
  const before = text.slice(0, Math.max(0, Math.min(offset, text.length)));
  const lines = before.split("\n");
  return { line: lines.length, column: (lines[lines.length - 1] ?? "").length + 1 };
}

function lineOffset(text: string, line: number): number {
  const lines = text.split("\n");
  let offset = 0;
  for (let index = 0; index < Math.min(line - 1, lines.length); index += 1) {
    offset += (lines[index]?.length ?? 0) + 1;
  }
  return offset;
}

/** 输出：字段所在行的行号（找不到就是第 1 行）。 */
function fieldLine(text: string, key: string): number {
  const pattern = new RegExp(`"${key}"\\s*:`);
  const found = text.split("\n").findIndex((row) => pattern.test(row));
  return found >= 0 ? found + 1 : 1;
}

export interface JsonIssue {
  message: string;
  line: number;
  column: number;
  field: string | null;
}

/** 输出：本地校验问题列表；同时给出"能不能应用"（有问题就不给应用）。 */
export function validateJsonConfig(
  text: string,
  schema: JsonSchema | null | undefined,
): JsonIssue[] {
  const issues: JsonIssue[] = [];
  const trimmed = text.trim();
  if (trimmed === "") return issues;

  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed) as unknown;
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    const match = /position (\d+)/.exec(message);
    const offset = match ? Number(match[1]) : 0;
    const at = positionAt(text, offset);
    issues.push({ message: `JSON 语法错误：${message}`, line: at.line, column: at.column, field: null });
    return issues;
  }

  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
    issues.push({
      message: "本节点配置必须是 JSON 对象（形如 {\"timeout_s\": 30}）",
      line: 1,
      column: 1,
      field: null,
    });
    return issues;
  }

  const record = parsed as Record<string, unknown>;
  const fields = fieldViews(schema, record);
  const declared = new Map(fields.map((field) => [field.name, field]));

  for (const [key, value] of Object.entries(record)) {
    const line = fieldLine(text, key);
    const field = declared.get(key);
    if (!field) {
      issues.push({
        message: `「${key}」不是这个零件声明的配置项`,
        line,
        column: 1,
        field: key,
      });
      continue;
    }
    for (const message of localFieldErrors(field, value)) {
      issues.push({ message, line, column: 1, field: key });
    }
    const texts = [value, ...nestedStrings(value)].map((item) => String(item));
    for (const candidate of texts) {
      const marker = EXPRESSION_MARKERS.find((token) => candidate.includes(token));
      if (marker) {
        issues.push({
          message: `「${key}」里出现表达式记号 ${marker}：配置只认纯数据（Q1 §19.5）`,
          line,
          column: 1,
          field: key,
        });
        break;
      }
    }
  }
  return issues;
}

function nestedStrings(value: unknown): unknown[] {
  if (Array.isArray(value)) return value.flatMap((item) => [item, ...nestedStrings(item)]);
  if (value !== null && typeof value === "object") {
    return Object.values(value as Record<string, unknown>).flatMap((item) => [
      item,
      ...nestedStrings(item),
    ]);
  }
  return [value];
}

export interface JsonEditorProps {
  schema: JsonSchema | null | undefined;
  value: string;
  onApply: (config: Record<string, unknown>) => void;
  onChange?: (text: string) => void;
}

export function JsonEditor({ schema, value, onApply, onChange }: JsonEditorProps) {
  const host = useRef<HTMLDivElement | null>(null);
  const view = useRef<EditorView | null>(null);
  const [text, setText] = useState(value);
  // 校验结果既要给 CodeMirror 画波浪线，也要给外面的"应用"按钮决定能不能按
  const [issues, setIssues] = useState<JsonIssue[]>([]);
  const latest = useRef({ schema, issues: [] as JsonIssue[] });
  latest.current = { ...latest.current, schema };

  useEffect(() => {
    if (!host.current) return undefined;
    const check = (doc: string): JsonIssue[] => validateJsonConfig(doc, latest.current.schema);

    const editor = new EditorView({
      doc: value,
      parent: host.current,
      extensions: [
        basicSetup,
        json(),
        linter(
          (view) =>
            check(view.state.doc.toString()).map<Diagnostic>((issue) => ({
              from: lineOffset(view.state.doc.toString(), issue.line),
              to: lineOffset(view.state.doc.toString(), issue.line) + 1,
              severity: "error",
              message: issue.field
                ? `${issue.message}（第 ${issue.line} 行 · 字段 ${issue.field}）`
                : issue.message,
            })),
          { delay: 120 },
        ),
        EditorView.updateListener.of((update) => {
          if (!update.docChanged) return;
          const next = update.state.doc.toString();
          setText(next);
          onChange?.(next);
          setIssues(check(next));
        }),
      ],
    });
    view.current = editor;
    setIssues(check(value));
    return () => {
      editor.destroy();
      view.current = null;
    };
    // 只在建实例时读一次 value：之后文档内容由 CodeMirror 持有，重挂会丢光标
  }, [value, onChange]);

  function apply() {
    const problems = validateJsonConfig(text, schema);
    setIssues(problems);
    if (problems.length > 0) return;
    const trimmed = text.trim();
    if (trimmed === "") {
      onApply({});
      return;
    }
    onApply(JSON.parse(trimmed) as Record<string, unknown>);
  }

  return (
    <div className="flex flex-col gap-2" data-testid="json-editor-wrap">
      <div ref={host} data-testid="json-editor" className="overflow-hidden rounded border border-slate-200" />
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={apply}
          disabled={issues.length > 0}
          data-testid="json-editor-apply"
          className="rounded border border-slate-200 bg-white px-2 py-0.5 text-[11px] text-slate-700 disabled:opacity-50"
        >
          应用到本节点配置
        </button>
        <span className="text-[10px] text-slate-500" data-testid="json-editor-state">
          {issues.length > 0 ? `${issues.length} 处问题，先改再应用` : "可以应用"}
        </span>
      </div>
      {issues.length > 0 ? (
        <ul className="flex flex-col gap-0.5" data-testid="json-editor-errors">
          {issues.map((issue) => (
            <li key={`${issue.line}-${issue.field}-${issue.message}`} className="text-[10px] text-red-700">
              第 {issue.line} 行
              {issue.column > 1 ? `:${issue.column}` : ""}
              {issue.field ? ` · ${issue.field}` : ""} — {issue.message}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
