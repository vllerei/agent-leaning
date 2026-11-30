#!/usr/bin/env bash
# 在干净的 Ubuntu 22.04/24.04 轻量服务器上部署演示环境。
# 用法：
#   sudo bash deploy/ecs-deploy.sh
# 可选环境变量：
#   APP_DIR=/opt/agent-builder
#   REPO=https://github.com/vllerei/agent-leaning.git
#   LLM_BASE_URL=...
#   LLM_MODEL=qwen-plus
#   LLM_API_KEY=...
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/agent-builder}"
REPO="${REPO:-https://github.com/vllerei/agent-leaning.git}"
LLM_BASE_URL="${LLM_BASE_URL:-https://dashscope.aliyuncs.com/compatible-mode/v1}"
LLM_MODEL="${LLM_MODEL:-qwen-plus}"

if [ "$(id -u)" -eq 0 ]; then SUDO=""; else SUDO="sudo"; fi

echo "== 1/7 安装基础依赖"
$SUDO apt-get update -y
$SUDO apt-get install -y git curl ca-certificates

echo "== 2/7 安装 Docker"
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | $SUDO sh
fi
$SUDO systemctl enable --now docker

echo "== 3/7 配置 swap（2G，构建更稳）"
if [ ! -f /swapfile ]; then
  $SUDO fallocate -l 2G /swapfile
  $SUDO chmod 600 /swapfile
  $SUDO mkswap /swapfile
  $SUDO swapon /swapfile
  echo '/swapfile none swap sw 0 0' | $SUDO tee -a /etc/fstab >/dev/null
fi

echo "== 4/7 拉取代码"
if [ ! -d "$APP_DIR/.git" ]; then
  $SUDO mkdir -p "$APP_DIR"
  $SUDO git clone "$REPO" "$APP_DIR"
else
  $SUDO git -C "$APP_DIR" pull --ff-only
fi
cd "$APP_DIR"

if [ ! -f .env ]; then
  PROXY_TOKEN="${PROXY_TOKEN:-$(openssl rand -hex 24)}"
  if [ -z "${LLM_API_KEY:-}" ] && [ -t 0 ]; then
    read -rsp "LLM_API_KEY（直接回车则用 Mock）: " LLM_API_KEY
    echo
  fi
  $SUDO tee .env >/dev/null <<EOF
LLM_BASE_URL=$LLM_BASE_URL
LLM_MODEL=$LLM_MODEL
LLM_API_KEY=${LLM_API_KEY:-}
LLM_TIMEOUT_S=120
PROXY_TOKEN=$PROXY_TOKEN
DEMO_MODE=0
DEMO_ALLOW_RUN=0
DEMO_MAX_RUNS_PER_HOUR=10
DEMO_MAX_TOKENS=4000
DEMO_TRUSTED_PROXIES=127.0.0.1,::1
EOF
fi

if ! grep -q '^PROXY_TOKEN=' .env; then
  echo "PROXY_TOKEN=$(openssl rand -hex 24)" | $SUDO tee -a .env >/dev/null
fi

COMPOSE="docker compose"
if ! docker compose version >/dev/null 2>&1; then COMPOSE="docker-compose"; fi

echo "== 5/7 构建并启动（首次 5–10 分钟）"
$SUDO $COMPOSE up -d --build

echo "== 6/7 等待后端并创建只读演示图"
for i in $(seq 1 60); do
  if curl -fsS http://127.0.0.1:3010/api/health >/dev/null 2>&1; then break; fi
  sleep 2
done
curl -fsS -X POST http://127.0.0.1:3010/api/graphs \
  -H 'Content-Type: application/json' \
  -d '{"template":"demo_agent","graph_id":"workbench","label":"演示 Agent · 只读"}' \
  >/dev/null 2>&1 || true

echo "== 7/7 开启演示模式"
$SUDO sed -i 's/^DEMO_MODE=.*/DEMO_MODE=1/' .env
$SUDO sed -i 's/^DEMO_ALLOW_RUN=.*/DEMO_ALLOW_RUN=1/' .env
$SUDO $COMPOSE up -d

echo
echo "部署完成。"
echo "请确认云防火墙已放行 TCP 3010（不要放行 8003）。"
echo "访问：http://<公网IP>:3010"
echo "健康检查：http://<公网IP>:3010/api/health"
