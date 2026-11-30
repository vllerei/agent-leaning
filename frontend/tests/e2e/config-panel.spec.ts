import { expect, test, type Page } from "@playwright/test";

import { openTemplate } from "./helpers";

/**
 * Q12 S13 配置面板（R2 / R3 / R5）在真实浏览器里的口径。
 *
 * 只验界面上看得见的三件事：生效值与来源徽标、简单/高级切换不丢覆盖、
 * 挂包后来源徽标换成「能力包」。三级优先级的算法在 pytest 与 vitest 里测，
 * 这里测的是"用户看到的那个说法对不对"。
 */

async function openToolsConfig(page: Page): Promise<string> {
  const path = await openTemplate(page, "template-linear", "linear");
  await page.getByTestId("canvas-node-tools").click();
  await page.getByRole("tab", { name: "配置" }).click();
  await expect(page.getByTestId("config-tab")).toBeVisible();
  return decodeURIComponent(path.split("/").pop() ?? "");
}

/** 只声明这个 spec 用到的那几层，避免 `any` 把断言的类型检查架空。 */
interface DocWithConfig {
  nodes: { config: Record<string, unknown> }[];
}

async function documentOf(page: Page, graphId: string): Promise<DocWithConfig> {
  const response = await page.request.get(`/api/graphs/${graphId}`);
  expect(response.ok()).toBe(true);
  const body = (await response.json()) as { document: DocWithConfig };
  return body.document;
}

test("R2 生效值：未设置显示默认，改后来源=本节点，恢复默认=删键", async ({ page }) => {
  const graphId = await openToolsConfig(page);

  await expect(page.getByTestId("config-unset")).toContainText("默认 20");
  await expect(page.getByTestId("config-source-default")).toBeVisible();

  await page.getByTestId("config-field-timeout_s").fill("30");
  await expect(page.getByTestId("config-value")).toContainText("30");
  await expect(page.getByTestId("config-source-node")).toBeVisible();
  await page.getByTestId("save-graph-button").click();
  expect((await documentOf(page, graphId)).nodes[1].config.timeout_s).toBe(30);

  // 恢复默认不能写成 `timeout_s: 20`——写了就永远算本节点覆盖，包/默认再也回不来
  await page.getByTestId("config-reset-timeout_s").click();
  await page.getByTestId("save-graph-button").click();
  expect("timeout_s" in (await documentOf(page, graphId)).nodes[1].config).toBe(false);
});

test("R3/D146 简单/高级：预填不算覆盖，用户改过才算；高级字段只露只读 chip", async ({ page }) => {
  const graphId = await openToolsConfig(page);
  // linear 的模板就带着 tool_allowlist（x-ui 是 advanced）：简单模式该只露摘要 chip，
  // 并且不把它算进"N 个高级参数仍在生效"——用户没填过的东西不该让他去追
  await expect(page.getByTestId("config-chip-tool_allowlist")).toContainText("echo");
  await expect(page.getByTestId("config-field-tool_allowlist")).toHaveCount(0);
  await expect(page.getByTestId("config-advanced-count")).toHaveText("");

  // 换一个真的没预填的高级字段：model 的 temperature
  await page.getByTestId("canvas-node-agent").click();
  await page.getByRole("tab", { name: "配置" }).click();
  await page.getByTestId("config-mode-advanced").click();
  await page.getByTestId("config-field-temperature").fill("0.9");
  await page.getByTestId("config-mode-simple").click();
  await expect(page.getByTestId("config-advanced-count")).toContainText("1 个高级参数仍在生效");
  await expect(page.getByTestId("config-advanced-count")).toContainText("temperature");
  // 切换不清覆盖：温度仍在文档里（存一次，让服务端说了算）
  await page.getByTestId("save-graph-button").click();
  const doc = await documentOf(page, graphId);
  expect(JSON.stringify(doc.nodes)).toContain("0.9");
});

test("E5/D142 JSON 编辑器：本地校验、行列↔字段、禁表达式、合法才给应用", async ({ page }) => {
  const graphId = await openToolsConfig(page);
  await page.getByTestId("config-json-open").click();
  await expect(page.getByTestId("json-editor")).toBeVisible();

  const editor = page.locator(".cm-content");
  await editor.click();
  await page.keyboard.press("Control+A");
  await page.keyboard.insertText('{\n  "timeout_s": 900,\n  "tool_allowlist": ["{{tool}}"]\n}');
  const errors = page.getByTestId("json-editor-errors");
  await expect(errors).toContainText("第 2 行");
  await expect(errors).toContainText("timeout_s");
  await expect(errors).toContainText("表达式");
  await expect(page.getByTestId("json-editor-apply")).toBeDisabled();

  await page.keyboard.press("Control+A");
  await page.keyboard.insertText('{"timeout_s": 30, "tool_allowlist": ["echo"]}');
  await expect(page.getByTestId("json-editor-state")).toContainText("可以应用");
  await page.getByTestId("json-editor-apply").click();
  await expect(page.getByTestId("config-value")).toHaveText("30");

  await page.getByTestId("save-graph-button").click();
  expect((await documentOf(page, graphId)).nodes[1].config.timeout_s).toBe(30);
});

test("R5 挂包：来源徽标变成能力包，包里的默认值参与生效，图还能跑", async ({ page }) => {
  const slug = "e2e-s13-pack";
  const written = await page.request.put(`/api/packs/${slug}`, {
    data: {
      slug,
      label: "S13 包",
      // D155：pack 这一级兜底来自 node_defaults（Q13 时代"取工具的 timeout_s"那条规则已作废）
      tools: [{ id: "echo", schema_ref: "echo", impl_ref: "echo", timeout_s: 20 }],
      node_defaults: { tool_executor: { timeout_s: 35 } },
      prompts: {},
      schemas: {},
      context_policies: {},
      guards: [],
      model_profiles: {},
      retrieval: {},
      evaluation: {},
    },
  });
  expect(written.ok()).toBe(true);

  const graphId = decodeURIComponent((await openTemplate(page, "template-linear", "linear"))
    .split("/")
    .pop() ?? "");
  await page.getByRole("tab", { name: "概览" }).click();
  await page.getByTestId(`pack-option-${slug}`).click();
  await page.getByTestId("save-graph-button").click();

  await page.getByTestId("canvas-node-tools").click();
  await page.getByRole("tab", { name: "配置" }).click();
  await expect(page.getByTestId("config-unset")).toContainText("默认 35");
  await expect(page.getByTestId("config-source-pack")).toBeVisible();

  // D130 的实际效果：挂了已装包的图不再被校验层判成坏图
  const response = await page.request.post(`/api/graphs/${graphId}/run`, {
    data: { mode: "mock", input: { task: "挂包跑一次" } },
  });
  const body = await response.text();
  expect(response.status(), body).toBe(200);
});
