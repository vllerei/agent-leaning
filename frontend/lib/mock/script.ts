import type { FaultMode } from "@/lib/store/mock";

/**
 * Mock 脚本的本地校验（Q15 §1.1 D161，mock-script-editor 的大脑）。
 *
 * 这里是**纯函数**：不碰 React、不碰 store，所以行列映射可以在 vitest 里逐条钉住。
 * 规则与后端 `MockScript` / `FaultSpec` 同源（enum、mode 必填配对、`at_call>=1`、
 * `pacing_ms` 0..5000、`extra="forbid"`），但权威仍在后端——这里只为"打字时就看见错"，
 * 不是为了替代校验闸门（Q12 R4 的分工）。
 */

export const MOCK_SCRIPT_KEYS = [
  "nodes",
  "tools",
  "faults",
  "context_overrides",
  "pacing_ms",
] as const;

const NODE_ACTIONS = ["tool", "final", "text"];
const NODE_KEYS = ["action", "tool", "args", "text"];
const FAULT_KEYS = ["target", "mode", "at_call", "error", "answers", "delay_ms"];
const FAULT_MODES: FaultMode[] = [
  "raise",
  "timeout",
  "empty",
  "malformed",
  "partial",
  "slow",
  "resume",
];
const EXPRESSION_MARKERS = ["{{", "}}", "=>", "eval(", "__proto__"];

/** mode 与必填参数的配对：后端 422 的同一张表，写在这儿才能当场标红。 */
const REQUIRED_BY_MODE: Record<string, string> = {
  raise: "error",
  partial: "answers",
  slow: "delay_ms",
};

export interface MockScriptIssue {
  message: string;
  line: number;
  column: number;
  field: string | null;
}

type JsonObject = Record<string, unknown>;

function isObject(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** 输出：某个键**第 n 次**出现的行号（1-based）；找不到就是第 1 行。 */
export function lineOfKey(text: string, key: string, occurrence = 0): number {
  const pattern = new RegExp(`"${key}"\\s*:`);
  let seen = 0;
  const lines = text.split("\n");
  for (let index = 0; index < lines.length; index += 1) {
    if (!pattern.test(lines[index] ?? "")) continue;
    if (seen === occurrence) return index + 1;
    seen += 1;
  }
  return 1;
}

function positionAt(text: string, offset: number): { line: number; column: number } {
  const before = text.slice(0, Math.max(0, Math.min(offset, text.length)));
  const lines = before.split("\n");
  return { line: lines.length, column: (lines[lines.length - 1] ?? "").length + 1 };
}

function scanExpressions(value: unknown, path: string): string | null {
  if (typeof value === "string") {
    return EXPRESSION_MARKERS.find((token) => value.includes(token)) ?? null;
  }
  if (Array.isArray(value)) {
    for (const item of value) {
      const marker = scanExpressions(item, path);
      if (marker) return marker;
    }
    return null;
  }
  if (isObject(value)) {
    for (const [key, item] of Object.entries(value)) {
      const marker = scanExpressions(item, `${path}.${key}`);
      if (marker) return marker;
    }
  }
  return null;
}

/** 输出：问题列表（空 = 可以提交）。行号按键出现次数定位，不猜缩进层级。 */
export function validateMockScript(text: string): MockScriptIssue[] {
  const issues: MockScriptIssue[] = [];
  const trimmed = text.trim();
  if (trimmed === "") return issues;

  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    const match = /position (\d+)/.exec(message);
    const at = positionAt(text, match ? Number(match[1]) : 0);
    issues.push({
      message: `JSON 语法错误：${message}`,
      line: at.line,
      column: at.column,
      field: null,
    });
    return issues;
  }
  if (!isObject(parsed)) {
    issues.push({
      message: "Mock 脚本必须是 JSON 对象（键：nodes / tools / faults / context_overrides / pacing_ms）",
      line: 1,
      column: 1,
      field: null,
    });
    return issues;
  }

  for (const key of Object.keys(parsed)) {
    if (!(MOCK_SCRIPT_KEYS as readonly string[]).includes(key)) {
      issues.push({
        message: `「${key}」不是 MockScript 的键（只接受 ${MOCK_SCRIPT_KEYS.join(" / ")}）`,
        line: lineOfKey(text, key),
        column: 1,
        field: key,
      });
    }
  }

  checkNodes(parsed["nodes"], text, issues);
  checkTools(parsed["tools"], text, issues);
  checkFaults(parsed["faults"], text, issues);
  checkPacing(parsed["pacing_ms"], text, issues);
  if ("context_overrides" in parsed && !isObject(parsed["context_overrides"])) {
    issues.push({
      message: "context_overrides 必须是对象",
      line: lineOfKey(text, "context_overrides"),
      column: 1,
      field: "context_overrides",
    });
  }

  // 表达式记号是整棵树一起扫的：配置只认纯数据（Q1 §19.5），前端也不给它开门
  for (const [key, value] of Object.entries(parsed)) {
    const marker = scanExpressions(value, key);
    if (marker) {
      issues.push({
        message: `「${key}」里出现表达式记号 ${marker}：Mock 脚本只认纯数据`,
        line: lineOfKey(text, key),
        column: 1,
        field: key,
      });
    }
  }
  return issues;
}

