"""零件注册表（Q1 D26）。

`Registry` 是实例化的容器：`AppContainer` 持有一个实例，测试各建各的，互不污染。
注册数据来自内置模块的 `SPECS` 收集列表，由 `load_builtins()` 显式 replay，
不依赖 import 副作用，也不需要 `importlib.reload` 或测试后门。
"""

from __future__ import annotations

import importlib
import logging
from typing import Any

from app.contracts.parts import NodeSpec, ReducerSpec, RouterSpec

logger = logging.getLogger("app.parts.registry")

BUILTIN_NODE_MODULES: tuple[str, ...] = ("app.parts.nodes",)
BUILTIN_ROUTER_MODULES: tuple[str, ...] = ("app.parts.routers",)
BUILTIN_REDUCER_MODULES: tuple[str, ...] = ("app.parts.reducers.builtin",)

PART_KINDS: tuple[str, ...] = ("node", "router", "reducer")


class RegistryError(RuntimeError):
    """注册表相关的实现期错误（含 Q1 D34 的 x-ui 缺失）。"""


class UnknownPartError(RegistryError, LookupError):
    """请求了未注册的零件或版本（诊断 PART_NOT_FOUND / PART_VERSION_UNSUPPORTED）。"""


class DuplicatePartError(RegistryError):
    """重复注册同一 `(id, version)`，属于启动期错误。"""


class RegistrySealedError(RegistryError):
    """注册表已封存，运行时不允许再注册。"""


