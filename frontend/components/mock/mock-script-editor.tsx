"use client";

import { EditorView, basicSetup } from "codemirror";
import { json } from "@codemirror/lang-json";
import { linter, type Diagnostic } from "@codemirror/lint";
import { useEffect, useMemo, useRef, useState } from "react";

import { useMockStore, mockScriptText, type MockScriptDraft } from "@/lib/store/mock";
import { summarizeMockScript, validateMockScript, type MockScriptIssue } from "@/lib/mock/script";

/**
 * Mock 脚本编辑器（Q15 §1.1 D161，S14 顺延项的收尾）。
 *
 * 与结构化表单（分支选择器、故障注入）**双向同步**，规则说死在两条：
 * - 表单改动 → 编辑器跟随重写，**但**只在你没有未应用的本地编辑时；否则给一个"从表单重载"按钮，
 *   不偷偷盖掉你正在敲的那一半（表单赢在"你没动手"的时候，人赢在"你正在动手"的时候）；
 * - 编辑器「应用」→ 写回 store，结构化表单立刻反映同一份事实。
 *
 * 校验是本地体验（行列 ↔ 字段 + mode 必填配对），权威仍在后端：坏脚本存草稿不拦，运行才拦。
 */

function offsetOfLine(text: string, line: number): number {
  const lines = text.split("\n");
  let offset = 0;
  for (let index = 0; index < Math.min(line - 1, lines.length); index += 1) {
    offset += (lines[index] ?? "").length + 1;
  }
  return offset;
}

export function MockScriptEditor() {
  const host = useRef<HTMLDivElement | null>(null);
  const view = useRef<EditorView | null>(null);
  const revision = useMockStore((state) => state.revision);
  const applyScript = useMockStore((state) => state.applyScript);
  const nodes = useMockStore((state) => state.nodes);
  const faults = useMockStore((state) => state.faults);
  const [text, setText] = useState(() => mockScriptText(useMockStore.getState()));
  const [issues, setIssues] = useState<MockScriptIssue[]>([]);
  // 编辑器外变了多少条、而本地有没有未应用的改动——两个都必须看得见，否则同步就成了猜
  const [pendingExternal, setPendingExternal] = useState(0);
  const lastApplied = useRef(text);
  const lastRevision = useRef(revision);

  useEffect(() => {
    if (!host.current) return undefined;
    // 初值直接从 store 取（不是从 React state），这样挂载效应没有 `text` 依赖，
    // 也保证首帧显示的与面板实际生效的脚本是同一份事实
    const initial = mockScriptText(useMockStore.getState());
    const editor = new EditorView({
      doc: initial,
      parent: host.current,
      extensions: [
        basicSetup,
        json(),
        linter(
          (instance) => {
            const doc = instance.state.doc.toString();
            return validateMockScript(doc).map<Diagnostic>((issue) => ({
              from: offsetOfLine(doc, issue.line),
              to: offsetOfLine(doc, issue.line) + 1,
              severity: "error",
              message: issue.field
                ? `${issue.message}（第 ${issue.line} 行 · ${issue.field}）`
                : issue.message,
            }));
          },
          { delay: 120 },
        ),
        EditorView.updateListener.of((update) => {
          if (!update.docChanged) return;
          const next = update.state.doc.toString();
          setText(next);
          setIssues(validateMockScript(next));
        }),
      ],
    });
    view.current = editor;
    setIssues(validateMockScript(initial));
    return () => {
      editor.destroy();
      view.current = null;
    };
    // 只挂一次：文档内容由 CodeMirror 持有，重挂会丢光标与撤销栈
  }, []);

  useEffect(() => {
    if (revision === lastRevision.current) return;
    const externalChanges = revision - lastRevision.current;
    lastRevision.current = revision;
    const local = view.current?.state.doc.toString() ?? text;
    if (local === lastApplied.current) {
      const next = mockScriptText(useMockStore.getState());
      lastApplied.current = next;
      setText(next);
      setPendingExternal(0);
      const instance = view.current;
      if (instance) {
        instance.dispatch({
          changes: { from: 0, to: instance.state.doc.length, insert: next },
        });
        setIssues(validateMockScript(next));
      }
      return;
    }
    setPendingExternal((value) => value + externalChanges);
  }, [revision, text]);

  const summary = useMemo(() => summarizeMockScript({ nodes, faults }), [nodes, faults]);

  function reloadFromForm() {
    const next = mockScriptText(useMockStore.getState());
    lastApplied.current = next;
    setText(next);
    setPendingExternal(0);
    const instance = view.current;
    if (instance) {
      instance.dispatch({
        changes: { from: 0, to: instance.state.doc.length, insert: next },
      });
    }
    setIssues(validateMockScript(next));
  }

  function apply() {
    const current = view.current?.state.doc.toString() ?? text;
    const problems = validateMockScript(current);
    setIssues(problems);
    if (problems.length > 0) return;
    const trimmed = current.trim();
    const parsed: MockScriptDraft = trimmed === "" ? {} : (JSON.parse(trimmed) as MockScriptDraft);
    lastApplied.current = current;
    setPendingExternal(0);
    applyScript(parsed);
  }

  return (
    <div className="flex flex-col gap-2" data-testid="mock-script-editor-wrap">
      <div className="flex items-center justify-between">
        <span className="text-[11px] font-medium text-slate-700">Mock 脚本（JSON）</span>
        <span className="text-[10px] text-slate-500" data-testid="mock-script-summary">
          钉住 {summary.nodes} 个节点 · 注入 {summary.faults} 条
        </span>
      </div>
      <div
        ref={host}
        data-testid="mock-script-editor"
        className="max-h-56 overflow-auto rounded border border-slate-200"
      />
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={apply}
          disabled={issues.length > 0}
          data-testid="mock-script-apply"
          className="rounded border border-slate-200 bg-white px-2 py-0.5 text-[11px] text-slate-700 disabled:opacity-50"
        >
          应用到本次运行请求
        </button>
        <span className="text-[10px] text-slate-500" data-testid="mock-script-state">
          {issues.length > 0 ? `${issues.length} 处问题，先改再应用` : "可以应用"}
        </span>
        {pendingExternal > 0 ? (
          <button
            type="button"
            onClick={reloadFromForm}
            data-testid="mock-script-reload"
            className="rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px] text-amber-900"
          >
            表单在外部改了 {pendingExternal} 处，从表单重载
          </button>
        ) : null}
      </div>
      {issues.length > 0 ? (
        <ul className="flex flex-col gap-0.5" data-testid="mock-script-errors">
          {issues.map((issue) => (
            <li
              key={`${issue.line}-${issue.field}-${issue.message}`}
              className="text-[10px] text-red-700"
            >
              第 {issue.line} 行{issue.column > 1 ? `:${issue.column}` : ""}
              {issue.field ? ` · ${issue.field}` : ""} — {issue.message}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
