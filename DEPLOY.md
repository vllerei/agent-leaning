# 部署与定位

这个项目定位是**个人设计 / 学习 Agent 的工作台**，不是生产 Agent 平台。

两种用法：

1. **本地完整模式**：拉下来自己跑，能改图、真实调用模型、写工作区。
2. **在线展示模式**：后端跑起来，前端给游客看；默认只读，不能改图或运行。

---

## 一、本地完整模式

### Docker Compose

```bash
git clone <repo>
cd qoder1121
# 先创建 .env（不要提交到 git），填 LLM_BASE_URL / LLM_MODEL / LLM_API_KEY
DEMO_MODE=0 docker compose up --build
```

打开：

```text
http://127.0.0.1:3010
```

后端在容器内 `8003`，前端 `3010`。

### 手动启动

后端：

```bash
cd backend
uv sync
# 先创建 backend/.env.local（不要提交到 git），填模型配置
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

前端：

```bash
cd frontend
npm install
npm run dev -- -p 3001
```

打开：

```text
http://127.0.0.1:3001/graphs/workbench
```

模型配置也可以在前端右上角「模型」面板里填，保存到后端配置，不需要改源码。

---

## 二、在线展示模式

### 只读展示

```bash
DEMO_MODE=1 docker compose up --build
```

只允许 GET 和只读校验；不能改图、不能运行。

### 游客可试运行千问

```bash
DEMO_MODE=1 DEMO_ALLOW_RUN=1 docker compose up --build
```

Qoder 账号提供 key 时，用环境变量注入：

```bash
LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
LLM_MODEL=qwen-plus
LLM_API_KEY=<Qoder 提供的 DashScope key>
```

`DEMO_ALLOW_RUN=1` 时：

- 游客可以输入任务并真实调用千问；
- 不能新建/保存/删除工作流；
- 不能改 hooks / schedules / 文件 / MCP；
- 服务端按 IP 限流（默认每小时 5 次）；
- 每次运行 token 上限默认 4000（run 累计 token，不是单节点）；
- 演示模式会拒绝 command / MCP / browser / git 等带 shell 或外部执行能力的节点，子图也会递归检查；
- 产物仍写到本次 `runs/<run_id>/`，不会覆盖别人的项目目录。

前端会显示：

```text
演示模式 · 可试运行千问；不能编辑或保存。
```

### 公开演示的注意点

- 演示模式会隐藏 `/api/runs` 历史列表、`/api/workspace` 文件浏览和系统信息；游客只看得到自己刚触发的 run_id 详情。
- 运行产物在 `runs/<run_id>/`，但演示模式不开放 workspace API。
- 限流是单进程内存限流；多 worker/多副本要换成 Redis 或网关限流。
- 后端只信任 `DEMO_TRUSTED_PROXIES` 里直连 IP 的 `X-Forwarded-For`；其他来源的 XFF 会被忽略，避免换 header 绕过限流。
- `DEMO_MAX_RUNS_PER_HOUR`、`DEMO_MAX_TOKENS` 必须按预算设置。
- 不要把 `8003` 暴露公网；只暴露前端或反向代理。
- 演示数据用独立 `data/`、`workspace/`，不要挂真实工作区。
- 模型面板写入的是 `ENV_FILE`（容器里为 `/data/.env.local`），随 `/data` 卷持久化；重启不会被 compose 的空 `LLM_API_KEY` 顶掉。

### 公开展示建议

- 不要把后端 `8003` 直接暴露公网，只暴露前端 / 反向代理；
- 用一个独立的 `data/` 和 `workspace/` 作为演示数据，别挂自己的真实工作区；
- 不要放真实 API key，演示模式不需要模型；
- 准备 1–2 张演示工作流和几条已完成运行记录，游客可以看画布和回放。

### 如果希望游客能“试运行”

现在没有开放。公开环境让游客运行需要额外做：

- 每游客独立 session / workspace；
- Mock-only 或服务端配额；
- 限流、超时、清理策略。

在这些做完之前，公开部署只建议只读展示。

---

## 三、当前边界

- 单用户、本地工作区；
- 没有登录、多租户、权限、审计、SLA；
- 真实模型 key 由服务端环境变量提供；
- 不是生产发布系统。

如果要给游客“真正编辑并运行”，正确方向是做 session 沙箱，而不是直接把完整后端暴露出去。
