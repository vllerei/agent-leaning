"""FastAPI 依赖注入容器（Q1 §9.11 D44 / Q2 D26 / Q6 §4.3）。

`AppContainer` 持有一次进程生命周期内的全部单例：Settings、SQLite 连接、全局写锁、
零件注册表、内置工具表、Runner。数据库写操作一律经 `write_lock`（D44），
DB 路由用同步 `def`，异步路由里的 DB 访问必须 `run_in_threadpool`。
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass

from fastapi import Request

from app.core.config import Settings
from app.parts.registry import Registry
from app.parts.tools_registry import ToolRegistry
from app.runtime.runner import Runner


@dataclass
class AppContainer:
    """进程级依赖容器。"""

    settings: Settings
    connection: sqlite3.Connection
    write_lock: threading.Lock
    registry: Registry
    tool_registry: ToolRegistry
    runner: Runner


def get_container(request: Request) -> AppContainer:
    """输出：挂在 `app.state.container` 上的容器；异常：未初始化时抛 ``RuntimeError``。"""
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise RuntimeError("应用容器未初始化，请通过 create_app() 启动")
    return container


def get_settings(request: Request) -> Settings:
    """输出：当前 Settings。"""
    return get_container(request).settings


def get_registry(request: Request) -> Registry:
    """输出：进程唯一的零件注册表实例。"""
    return get_container(request).registry


def get_tool_registry(request: Request) -> ToolRegistry:
    """输出：内置工具表（S5 只有 `echo`）。"""
    return get_container(request).tool_registry


def get_runner(request: Request) -> Runner:
    """输出：运行编排器。"""
    return get_container(request).runner


def get_connection(request: Request) -> sqlite3.Connection:
    """输出：SQLite 索引库连接。"""
    return get_container(request).connection


def get_write_lock(request: Request) -> threading.Lock:
    """输出：SQLite 写操作全局串行锁（Q1 D44）。"""
    return get_container(request).write_lock
