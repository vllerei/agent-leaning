"""内置工具注册表（Q1 D22 / Q6 §3.2）。

能力包的 `impl_ref` 只能引用这里已注册的名字，因此能力包保持纯数据、不可执行
（Q1 §1.4 禁止运行时生成或导入代码）。S5 只注册 `echo` 一个工具，无副作用、幂等、
不含业务词。
"""

from __future__ import annotations

import ast
import asyncio
import operator
import os
import shlex
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

ToolImpl = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


class ToolRegistryError(RuntimeError):
    """注册期错误（重复注册同名工具）。"""


class UnknownToolError(LookupError):
    """引用了未注册的工具名（运行期映射 `TOOL_NOT_IMPLEMENTED`，Q1 §8.9.1）。"""


@dataclass(frozen=True)
class RegisteredTool:
    """一个已注册工具的实现与元信息（M4 Tool Manifest）。"""

    name: str
    impl: ToolImpl
    idempotent: bool = True
    side_effect: bool = False
    # 给真实模型看的参数提示（当前注册表没有完整 JSON Schema 时的最小替代）。
    arg_hints: dict[str, str] = field(default_factory=dict)
    # 给前端与工具测试用的 manifest；不承载凭据值。
    version: int = 1
    title: str = ""
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] | None = None
    timeout_s: int = 20
    auth_required: bool = False
    auth_name: str | None = None
    network: tuple[str, ...] = ()
    methods: tuple[str, ...] = ("GET",)
    fixtures: tuple[str, ...] = ()
    health_check: str | None = None


class ToolRegistry:
    """启动期填充、运行期只读的工具表。"""

    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}

    def register(self, tool: RegisteredTool) -> None:
        """登记一个工具；异常：重名抛 ``ToolRegistryError``。"""
        if tool.name in self._tools:
            raise ToolRegistryError(f"工具重复注册：{tool.name}")
        self._tools[tool.name] = tool

    def has(self, name: str) -> bool:
        """判断工具是否已注册（L1 的 `IMPL_REF_INVALID` 判据）。"""
        return name in self._tools

    def names(self) -> list[str]:
        """输出：已注册工具名，升序。"""
        return sorted(self._tools)

    def all(self) -> list[RegisteredTool]:
        """输出：全部工具，按名字升序（D75 的无 pack 候选集）。"""
        return [self._tools[name] for name in sorted(self._tools)]

    def get(self, name: str) -> RegisteredTool | None:
        """输出：工具元信息；未注册返回 None（工具测试端点用）。"""
        return self._tools.get(name)

    def impl(self, name: str) -> ToolImpl:
        """输出：工具实现；异常：未注册抛 ``UnknownToolError``。"""
        tool = self._tools.get(name)
        if tool is None:
            raise UnknownToolError(f"工具未注册：{name}")
        return tool.impl

    def hints(self, names: list[str] | None = None) -> dict[str, dict[str, str]]:
        """输出：`{tool: {arg: hint}}`，只包含有提示且被选中的工具。"""
        selected = self.names() if names is None else sorted(set(names))
        return {
            name: dict(self._tools[name].arg_hints)
            for name in selected
            if name in self._tools and self._tools[name].arg_hints
        }

    async def execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """执行工具；异常：未注册抛 ``UnknownToolError``。"""
        return await self.impl(name)(args)


async def echo(args: dict[str, Any]) -> dict[str, Any]:
    """内置 `echo`：原样回显参数，便于 Mock 与最小闭环。"""
    return {"echoed": dict(args)}


