"""模型档位解析（Q16 §1.1 D170/D172）。

`ChatProvider.complete` 的签名（Q1 §6.4）里没有零件配置的位置，real 因此一直拿不到
`temperature` / `max_tokens` / `model_profile`（S15 的 G53）。D170 选"签名加 `config` 参数"，
**解析放在装配期**（就是这里），provider 只消费结果——两个 provider 因此不需要认识包结构，
也不会各算各的档位（Q14 G35 的教训：能算在两处就早晚会长成两个口径）。

价表优先级（D172）：`pack.model_profiles[档位]` > `Settings` 兜底 > **都没有 = 没有价**。
都没有价时 `max_cost_usd` 预算**禁用并留 warning**，`max_tokens` 预算照常生效——
拿假价去判超，报出来的"没超预算"是骗人的。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.packs.registry import PackRegistry
    from app.parts.nodes.model import ModelConfig


@dataclass(frozen=True)
class PriceTable:
    """每 1k token 的美元价（与供应商账单同单位）。"""

    input_usd_per_1k: float
    output_usd_per_1k: float

    def cost_usd(self, prompt_tokens: int, completion_tokens: int) -> float:
        """输出：这一段用量的成本。"""
        raw = (
            prompt_tokens / 1000 * self.input_usd_per_1k
            + completion_tokens / 1000 * self.output_usd_per_1k
        )
        return round(raw, 8)


@dataclass(frozen=True)
class Tier:
    """一次模型调用真正要带的东西（进 `complete(config=...)` 的那份 Mapping）。"""

    profile: str | None = None
    model: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    price: PriceTable | None = None
    priced_by: str = "none"

    def as_mapping(self) -> dict[str, Any]:
        """输出：给 provider 的 Mapping（键固定，缺的就是 None，不猜默认值）。"""
        return {
            "profile": self.profile,
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "input_usd_per_1k": None if self.price is None else self.price.input_usd_per_1k,
            "output_usd_per_1k": None if self.price is None else self.price.output_usd_per_1k,
            "priced_by": self.priced_by,
        }


def _pack_for(config: ModelConfig, packs: PackRegistry) -> Any | None:
    """输出：这条节点该用哪个包取档位——显式 `pack` 优先，否则图的第一个包（Q3 §3.1 的说法）。"""
    if config.pack and packs.has(config.pack):
        return packs.get(config.pack)
    installed = packs.list()
    return installed[0] if installed else None


def resolve_tier(
    config: ModelConfig,
    *,
    packs: PackRegistry,
    default_price: PriceTable | None,
) -> Tier:
    """输出：装配期解析好的档位；输入：节点 config + 已装包 + Settings 兜底价。

    `temperature` / `max_tokens` 的覆盖方向按 D170：**节点显式写过才赢**。
    `ModelConfig` 这俩字段带默认值，所以"有没有写过"只能问 `model_fields_set`——
    按值判会把默认 0.7 当成用户的覆盖，包作者写的档位永远生效不了。
    """
    pack = _pack_for(config, packs)
    entry = None
    if pack is not None and config.model_profile:
        entry = (pack.model_profiles or {}).get(config.model_profile)

    written: set[str] = set(getattr(config, "model_fields_set", set()))
    # D170 的覆盖方向：节点**显式写过**才赢。`ModelConfig` 这两个字段带默认值，
    # "写过没有"只能问 model_fields_set——按值判会把默认 1024 当成用户的覆盖，
    # 包作者写的档位 max_tokens 就永远生效不了。
    # 档位表（D172 的值域）没有 temperature 字段，所以温度只有零件自己那一个来源。
    profile_tokens = None if entry is None else entry.max_tokens
    max_tokens = profile_tokens if (
        profile_tokens is not None and "max_tokens" not in written
    ) else config.max_tokens

    price, priced_by = _price_for(entry, default_price)
    return Tier(
        profile=config.model_profile,
        model=None if entry is None else entry.model,
        temperature=config.temperature,
        max_tokens=max_tokens,
        price=price,
        priced_by=priced_by,
    )


def _price_for(entry: Any, default_price: PriceTable | None) -> tuple[PriceTable | None, str]:
    """输出：(价表, 来源标记 `pack` / `settings` / `none`)。

    包档位**两项齐全**才算有价：只写 input 不写 output 的半截价会被当成"没价"，
    因为按 0 计另一半等于把那一半免费了——那比承认没价更糟。
    """
    if entry is not None:
        pin = getattr(entry, "input_usd_per_1k", None)
        pout = getattr(entry, "output_usd_per_1k", None)
        if pin is not None and pout is not None:
            return PriceTable(pin, pout), "pack"
    if default_price is not None:
        return default_price, "settings"
    return None, "none"


__all__ = ["PriceTable", "Tier", "resolve_tier"]
