import { expect, test, type FrameLocator, type Page } from "@playwright/test";

async function openGraph(page: Page, template: string): Promise<FrameLocator> {
  const response = await page.request.post("/api/graphs", { data: { template } });
  expect(response.ok()).toBeTruthy();
  const { graph_id: graphId } = (await response.json()) as { graph_id: string };
  await page.goto(`/graphs/${graphId}`);
  const frame = page.frameLocator('[data-testid="studio-frame"]');
  await expect(frame.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  return frame;
}

async function graphIdOf(frame: FrameLocator): Promise<string> {
  return (await frame.locator("body").getAttribute("data-graph-id")) || "";
}

test("studio domain packs: 应用领域包并写入 packs/守卫规则", async ({ page }) => {
  test.slow();
  const frame = await openGraph(page, "agent_full");
  await frame.locator("#studio-graph").click();
  await expect(frame.locator("#dock-domain-open")).toBeVisible();
  await frame.locator("#dock-domain-open").click();
  await expect(frame.locator('[data-domain-pack="support"]')).toBeVisible();
  await expect(frame.locator('[data-domain-pack="docs"]')).toBeVisible();
  await expect(frame.locator('[data-domain-pack="ops"]')).toBeVisible();
  await frame.locator('[data-domain-pack="support"]').click();

  const graphId = await graphIdOf(frame);
  await expect
    .poll(async () => {
      const body = await (await page.request.get(`/api/graphs/${graphId}`)).json();
      return body.document.packs as string[];
    })
    .toContain("support");
  const detail = await (await page.request.get(`/api/graphs/${graphId}`)).json();
  const guard = detail.document.nodes.find((node: { part: string }) => node.part === "guard");
  expect(guard.config.rules).toContain("support_no_promise");
});

test("studio domain packs: 向导可选领域包", async ({ page }) => {
  test.slow();
  const frame = await openGraph(page, "agent_runtime");
  await frame.locator("#studio-graph").click();
  await frame.locator("#dock-wizard-open").click();
  const wizard = frame.locator("#studio-wizard");
  await wizard.locator('[data-archetype="task"]').click();
  await wizard.locator('[data-wz-pack="docs"]').click();
  await wizard.locator("[data-wz-next]").click();
  await wizard.locator('[data-pattern="task_steps"]').click();
  await wizard.locator("[data-wz-next]").click();
  await wizard.locator("[data-wz-next]").click();
  await wizard.locator("[data-wz-finish]").click();

  await expect(wizard).toHaveCount(0);
  await expect(frame.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  await expect(frame.locator("#dock-config")).toContainText("发布检查", { timeout: 30_000 });

  const graphId = await graphIdOf(frame);
  const detail = await (await page.request.get(`/api/graphs/${graphId}`)).json();
  expect(detail.document.packs).toContain("docs");
  const guard = detail.document.nodes.find((node: { part: string }) => node.part === "guard");
  expect(guard.config.rules).toContain("docs_citations");
});
