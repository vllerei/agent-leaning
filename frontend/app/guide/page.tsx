import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "使用说明 · Agent Builder",
  description: "把 Agent 画成图，再跑给你看它每一步怎么想：用法、演示模式边界与本地启动。",
};

const steps = [
  {
    title: "打开就是画布",
    body: "输入 → Agent 决策 → 工具 → 输出守卫 → 完成。连线上的小胶囊是通道名，看得到数据往哪走。",
  },
  {
    title: "点示例，或自己写一句任务",
    body: "右侧输入框接受自然语言，例如「用终端看看当前目录」。也可以直接点三个示例之一填进去。",
  },
  {
    title: "按运行，逐步看它怎么想",
    body: "右侧会依次显示判断、工具参数、工具结果和最终答复；双击任意节点看它的配置。",
  },
];

const demoLimits = [
  "只读：不能保存、导出、装包或改设置。要改图请把项目拉到本地启动。",
  "试运行按访客 IP 限次，每次运行有累计 token 上限——超限会明确报错，不会静默扣费。",
  "含命令、MCP、浏览器节点，或带副作用工具的图，在演示环境不允许运行。",
];

// JSX 会把多行文本子节点的换行折成空格，`<pre>` 里也就只剩一行——命令必须用字符串常量给。
const dockerCmd = "docker compose up --build\n# 前端 http://127.0.0.1:3010";
const devCmd = "sh run_dev.sh\ncd frontend && npm run dev\n# http://127.0.0.1:3000";
const envCmd =
  "LLM_API_KEY=sk-xxxx\nLLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1\nLLM_MODEL=qwen-plus";

export default function GuidePage() {
  return (
    <main className="min-h-screen bg-surface px-6 py-14 text-ink">
      <div className="mx-auto max-w-3xl">
        <p className="text-xs font-semibold tracking-wide text-brand-ink">Agent Builder</p>
        <h1 className="mt-2 text-3xl font-semibold leading-snug">
          把 Agent 画成图，再跑给你看它每一步怎么想
        </h1>
        <p className="mt-3 text-[15px] leading-7 text-muted">
          不是只给答案：判断、工具参数、工具结果、最终答复都会逐条显示出来。
        </p>

        <ol className="mt-9 space-y-5">
          {steps.map((step, index) => (
            <li key={step.title} className="flex gap-4 rounded-2xl border border-line bg-white p-5 shadow-card">
              <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-brand-soft text-[13px] font-bold text-brand-ink">
                {index + 1}
              </span>
              <div>
                <h2 className="text-[15px] font-semibold">{step.title}</h2>
                <p className="mt-1 text-sm leading-6 text-muted">{step.body}</p>
              </div>
            </li>
          ))}
        </ol>

        <section className="mt-10">
          <h2 className="text-lg font-semibold">演示模式的边界</h2>
          <ul className="mt-3 space-y-2 rounded-2xl border border-line bg-white p-5 text-sm leading-6 text-muted">
            {demoLimits.map((item) => (
              <li key={item} className="flex gap-2.5">
                <span aria-hidden className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-faint" />
                <span>{item}</span>
              </li>
            ))}
          </ul>
        </section>

        <section className="mt-10">
          <h2 className="text-lg font-semibold">本地启动</h2>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <div className="rounded-2xl border border-line bg-white p-5">
              <p className="text-sm font-semibold">Docker（一条命令）</p>
              <pre className="mt-2 overflow-x-auto rounded-lg bg-surface px-3 py-2 text-[12.5px] leading-6">
                {dockerCmd}
              </pre>
              <p className="mt-2 text-xs leading-5 text-faint">
                后端只在容器内网可达，公网只暴露前端。
              </p>
            </div>
            <div className="rounded-2xl border border-line bg-white p-5">
              <p className="text-sm font-semibold">开发模式（两个终端）</p>
              <pre className="mt-2 overflow-x-auto rounded-lg bg-surface px-3 py-2 text-[12.5px] leading-6">
                {devCmd}
              </pre>
              <p className="mt-2 text-xs leading-5 text-faint">
                默认用可丢弃的数据目录，Ctrl+C 后不保留。
              </p>
            </div>
          </div>
        </section>

        <section className="mt-10">
          <h2 className="text-lg font-semibold">接自己的模型</h2>
          <p className="mt-2 text-sm leading-6 text-muted">
            Mock 模式不需要任何密钥。真实模式走 OpenAI 兼容协议，仓库根目录建{" "}
            <code className="rounded bg-brand-soft px-1.5 py-0.5 text-[12.5px] text-brand-ink">.env</code>
            ：
          </p>
          <pre className="mt-3 overflow-x-auto rounded-xl border border-line bg-white px-4 py-3 text-[12.5px] leading-6">
            {envCmd}
          </pre>
          <p className="mt-2 text-xs leading-5 text-faint">
            后两项不写就用默认值；也可以指向本机 Ollama。公开展示请先加访问控制，再灌真密钥。
          </p>
        </section>

        <div className="mt-12 border-t border-line pt-6">
          <Link
            href="/"
            className="inline-flex items-center rounded-full bg-brand px-5 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-brand-ink"
          >
            回画布
          </Link>
        </div>
      </div>
    </main>
  );
}
