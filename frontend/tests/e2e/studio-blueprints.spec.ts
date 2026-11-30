import { expect, test, type Page } from "@playwright/test";

/**
 * M8：领域 Blueprint 首页入口 + 向导使用领域模板。
 */

async function openStudioForWizard(page: Page) {
  const response = await page.request.post("/api/graphs", {
    data: { template: "agent_runtime" },
  });
  const { graph_id: graphId } = await response.json();
  await page.goto(`/graphs/${graphId}`);
  const frame = page.frameLocator('[data-testid="studio-frame"]');
  await expect(frame.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  return frame;
}

test("domain blueprints: 领域包面板用 support 模板新建", async ({ page }) => {
  test.slow();
  const frame = await openStudioForWizard(page);
  await frame.locator("#studio-graph").click();
  await frame.locator("#dock-domain-open").click();
  const support = frame.locator('[data-blueprint-template="support_agent"]');
  await expect(support).toBeVisible({ timeout: 20_000 });
  await support.click();

  await expect(page).toHaveURL(/\/graphs\/[a-z0-9-]+/, { timeout: 60_000 });
  const next = page.frameLocator('[data-testid="studio-frame"]');
  await expect(next.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  await expect(next.locator('#nodes .node[data-kind="guard"]')).toHaveCount(1);
  const graphId = (await next.locator("body").getAttribute("data-graph-id")) || "";
  const detail = await (await page.request.get(`/api/graphs/${graphId}`)).json();
  expect(detail.document.packs).toContain("support");
  expect(detail.document.ui.template_id).toBe("support_agent");
});

test("domain blueprints: 领域包面板用 docs 模板新建", async ({ page }) => {
  test.slow();
  const frame = await openStudioForWizard(page);
  await frame.locator("#studio-graph").click();
  await frame.locator("#dock-domain-open").click();
  const docs = frame.locator('[data-blueprint-template="docs_agent"]');
  await expect(docs).toBeVisible({ timeout: 20_000 });
  await docs.click();

  const next = page.frameLocator('[data-testid="studio-frame"]');
  await expect(next.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  await expect(next.locator('#nodes .node[data-kind="guard"]')).toHaveCount(1);
  const graphId = (await next.locator("body").getAttribute("data-graph-id")) || "";
  const detail = await (await page.request.get(`/api/graphs/${graphId}`)).json();
  expect(detail.document.ui.template_id).toBe("docs_agent");
  const runner = detail.document.nodes.find((node: { part: string }) => node.part === "agent");
  expect(runner.config.tool_allowlist).toContain("docs_search");
  expect(detail.document.packs).toContain("docs");
});

test("domain blueprints: 向导选 support 包使用领域模板", async ({ page }) => {
  test.slow();
  const frame = await openStudioForWizard(page);
  await frame.locator("#studio-graph").click();
  await frame.locator("#dock-wizard-open").click();
  const wizard = frame.locator("#studio-wizard");
  await wizard.locator('[data-archetype="qa"]').click();
  await wizard.locator('[data-wz-pack="support"]').click();
  await wizard.locator("[data-wz-next]").click();
  await wizard.locator('[data-pattern="conversation"]').click();
  await wizard.locator("[data-wz-next]").click();
  await wizard.locator("[data-wz-next]").click();
  await wizard.locator("[data-wz-finish]").click();

  await expect(wizard).toHaveCount(0);
  await expect(frame.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  await expect(frame.locator('#nodes .node[data-kind="guard"]')).toHaveCount(1);
  const graphId = (await frame.locator("body").getAttribute("data-graph-id")) || "";
  const detail = await (await page.request.get(`/api/graphs/${graphId}`)).json();
  expect(detail.document.ui.template_id).toBe("support_agent");
  expect(detail.document.packs).toContain("support");
});
