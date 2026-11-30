import { expect, test, type Page } from "@playwright/test";

/**
 * S5 退出条件（Q6 Z8）：真实浏览器点"运行"，
 * 节点依次 idle→running→ok，检查器 State tab 有 delta，Mock 横幅与 M 徽标一致。
 */

async function createLinear(page: Page) {
  await page.goto("/");
  await page.getByTestId("template-linear").getByRole("button", { name: "使用模板" }).click();
  await expect(page).toHaveURL(/\/graphs\/linear-[0-9a-f]{8}/);
}

test("Mock 运行：节点状态推进 + 事件流 + 检查器 + Mock 标识", async ({ page }) => {
  await createLinear(page);
  const canvas = page.getByTestId("graph-canvas");

  await page.getByTestId("run-task-input").fill("研究一下 SSE");
  await page.getByTestId("run-graph-button").click();

  // 运行中：至少出现过 running
  await expect(canvas.getByTestId("run-status").first()).toBeVisible({ timeout: 10_000 });

  // 终态：三个零件节点都是「完成」
  const okChips = canvas.locator('[data-testid="run-status"]', { hasText: "完成" });
  await expect(okChips).toHaveCount(3, { timeout: 15_000 });

  // Mock 标识四处之一：全局横幅（由事件 mock 字段推导）
  await expect(page.getByTestId("mock-banner")).toBeVisible();
  // 四处之二：节点角标 M
  await expect(canvas.getByTestId("run-mode")).toHaveText(["M", "M", "M"]);

  // 运行结束：连接状态与运行状态可读
  await expect(page.getByTestId("run-connection")).toContainText("事件流", { timeout: 10_000 });
  await expect(page.getByTestId("run-a11y-summary")).toContainText("运行状态：completed");

  // 检查器 State tab：state_delta 至少覆盖 pending_action / status
  await page.getByRole("tab", { name: "State" }).click();
  await expect(page.getByTestId("state-delta-pending_action")).toBeVisible();
  await expect(page.getByTestId("state-delta-status")).toBeVisible();

  // 工具 tab：echo 被真实调用（Z3 的前端面）
  await page.getByRole("tab", { name: "工具" }).click();
  await expect(page.getByTestId("tools-list")).toContainText("echo");

  // 概览 tab 仍可读，且没有伪造成耗时
  await page.getByRole("tab", { name: "概览" }).click();
  await expect(page.getByTestId("inspector-overview")).toContainText("模拟节奏");
});

test("取消按钮在 run 结束后不再显示为运行中", async ({ page }) => {
  await createLinear(page);
  await page.getByTestId("run-graph-button").click();
  await expect(page.getByTestId("run-a11y-summary")).toContainText("completed", { timeout: 15_000 });
  await expect(page.getByTestId("run-graph-button")).toBeVisible();
  await expect(page.getByTestId("cancel-run-button")).toHaveCount(0);
});
