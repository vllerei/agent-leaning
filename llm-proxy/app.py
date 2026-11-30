"""Internal OpenAI-compatible relay.

The main backend talks to this service; only this process holds the real
commercial API key. The service is intentionally not published to the host.

It forwards only:
  POST /v1/chat/completions
  GET  /v1/models

The bearer token from the main backend is the internal PROXY_TOKEN, not the
upstream commercial key. Request and response bodies are never logged.
"""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from typing import AsyncIterator

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

UPSTREAM_BASE_URL = os.environ.get("UPSTREAM_BASE_URL", "").rstrip("/")
UPSTREAM_API_KEY = os.environ.get("UPSTREAM_API_KEY", "")
PROXY_TOKEN = os.environ.get("PROXY_TOKEN", "")
MAX_BODY_BYTES = int(os.environ.get("MAX_BODY_BYTES", "2000000"))
UPSTREAM_TIMEOUT = float(os.environ.get("UPSTREAM_TIMEOUT_S", "300"))

if not UPSTREAM_BASE_URL or not PROXY_TOKEN:
    raise RuntimeError("llm-proxy 需要 UPSTREAM_BASE_URL / PROXY_TOKEN")

client = httpx.AsyncClient(
    timeout=httpx.Timeout(connect=10, read=UPSTREAM_TIMEOUT, write=60, pool=10),
    limits=httpx.Limits(max_connections=50, max_keepalive_connections=20),
    follow_redirects=False,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    await client.aclose()


app = FastAPI(title="Agent Builder LLM Proxy", lifespan=lifespan)


def _check_token(request: Request) -> None:
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer ") or auth[7:] != PROXY_TOKEN:
        raise HTTPException(status_code=401, detail="invalid proxy token")


def _upstream_headers() -> dict[str, str]:
    if not UPSTREAM_API_KEY:
        raise HTTPException(status_code=503, detail="upstream key not configured; Mock still works")
    return {
        "Authorization": f"Bearer {UPSTREAM_API_KEY}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Accept-Encoding": "identity",
    }


def _response_headers(upstream: httpx.Response) -> dict[str, str]:
    headers: dict[str, str] = {}
    for name in ("content-type", "content-encoding", "cache-control", "retry-after", "x-request-id"):
        value = upstream.headers.get(name)
        if value:
            headers[name] = value
    return headers


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "llm-proxy"}


@app.get("/v1/models")
async def models(request: Request) -> Response:
    _check_token(request)
    try:
        upstream = await client.get(
            f"{UPSTREAM_BASE_URL}/models",
            headers=_upstream_headers(),
        )
    except httpx.HTTPError:
        return JSONResponse({"error": "upstream_unreachable"}, status_code=502)
    return Response(
        content=await upstream.aread(),
        status_code=upstream.status_code,
        headers=_response_headers(upstream),
    )


@app.post("/v1/chat/completions")
async def chat_completions(request: Request) -> Response:
    _check_token(request)
    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="request body too large")

    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="request body too large")
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="invalid json")
    if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list):
        raise HTTPException(status_code=400, detail="messages is required")

    try:
        upstream = await client.send(
            client.build_request(
                "POST",
                f"{UPSTREAM_BASE_URL}/chat/completions",
                content=body,
                headers=_upstream_headers(),
            ),
            stream=True,
        )
    except httpx.HTTPError:
        return JSONResponse({"error": "upstream_unreachable"}, status_code=502)

    if upstream.status_code >= 400:
        data = await upstream.aread()
        await upstream.aclose()
        return Response(
            content=data,
            status_code=upstream.status_code,
            headers=_response_headers(upstream),
        )

    async def stream() -> AsyncIterator[bytes]:
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()

    return StreamingResponse(
        stream(),
        status_code=upstream.status_code,
        headers=_response_headers(upstream),
    )
