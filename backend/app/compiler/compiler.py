"""编译器对外入口（Q1 §7.1 / Q6 §4.7）。

- `validate`：S5 只跑 L0（结构、核心五通道、id 唯一、`(reducer,type)` 白名单、上限）。
- `compile`：L0 必须 `ok=true`，否则抛 ``CompileError``（路由映射 400）；
  blueprint（state schema + 零件版本）按 `config_hash` LRU 缓存，LangGraph 图本身
  **每次运行重新组装**——`Runtime` 带 run_id / EventBus / FrozenClock，把 per-run 依赖
  塞进缓存图会让第二个 run 串台。
- L1–L5 属 S8/S9；引用与数据流问题在 S5 以运行期 `node_error` 暴露（D77）。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from app.compiler.cache import CompileCache
from app.compiler.document import config_hash, part_versions, state_schema_hash
from app.compiler.state_schema import StateSchemaBuild, build_state_schema
from app.compiler.validate.l0_document import validate_l0
from app.contracts.diagnostics import Diagnostic
from app.contracts.graph_document import GraphDocument
from app.parts.registry import Registry

ValidateLevel = Literal["fast", "full"]


class CompileError(RuntimeError):
    """L0–L4 或 L5 冒烟未通过；携带诊断列表供 API 返回 400。"""

    def __init__(self, diagnostics: list[Diagnostic], *, prefix: str = "L0–L4 校验未通过") -> None:
        errors = [item for item in diagnostics if item.level == "error"]
        codes = ", ".join(sorted({item.code.value for item in errors})) or "UNKNOWN"
        super().__init__(f"{prefix}：{codes}")
        self.diagnostics = diagnostics


@dataclass(frozen=True)
class Blueprint:
    """可跨 run 复用的编译信息。"""

    config_hash: str
    state_schema_hash: str
    parts_versions: dict[str, str]
    state_schema: StateSchemaBuild


class Compiler:
    """图文档 -> 诊断 / 可运行图 的入口。"""

    def __init__(
        self,
        registry: Registry,
        *,
        cache: CompileCache | None = None,
        tool_registry: Any = None,
        pack_loader: Callable[[Iterable[str]], Mapping[str, Any]] | None = None,
    ) -> None:
        self.registry = registry
        self.cache = cache if cache is not None else CompileCache()
        self.tool_registry = tool_registry
        # D130：校验层要能解析 `doc.packs` 引用的包。给一个"按 slug 读已装包"的回调，
        # 而不是把 db 连接塞进编译器——编译器的输入仍然只有图 + 目录。
        self.pack_loader = pack_loader
        # Q10 D114：L5 每个 config_hash 只自动跑一次；后续运行不再重复
        self._smoked: set[str] = set()

    def packs_for(self, doc: GraphDocument) -> Mapping[str, Any]:
        """输出：该图声明的 pack 里能解析到的部分（含内置领域包）。"""
        if not doc.packs:
            return {}
        packs: dict[str, Any] = (
            dict(self.pack_loader(doc.packs)) if self.pack_loader is not None else {}
        )
        from app.packs.builtin import builtin_pack

        for slug in doc.packs:
            if slug not in packs:
                pack = builtin_pack(slug)
                if pack is not None:
                    packs[slug] = pack
        return packs

    def pack_hashes(self, doc: GraphDocument) -> dict[str, str]:
        """输出：`{slug: 包内容摘要}`（D145）；没挂包就是空目录，不进 hash 的新项。"""
        from app.storage.repositories.packs import pack_config_hash

        return {slug: pack_config_hash(pack) for slug, pack in self.packs_for(doc).items()}

    def effective_configs(self, doc: GraphDocument) -> dict[str, dict[str, Any]]:
        """输出：`{node_id: {config, sources}}`（D29 三级：node > pack > default，S13）。"""
        from app.compiler.configs import effective_configs

        return effective_configs(doc, self.registry, self.packs_for(doc))

    def validate(
        self, doc: GraphDocument, *, level: ValidateLevel = "full"
    ) -> list[Diagnostic]:
        """输出：诊断列表；异常：无。

        口径（Q9 §2）：`fast` = L0（结构与通道白名单）；`full` = L0–L4
        （引用 / 结构 / 数据流 / 不变量）。L5 冒烟不在 validate 里做——它会产生运行副作用，
        只在 `compile(smoke=True)` 时执行。
        """
        from app.compiler.validate.l1_l2 import validate_refs, validate_structure
        from app.compiler.validate.l2_edges import edge_shape_issues
        from app.compiler.validate.l3_l4 import validate_dataflow, validate_invariants

        diagnostics = validate_l0(doc, self.registry)
        if level == "fast":
            return diagnostics
        return [
            *diagnostics,
            *edge_shape_issues(doc, self.registry),
            *validate_refs(doc, self.registry, self.packs_for(doc)),
            *validate_structure(doc, self.registry),
            *validate_dataflow(doc, self.registry),
            *validate_invariants(doc, self.registry, self.tool_registry),
        ]

    def needs_smoke(self, config_hash: str) -> bool:
        """输出：这个 config_hash 是否还没跑过 L5 冒烟（Q10 D114）。"""
        return config_hash not in self._smoked

    def mark_smoked(self, config_hash: str) -> None:
        """登记：该 config_hash 已冒烟过（成功或失败都算，避免每次运行重跑）。"""
        self._smoked.add(config_hash)

    def blueprint(self, doc: GraphDocument) -> Blueprint:
        """输出：按 `config_hash` 缓存的 blueprint；异常：L0 未过抛 ``CompileError``。"""
        diagnostics = self.validate(doc)
        if any(item.level == "error" for item in diagnostics):
            raise CompileError(diagnostics)

        digest = config_hash(doc, self.registry, pack_hashes=self.pack_hashes(doc))
        cached = self.cache.get(digest)
        if isinstance(cached, Blueprint):
            return cached

        lock = self.cache.acquire_build_lock(digest)
        try:
            again = self.cache.get(digest)
            if isinstance(again, Blueprint):
                return again
            build = Blueprint(
                config_hash=digest,
                state_schema_hash=state_schema_hash(doc),
                parts_versions=part_versions(doc, self.registry),
                state_schema=build_state_schema(doc, self.registry),
            )
            self.cache.put(digest, build)
            return build
        finally:
            self.cache.release_build_lock(digest, lock)

    def compile(
        self, doc: GraphDocument, *, runtime: Any, pacing_ms: int = 0, checkpointer: Any = None
    ) -> Any:
        """输出：CompiledGraph；异常：L0 未过 ``CompileError``，图形状不合规 ``AssembleError``。"""
        from app.compiler.assembler import assemble

        build = self.blueprint(doc)
        return assemble(
            doc,
            registry=self.registry,
            runtime=runtime,
            state_schema=build.state_schema,
            pacing_ms=pacing_ms,
            checkpointer=checkpointer,
        )
