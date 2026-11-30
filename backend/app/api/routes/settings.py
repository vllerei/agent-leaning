"""本地模型连接配置（前端“模型连接”面板）。

凭据仍只落在 `backend/.env.local`（D162）；这里只是把同一份本地文件做成可操作的界面：
- GET 只回显 base_url/model/是否已有 key，**绝不回显 key**；
- PUT 写 `.env.local` 并更新进程内 Settings（新 run 立即使用，无需重启）；
- POST /test 用 `/models` 检查 OpenAI 兼容端点是否可达，不消耗 token。
"""

from __future__ import annotations

from dataclasses import replace
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Request

from app.api.deps import get_container
from app.contracts.api import (
    RealSettingsStatus,
    RealSettingsTestRequest,
    RealSettingsTestResult,
    RealSettingsUpdate,
)
from app.core.config import write_env_local_values
from app.core.errors import AppError, ErrorCode
from app.providers.chat import missing_real_config

router = APIRouter(tags=["settings"])


def _status(settings: object) -> RealSettingsStatus:
    missing = missing_real_config(settings)  # type: ignore[arg-type]
    return RealSettingsStatus(
        base_url=str(getattr(settings, "llm_base_url", "") or ""),
        model=str(getattr(settings, "llm_model", "") or ""),
        api_key_set=bool(getattr(settings, "llm_api_key", "") or ""),
        configured=not missing,
        missing=missing,
    )


@router.get("/settings/real", response_model=RealSettingsStatus)
def read_real_settings(request: Request) -> RealSettingsStatus:
    """输出：模型连接状态；异常：无。"""
    return _status(get_container(request).settings)


@router.put("/settings/real", response_model=RealSettingsStatus)
def write_real_settings(request: Request, body: RealSettingsUpdate) -> RealSettingsStatus:
    """写入本地模型连接；异常：base_url 非 http(s) 时 422。"""
    container = get_container(request)
    current = container.settings
    updates: dict[str, object] = {}
    env_values: dict[str, str] = {}

    for label, value in (
        ("base_url", body.base_url or ""),
        ("model", body.model or ""),
        ("api_key", body.api_key or ""),
    ):
        if "\n" in value or "\r" in value:
            raise AppError(
                ErrorCode.VALIDATION_FAILED,
                f"{label} 不能包含换行",
                {"field": label},
            )

    if body.base_url is not None:
        base = body.base_url.strip().rstrip("/")
        if base:
            parsed = urlparse(base)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise AppError(
                    ErrorCode.VALIDATION_FAILED,
                    "base_url 必须是 http(s) URL",
                    {"base_url": body.base_url},
                )
        updates["llm_base_url"] = base
        env_values["LLM_BASE_URL"] = base

    if body.model is not None:
        model = body.model.strip()
        updates["llm_model"] = model
        env_values["LLM_MODEL"] = model

    if body.clear_api_key:
        updates["llm_api_key"] = ""
        env_values["LLM_API_KEY"] = ""
    elif body.api_key is not None and body.api_key != "":
        key = body.api_key.strip()
        updates["llm_api_key"] = key
        env_values["LLM_API_KEY"] = key

    if env_values:
        write_env_local_values(env_values)
    next_settings = replace(current, **updates) if updates else current  # type: ignore[arg-type]
    container.settings = next_settings  # type: ignore[assignment]
    container.runner.settings = next_settings
    request.app.state.settings = next_settings
    return _status(next_settings)


