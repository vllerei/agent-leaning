"""模型 provider 接口与输出结构（backend-spec §6.4）。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from app.parts.runtime import Runtime


@dataclass
class ModelOutput:
    """一次模型调用的结构化输出。"""

    messages: list[Any] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    structured: dict[str, Any] | None = None
    text: str | None = None


class ChatProvider(Protocol):
    """真实与 Mock 模型调用的共同接口。"""

    async def complete(
        self,
        *,
        messages: list[Any],
        tools: list[dict],
        output_schema: dict | None,
        config: Mapping[str, Any],
        ctx: Runtime,
    ) -> ModelOutput:
        """输入：消息、工具声明、输出 schema、**装配期解析好的档位**、Runtime；输出：ModelOutput。

        `config` 是 D170 新加的内部协议参数（同 D147 的 `pack_loader`：改内部协议不动跨端信封）。
        里面是 `parts.tiers.resolve_tier` 的结果——pack 档位 merge 节点覆盖后的
        `model/temperature/max_tokens/价格`，Mock 分支**照单忽略**（Mock 不花钱也不受温度影响）。
        """
        ...

    async def aclose(self) -> int:
        """关掉在飞的外部流（D174）；输出：关掉了几个。

        Mock 没有流可关，返回 0——但这一条**在协议里**，`Runner.cancel` 才能不问类型就调它，
        "取消运行"因此对两种模式是同一段代码，而不是 real 特供的分支。
        """
        ...


def resolve_available_tools(
    candidates: list[dict] | None, registered: list[str], allowlist: list[str] | None
) -> list[str]:
    """输出：这次能被模型选的工具名（D75 的交集），升序。

    口径只在这里写一份：候选（零件传入或注册表全部）∩ 已注册 ∩ allowlist。
    Mock 与 real 共用（Q1 §6.4 冻结的 `complete` 签名里没有图上下文，所以两边都得自己算）。
    `allowlist` 为空 = 拒绝全部：这是运行侧的保守方向，和 `FixtureToolProvider` 的空表拒绝一致。
    """
    pool = [
        str(item.get("name") or item.get("id"))
        for item in (candidates or [])
        if item.get("name") or item.get("id")
    ]
    known = set(registered)
    if not pool:
        pool = sorted(known)
    usable = [name for name in pool if name in known]
    if not allowlist:
        return sorted(set(usable))
    allowed = set(allowlist)
    return sorted({name for name in usable if name in allowed})


__all__ = ["ChatProvider", "ModelOutput", "resolve_available_tools"]
