# Docker / 本地启动

## 启动

```bash
docker compose up --build
```

- 前端：http://127.0.0.1:3010（唯一对外端口）
- 后端：只在 compose 内网可达（`expose: 8003`，不发布到宿主机），前端 `/api/*` rewrite 代理过去
- 工作区：`./workspace` 挂载到容器 `/workspace`
- 数据：`./data` 挂载到容器 `/data`（含 `ENV_FILE` 指向的 `.env.local`）

## 模型配置

Mock 模式不需要配置。真实模式在**仓库根目录**建 `.env`（compose 读的是根 `.env`，`backend/.env.local` 对它无效）：

```bash
# .env（不要 commit）
LLM_API_KEY=sk-xxxx
# 可选，不写就用 compose 里的默认值（百炼兼容端点 + qwen-plus）
LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
LLM_MODEL=qwen-plus
```

也可以用 Ollama：

```bash
export LLM_BASE_URL=http://host.docker.internal:11434/v1
export LLM_MODEL=qwen3:8b-q4_K_M
export LLM_API_KEY=ollama
```

> 前端容器里的 `127.0.0.1` 不是宿主机。调用宿主机 Ollama 时，Windows/Mac 用 `host.docker.internal`，Linux 加 `extra_hosts: ["host.docker.internal:host-gateway"]`。

### 在前端「设置 → 模型连接」里存 key

这条路径在容器里也走通了，但要理解落点：compose 把 `ENV_FILE` 指到 `/data/.env.local`，所以面板存的值落在 **`./data/` 卷**里（`data/` 已在 `.gitignore`，不会被 commit 出去），容器重建不丢。

环境变量优先于这个文件（`app/core/config.py:206`）——根 `.env` 里写了 `LLM_API_KEY` 时，面板的值会被盖掉。两个地方二选一，别指望面板能覆盖 `.env`。

## 命令节点工作目录

`command` 节点的 `cwd` 默认是 `.`，在容器里是 `/app`。
要操作挂载工作区，把命令节点的 `cwd` 改成：

```text
/workspace
```

## 注意

- 当前 Docker 方案是 **Workspace 模式**：容器只能操作 `/workspace`，不能直接控制宿主机全局文件/进程。
- 真正的 Host Runner 模式是后续能力，默认关闭。
- 运行 Claude/Codex CLI 需要把 CLI 安装进后端镜像，或改为本机 Host Runner；当前模板默认使用 `echo`，避免首次运行调用真实 CLI。


## 公开演示部署（给游客用）

顺序即安全：**先把访问控制做好，再灌真 key**。后端本身没有鉴权，`DEMO_*` 只是限流与只读，不是身份验证。

### 1. 干净 clone 能 build 的前提

这些文件必须进版本库，缺任一条 `docker compose build` 就报错（Dockerfile 里 `COPY` 指向不存在的目录）：

```text
docker-compose.yml  backend/Dockerfile  frontend/Dockerfile  DOCKER.md
backend/skills/  backend/scripts/  backend/mcp_servers/
```

### 2. 预置图

演示模式下游客**不能建图**，而 `app/page.tsx` 在建图失败后会回落 `/graphs/workbench`。
所以部署包里的 `data/` 必须已经有一张 `graph_id=workbench` 的图，否则游客打开就是"图不存在"。
`data/` 是 gitignore 的运行产物，不会随 clone 出现——要上线就自己带上（scp / 打包）。

### 3. `DEMO_*` 到底是什么语义

| 变量 | 实际含义 | 容易误判的地方 |
| --- | --- | --- |
| `DEMO_MODE=1` | 只读闸门 + 禁危险节点 | 不是鉴权，任何人仍能读画布与 bootstrap |
| `DEMO_ALLOW_RUN=1` | 放开 `run`/`cancel` | 游客即开始真实花钱 |
| `DEMO_MAX_TOKENS` | **整个 run 累计** prompt+completion，在每次模型调用之后判（`app/providers/usage.py:75`） | 最坏超支 = 上限 + 一整次调用；图里 N 个模型节点/ReAct 轮次是叠着算的，不是总共这么多 |
| `DEMO_MAX_RUNS_PER_HOUR` | 按 IP 的滑动窗口 | 只在直连方 ∈ `DEMO_TRUSTED_PROXIES` 时才认 `X-Forwarded-For` |
| `DEMO_TRUSTED_PROXIES` | 信任的代理来源 IP，默认 `127.0.0.1,::1` | 反代若跑在**另一个容器**里，直连方是 172.x → 不认 XFF → 全站访客共用一个桶 |

没有价表时 `max_cost_usd` 不生效（D172 明确不拿假价判超支），所以**成本护栏只有 token 这一条**。要让钱上限也生效，就在 pack 的 `model_profiles` 或 `LLM_INPUT_USD_PER_1K` / `LLM_OUTPUT_USD_PER_1K` 里给真价。

### 4. 冒烟

```bash
docker compose build && docker compose up -d
# skills 真的进了镜像（非 0 才对）
docker compose exec backend python -c "from app.skills import load_skills; print(len(load_skills()))"
# 中间件生效
curl -s localhost:3010/api/runs | head -c 200        # 期望 DEMO_PRIVATE 403
curl -s localhost:3010/api/graphs/workbench/bootstrap | head -c 300   # 期望 200 且 demo.enabled=true
```

浏览器侧再确认两件事：画布出图、点运行能出 token。游客视角点导出 / 装包 / 场景 / 记忆 / 工作区保存，应该看到「演示环境不开放」这类人话，而不是后端英文错误码。

### 5. 已知残余风险

- `POST /api/graphs/validate` 对游客放行（只编译不执行），拿大 document 反复打能量型消耗，需要限流时自己加。
- 演示图里的工具节点只剩无副作用工具（`echo`/`calc`/`read_file` 一类）；带 `side_effect` 或外联 `network` 的工具、以及 `skill_ids` 挂进来的同类工具，都会在 run 前被拒（`app/api/routes/runs.py:_demo_unsafe_nodes`）。
- 没上 HTTPS / 没加 basic auth 之前，不要把 3010 直接指到公网。

## 已验证

- `docker compose build`（backend + frontend）与 compose 启动：backend `/api/health`、前端 `/studio-api/api/health` 代理正常；
- 前端 `/api/*` 的 rewrite 目标需要**构建期**的 `API_ORIGIN`，compose 的 `build.args` 已注入——改 `next.config.ts` 后仍要重新 build 镜像才生效。

## 当前限制

- 后端镜像只装 Python 运行时，**没有 Claude Code / Codex CLI**；容器里 `command` 节点能跑 shell/测试，但不能跑 Claude CLI。
  二选一：把 CLI 装进后端镜像并注入凭据，或用 Host Runner 调宿主机已登录的 CLI。
- Windows 上从 Python 子进程拉起 Claude CLI 曾出现 `WinError 1455（页面文件太小）`；直接 shell 运行正常。这是本机资源限制，不是命令节点逻辑问题。
