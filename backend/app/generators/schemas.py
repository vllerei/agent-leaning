"""schemagen：后端 Pydantic 单一真相源 -> JSON Schema / OpenAPI / 前端类型。

规则来源 Q1 D11、Q2 §2.2/§2.3、Q3 §2.1/§2.2：

- **键可选性由模型流向决定**：`output_only` 全部必填（后端序列化必然输出该键），
  `input` 沿用 Pydantic required（用户提交时允许省略带默认值的字段）。
- 流向表由**根模型自动闭包推导**（Q3-1），同时被两类根引用时取 `input` 并记 warning。
- 键名取 `serialization_alias` / `alias` / 字段名；只有非 JS 标识符才加引号，
  即 `"x-ui"` 加引号；而 `$ref`、`$defs`、`not`、`additionalProperties` 一律不加引号
  （`$` 是合法 JS 标识符字符，Q3 §1.1 纠正 Q2 G3 的例子）。
- `manifest.json` 是生成物清单、流向表与契约计数的**唯一权威来源**（Q3-2）；
  `--check` 除比对文本外还断言 `counts` 与代码实际值一致。
- 映射：`frozenset`/`tuple` -> array、`Literal` -> union、`Optional` -> `| null`、
  `datetime` -> string、`Any` -> unknown、`StrEnum` -> union of values。
- 未登记流向的模型、不支持的注解、未建模的 JSON Schema 关键字：一律 fail loudly。
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import types
import typing
from collections.abc import Sequence
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Literal, get_args, get_origin

from pydantic import BaseModel
from pydantic.fields import FieldInfo

from app.contracts.api import (
    CoverageResult,
    CreateGraphRequest,
    ExportResult,
    GraphDetail,
    GraphDiff,
    GraphList,
    GraphSummary,
    GraphVersionList,
    NodeRunStatus,
    PackList,
    PartsCatalog,
    PartVersions,
    PinRequest,
    PinResult,
    RetentionReport,
    RunDetail,
    RunList,
    RunRequest,
    RunRestore,
    ScenarioList,
    ScenarioRequest,
    ScenarioResult,
    TemplateList,
    UpdateGraphRequest,
    ValidateGraphRequest,
    ValidateResult,
)
from app.contracts.channels import IMPLICIT_PRODUCERS, REACT_STEP_SCHEMA, STANDARD_CHANNELS
from app.contracts.diagnostics import DIAGNOSTIC_CODES, Diagnostic, DiagnosticCode, Severity
from app.contracts.errors import RUN_ERROR_CODES, RunErrorCode
from app.contracts.events import ENVELOPE_FIELDS, EVENT_TYPES, EventType, RunEvent
from app.contracts.graph_document import GraphDocument, ReducerId, StateTypeName
from app.contracts.json_schema import JsonSchema, JsonSchemaType
from app.contracts.limits import PlatformLimits
from app.contracts.mocks import MockScript
from app.contracts.packs import CapabilityPack
from app.contracts.parts import ErrorPolicy, ErrorPolicyName, RetryPolicy, UIProjection
from app.contracts.runs import RunMode, RunRecord, RunStatus
from app.contracts.snapshots import RetentionPolicy, SnapshotMeta
from app.parts.registry import Registry
from app.storage.migrate import migration_files

logger = logging.getLogger("app.generators.schemas")

Flow = Literal["input", "output_only"]

INPUT_ROOTS: tuple[type[BaseModel], ...] = (
    GraphDocument,
    MockScript,
    CapabilityPack,
    CreateGraphRequest,
    # Q5 §9.1：保存与校验的请求体是前端要构造的输入。
    UpdateGraphRequest,
    ValidateGraphRequest,
    # Q6 §4.5：运行请求体（mode / input / scenario_id / mock_script）。
    RunRequest,
    # Q10 §2.1：pin 开关是前端提交的输入体。
    PinRequest,
    # Q15 §1.1 D161：场景配方的提交体（存/取场景，Mock 面板用它复用一份配方）。
    ScenarioRequest,
)
OUTPUT_ROOTS: tuple[type[BaseModel], ...] = (
    RunEvent,
    RunRecord,
    SnapshotMeta,
    RetentionPolicy,
    Diagnostic,
    PartsCatalog,
    PartVersions,
    TemplateList,
    JsonSchema,
    UIProjection,
    ErrorPolicy,
    RetryPolicy,
    # Q4 §2.1：图 CRUD 的对外形状。GraphListItem 由 GraphList 闭包带出。
    GraphSummary,
    GraphDetail,
    GraphList,
    # Q5 §5.1：校验结果（Diagnostic 由闭包带出，流向仍是 output_only）。
    ValidateResult,
    # Q10 §2/§3：运行详情/列表/恢复、pin 结果、回收报告、包目录、版本与差异。
    RunList,
    RunDetail,
    RunRestore,
    PinResult,
    RetentionReport,
    PackList,
    GraphVersionList,
    GraphDiff,
    # Q13 §2.1：L1 定义包导出结果（七类产物的路径与清单）。
    ExportResult,
    # Q14 §1.3：分支覆盖率（F6 只报告，无补跑）。
    CoverageResult,
    # Q15 §1.1 D161：Mock 场景的读取与列表（面板存/取配方的数据源）。
    ScenarioResult,
    ScenarioList,
)

FLOW_OVERRIDES: dict[type[BaseModel], Flow] = {}
"""例外出口：默认空。任何 override 必须带注释说明理由并配测试（Q3 §2.1）。"""

ROOT_MODELS: tuple[type[BaseModel], ...] = INPUT_ROOTS + OUTPUT_ROOTS

UNION_TYPES: dict[str, Any] = {
    "EventType": EventType,
    "RunMode": RunMode,
    "RunStatus": RunStatus,
    "NodeRunStatus": NodeRunStatus,
    "StateTypeName": StateTypeName,
    "ReducerId": ReducerId,
    "Severity": Severity,
    "DiagnosticCode": DiagnosticCode,
    "RunErrorCode": RunErrorCode,
    "ErrorPolicyName": ErrorPolicyName,
    "JsonSchemaType": JsonSchemaType,
}

HEADER = "// 自动生成：backend/app/generators/schemas.py（Q1 D11 / Q2 §2 / Q3 §2）— 请勿手改。\n"

_IDENTIFIER = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")
_CREATE_TABLE = re.compile(r"CREATE TABLE(?:\s+IF\s+NOT\s+EXISTS)?\s+(\w+)", re.IGNORECASE)

ARTIFACTS: tuple[str, ...] = (
    "openapi.json",
    "graph.schema.json",
    "events.schema.json",
    "channels.json",
    "manifest.json",
    "types.generated.ts",
)

GENERATOR_PATH = "app/generators/schemas.py"


class FlowError(RuntimeError):
    """模型未登记流向；新增跨端模型必须由根模型可达或显式列为根（Q3 §2.1）。"""


def _iter_model_annotations(annotation: Any) -> list[Any]:
    """输出：注解内出现的全部 BaseModel 子类；异常：无法判定的注解抛 ``RuntimeError``。

    只遍历容器（`list`/`dict`/`tuple`/`set`/`frozenset`/联合/`Annotated`）；
    标量、`Any`、`Enum`、`Literal` 参数、`Ellipsis`、`ForwardRef` 是不含模型的叶子，跳过。
    """
    found: list[Any] = []
    stack: list[Any] = [annotation]
    while stack:
        current = stack.pop()
        if isinstance(current, type) and issubclass(current, BaseModel):
            found.append(current)
            continue
        if current is Any or current is type(None) or isinstance(current, (str, bytes)):
            continue
        if isinstance(current, type) and (
            issubclass(current, (str, bool, int, float, datetime)) or issubclass(current, Enum)
        ):
            continue
        if current is Ellipsis or isinstance(current, typing.ForwardRef):
            continue
        origin = get_origin(current)
        if origin is None:
            raise RuntimeError(f"流向闭包遇到不支持的注解：{current!r}")
        if origin is typing.Annotated:
            stack.append(get_args(current)[0])
            continue
        if origin is typing.Literal:
            continue
        stack.extend(get_args(current))
    return found


def build_flow_map(
    input_roots: Sequence[type[BaseModel]] = INPUT_ROOTS,
    output_roots: Sequence[type[BaseModel]] = OUTPUT_ROOTS,
) -> dict[type[BaseModel], Flow]:
    """从根模型递归遍历字段注解，推导每个模型的流向（Q3-1）。

    冲突时取 `INPUT`（宽松方向安全）并记 warning；自引用模型不会导致死循环。
    """
    flows: dict[type[BaseModel], Flow] = {}

    def visit(model: type[BaseModel], flow: Flow) -> None:
        if model in flows:
            if flows[model] != flow:
                flows[model] = "input"
                logger.warning(
                    "模型流向冲突，取 input：%s", model.__name__, extra={"event": "flow_conflict"}
                )
            return
        flows[model] = flow
        for field in model.model_fields.values():
            for sub in _iter_model_annotations(field.annotation):
                visit(sub, flow)

    for root in input_roots:
        visit(root, "input")
    for root in output_roots:
        visit(root, "output_only")
    return {**flows, **FLOW_OVERRIDES}


MODEL_FLOW: dict[type[BaseModel], Flow] = build_flow_map()
ANNOTATION_NAMES: dict[Any, str] = {annotation: name for name, annotation in UNION_TYPES.items()}


def flow_of(model: type[BaseModel]) -> Flow:
    """输出：模型流向；异常：闭包不可达且未登记时抛 ``FlowError``。"""
    try:
        return MODEL_FLOW[model]
    except KeyError as exc:
        raise FlowError(
            f"模型 {model.__name__} 不在流向闭包内，请挂到某个根上或显式列为根（Q3 §2.1）"
        ) from exc


def _literal(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return json.dumps(value, ensure_ascii=False)


def _ts_type(
    annotation: Any,
    models: dict[str, type[BaseModel]],
    where: str = "",
    expand: bool = False,
) -> str:
    """把一个 Python 注解映射成 TS 类型；异常：不支持的注解抛 ``RuntimeError``。"""
    if not expand and annotation in ANNOTATION_NAMES:
        return ANNOTATION_NAMES[annotation]
    if annotation is Any:
        return "unknown"
    if annotation is type(None):
        return "null"
    if annotation is str:
        return "string"
    if annotation is bool:
        return "boolean"
    if annotation in (int, float):
        return "number"
    if annotation is datetime:
        return "string"
    origin = get_origin(annotation)
    if origin is typing.Annotated:
        return _ts_type(get_args(annotation)[0], models, where)
    if origin is typing.Literal:
        return " | ".join(_literal(item) for item in get_args(annotation))
    if origin in (typing.Union, getattr(types, "UnionType", typing.Union)):
        return " | ".join(_ts_type(item, models, where) for item in get_args(annotation))
    if origin is tuple:
        args = get_args(annotation)
        if not args:
            return "unknown[]"
        if len(args) == 2 and args[1] is Ellipsis:
            return f"{_ts_type(args[0], models, where)}[]"
        return "[" + ", ".join(_ts_type(item, models, where) for item in args) + "]"
    if origin is list:
        args = get_args(annotation)
        return f"{_ts_type(args[0], models, where)}[]" if args else "unknown[]"
    if origin is dict or annotation is dict:
        args = get_args(annotation)
        if len(args) == 2:
            key, value = args
            if key is not str:
                raise RuntimeError(f"TS 生成器只支持 str 键：{where or annotation!r}")
            return f"Record<string, {_ts_type(value, models, where)}>"
        return "Record<string, unknown>"
    if origin in (frozenset, set):
        args = get_args(annotation)
        return f"{_ts_type(args[0], models, where)}[]" if args else "unknown[]"
    if isinstance(annotation, type):
        if issubclass(annotation, Enum):
            return " | ".join(_literal(member.value) for member in annotation)
        if issubclass(annotation, BaseModel):
            flow_of(annotation)
            models.setdefault(annotation.__name__, annotation)
            return annotation.__name__
    raise RuntimeError(f"TS 生成器不支持的注解：{annotation!r}（字段 {where}）")


def _ts_key(field_name: str, field: FieldInfo) -> str:
    """输出：TS 键名；仅非 JS 标识符（如 `x-ui`）加引号（Q3 §1.1）。"""
    name = field.serialization_alias or field.alias or field_name
    return name if _IDENTIFIER.match(name) else json.dumps(name, ensure_ascii=False)


def build_typescript(roots: Sequence[type[BaseModel]] | None = None) -> str:
    """输出：完整的 `types.generated.ts`；异常：模型无流向或不支持注解时抛错。"""
    selected = list(ROOT_MODELS if roots is None else roots)
    for model in selected:
        flow_of(model)

    models: dict[str, type[BaseModel]] = {model.__name__: model for model in selected}
    emitted: list[str] = []
    done: set[str] = set()
    while True:
        pending = [(name, model) for name, model in models.items() if name not in done]
        if not pending:
            break
        for name, model in pending:
            done.add(name)
            flow = flow_of(model)
            lines = [f"export interface {name} {{"]
            for field_name, field in model.model_fields.items():
                ts = _ts_type(field.annotation, models, f"{name}.{field_name}")
                keep_required = flow == "output_only" or field.is_required()
                lines.append(
                    f"  {_ts_key(field_name, field)}{'' if keep_required else '?'}: {ts};"
                )
            lines.append("}")
            emitted.append("\n".join(lines))

    parts = [HEADER]
    for union_name in sorted(UNION_TYPES):
        parts.append(
            f"export type {union_name} = "
            f"{_ts_type(UNION_TYPES[union_name], {}, union_name, expand=True)};\n"
        )
    parts.extend(f"{block}\n" for block in emitted)
    return "\n".join(parts)


def _output_names() -> frozenset[str]:
    """输出：流向为 output_only 的模型名集合（required 补全的作用对象）。"""
    return frozenset(
        model.__name__ for model, flow in MODEL_FLOW.items() if flow == "output_only"
    )


def _make_all_required(schema: dict[str, Any]) -> None:
    """把 output_only 模型的 `required` 补成全部 properties 键（Q2 §2.3 G4）。"""
    properties = schema.get("properties")
    if isinstance(properties, dict):
        existing = schema.get("required") or []
        schema["required"] = sorted(set(existing) | set(properties))


def _apply_flow_rules(node: Any, names: frozenset[str]) -> None:
    """递归定位以模型名命名的定义并补 `required`；只动 `required`，不动其他字段。"""
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, dict):
                if key in names and "properties" in value:
                    _make_all_required(value)
                _apply_flow_rules(value, names)
            elif isinstance(value, list):
                for item in value:
                    _apply_flow_rules(item, names)
    elif isinstance(node, list):
        for item in node:
            _apply_flow_rules(item, names)


def _document(value: Any) -> str:
    """输出：稳定顺序的 JSON 文本，并按流向补 required。"""
    data = json.loads(json.dumps(value))
    _apply_flow_rules(data, _output_names())
    return json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _channels_document() -> dict[str, Any]:
    """输出：标准通道 + ReAct schema + 编译器隐式生产者（前端 provenance 需要）。"""
    return {
        "standard_channels": {
            name: spec.model_dump(mode="json") for name, spec in STANDARD_CHANNELS.items()
        },
        "react_step_schema": REACT_STEP_SCHEMA,
        "implicit_producers": dict(sorted(IMPLICIT_PRODUCERS.items())),
    }


def contract_counts() -> dict[str, int]:
    """输出：契约计数的**实际值**（manifest 与 --check 共用，Q3-2）。"""
    registry = Registry()
    registry.load_builtins()
    return {
        "envelope_fields": len(ENVELOPE_FIELDS),
        "event_types": len(EVENT_TYPES),
        "diagnostic_codes": len(DIAGNOSTIC_CODES),
        "run_error_codes": len(RUN_ERROR_CODES),
        "reducers": len(registry.list_reducers()),
        "standard_channels": len(STANDARD_CHANNELS),
        "platform_max_edges": PlatformLimits.MAX_EDGES,
    }


def frozen_tables() -> list[str]:
    """输出：从迁移脚本推导的表清单（不手写，Q3 §2.2 权威化纪律）。"""
    names: set[str] = set()
    for path in migration_files():
        sql = path.read_text(encoding="utf-8")
        for match in _CREATE_TABLE.findall(sql):
            if match.endswith("_new") or match.startswith("sqlite_"):
                continue
            names.add(match)
    return sorted(names)


def build_manifest() -> dict[str, Any]:
    """输出：`manifest.json` 内容——生成物清单、流向表与计数（Q3-2）。"""
    flows = {model.__name__: flow for model, flow in MODEL_FLOW.items()}
    return {
        "generator": GENERATOR_PATH,
        "artifacts": list(ARTIFACTS),
        "model_flows": dict(sorted(flows.items())),
        "counts": contract_counts(),
        "frozen_tables": frozen_tables(),
        "migration_version": len(migration_files()),
    }


def verify_counts(manifest: dict[str, Any]) -> list[str]:
    """输出：manifest 计数与代码实际值不一致的项（空列表即一致）。"""
    actual = contract_counts()
    recorded = manifest.get("counts") or {}
    return sorted(name for name, value in actual.items() if recorded.get(name) != value)


def build_documents() -> dict[str, str]:
    """输出：文件名 -> 文本内容；异常：模型无流向或不支持注解时抛错。"""
    from app.main import create_app  # 延迟导入：只有生成 OpenAPI 时才需要 FastAPI

    return {
        "openapi.json": _document(create_app().openapi()),
        "graph.schema.json": _document(GraphDocument.model_json_schema()),
        "events.schema.json": _document(
            {
                "$defs": {"RunEvent": RunEvent.model_json_schema()},
                "event_types": sorted(get_args(EventType)),
            }
        ),
        "channels.json": _document(_channels_document()),
        "manifest.json": _document(build_manifest()),
        "types.generated.ts": build_typescript(),
    }


def repo_root() -> Path:
    """输出：仓库根目录（backend/app/generators/schemas.py 的上三层）。"""
    return Path(__file__).resolve().parents[3]


def targets(root: Path | None = None) -> dict[str, Path]:
    """输出：文档名 -> 落盘路径。"""
    base = root if root is not None else repo_root()
    return {
        "openapi.json": base / "packages/schemas/generated/openapi.json",
        "graph.schema.json": base / "packages/schemas/generated/graph.schema.json",
        "events.schema.json": base / "packages/schemas/generated/events.schema.json",
        "channels.json": base / "packages/schemas/generated/channels.json",
        "manifest.json": base / "packages/schemas/generated/manifest.json",
        "types.generated.ts": base / "frontend/lib/types.generated.ts",
    }


def main(argv: list[str] | None = None) -> int:
    """CLI 入口；输入：`--check` 只校验；输出：进程返回码（1 表示过期或计数漂移）。"""
    parser = argparse.ArgumentParser(description="生成 JSON Schema / OpenAPI / 前端类型与 manifest")
    parser.add_argument("--check", action="store_true", help="只比较生成物与计数，不写文件")
    arguments = parser.parse_args(argv)

    root = repo_root()
    documents = build_documents()

    if arguments.check:
        stale = [
            name
            for name, path in targets(root).items()
            if not path.exists() or path.read_text(encoding="utf-8") != documents[name]
        ]
        if stale:
            print(f"生成物过期：{', '.join(stale)}（请运行 make types）")
            return 1
        drift = verify_counts(json.loads(documents["manifest.json"]))
        if drift:
            print(f"manifest 计数与代码不一致：{', '.join(drift)}")
            return 1
        print("生成物与后端契约一致")
        return 0

    for name, path in targets(root).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(documents[name], encoding="utf-8", newline="\n")
        print(f"wrote {path.relative_to(root)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
