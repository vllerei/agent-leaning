import { describe, expect, it } from "vitest";

import {
  lineOfKey,
  summarizeMockScript,
  validateMockScript,
} from "@/lib/mock/script";
import { describeCost } from "@/components/timeline/run-timeline";

/**
 * Mock 脚本本地校验与成本口径（Q15 D161 / D163）的纯函数面。
 *
 * 这些规则与后端 `MockScript` / `FaultSpec` 同源，但**这里能当场测**：坏脚本的行列、
 * mode 的必填配对、表达式记号——浏览器用例只演一次交互，规则本身要逐条钉住。
 */

const SPACED = `{
  "nodes": {
    "agent": { "action": "final" }
  },
  "faults": [],
  "pacing_ms": 0
}`;

describe("validateMockScript", () => {
  it("空文本与合法脚本都不报错", () => {
    expect(validateMockScript("")).toEqual([]);
    expect(validateMockScript(SPACED)).toEqual([]);
  });

  it("顶层未知键要点名，并带出它所在行", () => {
    const issues = validateMockScript('{\n  "node": {},\n  "faults": []\n}');
    expect(issues).toHaveLength(1);
    expect(issues[0]?.field).toBe("node");
    expect(issues[0]?.line).toBe(2);
    expect(issues[0]?.message).toContain("不是 MockScript 的键");
  });

  it("action 枚举写错要说清接受哪些值", () => {
    const issues = validateMockScript('{"nodes": {"agent": {"action": "maybe"}}}');
    expect(issues.some((item) => item.field === "nodes.agent.action")).toBe(true);
    expect(issues.some((item) => item.message.includes("tool / final / text"))).toBe(true);
  });

  it("节点里多余的键不能混过去（extra=forbid 的同一条口径）", () => {
    const issues = validateMockScript('{"nodes": {"agent": {"action": "final", "toolname": "x"}}}');
    expect(issues.some((item) => item.message.includes("toolname"))).toBe(true);
  });

  it("mode 与必填参数配对：raise 要 error、slow 要 delay_ms、partial 要 answers", () => {
    for (const [mode, expected] of [
      ["raise", "error"],
      ["slow", "delay_ms"],
      ["partial", "answers"],
    ] as const) {
      const issues = validateMockScript(
        `{"faults": [{ "target": "agent", "mode": "${mode}" }]}`
      );
      expect(issues.some((item) => item.message.includes(`mode=${mode} 必须带 ${expected}`)), mode).toBe(
        true
      );
    }
  });

  it("resume 只要 target 就合法，at_call 说的是第几次唤醒", () => {
    expect(validateMockScript('{"faults": [{"target": "approve", "mode": "resume"}]}')).toEqual([]);
    expect(
      validateMockScript('{"faults": [{"target": "approve", "mode": "resume", "at_call": 0}]}')
        .length,
    ).toBe(1);
  });

  it("mode 只能是那七种（D167 之后 slow/resume 不再被排除）", () => {
    const issues = validateMockScript('{"faults": [{"target": "a", "mode": "explode"}]}');
    expect(issues.some((item) => item.message.includes("slow"))).toBe(true);
    expect(issues.some((item) => item.message.includes("resume"))).toBe(true);
  });

  it("工具侧故障的 target 缺失要点名 D115 的口径", () => {
    const issues = validateMockScript('{"faults": [{"mode": "raise", "error": "X"}]}');
    expect(issues.some((item) => item.message.includes("D115"))).toBe(true);
  });

  it("pacing_ms 超出 0..5000 要拦（后端同一个上限）", () => {
    expect(validateMockScript('{"pacing_ms": 9000}')[0]?.field).toBe("pacing_ms");
    expect(validateMockScript('{"pacing_ms": 120}')).toEqual([]);
  });

  it("表达式记号一律拒绝：配置只认纯数据（Q1 §19.5）", () => {
    const issues = validateMockScript('{"nodes": {"agent": {"action": "final", "text": "{{tool}}"}}}');
    expect(issues.some((item) => item.message.includes("表达式记号"))).toBe(true);
  });

  it("语法错误给出行列，而不是只说 parse 失败", () => {
    const issues = validateMockScript('{\n  "nodes": {,\n}}');
    expect(issues[0]?.message).toContain("JSON 语法错误");
    expect(issues[0]?.line).toBeGreaterThanOrEqual(2);
    expect(issues[0]?.column).toBeGreaterThan(1);
  });

  it("根不是对象时直说（避免后面每一条都在猜）", () => {
    expect(validateMockScript("[1,2]")[0]?.message).toContain("必须是 JSON 对象");
  });

  it("tools 的每一项必须是数组（按调用次序列返回值）", () => {
    const issues = validateMockScript('{"tools": {"echo": {"result": 1}}}');
    expect(issues.some((item) => item.field === "tools.echo")).toBe(true);
  });

  it("lineOfKey 按第 n 次出现定位，重复键不会都指到第一行", () => {
    const text = '{\n "mode": "raise",\n "x": 1,\n "mode": "slow"\n}';
    expect(lineOfKey(text, "mode")).toBe(2);
    expect(lineOfKey(text, "mode", 1)).toBe(4);
    expect(lineOfKey(text, "nope")).toBe(1);
  });

  it("summarizeMockScript 复述配方钉了什么", () => {
    expect(
      summarizeMockScript({ nodes: { a: { action: "final" } }, faults: [{ target: "a" }] }),
    ).toEqual({ nodes: 1, faults: 1 });
  });
});

describe("describeCost（D163 成本口径分叉）", () => {
  it("Mock 明说计不了成本，不编一个 0", () => {
    expect(describeCost([{ event: "run_end", payload: {} }], true).text).toContain("不计成本");
  });

  it("real 报 token / 美元 / 调用次数", () => {
    const view = describeCost(
      [
        {
          event: "run_end",
          payload: { usage: { total_tokens: 18, cost_usd: 0.000078, calls: 1 } },
        },
      ],
      false,
    );
    expect(view.text).toContain("18 tokens");
    expect(view.text).toContain("$0.000078");
    expect(view.exceeded).toBe(false);
  });

  it("超预算要在这行字里说出来", () => {
    const view = describeCost(
      [
        { event: "log", status: "error", payload: { error_code: "BUDGET_EXCEEDED" } },
        { event: "run_end", payload: { usage: { total_tokens: 1800, cost_usd: 0.01, calls: 2 } } },
      ],
      false,
    );
    expect(view.exceeded).toBe(true);
    expect(view.text).toContain("预算超限终止");
  });

  it("real 但还没有 usage（比如刚起步）不要显示成 0 成本", () => {
    expect(describeCost([{ event: "run_start", payload: {} }], false).text).toContain("尚无 usage");
  });
});
