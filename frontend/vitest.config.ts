import { fileURLToPath } from "node:url";

import { defineConfig } from "vitest/config";
import tsconfigPaths from "vite-tsconfig-paths";

const root = fileURLToPath(new URL(".", import.meta.url));

export default defineConfig({
  plugins: [tsconfigPaths()],
  // 显式 alias 与 tsconfig 的 `@/*` 保持一致：Windows 上 tsconfig-paths 偶发解析不到
  // 绝对 importer，直接给出 alias 更确定。
  resolve: { alias: { "@": root } },
  // tsconfig 的 jsx 是 Next 的 "preserve"，vitest 侧要自己转成 automatic runtime
  esbuild: { jsx: "automatic" },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./tests/setup.ts"],
    include: ["tests/unit/**/*.test.{ts,tsx}"],
    // CI/低内存机器上并发 worker 容易 OOM；单 fork 更稳，慢一点但可复现。
    pool: "forks",
    poolOptions: { forks: { singleFork: true } },
    fileParallelism: false,
    maxWorkers: 1,
  },
});
