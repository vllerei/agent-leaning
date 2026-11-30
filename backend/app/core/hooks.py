"""Hook 投递策略：本机默认可用，外网域名必须显式放行。"""

from __future__ import annotations

import os
from urllib.parse import urlparse

LOCAL_HOSTS: tuple[str, ...] = ("localhost", "127.0.0.1", "::1")


def allowed_hosts() -> tuple[str, ...]:
    """输出：允许的 host；没配 HOOK_ALLOWED_HOSTS 时只允许本机回环。"""
    raw = os.environ.get("HOOK_ALLOWED_HOSTS", "").strip()
    if not raw:
        return LOCAL_HOSTS
    return tuple(item.strip().lower() for item in raw.split(",") if item.strip())


def external_configured() -> bool:
    return bool(os.environ.get("HOOK_ALLOWED_HOSTS", "").strip())


def host_allowed(url: str, allowed: tuple[str, ...] | None = None) -> bool:
    """host 匹配：精确域名或 `*.example.com`；本机回环按 hostname 判断。"""
    host = (urlparse(url).hostname or "").lower().rstrip(".")
    for item in allowed if allowed is not None else allowed_hosts():
        if item.startswith("*."):
            if host.endswith(item[1:]) and host != item[2:]:
                return True
        elif host == item:
            return True
    return False