@router.post("/settings/real/test", response_model=RealSettingsTestResult)
async def test_real_settings(
    request: Request, body: RealSettingsTestRequest | None = None
) -> RealSettingsTestResult:
    """检查模型服务 `/models` 是否可达；不产生模型调用、不消耗 token。

    `body` 可带前端表单里尚未保存的 base_url / api_key；省略则测已保存配置。
    """
    settings = get_container(request).settings
    base = str((body.base_url if body else None) or settings.llm_base_url or "").strip().rstrip("/")
    key = str((body.api_key if body else None) or settings.llm_api_key or "").strip()
    missing = []
    if not base:
        missing.append("LLM_BASE_URL")
    if not key:
        missing.append("LLM_API_KEY")
    if missing:
        return RealSettingsTestResult(
            ok=False,
            status=None,
            message="缺配置：" + "、".join(missing),
        )
    parsed = urlparse(base)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return RealSettingsTestResult(ok=False, message="base_url 必须是 http(s) URL")
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")]
    url = f"{base}/models"
    headers = {"Authorization": f"Bearer {key}"}
    try:
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            response = await client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        return RealSettingsTestResult(ok=False, message=f"连接失败：{type(exc).__name__}: {exc}")
    models: list[str] = []
    try:
        payload = response.json()
        items = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(items, list):
            models = [
                str(item.get("id"))
                for item in items
                if isinstance(item, dict) and item.get("id")
            ]
    except ValueError:
        pass
    if not 200 <= response.status_code < 300:
        if response.status_code in {401, 403}:
            message = (
                f"认证失败（HTTP {response.status_code}）：API key 无效、过期或不是 API key"
                "（DeepSeek/OpenAI 需要平台生成的 API key，不是网页登录 token）"
            )
        elif response.status_code == 404:
            message = "端点不存在（HTTP 404）：base_url 通常需要包含 /v1"
        elif response.status_code == 402:
            message = "账户余额不足（HTTP 402）：请到服务商后台充值"
        elif response.status_code == 429:
            message = "请求被限流（HTTP 429）：稍后重试或检查配额"
        else:
            message = f"服务返回 HTTP {response.status_code}；确认 base_url 是否包含 /v1"
        return RealSettingsTestResult(
            ok=False,
            status=response.status_code,
            message=message,
        )
    if body and body.probe:
        # /models 只证明端点在线，不证明模型能加载。用最小的真实调用验证一次，
        # 避免“连接成功、对话 500”的假阳性。
        model = (body.model or settings.llm_model or "").strip()
        if not model:
            return RealSettingsTestResult(ok=False, message="缺模型名，无法验证模型加载")
        try:
            async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
                chat = await client.post(
                    f"{base}/chat/completions",
                    headers=headers,
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": "ping"}],
                        "max_tokens": 1,
                        "stream": False,
                    },
                )
        except httpx.HTTPError as exc:
            return RealSettingsTestResult(
                ok=False,
                status=None,
                message=f"模型调用失败：{type(exc).__name__}: {exc}",
                models=models[:50],
            )
        if not 200 <= chat.status_code < 300:
            detail = " ".join(chat.text.split())[:400]
            lowered = detail.lower()
            if chat.status_code in {401, 403}:
                prefix = "认证失败：API key 无效或已过期"
            elif chat.status_code == 404:
                prefix = "模型或端点不存在：检查模型名与 base_url（通常要带 /v1）"
            elif chat.status_code == 402:
                prefix = "账户余额不足，请到服务商后台充值"
            elif chat.status_code == 429:
                prefix = "请求被限流，稍后重试或检查配额"
            elif "out of memory" in lowered or "cuda" in lowered or "oom" in lowered:
                prefix = "模型加载失败：显存/内存不足，换更小模型或改用远程 API"
            else:
                prefix = f"模型无法加载或调用（HTTP {chat.status_code}）"
            return RealSettingsTestResult(
                ok=False,
                status=chat.status_code,
                message=f"{prefix}：{detail}" if detail else prefix,
                models=models[:50],
            )
        return RealSettingsTestResult(
            ok=True,
            status=chat.status_code,
            message=f"连接成功 · {len(models)} 个模型 · 模型调用通过",
            models=models[:50],
        )
    return RealSettingsTestResult(
        ok=True,
        status=response.status_code,
        message=f"连接成功 · {len(models)} 个模型",
        models=models[:50],
    )
