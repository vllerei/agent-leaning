# Agent Builder

可视化 Agent 原型沙箱：把 Agent 画成节点图，运行后逐步看到它的判断、工具参数、工具结果和最终答复，而不是只收到一个答案。

![工作台](docs/workbench.png)

## 这是什么

Agent Builder 是一个面向个人学习、原型设计和专项 Agent 拼接的工作台：

- **画出来**：模型、工具、路由、输出守卫、终态都是可编辑的节点和边；
- **跑起来**：运行时间线展示每一步的模型决策、工具调用、参数、结果、耗时和 token；
- **改得动**：提示词、工具白名单、守卫规则、记忆、路由都在节点里配置；
- **带得走**：当前工作流可以导出成独立运行的 Python Agent 项目。

不是生产级 Agent 平台，不做多租户、权限和 SLA。

## 功能

- 可视化节点画布，支持拖拽、连线、缩放、双击配置
- 默认通用 Agent 工作流：输入 → Agent 决策 → 工具 → 输出守卫 → 完成
- Mock / 真实模型双模式，真实模式支持任意 OpenAI 兼容接口
- SSE/NDJSON 运行事件流，支持断流查看和取消
- 运行快照、时间线、节点状态联动
- 工具注册表：文件读写、目录、计算、文档检索、Python 静态检查、命令等
- 工作区文件面板，运行产物按 `runs/<run_id>/` 隔离
- 记忆库：独立面板增删改查，供 Agent 跨轮读取
- 多工作流管理，支持子 Agent / Agent Team 组合
- Docker Compose 部署与公开演示模式（只读、限流、危险节点拦截）
- 可导出独立 Python Agent 项目

## 快速开始

### 方式一：Docker Compose

需要 Docker 和 Docker Compose。

```bash
git clone https://github.com/vllerei/agent-leaning.git
cd agent-leaning
cp env.example .env
# 编辑 .env，填 LLM_API_KEY；不填也能用 Mock 模式
docker compose up --build
```

打开：

```text
http://127.0.0.1:3010
```

前端对外 `3010`，后端只在 Compose 内网 `8003`。

### 方式二：本地开发

前置：

- Python 3.12+
- Node.js 20+
- [uv](https://docs.astral.sh/uv/)

后端：

```bash
cd backend
uv sync
cp .env.example .env.local
# 编辑 .env.local，填 LLM_API_KEY；不填则使用 Mock
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

前端：

```bash
cd frontend
npm ci
npm run dev -- -p 3001
```

打开：

```text
http://127.0.0.1:3001
```

首页会直接进入工作台。首次启动如果没有图，后端会自动创建默认 Agent 工作流；演示模式下不会自动建图，需要先预置 `data/` 里的 `workbench` 图（见 [DOCKER.md](DOCKER.md)）。

## 模型配置

Mock 模式不需要 key，适合看交互和跑测试。

真实模式支持任意 OpenAI 兼容接口。以千问 DashScope 为例：

```bash
LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
LLM_MODEL=qwen-plus
LLM_API_KEY=sk-...
```

也可以用 DeepSeek、OpenAI 兼容服务或 Ollama：

```bash
# Ollama
LLM_BASE_URL=http://127.0.0.1:11434/v1
LLM_MODEL=qwen3:8b-q4_K_M
LLM_API_KEY=ollama
```

凭据只放在 `.env` / `backend/.env.local`，不要提交到 git。导出项目不包含密钥。

## 公开演示模式

```bash
DEMO_MODE=1
DEMO_ALLOW_RUN=1
DEMO_MAX_RUNS_PER_HOUR=5
DEMO_MAX_TOKENS=4000
```

- `DEMO_MODE=1`：游客不能改图、保存、删除；带命令/MCP/浏览器等危险节点的图不能运行；
- `DEMO_ALLOW_RUN=1`：游客可以试运行；
- 限流按 IP，token 预算按整次 run 累计；
- 演示模式不是登录鉴权，只是只读和限流。不要把 `8003` 直接暴露公网。

完整部署、代理和 SSH/隧道注意事项见 [DEPLOY.md](DEPLOY.md) 与 [DOCKER.md](DOCKER.md)。

## 项目结构

```text
backend/                 FastAPI、图编译器、运行时、工具、存储
  app/api/               REST 与 SSE 路由
  app/compiler/          图校验、编译、冒烟
  app/contracts/         GraphDocument、事件、能力包契约
  app/parts/             节点、路由、reducer、运行时原语
  app/runtime/           运行器、快照、图摘要
  app/generators/        模板与独立项目导出
  tests/                 单元、契约、验收测试
frontend/                Next.js 外壳
  app/                   路由与 /studio-api 流式代理
  public/studio.html     独立工作台画布
  public/studio-*.js     时间线、向导、SDK
  tests/e2e/             Playwright 验收
qoder-site/              比赛/展示用静态入口页
docs/                    README 截图
```

## 测试

```bash
# 后端
cd backend
uv run pytest -q

# 后端静态检查
uv run ruff check app tests
uv run mypy app

# 前端
cd frontend
npm run lint
npm run typecheck
npm test

# 一键检查（不含 E2E）
make check

# E2E
make check-e2e
```

Docker 沙箱用例需要本机 Docker 可用；没有 Docker 时先跳过该用例。

## 已知边界

- 单用户、本地工作区，没有登录、多租户、权限和审计；
- 不是生产发布系统，不做 SLA；
- 真实模型 key 由服务端环境变量提供；
- 公开演示只适合小流量，限流是单进程内存实现；
- Docker 镜像只装 Python 运行时，不包含 Claude Code / Codex CLI。

## 相关文档

- [DEPLOY.md](DEPLOY.md)：本地、Docker、公开演示模式
- [DOCKER.md](DOCKER.md)：Compose、模型配置、演示闸门
- [SUBMISSION.md](SUBMISSION.md)：比赛作品介绍

## License

未指定。发布到 GitHub 前请选择 MIT / Apache-2.0 等许可证并添加 `LICENSE` 文件。
