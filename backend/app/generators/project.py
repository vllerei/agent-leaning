"""把图导出成一个能独立运行的 Python Agent 项目。

和 L1 定义包不同：这里生成的是可以 `pip install -r requirements.txt` 后直接
`python main.py "任务"` 的项目，包含模型循环、工具实现、环境变量模板和 README。
只导出提示词、工具白名单和步数，不导出平台凭据。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.contracts.graph_document import GraphDocument

DEFAULT_PROMPT = (
    "你是通用 Agent。先理解任务；需要外部信息或执行动作时调用工具，"
    "拿到结果后继续判断；完成时给出可交付的最终答复。写文件用相对路径。"
)


@dataclass(frozen=True)
class ProjectOutcome:
    """可运行项目导出结果。"""

    graph_id: str
    revision: int
    path: str
    includes: list[str]


def _prompt(doc: GraphDocument) -> str:
    for node in doc.nodes:
        if node.part not in {"model", "agent"}:
            continue
        config = node.config or {}
        value = config.get("prompt") or config.get("react_prompt")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return DEFAULT_PROMPT


def _tools(doc: GraphDocument) -> list[str]:
    for node in doc.nodes:
        if node.part == "tool_executor":
            values = (node.config or {}).get("tool_allowlist")
            if isinstance(values, list):
                return [str(item) for item in values if str(item).strip()]
    for node in doc.nodes:
        if node.part in {"model", "agent"}:
            values = (node.config or {}).get("tool_allowlist")
            if isinstance(values, list):
                return [str(item) for item in values if str(item).strip()]
    return ["echo"]


def _render_tools() -> str:
    return '''"""工作区工具：独立项目的最小实现。"""
from __future__ import annotations

import ast
import json
import operator
import os
import subprocess
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("WORKSPACE_DIR", Path(__file__).parent / "workspace")).resolve()
ROOT.mkdir(parents=True, exist_ok=True)


def _safe(raw: str) -> Path:
    target = (ROOT / (raw or ".")).resolve()
    if target != ROOT and ROOT not in target.parents:
        raise ValueError(f"路径逃逸 workspace：{raw}")
    return target


def read_file(args: dict[str, Any]) -> dict[str, Any]:
    path = _safe(str(args.get("path") or ""))
    if not path.is_file():
        raise ValueError(f"文件不存在：{args.get('path')}")
    return {"path": path.relative_to(ROOT).as_posix(), "content": path.read_text(encoding="utf-8", errors="replace")[:200000]}


def write_file(args: dict[str, Any]) -> dict[str, Any]:
    path = _safe(str(args.get("path") or ""))
    if not path.name:
        raise ValueError("write_file 需要 path")
    content = str(args.get("content") or "")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return {"path": path.relative_to(ROOT).as_posix(), "bytes": len(content.encode("utf-8"))}


def create_dir(args: dict[str, Any]) -> dict[str, Any]:
    path = _safe(str(args.get("path") or ""))
    if path == ROOT:
        raise ValueError("create_dir 需要 path")
    path.mkdir(parents=True, exist_ok=True)
    return {"path": path.relative_to(ROOT).as_posix(), "created": True}


def list_files(args: dict[str, Any]) -> dict[str, Any]:
    path = _safe(str(args.get("path") or "."))
    if not path.is_dir():
        raise ValueError(f"目录不存在：{args.get('path')}")
    return {"path": path.relative_to(ROOT).as_posix(), "items": sorted(item.name + ("/" if item.is_dir() else "") for item in path.iterdir())}


def echo(args: dict[str, Any]) -> dict[str, Any]:
    return {"echoed": args}


def calc(args: dict[str, Any]) -> dict[str, Any]:
    expression = str(args.get("expression") or "").strip()
    if not expression or len(expression) > 200:
        raise ValueError("calc 需要合法 expression")
    ops = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}
    def walk(node: ast.AST) -> float | int:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in ops:
            return ops[type(node.op)](walk(node.left), walk(node.right))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = walk(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        raise ValueError("calc 只接受数字和四则运算")
    return {"value": walk(ast.parse(expression, mode="eval"))}


def run_command(args: dict[str, Any]) -> dict[str, Any]:
    command = str(args.get("command") or "").strip()
    if not command:
        raise ValueError("run_command 需要 command")
    allowed = {"python", "python3", "pytest", "git", "ls", "cat", "echo"}
    import shlex
    argv = shlex.split(command, posix=os.name != "nt")
    if not argv or os.path.basename(argv[0]) not in allowed:
        raise ValueError("命令不在 allowlist")
    proc = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=60)
    return {"exit_code": proc.returncode, "stdout": proc.stdout[-50000:], "stderr": proc.stderr[-50000:]}


IMPLEMENTATIONS = {
    "read_file": read_file,
    "write_file": write_file,
    "create_dir": create_dir,
    "list_files": list_files,
    "echo": echo,
    "calc": calc,
    "run_command": run_command,
}

SCHEMAS = {
    "read_file": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    "write_file": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]},
    "create_dir": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    "list_files": {"type": "object", "properties": {"path": {"type": "string"}}},
    "echo": {"type": "object", "properties": {"text": {"type": "string"}}},
    "calc": {"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]},
    "run_command": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]},
}


def schemas(enabled: list[str]) -> list[dict[str, Any]]:
    return [
        {"type": "function", "function": {"name": name, "description": f"工具 {name}", "parameters": SCHEMAS[name]}}
        for name in enabled
        if name in SCHEMAS
    ]


def run_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    impl = IMPLEMENTATIONS.get(name)
    if impl is None:
        return {"ok": False, "error": f"这个独立项目没有实现工具：{name}"}
    try:
        return {"ok": True, "result": impl(args)}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
'''


def _render_agent(prompt: str, tools: list[str], max_steps: int) -> str:
    return f'''"""独立 Agent 循环：OpenAI 兼容接口 + 原生 tool calls。"""
from __future__ import annotations

import json
import os

from dotenv import load_dotenv
from openai import OpenAI

from tools import run_tool, schemas

load_dotenv()
SYSTEM_PROMPT = {prompt!r}
TOOL_NAMES = {tools!r}
MAX_STEPS = {max_steps}


def run_agent(task: str) -> str:
    if not os.getenv("LLM_API_KEY"):
        raise RuntimeError("缺少 LLM_API_KEY：复制 .env.example 为 .env，填入模型 key")
    client = OpenAI(
        base_url=os.getenv("LLM_BASE_URL") or None,
        api_key=os.getenv("LLM_API_KEY"),
        timeout=120,
    )
    messages = [
        {{"role": "system", "content": SYSTEM_PROMPT}},
        {{"role": "user", "content": task}},
    ]
    tools = schemas(TOOL_NAMES)
    for step in range(MAX_STEPS):
        response = client.chat.completions.create(
            model=os.getenv("LLM_MODEL") or "deepseek-chat",
            messages=messages,
            tools=tools or None,
            tool_choice="auto" if tools else None,
        )
        message = response.choices[0].message
        if message.tool_calls:
            messages.append(
                {{
                    "role": "assistant",
                    "content": message.content or "",
                    "tool_calls": [
                        {{
                            "id": call.id,
                            "type": "function",
                            "function": {{"name": call.function.name, "arguments": call.function.arguments}},
                        }}
                        for call in message.tool_calls
                    ],
                }}
            )
            for call in message.tool_calls:
                try:
                    args = json.loads(call.function.arguments or "{{}}")
                except json.JSONDecodeError:
                    args = {{}}
                result = run_tool(call.function.name, args)
                messages.append(
                    {{
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps(result, ensure_ascii=False, default=str),
                    }}
                )
            continue
        answer = (message.content or "").strip()
        print(answer)
        return answer
    answer = "达到最大步数，最后没有生成最终答复。"
    print(answer)
    return answer
'''


def _render_readme(doc: GraphDocument, tools: list[str], max_steps: int) -> str:
    return f'''# {doc.label or doc.graph_id}

这是一个从可视化工作台导出的**可独立运行**的 Python Agent 项目。

## 运行

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env   # Windows
# cp .env.example .env   # macOS/Linux
# 编辑 .env，填入 LLM_BASE_URL / LLM_MODEL / LLM_API_KEY
python main.py "创建 demo 文件夹，里面放三个空子文件夹"
```

## 结构

- `main.py`：命令行入口
- `agent.py`：模型循环，使用原生 tool calls
- `tools.py`：工作区文件、计算、命令工具
- `workspace/`：所有读写都限制在这里
- `.env.example`：模型连接模板，不包含真实 key
- `requirements.txt`：依赖

## 当前配置

- 工具：{", ".join(tools) or "无"}
- 最大步数：{max_steps}
- 图：`{doc.graph_id}` v{doc.revision}

`workspace/` 是唯一工作目录；文件工具会拒绝 `..` 和绝对路径逃逸。
'''


def export_runnable_project(
    doc: GraphDocument,
    *,
    out_root: Path,
    app_version: str,
) -> ProjectOutcome:
    """生成独立项目；不写凭据，不依赖工作台运行时。"""
    root = out_root / doc.graph_id
    root.mkdir(parents=True, exist_ok=True)
    prompt = _prompt(doc)
    tools = _tools(doc)
    max_steps = max(1, min(int(doc.limits.max_steps), 24))
    files: dict[str, str] = {
        "main.py": '''from __future__ import annotations

import sys

from agent import run_agent


def main() -> None:
    task = " ".join(sys.argv[1:]).strip()
    if not task:
        task = input("任务：").strip()
    if not task:
        raise SystemExit("没有任务")
    run_agent(task)


if __name__ == "__main__":
    main()
''',
        "agent.py": _render_agent(prompt, tools, max_steps),
        "tools.py": _render_tools(),
        "requirements.txt": "openai>=1.30\\npython-dotenv>=1.0\\n",
        ".env.example": (
            "LLM_BASE_URL=https://api.deepseek.com/v1\\n"
            "LLM_MODEL=deepseek-chat\\n"
            "LLM_API_KEY=\\n"
            "WORKSPACE_DIR=workspace\\n"
        ),
        ".gitignore": ".venv/\\n.env\\n__pycache__/\\nworkspace/*\\n!workspace/.gitkeep\\n",
        "README.md": _render_readme(doc, tools, max_steps),
        "workspace/.gitkeep": "",
    }
    includes: list[str] = []
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        includes.append(relative)
    return ProjectOutcome(
        graph_id=doc.graph_id,
        revision=doc.revision,
        path=str(root),
        includes=includes,
    )
