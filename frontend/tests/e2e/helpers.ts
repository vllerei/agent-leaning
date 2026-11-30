import { expect, type Page } from "@playwright/test";

/**
 * E2E 共用动作（Q5 §11 / Q6 R9 / Q7 D81 / Q9 D111 / Q10 E 系列）。
 *
 * 端口按行精确命中（约 12px），而 fitView 与 handleBounds 重测会让端口在屏幕上挪几像素，
 * 所以拖拽必须：等视口静止 → 每个盒子读到稳定为止 → 按下后确认连接线出现 → 抬手前重量落点。
 */

export async function openTemplate(page: Page, testId: string, pattern: string) {
  await page.goto("/");
  await page.getByTestId(testId).getByRole("button", { name: "使用模板" }).click();
  await expect(page).toHaveURL(new RegExp(`/graphs/${pattern}-[0-9a-f]{8}`));
  return new URL(page.url()).pathname;
}

export async function dropPart(page: Page, testId: string, x: number, y: number) {
  const dataTransfer = await page.evaluateHandle(() => new DataTransfer());
  await page.getByTestId(testId).dispatchEvent("dragstart", { dataTransfer });
  await page
    .getByTestId("graph-canvas")
    .dispatchEvent("drop", { dataTransfer, clientX: x, clientY: y });
}

/**
 * 落点相对 finish 自身：左边一个节点宽 + 80px 间距。
 * 绝对像素偏移会随画布高度变化（时间线上/折叠）而因 fitView 缩放不同让两个节点重叠，
 * 重叠时抬手落点会命中自己或邻居端口——正是 R9 那类 flake 的根因。
 */
export async function dropLeftOfFinish(page: Page, testId: string) {
  const canvasBox = await page.getByTestId("graph-canvas").boundingBox();
  const finishBox = await page
    .getByTestId("graph-canvas")
    .getByTestId("canvas-node-finish")
    .boundingBox();
  expect(canvasBox).not.toBeNull();
  expect(finishBox).not.toBeNull();
  if (!canvasBox || !finishBox) return;
  const x = Math.max(finishBox.x - finishBox.width - 80, canvasBox.x + 40);
  await dropPart(page, testId, x, finishBox.y + 40);
}

/** 等 React Flow 视口变换停住：冷启动时 catalog 到齐才会 fitView，中途量到的坐标会失效。 */
export async function waitViewportIdle(page: Page) {
  const viewport = page.locator(".react-flow__viewport");
  let previous = "";
  let stable = 0;
  for (let attempt = 0; attempt < 40; attempt += 1) {
    const transform = await viewport.evaluate((el) => getComputedStyle(el).transform);
    // 连续三次一致才算停下：fitView 动画分批启动，只比两次会在启动前的空档误判为静止
    stable = transform === previous ? stable + 1 : 0;
    if (stable >= 3) return;
    previous = transform;
    await page.waitForTimeout(100);
  }
}

/** 连续两次读数一致才算盒子稳定；端口会随 handleBounds 重测而挪动几像素。 */
async function settleBox(page: Page, locator: ReturnType<Page["locator"]>) {
  let previous = await locator.boundingBox();
  for (let attempt = 0; attempt < 12; attempt += 1) {
    await page.waitForTimeout(60);
    const current = await locator.boundingBox();
    if (
      previous &&
      current &&
      Math.abs(previous.x - current.x) < 0.5 &&
      Math.abs(previous.y - current.y) < 0.5
    ) {
      return current;
    }
    previous = current;
  }
  return previous;
}

async function tryDrag(
  page: Page,
  from: ReturnType<Page["locator"]>,
  to: ReturnType<Page["locator"]>,
) {
  const start = await settleBox(page, from);
  const target = await settleBox(page, to);
  if (!start || !target) return false;
  // Q12 D140：按下前**即时**重取起点盒子。就绪信号只能保证"曾经稳过"，
  // 面板展开/fitView 这类事后位移发生在信号之后，缓存坐标必然按空。
  const press = (await from.boundingBox()) ?? start;
  await page.mouse.move(press.x + press.width / 2, press.y + press.height / 2);
  await page.mouse.down();
  await page.mouse.move((press.x + target.x) / 2, (press.y + target.y) / 2 - 20, { steps: 8 });
  // 没连上线说明按下那一刻端口已经挪走：抬手重来，而不是把假象留给后续断言
  const line = await canvasConnectionLines(page);
  if (!line) {
    await page.mouse.up();
    return false;
  }
  const fresh = (await to.boundingBox()) ?? target;
  await page.mouse.move(fresh.x + fresh.width / 2, fresh.y + fresh.height / 2, { steps: 8 });
  await page.mouse.up();
  return true;
}

async function canvasConnectionLines(page: Page) {
  return (await canvas(page).locator(".react-flow__connectionline").count()) > 0;
}

function canvas(page: Page) {
  return page.getByTestId("graph-canvas");
}

/**
 * 端口可连的确定性信号：画布把"每个节点的盒子都量完了"写在 `data-nodes-ready` 上，
 * 而 handleBounds 只在测量完成之后才存在——没量完就按下必然抓空。
 *
 * 为什么不用 `data-edge-health`：拖入新节点后那一刻自检还是上一轮的 `ok`（放行标志是单向的），
 * 于是"看起来就绪、实际没就绪"（W8/W9 就是这么红的）。Q12 D134 因此换成节点自身的测量事实。
 */
export async function waitHandlesReady(page: Page) {
  await expect
    .poll(async () => (await canvas(page).getAttribute("data-nodes-ready")) === "true", {
      timeout: 15_000,
    })
    .toBe(true);
}

/**
 * 起一条连线。Q13 D143 的口径：**这里不判定成败，判定的是用例里的操作结果**
 * （出现了预期的边 / 出现了类型不匹配提示条）。
 *
 * 为什么：按下没命中端口是布局抖动（面板展开、fitView、测量帧）的产物，不是产品行为；
 * 把它写成断言就等于"要求一次命中"，而那本质不可保证。口径风险已由 D143 明确接受——
 * 换来的是：连线真的连不上时，仍然是结果断言把问题报出来。
 * 重试保持有界（≤2 次补救），只与 `waitHandlesReady` + 按下前即时重取配合使用。
 */
export async function dragHandle(
  page: Page,
  from: ReturnType<Page["locator"]>,
  to: ReturnType<Page["locator"]>,
): Promise<boolean> {
  await waitViewportIdle(page);
  await waitHandlesReady(page);
  for (let attempt = 0; attempt < 3; attempt += 1) {
    if (await tryDrag(page, from, to)) return true;
    await waitViewportIdle(page);
    await waitHandlesReady(page);
  }
  return false;
}

/** 每个节点同一侧的端口 y 坐标清单（W7 用它证明端口没有叠在一起）。 */
export async function handleRows(page: Page) {
  return canvas(page)
    .locator(".react-flow__handle")
    .evaluateAll((els) =>
      els.map((el) => {
        const rect = el.getBoundingClientRect();
        const side = el.className.includes("right") ? "R" : "L";
        const node = el.closest(".react-flow__node")?.getAttribute("data-id") ?? "?";
        return `${node}|${side}|${el.getAttribute("data-handleid")}|${Math.round(rect.y)}`;
      }),
    );
}
