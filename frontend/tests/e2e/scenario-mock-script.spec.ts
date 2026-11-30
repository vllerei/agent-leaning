import { expect, test, type Page } from "@playwright/test";

import { openTemplate } from "./helpers";

/**
 * Q15 D161（H7）：Mock 脚本编辑器 + 场景存/取，在真实浏览器里的样子。
 *
 * 两条纪律值得单独钉：
 * - 脚本编辑器的「应用」必须**改变下一次运行的路径**，否则它只是一个 JSON 文本框；
 * - 场景载入必须把**输入与脚本一起**换回来，并且表单改动要能在编辑器里看见——
 *   双向同步丢哪一边，用户都会以为"我改的没生效"。
 */

async function openMockTab(page: Page): Promise<string> {
  const path = await openTemplate(page, "template-react", "react");
  await page.getByTestId("canvas-node-agent").click();
  await page.getByRole("tab", { name: "Mock" }).click();
  await expect(page.getByTestId("mock-tab")).toBeVisible();
  return decodeURIComponent(path.split("/").pop() ?? "");
}

async function typeScript(page: Page, text: string): Promise<void> {
  await page.getByTestId("mock-script-editor").click();
  await page.keyboard.press("Control+A");
  await page.keyboard.press("Delete");
  // insertText 而不是 type：CodeMirror 的 autoCloseBrackets 会对逐键输入补上引号/括号，
  // 那会让"我打的字"和"文档里的字"不是同一份 JSON——测的是校验器，不该被编辑器补全绊住。
  await page.keyboard.insertText(text);
}

async function runToDone(page: Page): Promise<string> {
  await expect(page.getByTestId("run-graph-button")).toBeEnabled({ timeout: 20_000 });
  await page.getByTestId("run-graph-button").click();
  await expect(page.getByTestId("run-connection")).toContainText("事件流已结束", {
    timeout: 30_000,
  });
  const graphId = decodeURIComponent(new URL(page.url()).pathname.split("/").pop() ?? "");
  const list = await (await page.request.get(`/api/runs?graph_id=${graphId}&limit=1`)).json();
  return String(list.runs[0].run_id);
}

async function visitedNodes(page: Page, runId: string): Promise<Set<string>> {
  const response = await page.request.get(`/api/runs/${runId}/trace`);
  expect(response.ok()).toBe(true);
  const events = (await response.text())
    .split("\n")
    .filter((line) => line.trim())
    .map((line) => JSON.parse(line) as Record<string, unknown>);
  return new Set(
    events.filter((event) => event.event === "node_start").map((event) => String(event.node_id)),
  );
}

test("H7 编辑器写脚本 → 应用 → 这次运行真的不走工具节点", async ({ page }) => {
  await openMockTab(page);
  await typeScript(
    page,
    '{\n  "nodes": {\n    "agent": { "action": "final", "text": "编辑器钉住的收口" }\n  },\n  "faults": []\n}',
  );
  await expect(page.getByTestId("mock-script-state")).toContainText("可以应用", {
    timeout: 10_000,
  });
  await page.getByTestId("mock-script-apply").click();
  await expect(page.getByTestId("mock-script-summary")).toContainText("钉住 1 个节点");

  const runId = await runToDone(page);
  const visited = await visitedNodes(page, runId);
  expect(visited.has("agent")).toBe(true);
  expect(visited.has("tools")).toBe(false);
});

test("H7 坏脚本：点名 faults[0] 缺的那一项，并且不给应用", async ({ page }) => {
  await openMockTab(page);
  await typeScript(
    page,
    '{\n  "nodes": {},\n  "faults": [\n    { "target": "agent", "mode": "raise" }\n  ]\n}',
  );
  const errors = page.getByTestId("mock-script-errors");
  await expect(errors).toContainText("mode=raise 必须带 error", { timeout: 10_000 });
  await expect(errors).toContainText("第 4 行");
  await expect(page.getByTestId("mock-script-apply")).toBeDisabled();
  await expect(page.getByTestId("mock-script-state")).toContainText("1 处问题");

  // 改成合法：错误当场消失、按钮放开（本地校验只为"打字时就看见错"）
  await typeScript(
    page,
    '{\n  "nodes": {},\n  "faults": [\n    { "target": "agent", "mode": "raise", "error": "MOCK_MISSING" }\n  ]\n}',
  );
  await expect(page.getByTestId("mock-script-apply")).toBeEnabled({ timeout: 10_000 });
});

test("J6 同名覆盖要确认第二次才落盘，删除后列表里真的消失", async ({ page }) => {
  await openMockTab(page);
  // 第一次：新名字，直接存
  await page.getByTestId("scenario-name").fill("e2e-s16-del");
  await page.getByTestId("scenario-save").click();
  await expect(page.getByTestId("scenario-row-e2e-s16-del")).toBeVisible({ timeout: 15_000 });

  // 第二次同名：全局命名空间（D175）意味着这一盖就真丢了，所以要确认，不静默覆盖
  await page.getByTestId("scenario-save").click();
  await expect(page.getByTestId("scenario-overwrite-hint")).toBeVisible();
  await expect(page.getByTestId("scenario-save")).toContainText("确认覆盖");
  await page.getByTestId("scenario-save").click();
  await expect(page.getByRole("status").last()).toContainText("已覆盖场景 e2e-s16-del", {
    timeout: 15_000,
  });

  // 删除（D175）：行消失 + 后端 404，两处都对得上才算真删了
  await page.getByTestId("scenario-delete-e2e-s16-del").click();
  await expect(page.getByTestId("scenario-row-e2e-s16-del")).toHaveCount(0, { timeout: 15_000 });
  const gone = await page.request.get("/api/scenarios/e2e-s16-del");
  expect(gone.status()).toBe(404);
});

test("H7 场景存了取回来：输入与脚本一起换，不是只换脚本", async ({ page }) => {
  await openMockTab(page);
  await page.getByTestId("branch-picker-select").selectOption("final");
  await page.getByTestId("run-task-input").fill("场景里的那个任务");
  await page.getByTestId("scenario-name").fill("e2e-s15-scenario");
  await page.getByTestId("scenario-save").click();
  await expect(page.getByRole("status").last()).toContainText("场景已存为 e2e-s15-scenario", {
    timeout: 15_000,
  });

  // 存完之后改表单：分支换 tool、输入换掉——载入必须把两处一起还原
  await page.getByTestId("branch-picker-select").selectOption("tool");
  await page.getByTestId("run-task-input").fill("改过的输入");
  await expect(page.getByTestId("scenario-load-e2e-s15-scenario")).toBeVisible();
  await page.getByTestId("scenario-load-e2e-s15-scenario").click();
  await expect(page.getByTestId("branch-picker-select")).toHaveValue("final");
  await expect(page.getByTestId("run-task-input")).toHaveValue("场景里的那个任务");

  // 编辑器与表单是同一份事实：载入之后脚本里就该看得见那一条钉住
  await expect(page.getByTestId("mock-tab")).toContainText('"final"', { timeout: 10_000 });

  const runId = await runToDone(page);
  const visited = await visitedNodes(page, runId);
  expect(visited.has("tools")).toBe(false);
});
