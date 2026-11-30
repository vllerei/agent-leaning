import { expect, test, type Page } from "@playwright/test";

import { dragHandle, dropLeftOfFinish, dropPart, openTemplate } from "./helpers";

/**
 * S4 退出条件（Q5 §11.2 Y9/Y10/Y12/Y15）+ Q6 Z9：
 * 拖入零件 → 连一条边 → 改标题 → 保存 → 刷新仍在；两标签并发保存 → 409 → 基于最新重试。
 * 拖拽动作统一走 tests/e2e/helpers.ts（落点相对节点自身，画布高度变化不影响命中）。
 */

async function createBlank(page: Page) {
  return openTemplate(page, "template-blank", "blank");
}


test("拖入 model、连 answer 边、改标题、保存，刷新仍在", async ({ page }) => {
  await createBlank(page);
  const canvas = page.getByTestId("graph-canvas");

  await expect(canvas.locator(".react-flow__node")).toHaveCount(3);
  await expect(canvas.locator(".react-flow__edge")).toHaveCount(2);

  await dropLeftOfFinish(page, "part-model");
  const answerSource = canvas.locator('[data-handleid="answer"].react-flow__handle-right');
  await expect(answerSource).toHaveCount(1);
  const answerTarget = canvas.locator(
    '[data-id="finish"] [data-handleid="answer"].react-flow__handle-left',
  );

  await dragHandle(page, answerSource, answerTarget);
  await expect(canvas.locator(".react-flow__edge")).toHaveCount(3);
  await expect(page.getByTestId("connection-reason")).toHaveCount(0);

  await canvas.getByTestId("canvas-node-finish").click();
  await page.getByTestId("node-title-input-finish").fill("最终答复");
  await page.getByTestId("save-graph-button").click();
  await expect(page.getByText("已保存为 v2")).toBeVisible();

  await page.reload();
  await expect(canvas.getByTestId("canvas-node-finish")).toBeVisible();
  await expect(canvas.getByText("最终答复", { exact: true })).toBeVisible();
  await expect(canvas.locator(".react-flow__node")).toHaveCount(4);
  await expect(canvas.locator(".react-flow__edge")).toHaveCount(3);
});

test("类型不匹配的连线：不产生边，且提示条给出可读原因（Q6 Z9/D70）", async ({ page }) => {
  await createBlank(page);
  const canvas = page.getByTestId("graph-canvas");
  await dropLeftOfFinish(page, "part-model");

  const pendingSource = canvas.locator('[data-handleid="pending_action"]');
  await expect(pendingSource).toHaveCount(1);
  const answerTarget = canvas.locator(
    '[data-id="finish"] [data-handleid="answer"].react-flow__handle-left',
  );

  await dragHandle(page, pendingSource, answerTarget);
  await expect(canvas.locator(".react-flow__edge")).toHaveCount(2);
  const reason = page.getByTestId("connection-reason");
  await expect(reason).toBeVisible();
  await expect(reason).toContainText("类型不匹配");

  // 提示条只在落点确定时出现，不随悬停反复改写：成功连线后清掉
  await dragHandle(page, canvas.locator('[data-handleid="answer"].react-flow__handle-right'), answerTarget);
  await expect(canvas.locator(".react-flow__edge")).toHaveCount(3);
  await expect(page.getByTestId("connection-reason")).toHaveCount(0);
});

test("两个标签并发保存：第二个 409 → 基于最新重试", async ({ page, context }) => {
  const path = await createBlank(page);
  const other = await context.newPage();
  await other.goto(path);

  await page.getByTestId("graph-label-input").fill("标签甲");
  await page.getByTestId("save-graph-button").click();
  await expect(page.getByText("已保存为 v2")).toBeVisible();

  await other.getByTestId("graph-label-input").fill("标签乙");
  await other.getByTestId("save-graph-button").click();
  const banner = other.getByTestId("conflict-banner");
  await expect(banner).toBeVisible();
  await expect(banner).toContainText("当前 v2");

  await banner.getByRole("button", { name: "基于最新重试" }).click();
  await expect(other.getByText("已保存为 v3")).toBeVisible();

  await page.reload();
  await expect(page.getByTestId("graph-label-input")).toHaveValue("标签乙");
});

test("Ctrl+Z 撤销语义编辑，位置随之回跳（D67）", async ({ page }) => {
  await createBlank(page);
  const canvas = page.getByTestId("graph-canvas");
  await dropPart(page, "part-model", 280, 160);
  await expect(canvas.locator(".react-flow__node")).toHaveCount(4);

  await page.keyboard.press("Control+z");
  await expect(canvas.locator(".react-flow__node")).toHaveCount(3);

  await page.keyboard.press("Control+Shift+z");
  await expect(canvas.locator(".react-flow__node")).toHaveCount(4);
});