function checkNodes(value: unknown, text: string, issues: MockScriptIssue[]): void {
  if (value === undefined) return;
  if (!isObject(value)) {
    issues.push({
      message: "nodes 必须是 `{节点 id: 动作}` 对象",
      line: lineOfKey(text, "nodes"),
      column: 1,
      field: "nodes",
    });
    return;
  }
  Object.entries(value).forEach(([nodeId, action], index) => {
    const line = lineOfKey(text, nodeId, index);
    if (!isObject(action)) {
      issues.push({
        message: `nodes.${nodeId} 必须是对象`,
        line,
        column: 1,
        field: `nodes.${nodeId}`,
      });
      return;
    }
    for (const key of Object.keys(action)) {
      if (!NODE_KEYS.includes(key)) {
        issues.push({
          message: `nodes.${nodeId} 没有「${key}」这个键（只接受 ${NODE_KEYS.join(" / ")}）`,
          line,
          column: 1,
          field: `nodes.${nodeId}.${key}`,
        });
      }
    }
    const kind = action["action"];
    if (typeof kind !== "string" || !NODE_ACTIONS.includes(kind)) {
      issues.push({
        message: `nodes.${nodeId}.action 只能是 ${NODE_ACTIONS.join(" / ")}，收到 ${JSON.stringify(kind)}`,
        line,
        column: 1,
        field: `nodes.${nodeId}.action`,
      });
    }
    if (kind === "tool" && !isObject(action["args"]) && action["args"] !== undefined) {
      issues.push({
        message: `nodes.${nodeId}.args 必须是对象`,
        line,
        column: 1,
        field: `nodes.${nodeId}.args`,
      });
    }
  });
}

function checkTools(value: unknown, text: string, issues: MockScriptIssue[]): void {
  if (value === undefined) return;
  if (!isObject(value)) {
    issues.push({
      message: "tools 必须是 `{工具名: [返回...]}` 对象",
      line: lineOfKey(text, "tools"),
      column: 1,
      field: "tools",
    });
    return;
  }
  Object.entries(value).forEach(([tool, list], index) => {
    if (!Array.isArray(list)) {
      issues.push({
        message: `tools.${tool} 必须是数组（按调用次序列出返回值）`,
        line: lineOfKey(text, tool, index),
        column: 1,
        field: `tools.${tool}`,
      });
    }
  });
}

function checkFaults(value: unknown, text: string, issues: MockScriptIssue[]): void {
  if (value === undefined) return;
  if (!Array.isArray(value)) {
    issues.push({
      message: "faults 必须是数组",
      line: lineOfKey(text, "faults"),
      column: 1,
      field: "faults",
    });
    return;
  }
  value.forEach((item, index) => {
    // 数组项没有自己的键名可定位，用 `"mode":` 第 N 次出现的行——够把光标带到那一行
    const line = lineOfKey(text, "mode", index);
    const at = `faults[${index}]`;
    if (!isObject(item)) {
      issues.push({ message: `${at} 必须是对象`, line, column: 1, field: at });
      return;
    }
    for (const key of Object.keys(item)) {
      if (!FAULT_KEYS.includes(key)) {
        issues.push({
          message: `${at} 没有「${key}」这个键（只接受 ${FAULT_KEYS.join(" / ")}）`,
          line,
          column: 1,
          field: `${at}.${key}`,
        });
      }
    }
    if (typeof item["target"] !== "string" || item["target"] === "") {
      issues.push({
        message: `${at}.target 必填：model 故障写节点 id，工具故障写工具名（D115）`,
        line,
        column: 1,
        field: `${at}.target`,
      });
    }
    const mode = item["mode"];
    if (typeof mode !== "string" || !FAULT_MODES.includes(mode as FaultMode)) {
      issues.push({
        message: `${at}.mode 只能是 ${FAULT_MODES.join(" / ")}，收到 ${JSON.stringify(mode)}`,
        line,
        column: 1,
        field: `${at}.mode`,
      });
    } else {
      const required = REQUIRED_BY_MODE[mode];
      if (required && item[required] === undefined) {
        issues.push({
          message: `${at} 的 mode=${mode} 必须带 ${required}`,
          line,
          column: 1,
          field: `${at}.${required}`,
        });
      }
    }
    const atCall = item["at_call"];
    if (atCall !== undefined && (typeof atCall !== "number" || !Number.isInteger(atCall) || atCall < 1)) {
      issues.push({
        message: `${at}.at_call 是 1-based 的整数（mode=resume 时表示第几次唤醒）`,
        line,
        column: 1,
        field: `${at}.at_call`,
      });
    }
    const delay = item["delay_ms"];
    if (delay !== undefined && (typeof delay !== "number" || delay < 0)) {
      issues.push({
        message: `${at}.delay_ms 必须是 0 以上的毫秒`,
        line,
        column: 1,
        field: `${at}.delay_ms`,
      });
    }
  });
}

function checkPacing(value: unknown, text: string, issues: MockScriptIssue[]): void {
  if (value === undefined) return;
  if (typeof value !== "number" || !Number.isInteger(value) || value < 0 || value > 5000) {
    issues.push({
      message: "pacing_ms 必须是 0..5000 的整数（节点事件之间的模拟间隔）",
      line: lineOfKey(text, "pacing_ms"),
      column: 1,
      field: "pacing_ms",
    });
  }
}

/** 输出：脚本里被钉住的节点数与注入条数（面板用它复述"这份配方钉了什么"）。 */
export function summarizeMockScript(script: JsonObject): { nodes: number; faults: number } {
  const nodes = isObject(script["nodes"]) ? Object.keys(script["nodes"]).length : 0;
  const faults = Array.isArray(script["faults"]) ? script["faults"].length : 0;
  return { nodes, faults };
}
