import { expect, test, type FrameLocator, type Page } from "@playwright/test";

/**
 * M6：四步向导生成图 + 发布检查。
 */

async function openStudio(page: Page): Promise<FrameLocator> {
  const response = await page.request.post("/api/graphs", {
    data: { template: "agent_runtime" },
  });
  expect(response.ok()).toBeTruthy();
  const { graph_id: graphId } = (await response.json()) as { graph_id: string };
  await page.goto(`/graphs/${graphId}`);
  const frame = page.frameLocator('[data-testid="studio-frame"]');
  await expect(frame.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  return frame;
}

test("studio wizard: 问答模板选规则时自动插入守卫", async ({ page }) => {
  test.slow();
  const frame = await openStudio(page);
  await frame.locator("#studio-graph").click();
  await frame.locator("#dock-wizard-open").click();
  const wizard = frame.locator("#studio-wizard");
  await wizard.locator('[data-archetype="qa"]').click();
  await wizard.locator("[data-wz-next]").click();
  await wizard.locator('[data-pattern="conversation"]').click();
  await wizard.locator("[data-wz-next]").click();
  await wizard.locator("[data-wz-next]").click();
  await wizard.locator("[data-wz-finish]").click();

  await expect(wizard).toHaveCount(0);
  await expect(frame.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  await expect(frame.locator('#nodes .node[data-kind="guard"]')).toHaveCount(1);
  await expect(frame.locator("#dock-config")).toContainText("发布检查", { timeout: 30_000 });
});

test("studio wizard: 审批型生成带 human 节点", async ({ page }) => {
  test.slow();
  const frame = await openStudio(page);
  await frame.locator("#studio-graph").click();
  await frame.locator("#dock-wizard-open").click();
  const wizard = frame.locator("#studio-wizard");
  await wizard.locator('[data-archetype="approval"]').click();
  await wizard.locator("[data-wz-next]").click();
  await wizard.locator('[data-pattern="approval"]').click();
  await wizard.locator("[data-wz-next]").click();
  await wizard.locator("[data-wz-next]").click();
  await wizard.locator("[data-wz-finish]").click();

  await expect(wizard).toHaveCount(0);
  await expect(frame.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  await expect(frame.locator('#nodes .node[data-kind="human"]')).toHaveCount(1);
  await expect(frame.locator("#dock-config")).toContainText("发布检查", { timeout: 30_000 });
});

test("studio wizard: 四步生成并打开发布检查", async ({ page }) => {
  test.slow();
  const frame = await openStudio(page);
  await frame.locator("#studio-graph").click();
  await expect(frame.locator("#dock-wizard-open")).toBeVisible();
  await frame.locator("#dock-wizard-open").click();

  const wizard = frame.locator("#studio-wizard");
  await expect(wizard).toBeVisible();
  await wizard.locator('[data-archetype="task"]').click();
  await wizard.locator("[data-wz-next]").click();
  await expect(wizard.locator('[data-pattern="tool_loop"]')).toBeVisible();
  await wizard.locator('[data-pattern="tool_loop"]').click();
  await wizard.locator("[data-wz-next]").click();
  await wizard.locator('[data-wz-tool="calc"]').check();
  await wizard.locator("[data-wz-next]").click();
  await wizard.locator('[data-wz-rule="citations_required"]').check();
  await wizard.locator("[data-wz-finish]").click();

  await expect(wizard).toHaveCount(0);
  await expect(frame.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  await expect(frame.locator("#dock-config")).toContainText("发布检查", { timeout: 30_000 });
  await expect(frame.locator("#dock-config")).toContainText("还需要补");
  await expect(frame.locator('#nodes .node[data-kind="guard"]')).toHaveCount(1);

  const graphId = (await frame.locator("body").getAttribute("data-graph-id")) || "";
  expect(graphId).toBeTruthy();
  const detail = await (await page.request.get(`/api/graphs/${graphId}`)).json();
  const guard = detail.document.nodes.find((node: { part: string }) => node.part === "guard");
  const tools = detail.document.nodes.find((node: { part: string }) => node.part === "tool_executor");
  expect(guard.config.rules).toContain("citations_required");
  expect(tools.config.tool_allowlist).toContain("calc");
  expect(detail.document.state.channels.pending_action).toBeTruthy();
});
