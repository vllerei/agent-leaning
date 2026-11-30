"""backfill 脚本测试（Q6 D72 / Z10）。

脚本在 `backend/scripts/`（非包），因此用 importlib 按路径加载；
覆盖三种行：已有文件、可从 blob 回填、blob 也缺失。
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
import threading
from pathlib import Path
from types import ModuleType

import pytest

from app.compiler.document import dump_document
from app.core.config import Settings
from app.storage.repositories.graphs import graph_file_path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "backfill_graph_files.py"


def load_script() -> ModuleType:
    """输出：按文件路径加载的脚本模块；异常：文件缺失时 ``FileNotFoundError``。"""
    assert SCRIPT.exists(), f"缺少脚本 {SCRIPT}"
    spec = importlib.util.spec_from_file_location("backfill_graph_files", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    __import__("sys").modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def seed_rows(connection: sqlite3.Connection, settings: Settings, registry: object) -> None:
    """写三行图：一个文件已存在、一个只有 blob、一个两头都缺。"""
    from app.generators.template import instantiate
    from app.storage.repositories.graphs import save_graph

    with_file = instantiate("linear", graph_id="keep-file", label="甲")
    save_graph(
        connection,
        threading.Lock(),
        doc=with_file,
        graphs_dir=settings.graphs_dir,
        registry=registry,  # type: ignore[arg-type]
    )

    only_blob = instantiate("linear", graph_id="from-blob", label="乙")
    text = dump_document(only_blob)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    settings.blobs_dir.mkdir(parents=True, exist_ok=True)
    (settings.blobs_dir / f"{digest}.json").write_text(text, encoding="utf-8")
    with connection:
        connection.execute(
            "INSERT INTO graphs (graph_id, revision, label, config_hash, content_hash, packs,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("from-blob", 1, "乙", "cfg", digest, "[]", "t", "t"),
        )

    with connection:
        connection.execute(
            "INSERT INTO graphs (graph_id, revision, label, config_hash, content_hash, packs,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("lost-both", 1, "丙", "cfg", "0" * 64, "[]", "t", "t"),
        )
    connection.commit()


@pytest.fixture
def env(tmp_path: Path) -> tuple[Settings, sqlite3.Connection, object]:
    from app.parts.registry import Registry
    from app.storage.db import connect
    from app.storage.migrate import migrate

    settings = Settings(data_dir=tmp_path / "data", db_path=tmp_path / "data" / "index.sqlite")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    connection = connect(settings.db_path)
    migrate(
        connection,
        db_path=settings.db_path,
        blobs_dir=settings.blobs_dir,
        backups_dir=settings.backups_dir,
    )
    registry = Registry()
    registry.load_builtins()
    return settings, connection, registry


def test_apply_plan_backfills_from_blob_and_reports_missing(env: tuple) -> None:
    settings, connection, registry = env
    seed_rows(connection, settings, registry)
    script = load_script()

    actions = {item.graph_id: item.action for item in script.plan(connection, settings)}
    assert actions == {
        "keep-file": "already",
        "from-blob": "backfill",
        "lost-both": "missing",
    }

    counts = script.apply_plan(connection, settings)
    assert counts == {"already": 1, "backfilled": 1, "missing": 1}

    target = graph_file_path(settings.graphs_dir, "from-blob", 1)
    assert target.exists()
    assert json.loads(target.read_text(encoding="utf-8"))["label"] == "乙"
    assert not graph_file_path(settings.graphs_dir, "lost-both", 1).exists()

    assert script.main([], settings=settings, connection=connection) == 1, "仍有缺项时返回 1"
    connection.close()


def test_dry_run_writes_nothing(env: tuple) -> None:
    settings, connection, registry = env
    seed_rows(connection, settings, registry)
    script = load_script()

    counts = script.apply_plan(connection, settings, dry_run=True)
    assert counts["backfilled"] == 1
    assert not graph_file_path(settings.graphs_dir, "from-blob", 1).exists()
    connection.close()


def test_backfilled_file_can_be_read_and_run(env: tuple) -> None:
    """回填后的图能被 O1 真相源路径直接读出来（旧行不再 404）。"""
    settings, connection, registry = env
    seed_rows(connection, settings, registry)
    script = load_script()
    script.apply_plan(connection, settings)
    connection.close()

    from app.storage.repositories.graphs import read_graph_document

    document = read_graph_document(settings.graphs_dir, "from-blob", 1)
    assert document.graph_id == "from-blob"
    assert document.nodes and document.state.channels
