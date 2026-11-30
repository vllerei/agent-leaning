"""`browser` 零件：受限 HTTP 抓取。

不是完整浏览器：不做 JS 渲染/登录/点击，只抓 URL 文本，适合读文档和接口。
外部 host 需要显式 allowlist（BROWSER_ALLOWED_HOSTS），默认拒绝。
"""

from __future__ import annotations

import os
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.contracts.parts import ErrorPolicy, NodeFn, NodeSpec, RetryPolicy, UIProjection
from app.parts.approval import require_approval
from app.parts.runtime import Runtime
from app.parts.spec import register_node

SPECS: list[NodeSpec] = []
MAX_TEXT = 20_000


class BrowserConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(
        default="",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 10,
                "group": "basic",
                "help": "要抓取的 URL；host 必须在 BROWSER_ALLOWED_HOSTS",
            }
        },
    )
    method: Literal["GET", "POST"] = Field(
        default="GET",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 20,
                "group": "basic",
                "help": "GET / POST",
            }
        },
    )
    body: str = Field(
        default="",
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "textarea",
                "order": 30,
                "group": "basic",
                "help": "POST 原始文本 body",
            }
        },
    )
    timeout_s: int = Field(
        default=20,
        ge=1,
        le=60,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 40,
                "group": "limits",
                "help": "抓取超时",
            }
        },
    )
    requires_approval: bool = Field(
        default=False,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "switch",
                "order": 50,
                "group": "policy",
                "help": "外部请求前需要审批",
            }
        },
    )


def _allowed_hosts() -> tuple[str, ...]:
    raw = os.environ.get("BROWSER_ALLOWED_HOSTS", "")
    return tuple(item.strip().lower() for item in raw.split(",") if item.strip())


def _host_allowed(host: str, allowed: tuple[str, ...]) -> bool:
    normalized = host.lower().rstrip(".")
    for item in allowed:
        if item.startswith("*."):
            if normalized.endswith(item[1:]) and normalized != item[2:]:
                return True
        elif normalized == item:
            return True
    return False


def _unbound_factory(config: Any, runtime: Runtime) -> Any:
    raise NotImplementedError("_unbound_factory 不应被调用")


@register_node(
    NodeSpec(
        id="browser",
        version=1,
        title="浏览器 / HTTP",
        description="抓取受限 URL 文本（不做 JS 渲染）；host 需要 allowlist",
        inputs={"messages": "messages"},
        outputs={"messages": "messages"},
        optional_inputs={},
        config_model=BrowserConfig,
        capabilities=frozenset({"browser", "external"}),
        emits=(UIProjection(event="node_end", fields=("messages",), mode="append"),),
        side_effects=frozenset({"external"}),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=1, backoff_ms=0),
        factory=_unbound_factory,
    )
)
def make_browser(config: BrowserConfig, runtime: Runtime) -> NodeFn:
    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        require_approval(state, config.requires_approval, f"浏览器 {config.url}", runtime=runtime)
        url = config.url or str(state.get("task") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("browser 需要 http(s) URL")
        allowed = _allowed_hosts()
        if not allowed:
            raise ValueError("browser 未启用：设置 BROWSER_ALLOWED_HOSTS")
        if not _host_allowed(parsed.hostname, allowed):
            raise ValueError(f"browser 不允许访问 host：{parsed.hostname}")
        async with httpx.AsyncClient(
            timeout=config.timeout_s, follow_redirects=False, trust_env=False
        ) as client:
            response = await client.request(
                config.method,
                url,
                content=config.body.encode("utf-8") if config.method == "POST" else None,
            )
        text = response.text[:MAX_TEXT]
        return {
            "messages": [
                {
                    "role": "user",
                    "content": f"浏览器 {config.method} {url} → HTTP {response.status_code}\n{text}",
                }
            ]
        }

    return node_fn


__all__ = ["BrowserConfig", "make_browser"]
