import { defineConfig, devices } from "@playwright/test";

/**
 * E2E 配置（Q4 §5.1 / D58）。
 *
 * Playwright 自己拉起后端与前端；本地已有服务时复用（`reuseExistingServer`），
 * CI 上永远新起。E2E 不进 `check.sh`，只由 `check-e2e.sh` 与 CI 执行。
 */
export default defineConfig({
  testDir: "./tests/e2e",
  // D182：超时放宽是为了覆盖**冷编译**（Next 按需编译每个路由，本机负载高时 60s 不够，
  // Q16 实测出现过三条 `page.goto` 60s 超时——那是环境红，不是产品红）。
  // 同时**明确 retries: 0**：加重试会把真断言红洗成"跑三次总有一次绿"，那正是我们要防的假绿。
  timeout: 90_000,
  retries: 0,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: process.env.PLAYWRIGHT_BASE_URL || "http://127.0.0.1:3000",
    viewport: { width: 1680, height: 1050 },
    trace: "retain-on-failure",
  },
  // 注意：`projects[].use` 会**覆盖**顶层 `use`，把 devices 的视口写在这里会顶掉上面的设置
  // （Q1 §15.2 三栏 + S7 时间线要 ≥1280 才不挤，探针实测 1280×720 时画布只剩 680×412）。
  projects: [
    {
      name: "chromium",
      // observe 用例属于"报告但不 gate"的那一族（D176），所以和 narrow 一样从门禁里排除
      testMatch: /^(?!.*(?:narrow|observe)).*\.spec\.ts$/,
      // D150：端口拖拽族挪进独立 project（非门禁）。它们对布局抖动本质脆弱，
      // 留在门禁里只会把"产品行为对不对"和"这一帧坐标稳不稳"混成同一个红。
      // 注意 grep 匹配的是 titlePath（含文件路径），所以不能用 ^ 锚定标题开头。
      grepInvert: /(拖入 model|类型不匹配的连线|W7 多端口|W8\/W9)/,
      use: { ...devices["Desktop Chrome"], viewport: { width: 1680, height: 1050 } },
    },
    {
      // Q16 D176：观测族。跑、打印数字、不 gate 退出——与 drag 同等待遇。
      // 顶栏"永远单行"当硬门禁是对未来 UI 的过度约束，但它量到过的真问题值得继续报。
      name: "observation",
      testMatch: /\.observe\.spec\.ts$/,
      use: { ...devices["Desktop Chrome"], viewport: { width: 1680, height: 1050 } },
    },
    {
      // Q12 D150：已知缺陷 tracked。这里跑通不代表稳，跑红也不 gate 退出——
      // 真正的结论要等 CI/另一环境的对照（remote 接上后跑）。
      name: "drag",
      testMatch: /^(?!.*(?:narrow|observe)).*\.spec\.ts$/,
      grep: /(拖入 model|类型不匹配的连线|W7 多端口|W8\/W9)/,
      fullyParallel: false,
      use: { ...devices["Desktop Chrome"], viewport: { width: 1680, height: 1050 } },
    },
    {
      // Q9 D109：窄屏专测（时间线默认折叠 + <1280 检查器抽屉）
      name: "narrow",
      testMatch: /narrow.*\.spec\.ts$/,
      use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 720 } },
    },
  ],
  webServer: [
    {
      command:
        "uv run --directory ../backend uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log",
      url: "http://127.0.0.1:8000/api/health",
      // D135：check-e2e.sh 会注入一次性 DATA_DIR。此时**绝不能**复用已在 :8000 上的服务——
      // 复用的话环境变量根本不生效，跑的还是那份 1162 张图的旧基线，隔离就成了假话。
      reuseExistingServer: !process.env.CI && !process.env.DATA_DIR,
      // D182：本机负载高时后端冷启动可能超过 2 分钟（uvicorn + 零件 replay + 迁移）
      timeout: 240_000,
      stdout: "ignore",
      stderr: "pipe",
    },
    {
      command: "npm run dev",
      url: "http://127.0.0.1:3000",
      reuseExistingServer: !process.env.CI,
      timeout: 180_000,
      stdout: "ignore",
      stderr: "pipe",
    },
  ],
});
