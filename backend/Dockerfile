FROM python:3.12-slim

WORKDIR /app

# 基础镜像与依赖都走 Docker Hub / 阿里云 PyPI 镜像，避免 ghcr.io 与
# files.pythonhosted.org 在国内 ECS 上断流。本地开发仍使用 uv + uv.lock。
ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
RUN pip install --no-cache-dir -i "${PIP_INDEX_URL}" \
    "fastapi>=0.115" \
    "uvicorn>=0.32" \
    "pydantic>=2.9" \
    "sse-starlette>=2.1" \
    "httpx>=0.27,<0.29" \
    "langgraph>=0.2,<0.3" \
    "langchain-core>=0.3,<0.4" \
    "langgraph-checkpoint-sqlite>=2,<3" \
    "aiosqlite<0.21"

COPY app ./app
COPY skills ./skills
COPY scripts ./scripts
COPY mcp_servers ./mcp_servers

ENV PYTHONPATH=/app \
    DATA_DIR=/data \
    WORKSPACE_DIR=/workspace \
    PYTHONUNBUFFERED=1

EXPOSE 8003
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8003", "--no-access-log"]
