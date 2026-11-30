import Link from "next/link";

/** frontend-spec §17：图不存在 / 路由不存在统一 404 页。 */
export default function NotFound() {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-3">
      <h1 className="text-lg font-semibold text-slate-900">页面不存在</h1>
      <p className="text-sm text-slate-500">目标图或运行记录可能已被删除</p>
      <Link className="text-sm text-running underline" href="/">
        返回工作区
      </Link>
    </div>
  );
}