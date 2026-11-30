import { expect, test } from "@playwright/test";

/**
 * S3 冒烟（Q5 D68 后：锚点可见，react 节点数 3+2=5、边 4 条）。
 */
test("从 ReAct 模板建图并看到画布与列表", async ({ page }) => {
  await page.goto("/");

  const card = page.getByTestId("template-react");
  await expect(card).toBeVisible();
  await card.getByRole("button", { name: "使用模板" }).click();

  await expect(page).toHaveURL(/\/graphs\/react-[0-9a-f]{8}/);

  const canvas = page.getByTestId("graph-canvas");
  await expect(canvas.locator(".react-flow__node")).toHaveCount(5);
  await expect(canvas.getByTestId("canvas-node-agent")).toBeVisible();
  await expect(canvas.getByTestId("canvas-node-tools")).toBeVisible();
  await expect(canvas.getByTestId("canvas-node-finish")).toBeVisible();
  await expect(canvas.getByTestId("canvas-anchor-start")).toBeVisible();
  await expect(canvas.getByTestId("canvas-anchor-end")).toBeVisible();
  // D68 的「边数 4」按**逻辑边**计：start→agent、agent 条件边、tools→agent、finish→end。
  // 画布上一条条件边的每个 label 各画一根（React Flow 无法一边双目标），故 DOM 里是 5 根。
  // Q8 D93：react 多了一条 tools→finish 收口边（2 分支 + 1 循环 + 1 收口 + 2 静态）
  await expect(canvas.locator(".react-flow__edge")).toHaveCount(6);
  await expect(canvas.getByText("上限 8 次", { exact: false }).first()).toBeVisible();

  const labels = canvas.locator(".react-flow__edge");
  await expect(labels.first()).toBeVisible();
  await expect(canvas.getByText("tool", { exact: true }).first()).toBeVisible();
  await expect(canvas.getByText("final", { exact: true }).first()).toBeVisible();

  const graphId = new URL(page.url()).pathname.split("/").pop() ?? "";
  await page.goto("/");
  const row = page.getByTestId(`graph-row-${graphId}`);
  await expect(row).toBeVisible();
  await row.click();
  await expect(page.getByTestId("graph-canvas")).toBeVisible();
});