class Registry:
    """只读的零件目录；`seal()` 是实例级不变量。"""

    def __init__(self) -> None:
        self._nodes: dict[tuple[str, int], NodeSpec] = {}
        self._routers: dict[tuple[str, int], RouterSpec] = {}
        self._reducers: dict[str, ReducerSpec] = {}
        self._sealed = False
        self._loaded = False

    @property
    def is_sealed(self) -> bool:
        """注册表是否已封存。"""
        return self._sealed

    @property
    def is_loaded(self) -> bool:
        """内置零件是否已 replay。"""
        return self._loaded

    def _check_open(self) -> None:
        if self._sealed:
            raise RegistrySealedError("注册表已只读封存，运行时不允许注册")

    def register_node(self, spec: NodeSpec) -> None:
        """登记节点零件；异常：重复 ``DuplicatePartError``、封存 ``RegistrySealedError``。"""
        self._check_open()
        key = (spec.id, spec.version)
        if key in self._nodes:
            raise DuplicatePartError(f"零件重复注册：{spec.id}@{spec.version}")
        self._nodes[key] = spec

    def register_router(self, spec: RouterSpec) -> None:
        """登记一个条件边函数；异常同 ``register_node``。"""
        self._check_open()
        key = (spec.id, spec.version)
        if key in self._routers:
            raise DuplicatePartError(f"路由器重复注册：{spec.id}@{spec.version}")
        self._routers[key] = spec

    def register_reducer(self, spec: ReducerSpec) -> None:
        """登记一个白名单 reducer；异常同 ``register_node``。"""
        self._check_open()
        if spec.id in self._reducers:
            raise DuplicatePartError(f"reducer 重复注册：{spec.id}")
        self._reducers[spec.id] = spec

    def load_builtins(self) -> dict[str, int]:
        """replay 内置模块的 SPECS；重复调用是幂等的。

        输出：`{"nodes", "routers", "reducers"}` 计数；
        异常：收集项类型未知时抛 ``RegistryError``。
        """
        if self._loaded:
            return self.counts()
        modules = (*BUILTIN_NODE_MODULES, *BUILTIN_ROUTER_MODULES, *BUILTIN_REDUCER_MODULES)
        for name in modules:
            module = importlib.import_module(name)
            for spec in tuple(getattr(module, "SPECS", ())):
                self._register_collected(spec)
        self._loaded = True
        logger.info("零件 replay 完成", extra={"event": "parts_loaded"})
        return self.counts()

    def _register_collected(self, spec: Any) -> None:
        if isinstance(spec, NodeSpec):
            self.register_node(spec)
        elif isinstance(spec, RouterSpec):
            self.register_router(spec)
        elif isinstance(spec, ReducerSpec):
            self.register_reducer(spec)
        else:
            raise RegistryError(f"SPECS 收集项类型未知：{type(spec).__name__}")

    def counts(self) -> dict[str, int]:
        """输出：三类零件的数量。"""
        return {
            "nodes": len(self._nodes),
            "routers": len(self._routers),
            "reducers": len(self._reducers),
        }

    def node(self, part_id: str, version: int | None = None) -> NodeSpec:
        """按 ID 与可选版本取 NodeSpec；`version=None` 取最高版本；异常：``UnknownPartError``。"""
        if version is None:
            candidates = [key for key in self._nodes if key[0] == part_id]
            if not candidates:
                raise UnknownPartError(f"零件未注册：{part_id}")
            return self._nodes[max(candidates, key=lambda key: key[1])]
        spec = self._nodes.get((part_id, version))
        if spec is None:
            known = sorted(known for pid, known in self._nodes if pid == part_id)
            raise UnknownPartError(f"零件版本未注册：{part_id}@{version}，已知版本 {known}")
        return spec

    def router(self, router_id: str, version: int | None = None) -> RouterSpec:
        """按 ID 与可选版本取 RouterSpec；异常：``UnknownPartError``。"""
        if version is None:
            candidates = [key for key in self._routers if key[0] == router_id]
            if not candidates:
                raise UnknownPartError(f"路由器未注册：{router_id}")
            return self._routers[max(candidates, key=lambda key: key[1])]
        spec = self._routers.get((router_id, version))
        if spec is None:
            raise UnknownPartError(f"路由器版本未注册：{router_id}@{version}")
        return spec

    def reducer(self, reducer_id: str) -> ReducerSpec:
        """按 ID 取 reducer；异常：不在白名单时抛 ``UnknownPartError``。"""
        spec = self._reducers.get(reducer_id)
        if spec is None:
            raise UnknownPartError(f"reducer 不在白名单：{reducer_id}")
        return spec

    def accepts(self, reducer_id: str) -> frozenset[str]:
        """输出：reducer 允许的状态类型集合（唯一白名单，Q1 D1）。"""
        return frozenset(self.reducer(reducer_id).accepts)

    def versions(self, kind: str, part_id: str) -> list[int]:
        """列出可版本化零件的版本；异常：``UnknownPartError``。

        `kind` 只接受 node/router（Q2-3 修订 Q1 D9）：reducer 是冻结白名单，
        `ReducerSpec` 没有 version 维度，返回恒定 `[1]` 属投影层造语义。
        """
        if kind == "node":
            found = sorted(version for pid, version in self._nodes if pid == part_id)
        elif kind == "router":
            found = sorted(version for pid, version in self._routers if pid == part_id)
        elif kind == "reducer":
            raise UnknownPartError("reducer 不参与版本化（Q2-3）")
        else:
            raise UnknownPartError(f"未知零件类型：{kind}")
        if not found:
            raise UnknownPartError(f"零件未注册：{kind}/{part_id}")
        return found

    def list_nodes(self) -> list[NodeSpec]:
        """输出：节点零件，按 `(id, version)` 升序。"""
        return [self._nodes[key] for key in sorted(self._nodes)]

    def list_routers(self) -> list[RouterSpec]:
        """输出：路由器，按 `(id, version)` 升序。"""
        return [self._routers[key] for key in sorted(self._routers)]

    def list_reducers(self) -> list[ReducerSpec]:
        """输出：reducer，按 id 升序。"""
        return [self._reducers[key] for key in sorted(self._reducers)]

    def has_node(self, part_id: str, version: int | None = None) -> bool:
        """判断零件（可选版本）是否已注册。"""
        try:
            self.node(part_id, version)
        except UnknownPartError:
            return False
        return True

    def seal(self) -> None:
        """封存注册表；此后任何注册都失败。"""
        self._sealed = True
