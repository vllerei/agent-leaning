"""能力包只读目录（backend-spec §6.2 ``Runtime.packs``）。

加载器 ``packs/loader.py`` 属于 B6，本文件只提供运行时读取视图，不做文件扫描。
"""

from __future__ import annotations

from app.contracts.packs import CapabilityPack, ToolDef


class PackRegistry:
    """按 slug 索引的能力包视图。"""

    def __init__(self, packs: list[CapabilityPack] | None = None) -> None:
        self._by_slug: dict[str, CapabilityPack] = {pack.slug: pack for pack in (packs or [])}

    def add(self, pack: CapabilityPack) -> None:
        """放入一个能力包；同 slug 覆盖，供启动期加载使用。"""
        self._by_slug[pack.slug] = pack

    def get(self, slug: str) -> CapabilityPack:
        """按 slug 取包；异常：未注册抛 ``KeyError``。"""
        return self._by_slug[slug]

    def has(self, slug: str) -> bool:
        """判断 slug 是否存在。"""
        return slug in self._by_slug

    def list(self) -> list[CapabilityPack]:
        """输出：按 slug 升序的全部能力包。"""
        return [self._by_slug[slug] for slug in sorted(self._by_slug)]

    def tool(self, slug: str, tool_id: str) -> ToolDef:
        """取包内某个工具声明；异常：包或工具不存在抛 ``KeyError``。"""
        pack = self.get(slug)
        for tool in pack.tools:
            if tool.id == tool_id:
                return tool
        raise KeyError(f"能力包 {slug} 中没有工具 {tool_id}")
