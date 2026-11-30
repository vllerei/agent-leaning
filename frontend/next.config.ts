import type { NextConfig } from "next";

const apiOrigin = process.env.API_ORIGIN ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  // 本地并行跑多个 dev server 时给每个实例独立构建目录，避免共享 .next 互相覆盖 chunk。
  distDir: process.env.NEXT_DIST_DIR || ".next",
  // Q5 §8 / D69：E2E 与本地用 127.0.0.1 访问 dev server，显式允许避免警告与将来 break。
  allowedDevOrigins: ["127.0.0.1", "localhost"],
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiOrigin}/api/:path*` }];
  },
};

export default nextConfig;
