import { expect, test, type FrameLocator, type Page } from "@playwright/test";

/**
 * M4：Tool Manifest 绑定/测试 + Channel Pattern / 读写矩阵。
 */

async function openGraph(page: Page, template: string): Promise<FrameLocator> {
  const response = await page.request.post("/api/graphs", { data: { template } });
  expect(response.ok()).toBeTruthy();
  const { graph_id: graphId } = (await response.json()) as { graph_id: string };
  await page.goto(`/graphs/${graphId}`);
  const frame = page.frameLocator('[data-testid="studio-frame"]');
  await expect(frame.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  return frame;
}

test("studio capabilities: 工具绑定 + 测试 + 状态模式/矩阵", async ({ page }) => {
  test.slow();
  const frame = await openGraph(page, "agent_full");

  // 工具节点：勾选 + 显式测试 calc。
  await frame.locator('#nodes .node[data-kind="tool"]').first().dblclick();
  const dock = frame.locator(".studio-edit-panel");
  await expect(dock.locator('[data-tool-bind="calc"]')).toBeVisible();
  await expect(dock.locator('[data-tool-bind="calc"]')).toBeChecked();
  await dock.locator('[data-tool-toggle="calc"]').click();
  await dock.locator('[data-tool-args="calc"]').fill('{"expression":"2 + 3"}');
  await dock.locator('[data-tool-run="calc"]').click();
  await expect(dock.locator('[data-tool-result="calc"]')).toContainText("通过", { timeout: 15_000 });
  await dock.locator("#studio-node-save").click();

  // 状态通道：从模式开始 + 读写矩阵。
  await frame.locator("#studio-graph").click();
  await expect(frame.locator("#dock-state-open")).toBeVisible();
  await frame.locator("#dock-state-open").click();
  await expect(frame.locator('[data-channel-pattern="tool_loop"]')).toBeVisible();
  await frame.locator('[data-channel-pattern="tool_loop"]').click();
  await expect(frame.locator("#dock-config")).toContainText("pending_action");
  await expect(frame.locator("#dock-config")).toContainText("tool_results");
  await expect(frame.locator("#dock-config")).toContainText("读写矩阵");
});