_BINARY_OPS: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
_UNARY_OPS: dict[type[ast.unaryop], Callable[[Any], Any]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _calc_node(node: ast.AST) -> float | int:
    """只允许数字字面量、括号与四则/取模/整除；其它一律拒绝。"""
    if isinstance(node, ast.Expression):
        return _calc_node(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError("calc 只接受数字")
        return node.value
    if isinstance(node, ast.BinOp):
        binary_op = _BINARY_OPS.get(type(node.op))
        if binary_op is None:
            raise ValueError(f"calc 不支持运算符：{type(node.op).__name__}")
        return binary_op(_calc_node(node.left), _calc_node(node.right))
    if isinstance(node, ast.UnaryOp):
        unary_op = _UNARY_OPS.get(type(node.op))
        if unary_op is None:
            raise ValueError(f"calc 不支持一元运算符：{type(node.op).__name__}")
        return unary_op(_calc_node(node.operand))
    raise ValueError(f"calc 只接受纯算术表达式，不接受 {type(node).__name__}")


async def calc(args: dict[str, Any]) -> dict[str, Any]:
    """内置安全计算器：AST 白名单，不 eval、不访问名字/属性/函数。

    只支持数字、括号与 `+ - * / // %`；Mock 也走真实实现，因此同样确定性。
    """
    expression = str(args.get("expression") or args.get("expr") or "").strip()
    if not expression:
        raise ValueError("calc 需要 expression")
    if len(expression) > 200:
        raise ValueError("calc 表达式过长（>200）")
    tree = ast.parse(expression, mode="eval")
    value = _calc_node(tree)
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        raise ValueError("calc 结果不是有限数")
    return {"expression": expression, "value": value}


_SENSITIVE_HEADERS: frozenset[str] = frozenset(
    {"authorization", "cookie", "set-cookie", "proxy-authorization"}
)


def _http_allowed_hosts() -> tuple[str, ...]:
    raw = os.environ.get("HTTP_TOOL_ALLOWED_HOSTS", "")
    return tuple(item.strip().lower() for item in raw.split(",") if item.strip())


def _host_allowed(host: str, allowed: tuple[str, ...]) -> bool:
    normalized = host.lower().rstrip(".")
    for item in allowed:
        if item.startswith("*."):
            suffix = item[1:]
            if normalized.endswith(suffix) and normalized != item[2:]:
                return True
        elif normalized == item:
            return True
    return False


async def http_request(args: dict[str, Any]) -> dict[str, Any]:
    """受限 HTTP 工具：host 必须在环境变量白名单里，模型不能传任意 URL。

    安全边界：
    - `HTTP_TOOL_ALLOWED_HOSTS` 为空时拒绝所有请求（默认关闭）；
    - 只允许 GET/POST，不跟随重定向；
    - 模型不能覆盖 Authorization/Cookie；服务端可用
      `HTTP_TOOL_AUTH_HEADER` + `HTTP_TOOL_AUTH_VALUE` 注入凭据。
    """
    url = str(args.get("url") or "").strip()
    if not url:
        raise ValueError("http_request 需要 url")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("http_request 只接受 http(s) URL")
    allowed = _http_allowed_hosts()
    if not allowed:
        raise ValueError("http_request 未启用：设置 HTTP_TOOL_ALLOWED_HOSTS")
    if not _host_allowed(parsed.hostname, allowed):
        raise ValueError(f"http_request 不允许访问 host：{parsed.hostname}")
    method = str(args.get("method") or "GET").upper()
    if method not in {"GET", "POST"}:
        raise ValueError("http_request 只支持 GET / POST")
    headers = args.get("headers") or {}
    if not isinstance(headers, dict):
        raise ValueError("headers 必须是对象")
    safe_headers = {
        str(key): str(value)
        for key, value in headers.items()
        if str(key).lower() not in _SENSITIVE_HEADERS
    }
    auth_header = os.environ.get("HTTP_TOOL_AUTH_HEADER", "").strip()
    auth_value = os.environ.get("HTTP_TOOL_AUTH_VALUE", "")
    if auth_header and auth_value:
        safe_headers[auth_header] = auth_value
    body = args.get("json")
    if body is not None and not isinstance(body, (dict, list)):
        raise ValueError("json 必须是对象或数组")
    timeout = min(30, max(1, int(args.get("timeout_s") or 15)))
    async with httpx.AsyncClient(
        timeout=timeout, follow_redirects=False, trust_env=False
    ) as client:
        response = await client.request(
            method,
            url,
            headers=safe_headers,
            json=body if method == "POST" else None,
        )
    text = response.text[:4000]
    if response.status_code >= 400:
        raise ValueError(f"HTTP {response.status_code}: {text[:200]}")
    payload: dict[str, Any] = {
        "status": response.status_code,
        "content_type": response.headers.get("content-type", ""),
        "text": text,
    }
    try:
        payload["json"] = response.json()
    except ValueError:
        pass
    return payload


_DOC_SUFFIXES: frozenset[str] = frozenset({".md", ".markdown", ".txt", ".json"})
_MAX_DOC_FILES = 200
_MAX_DOC_BYTES = 2_000_000


def _docs_root() -> Path:
    raw = os.environ.get("DOCS_DIR", "").strip()
    if not raw:
        workspace = os.environ.get("WORKSPACE_DIR", "").strip()
        if workspace:
            raw = str(Path(workspace) / "docs")
    if not raw:
        raise ValueError("docs_search 未配置目录：设置 DOCS_DIR（或 WORKSPACE_DIR）")
    root = Path(raw).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"docs_search 目录不存在：{root}")
    return root


def _query_tokens(query: str) -> list[str]:
    tokens = [item.casefold() for item in query.split() if item.strip()]
    return tokens or [query.casefold()]


async def docs_search(args: dict[str, Any]) -> dict[str, Any]:
    """只读本地文档检索：在 DOCS_DIR 下找 .md/.txt/.json，按词频返回片段。

    安全边界：只读、只允许配置目录内的普通文件、不跟随越界路径、单文件限 2MB。
    """
    query = str(args.get("query") or "").strip()
    if not query:
        raise ValueError("docs_search 需要 query")
    if len(query) > 200:
        raise ValueError("query 过长（>200）")
    try:
        limit = int(args.get("limit") or 3)
    except (TypeError, ValueError):
        raise ValueError("limit 必须是整数") from None
    limit = max(1, min(5, limit))
    root = _docs_root()
    tokens = _query_tokens(query)
    results: list[dict[str, Any]] = []
    scanned = 0
    for path in sorted(root.rglob("*")):
        if scanned >= _MAX_DOC_FILES:
            break
        if not path.is_file() or path.suffix.lower() not in _DOC_SUFFIXES:
            continue
        resolved = path.resolve()
        if resolved != root and root not in resolved.parents:
            continue
        try:
            if path.stat().st_size > _MAX_DOC_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        scanned += 1
        folded = text.casefold()
        score = sum(folded.count(token) for token in tokens)
        if score <= 0:
            continue
        positions = [folded.find(token) for token in tokens if token in folded]
        index = min(positions) if positions else 0
        snippet = " ".join(text[max(0, index - 80) : index + 240].split())
        heading = ""
        for line in text.splitlines():
            if line.lstrip().startswith("#"):
                heading = line.lstrip("# ").strip()
                break
        results.append(
            {
                "path": str(path.relative_to(root)).replace("\\", "/"),
                "title": heading or path.name,
                "snippet": snippet,
                "score": score,
            }
        )
    results.sort(key=lambda item: (-item["score"], item["path"]))
    return {
        "query": query,
        "results": results[:limit],
        "scanned": scanned,
        "truncated": scanned >= _MAX_DOC_FILES,
    }


MAX_FILE_BYTES = 200_000
MAX_COMMAND_OUTPUT = 50_000
MAX_CHECK_FILES = 80
MAX_CHECK_BYTES = 400_000
MAX_CHECK_ISSUES = 20


_RUN_WORKSPACE_ROOT: ContextVar[Path | None] = ContextVar(
    "run_workspace_root", default=None
)


def set_run_workspace(root: Path | str) -> Any:
    """把工具调用临时限定到某个 run 输出目录；返回 token 供 reset。"""
    return _RUN_WORKSPACE_ROOT.set(Path(root).resolve())


def reset_run_workspace(token: Any) -> None:
    _RUN_WORKSPACE_ROOT.reset(token)


def _global_workspace_root() -> Path:
    raw = os.environ.get("WORKSPACE_DIR", "").strip()
    root = Path(raw) if raw else Path.cwd() / "workspace"
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def _workspace_root() -> Path:
    active = _RUN_WORKSPACE_ROOT.get()
    return active if active is not None else _global_workspace_root()


def _display_workspace_path(path: Path) -> str:
    """输出给 UI 的路径始终相对全局 workspace，例如 runs/<id>/demo/a.py。"""
    try:
        return path.resolve().relative_to(_global_workspace_root()).as_posix()
    except ValueError:
        return path.as_posix()


def _scope_path(path: Path) -> str:
    """输出给模型的路径相对当前作用域，避免下一次调用重复拼 runs/<id>/。"""
    root = _workspace_root()
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _safe_path_under(root: Path, raw: str) -> Path:
    target = (root / (raw or ".")).resolve()
    if target != root and root not in target.parents:
        raise ValueError(f"路径逃逸 workspace：{raw}")
    return target


def _safe_workspace_path(raw: str) -> Path:
    return _safe_path_under(_workspace_root(), raw)


_SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".next"}


