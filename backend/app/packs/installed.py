"""已装能力包的读取（Q12 D130：validate 要能解析 `doc.packs` 引用的包）。

以前 `_pack_refs` 对任何包引用都直接报 error——因为校验层手里根本没有包。
这里给校验层一个"按 slug 读已装包"的入口：读得到就放行，读不到才是真错误。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from pathlib import Path

from app.contracts.packs import CapabilityPack
from app.packs.builtin import builtin_pack
from app.storage.repositories.packs import read_pack


def load_installed(
    connection: sqlite3.Connection, blobs_dir: Path, slugs: Iterable[str]
) -> dict[str, CapabilityPack]:
    """输出：`{slug: 包体}`；缺席 = 没装或包体坏了，由 L1 报 `REF_NOT_FOUND`，不静默放行。"""
    installed: dict[str, CapabilityPack] = {}
    for slug in dict.fromkeys(str(item) for item in slugs):
        try:
            pack = read_pack(connection, blobs_dir, slug)
        except Exception:  # noqa: BLE001 - 包体坏了等价于"没装"：错误该由校验说出来
            pack = None
        if pack is None:
            # 内置领域包不落库：按 slug 直接解析，模板/图可以引用 support/docs/ops。
            pack = builtin_pack(slug)
        if pack is not None:
            installed[slug] = pack
    return installed
