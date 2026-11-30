import { expect, test, type Page } from "@playwright/test";

async function openStudio(page: Page) {
  const response = await page.request.post("/api/graphs", {
    data: { template: "agent_runtime" },
  });
  const { graph_id: graphId } = await response.json();
  await page.goto(`/graphs/${graphId}`);
  const frame = page.frameLocator('[data-testid="studio-frame"]');
  await expect(frame.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  return frame;
}

test("studio system: 状态、诊断复制、回收入口", async ({ page }) => {
  test.slow();
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  const frame = await openStudio(page);
  await frame.locator("#studio-graph").click();
  await expect(frame.locator("#dock-system-open")).toBeVisible();
  await frame.locator("#dock-system-open").click();

  await expect(frame.locator("#dock-config")).toContainText("系统状态");
  await expect(frame.locator("#dock-config")).toContainText("parts");
  await expect(frame.locator("#dock-config")).toContainText("存储");
  await expect(frame.locator("#dock-config")).toContainText("保留期");

  await frame.locator("#studio-system-copy").click();
  await expect(frame.locator("#fn-toast")).toContainText("诊断已复制");

  page.once("dialog", (dialog) => dialog.accept());
  await frame.locator("#studio-retention-run").click();
  await expect(frame.locator("#studio-retention-result")).toContainText("checkpoint", {
    timeout: 20_000,
  });
});