def _iter_python_files(base: Path) -> list[Path]:
    """列出项目内可检查的 .py；跳过依赖/缓存目录，限制文件数与体积。"""
    files: list[Path] = []
    for path in sorted(base.rglob("*.py")):
        try:
            rel = path.relative_to(base)
        except ValueError:
            continue
        if any(part in _SKIP_DIRS for part in rel.parts):
            continue
        if not path.is_file():
            continue
        try:
            if path.stat().st_size > MAX_CHECK_BYTES:
                continue
        except OSError:
            continue
        files.append(path)
        if len(files) >= MAX_CHECK_FILES:
            break
    return files


def _python_exports(tree: ast.Module) -> set[str]:
    """模块顶层可被 `from module import name` 拿到的名字。"""
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.ImportFrom):
            names.update(alias.asname or alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            names.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
    return names


def _module_candidates(base: Path, importer: Path, module: str) -> list[Path]:
    """`from x.y import z` 的本地候选：先按导入文件所在目录，再按项目根。"""
    parts = [item for item in module.split(".") if item]
    candidates: list[Path] = []
    for root in (importer.parent, base):
        target = root.joinpath(*parts)
        candidates.extend([target.with_suffix(".py"), target / "__init__.py"])
    return candidates


def _check_python_project(base: Path) -> dict[str, Any]:
    """静态检查 Python 小项目：语法 + 同项目相对导入的名称。

    只读 AST，不执行任何代码，因此演示环境也能安全调用。目的是抓住
    「main.py 导入了 converter.py 里根本不存在的函数」这类多文件不一致。
    """
    files = _iter_python_files(base)
    parsed: dict[Path, ast.Module | None] = {}
    exports: dict[Path, set[str]] = {}
    issues: list[dict[str, Any]] = []

    for path in files:
        try:
            source = path.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(source, filename=str(path))
        except SyntaxError as exc:
            issues.append(
                {
                    "kind": "syntax",
                    "file": path.relative_to(base).as_posix(),
                    "line": exc.lineno,
                    "message": exc.msg or "语法错误",
                }
            )
            parsed[path] = None
            continue
        except OSError as exc:
            issues.append(
                {
                    "kind": "read_error",
                    "file": path.relative_to(base).as_posix(),
                    "line": None,
                    "message": str(exc),
                }
            )
            parsed[path] = None
            continue
        parsed[path] = tree
        exports[path] = _python_exports(tree)

    for path, parsed_tree in parsed.items():
        if parsed_tree is None:
            continue
        for node in ast.walk(parsed_tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            if node.level or not node.module or node.module == "__future__":
                continue
            target = next(
                (item for item in _module_candidates(base, path, node.module) if item.is_file()),
                None,
            )
            if target is None or parsed.get(target) is None:
                continue
            available = exports.get(target) or set()
            for alias in node.names:
                if alias.name == "*" or alias.name in available:
                    continue
                issues.append(
                    {
                        "kind": "missing_name",
                        "file": path.relative_to(base).as_posix(),
                        "line": node.lineno,
                        "message": (
                            f"from {node.module} import {alias.name}，但 "
                            f"{target.relative_to(base).as_posix()} 未定义；"
                            f"可用：{', '.join(sorted(available)[:12]) or '（无）'}"
                        ),
                    }
                )

    return {
        "ok": not issues,
        "files_checked": len(files),
        "issues": issues[:MAX_CHECK_ISSUES],
        "truncated": len(issues) > MAX_CHECK_ISSUES or len(files) >= MAX_CHECK_FILES,
    }


async def check_project(args: dict[str, Any]) -> dict[str, Any]:
    """对 workspace 内的 Python 项目做只读静态检查。"""
    raw = str(args.get("path") or ".").strip() or "."
    base, _scope = _read_path(raw)
    if base.is_file():
        base = base.parent
    if not base.is_dir():
        raise ValueError(f"目录不存在：{raw}")
    result = _check_python_project(base)
    return {
        "path": _scope_path(base),
        "workspace_path": _display_workspace_path(base),
        "files_checked": result["files_checked"],
        "ok": result["ok"],
        "issues": result["issues"],
        "truncated": result["truncated"],
    }


def _read_path(raw: str) -> tuple[Path, str]:
    """读取优先当前 run 输出，再回退到全局 workspace（上传/历史文件）。"""
    active = _RUN_WORKSPACE_ROOT.get()
    if active is None:
        return _safe_path_under(_global_workspace_root(), raw), "workspace"
    local = _safe_path_under(active, raw or ".")
    if local.exists():
        return local, "run"
    fallback = _safe_path_under(_global_workspace_root(), raw or ".")
    if fallback.exists():
        return fallback, "workspace"
    return local, "run"


async def read_file(args: dict[str, Any]) -> dict[str, Any]:
    path, scope = _read_path(str(args.get("path") or ""))
    if not path.is_file():
        raise ValueError(f"文件不存在：{args.get('path')}")
    return {
        "path": _scope_path(path),
        "workspace_path": _display_workspace_path(path),
        "scope": scope,
        "content": path.read_text(encoding="utf-8", errors="replace")[:MAX_FILE_BYTES],
    }


async def write_file(args: dict[str, Any]) -> dict[str, Any]:
    raw = str(args.get("path") or "").strip()
    if not raw:
        raise ValueError("write_file 需要 path；空参数不会写入任何文件")
    path = _safe_workspace_path(raw)
    if path == _workspace_root() or path.is_dir():
        raise ValueError(f"write_file 的 path 必须是文件，不能是目录：{raw}")
    content = str(args.get("content") or "")
    created = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    payload: dict[str, Any] = {
        "path": _scope_path(path),
        "workspace_path": _display_workspace_path(path),
        "created": created,
        "bytes": len(content.encode("utf-8")),
    }
    # 写 Python 文件时立刻做一次同目录静态检查，让模型下一轮直接看到
    # 「入口导入了不存在的函数」这类多文件不一致，而不是等最终答复才暴露。
    if path.suffix == ".py":
        payload["static_check"] = _check_python_project(path.parent)
    return payload


async def create_dir(args: dict[str, Any]) -> dict[str, Any]:
    path = _safe_workspace_path(str(args.get("path") or ""))
    root = _workspace_root()
    if path == root:
        raise ValueError("create_dir 需要 path，不能是 workspace 根目录")
    if path.exists() and not path.is_dir():
        raise ValueError(f"同名路径已是文件：{args.get('path')}")
    created = not path.exists()
    path.mkdir(parents=True, exist_ok=True)
    return {
        "path": _scope_path(path),
        "workspace_path": _display_workspace_path(path),
        "created": created,
        "empty": not any(path.iterdir()),
    }


async def list_files(args: dict[str, Any]) -> dict[str, Any]:
    raw = str(args.get("path") or ".")
    active = _RUN_WORKSPACE_ROOT.get()
    dirs: list[Path] = []
    if active is not None:
        local = _safe_path_under(active, raw)
        if local.is_dir():
            dirs.append(local)
    global_dir = _safe_path_under(_global_workspace_root(), raw)
    if global_dir.is_dir() and global_dir not in dirs:
        dirs.append(global_dir)
    if not dirs:
        raise ValueError(f"目录不存在：{args.get('path')}")
    names = sorted(
        {
            item.name + ("/" if item.is_dir() else "")
            for path in dirs
            for item in path.iterdir()
        }
    )
    return {
        "path": raw,
        "workspace_path": _display_workspace_path(dirs[0]),
        "scope": (
            "run+workspace"
            if len(dirs) > 1
            else (
                "run"
                if active is not None and dirs[0] is not global_dir
                else "workspace"
            )
        ),
        "items": names[:500],
    }


async def run_command(args: dict[str, Any]) -> dict[str, Any]:
    command = str(args.get("command") or "").strip()
    if not command:
        raise ValueError("run_command 需要 command")
    argv = shlex.split(command, posix=os.name != "nt")
    if not argv:
        raise ValueError("command 为空")
    allowed = {
        item.strip()
        for item in os.environ.get(
            "WORKSPACE_COMMANDS", "python,python3,pytest,git,ls,cat,echo"
        ).split(",")
        if item.strip()
    }
    name = os.path.basename(argv[0])
    if name not in allowed:
        raise ValueError(f"命令不在 WORKSPACE_COMMANDS：{name}")
    cwd_path = _workspace_root()
    cwd_path.mkdir(parents=True, exist_ok=True)
    cwd: str | Path | None = str(cwd_path)
    sandbox = os.environ.get("WORKSPACE_COMMAND_SANDBOX", "").strip().lower()
    if sandbox == "docker":
        root = _global_workspace_root()
        try:
            relative = cwd_path.resolve().relative_to(root)
        except ValueError as exc:
            raise ValueError(f"命令目录逃逸 workspace：{cwd_path}") from exc
        container_cwd = (
            "/workspace"
            if relative.as_posix() == "."
            else f"/workspace/{relative.as_posix()}"
        )
        image = (
            os.environ.get("WORKSPACE_DOCKER_IMAGE", "python:3.11-slim").strip()
            or "python:3.11-slim"
        )
        argv = [
            "docker", "run", "--rm",
            "--network", "none",
            "--memory", "512m",
            "--cpus", "1",
            "--pids-limit", "128",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "-v", f"{root}:/workspace",
            "-w", container_cwd,
            image,
            *argv,
        ]
        cwd = None
        env = None
    else:
        keep = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT"}
        env = {key: value for key, value in os.environ.items() if key in keep}
    process = await asyncio.create_subprocess_exec(
        *argv, cwd=cwd, env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=60)
    except TimeoutError as exc:
        process.kill()
        await process.wait()
        raise ValueError("命令超时（60s）") from exc
    return {
        "command": command,
        "exit_code": int(process.returncode or 0),
        "stdout": stdout.decode("utf-8", errors="replace")[:MAX_COMMAND_OUTPUT],
        "stderr": stderr.decode("utf-8", errors="replace")[:MAX_COMMAND_OUTPUT],
    }


def build_builtin_tools() -> ToolRegistry:
    """输出：内置工具表（echo + 安全计算器）。"""
    registry = ToolRegistry()
    registry.register(
        RegisteredTool(
            name="echo",
            impl=echo,
            title="回显",
            description="原样返回输入参数，用于联调与最小闭环。",
            arg_hints={"query": "要回显的任意字符串"},
            input_schema={
                "type": "object",
                "properties": {"query": {"type": "string", "description": "要回显的文本"}},
                "required": ["query"],
            },
            output_schema={
                "type": "object",
                "properties": {"echoed": {"type": "object"}},
            },
            timeout_s=10,
        )
    )
    registry.register(
        RegisteredTool(
            name="calc",
            impl=calc,
            title="安全计算器",
            description="只做纯算术表达式求值；AST 白名单，不执行任意代码。",
            arg_hints={
                "expression": "纯算术表达式，例如 (2 + 3) * 4；只支持 + - * / // %",
            },
            input_schema={
                "type": "object",
                "properties": {
                    "expression": {
                        "type": "string",
                        "description": "纯算术表达式，例如 (2 + 3) * 4",
                    }
                },
                "required": ["expression"],
            },
            output_schema={
                "type": "object",
                "properties": {
                    "expression": {"type": "string"},
                    "value": {"type": "number"},
                },
            },
            timeout_s=5,
        )
    )
    registry.register(
        RegisteredTool(
            name="docs_search",
            impl=docs_search,
            title="文档检索",
            description="只读检索 DOCS_DIR 下的 .md/.txt/.json，返回标题、片段与匹配分数。",
            arg_hints={"query": "要检索的关键词或问题", "limit": "返回条数，默认 3"},
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索词"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 5},
                },
                "required": ["query"],
            },
            output_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "results": {"type": "array"},
                    "scanned": {"type": "integer"},
                    "truncated": {"type": "boolean"},
                },
            },
            timeout_s=10,
        )
    )
    if os.environ.get("HTTP_TOOL_ENABLED", "").strip().lower() in {"1", "true", "yes"}:
        registry.register(
            RegisteredTool(
                name="http_request",
                impl=http_request,
                title="HTTP 请求",
                description=(
                    "受限 HTTP GET/POST；host 必须在 HTTP_TOOL_ALLOWED_HOSTS 白名单里，"
                    "模型不能覆盖 Authorization/Cookie。"
                ),
                side_effect=True,
                idempotent=False,
                arg_hints={
                    "url": "完整 http(s) URL，host 必须在白名单内",
                    "method": "GET 或 POST",
                    "headers": "可选请求头对象；敏感头会被忽略",
                    "json": "POST 的 JSON 请求体",
                },
                input_schema={
                    "type": "object",
                    "properties": {
                        "url": {"type": "string"},
                        "method": {"enum": ["GET", "POST"]},
                        "headers": {"type": "object"},
                        "json": {"type": ["object", "array"]},
                        "timeout_s": {"type": "integer", "minimum": 1, "maximum": 30},
                    },
                    "required": ["url"],
                },
                output_schema={
                    "type": "object",
                    "properties": {
                        "status": {"type": "integer"},
                        "content_type": {"type": "string"},
                        "text": {"type": "string"},
                        "json": {},
                    },
                },
                timeout_s=30,
                methods=("GET", "POST"),
                network=_http_allowed_hosts(),
                health_check="/health",
            )
        )
    registry.register(
        RegisteredTool(
            name="read_file",
            impl=read_file,
            title="读文件",
            description="读取 workspace 内的文本文件",
            arg_hints={"path": "相对 workspace 的路径"},
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
            timeout_s=10,
        )
    )
    registry.register(
        RegisteredTool(
            name="write_file",
            impl=write_file,
            title="写文件",
            description="写入 workspace 内的文本文件",
            side_effect=True,
            idempotent=True,
            arg_hints={"path": "相对路径", "content": "完整文件内容"},
            input_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
            timeout_s=10,
        )
    )
    registry.register(
        RegisteredTool(
            name="create_dir",
            impl=create_dir,
            title="建目录",
            description="创建 workspace 内的目录，可一次创建多层；目录可以留空",
            side_effect=True,
            idempotent=True,
            arg_hints={"path": "相对 workspace 的目录路径，例如 demo/sub1"},
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
            timeout_s=10,
        )
    )
    registry.register(
        RegisteredTool(
            name="list_files",
            impl=list_files,
            title="列文件",
            description="列出 workspace 目录",
            arg_hints={"path": "相对目录，默认 ."},
            input_schema={"type": "object", "properties": {"path": {"type": "string"}}},
            timeout_s=10,
        )
    )
    registry.register(
        RegisteredTool(
            name="check_project",
            impl=check_project,
            title="静态检查 Python 项目",
            description="只读检查 Python 语法和同项目 from ... import 的名称；不执行代码",
            arg_hints={"path": "项目目录，默认 ."},
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string", "description": "项目目录，默认 ."}},
            },
            timeout_s=10,
        )
    )
    registry.register(
        RegisteredTool(
            name="run_command",
            impl=run_command,
            title="运行命令",
            description="在 workspace 内运行 allowlist 命令（python/pytest/git/ls/cat/echo）",
            side_effect=True,
            idempotent=False,
            arg_hints={"command": "命令字符串，例如 pytest -q"},
            input_schema={
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
            timeout_s=60,
        )
    )
    return registry
