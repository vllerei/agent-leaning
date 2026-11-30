import type { Metadata } from "next";
import type { ReactNode } from "react";

import { Providers } from "./providers";
// React Flow 样式只在根布局引入一次（Q4 D56 / X14）：页面或组件内重复引入会导致
// 路由切换时反复注入/卸载，CSS 顺序不一致引起样式抖动。
import "@xyflow/react/dist/style.css";
import "./globals.css";

export const metadata: Metadata = {
  title: "Agent Builder · 原型沙箱",
  description: "可视化 Agent 原型沙箱：画布、Mock 运行、事件流与回放",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="zh-CN" suppressHydrationWarning>
      <body className="min-h-screen" suppressHydrationWarning>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
