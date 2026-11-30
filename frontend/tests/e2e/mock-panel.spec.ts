import { expect, test, type Page } from "@playwright/test";

import { openTemplate } from "./helpers";

/**
 * Q14 S14 Mock 面板（F5 / F6）在真实浏览器里的样子。
 *
 * 两件必须看见的事：
 * - 指定分支**真的改变路径**（不是界面上选了就完事），未走分支要留在覆盖率的分母里；
 * - 覆盖率面板**没有补跑按钮**（D156）：没走到的分支要用户自己改图/改脚本再跑，
 *   面板不替用户造一条绿。
 */

async function runToDone(page: Page): Promise<string> {
  await expect(page.getByTestId("run-graph-button")).toBeEnabled({ timeout: 20_000 });
  await page.getByTestId("run-graph-button").click();
  await expect(page.getByTestId("run-connection")).toContainText("事件流已结束", {
    timeout: 30_000,
  });
  const url = new URL(page.url()).pathname;
  const graphId = decodeURIComponent(url.split("/").pop() ?? "");
  const list = await (await page.request.get(`/api/runs?graph_id=${graphId}&limit=1`)).json();
  return String(list.runs[0].run_id);
}

async function traceOf(page: Page, runId: string): Promise<Record<string, unknown>[]> {
  const response = await page.request.get(`/api/runs/${runId}/trace`);
  expect(response.ok()).toBe(true);
  return (await response.text())
    .split("\n")
    .filter((line) => line.trim())
    .map((line) => JSON.parse(line) as Record<string, unknown>);
}

async function openMockTab(page: Page, template: string, node: string): Promise<string> {
  const path = await openTemplate(page, `template-${template}`, template);
  await page.getByTestId(`canvas-node-${node}`).click();
  await page.getByRole("tab", { name: "Mock" }).click();
  await expect(page.getByTestId("mock-tab")).toBeVisible();
  return decodeURIComponent(path.split("/").pop() ?? "");
}

test("F5 指定分支改变路径；F6 覆盖率如实标出未走分支，且没有补跑按钮", async ({ page }) => {
  await openMockTab(page, "react", "agent");

  // 选项来自图文档里 agent 的条件出边，不是写死的 tool/final
  await expect(page.getByTestId("branch-picker-select")).toBeVisible();
  await expect(page.getByTestId("branch-picker-select")).toContainText("final");
  await page.getByTestId("branch-picker-select").selectOption("final");

  const runId = await runToDone(page);
  const events = await traceOf(page, runId);
  const started = new Set(
    events.filter((event) => event.event === "node_start").map((event) => event.node_id),
  );
  expect(started.has("agent")).toBe(true);
  expect(started.has("finish")).toBe(true);
  // 指定走 final：工具节点这次不该被走到
  expect(started.has("tools")).toBe(false);

  await expect(page.getByTestId("coverage-panel")).toContainText("分支覆盖");
  await expect(page.getByTestId("coverage-row-agent:final")).toContainText("已覆盖");
  await expect(page.getByTestId("coverage-row-agent:tool")).toContainText("未覆盖");
  // D156：面板里不能有"把没走的分支补跑一遍"这种按钮
  await expect(page.getByRole("button", { name: /补跑|重跑|rerun/i })).toHaveCount(0);
});

test("F5 注入 raise 故障 → 真重试（trace 里 attempt=2 与 node_error 都在）", async ({ page }) => {
  await openMockTab(page, "react", "agent");
  await page.getByTestId("fault-add").click();
  // D115：model 故障的 target 是**节点 id**（工具故障才是工具名，而工具侧故障只落在
  // tool_result 里，不触发重试）。要验"真重试"就得指 agent。
  await page.getByTestId("fault-target-0").fill("agent");
  await page.getByTestId("fault-mode-0").selectOption("raise");
  await page.getByTestId("fault-error-0").fill("MOCK_MISSING");

  const runId = await runToDone(page);
  const events = await traceOf(page, runId);
  const errors = events.filter((event) => event.event === "node_error");
  expect(errors.length).toBeGreaterThan(0);
  expect(JSON.stringify(errors[0]?.payload)).toContain("MOCK_MISSING");
  // 重试是真发生的：同一个节点出现过 attempt=2 的 node_start
  const retries = events.filter(
    (event) => event.event === "node_start" && Number(event.attempt) >= 2,
  );
  expect(retries.length).toBeGreaterThan(0);
  // 降级收口：最终仍然是 completed
  const detail = await (await page.request.get(`/api/runs/${runId}`)).json();
  expect(detail.status).toBe("completed");
});
