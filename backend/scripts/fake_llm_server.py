"""本地假 LLM 服务（Q15 §2.3 D163 的 real 路径自证替身）。

一份实现，三个地方用：pytest 集成测试、`verify_s15.py` 的真实 HTTP 面、以及
手动验证时你自己起的替身（`python backend/scripts/fake_llm_server.py --port 8011`）。
导出与复现共用 harness 是同一条理由（G26）：假服务写两份，早晚一份会"更像真的"。

形状是 OpenAI 兼容的 `/chat/completions`：默认 **SSE 流式**（token 逐块，D165），
`--no-stream` 走非流式 JSON。固定回答一个 `react_step` 的工具动作，所以挂上
linear / react 图都能走完；`--usage` 控制成本口径（D163/D166）。
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import socket
import threading
import time
from collections.abc import AsyncIterator, Iterator
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

# 一个"会调工具"的 react_step 回答：linear 图靠它把 tool_executor 走通
TOOL_REPLY = '{"action": "tool", "tool": "echo", "args": {"query": "hi"}}'
DEFAULT_USAGE = {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}


def fake_app(
    *,
    reply: str = TOOL_REPLY,
    usage: dict[str, Any] | None = None,
    stream: bool = True,
    chunk_size: int = 18,
    capture: dict[str, Any] | None = None,
    delay_ms: int = 0,
    stats: dict[str, int] | None = None,
) -> FastAPI:
    """输出：假服务 app；输入：回答文本、usage、是否流式、请求捕获字典。

    Q16（J5）加的两件：
    - `delay_ms`：每块之间真等一会儿，制造"还在流"的窗口给取消用；
    - `stats`：服务端计数。`completed` 是吐完的流，`aborted` 是**被客户端掐断**的流。
      "取消能断流"这句话只有服务端数得到 abort 才算证明——客户端自己说"我关了"不算。
    """
    app = FastAPI(title="fake-llm")
    meter = usage or dict(DEFAULT_USAGE)

    @app.get("/health")
    def health() -> dict[str, str]:
        """探活用（run_verify 与手动脚本都靠它等就绪）。"""
        return {"status": "ok"}

    @app.post("/v1/chat/completions")
    async def completions(request: Request) -> Any:
        received = await request.json()
        if capture is not None:
            capture["body"] = received
            capture["auth"] = request.headers.get("authorization", "")
        if not stream:
            return JSONResponse(
                {
                    "choices": [{"message": {"role": "assistant", "content": reply}}],
                    "usage": meter,
                }
            )
        pieces = [reply[start : start + chunk_size] for start in range(0, len(reply), chunk_size)]

        async def events() -> AsyncIterator[bytes]:
            try:
                for piece in pieces:
                    yield f"data: {json.dumps({'choices': [{'delta': {'content': piece}}]})}\n\n"
                    if delay_ms:
                        await asyncio.sleep(delay_ms / 1000)
                yield f"data: {json.dumps({'choices': [], 'usage': meter})}\n\n".encode()
                yield b"data: [DONE]\n\n"
                if stats is not None:
                    stats["completed"] = stats.get("completed", 0) + 1
            except asyncio.CancelledError:
                if stats is not None:
                    stats["aborted"] = stats.get("aborted", 0) + 1
                raise

        return StreamingResponse(events(), media_type="text/event-stream")

    return app


@contextlib.contextmanager
def serve(app: FastAPI, *, port: int | None = None) -> Iterator[str]:
    """在随机空闲端口起服务；输出：`http://127.0.0.1:<port>/v1`（直接当 `LLM_BASE_URL`）。

    线程是 daemon：非守护线程会让解释器退出时永久 join（D136 那个"check.sh 挂住"的根因）。
    """
    chosen = port
    if chosen is None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            chosen = int(probe.getsockname()[1])
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=int(chosen), log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 20
    while not server.started:
        if time.time() > deadline:
            raise RuntimeError("假 LLM 服务没起来")
        time.sleep(0.02)
    yield f"http://127.0.0.1:{chosen}/v1"
    server.should_exit = True
    thread.join(timeout=10)


def main(argv: list[str] | None = None) -> int:
    """手动起一个常驻替身：`python backend/scripts/fake_llm_server.py --port 8011`。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8011)
    parser.add_argument("--reply", default=TOOL_REPLY)
    parser.add_argument("--no-stream", action="store_true", help="用非流式 JSON 返回")
    arguments = parser.parse_args(argv)
    app = fake_app(reply=arguments.reply, stream=not arguments.no_stream)
    base = f"http://127.0.0.1:{arguments.port}/v1"
    print(f"假 LLM：{base}  （stream={not arguments.no_stream}）")
    print(f"给后端：LLM_BASE_URL={base} LLM_MODEL=fake LLM_API_KEY=sk-fake")
    uvicorn.run(app, host="127.0.0.1", port=arguments.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
