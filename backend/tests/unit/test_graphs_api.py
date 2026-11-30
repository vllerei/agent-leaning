"""图 CRUD 端点与文件真相源测试（Q5 §11.2 Y2/Y4/Y5/Y6/Y7 + Q4 X6/X7 沿用）。"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.contracts.api import UpdateGraphRequest, ValidateGraphRequest, ValidateResult
from app.contracts.graph_document import CORE_CHANNEL_SPECS
from app.core.config import Settings
from app.generators.template import instantiate
from app.storage.repositories.graphs import (
    GraphConflictError,
    graph_file_path,
    save_graph,
    write_graph_file,
)

REACT_ID_RE = re.compile(r"^react-[0-9a-f]{8}$")


def _blob_names(settings: Settings) -> set[str]:
    """输出：当前 blob 目录文件名集合（用于断言 graph 存储不碰 blob，Q5 O1）。"""
    directory = settings.blobs_dir
    if not directory.exists():
        return set()
    return {path.name for path in directory.glob("*.json")}


def _post(client: TestClient, body: dict[str, object]) -> tuple[int, dict[str, object]]:
    response = client.post("/api/graphs", json=body)
    return response.status_code, response.json()


def test_create_writes_graph_file_not_blob(client: TestClient, settings: Settings) -> None:
    """Y2：`data/graphs/<id>/1.json` 是真相，含 ui.layout；blob 目录不新增文件。"""
    blobs_before = _blob_names(settings)
    status, body = _post(client, {"template": "react"})
    assert status == 200
    assert REACT_ID_RE.match(str(body["graph_id"])), body
    assert set(body) == {"graph_id", "revision", "label", "config_hash", "updated_at"}

    graph_id = str(body["graph_id"])
    path = graph_file_path(settings.graphs_dir, graph_id, 1)
    assert path.exists()
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["ui"]["layout"], "graph 文件必须含 ui.layout（Q5 R3）"
    assert raw["graph_id"] == graph_id
    assert _blob_names(settings) == blobs_before, "graph 存储不再写 blob（O1）"

    response = client.get(f"/api/graphs/{graph_id}")
    assert response.status_code == 200
    detail = response.json()
    assert set(detail) == {
        "document",
        "revision",
        "latest_revision",
        "config_hash",
        "state_schema_hash",
        "document_hash",
        "updated_at",
    }
    assert detail["document"]["edges"] == raw["edges"]


def test_two_creations_get_unique_ids(client: TestClient) -> None:
    first = _post(client, {"template": "react"})[1]["graph_id"]
    second = _post(client, {"template": "react"})[1]["graph_id"]
    assert first != second


def test_post_duplicate_graph_id_is_already_exists(client: TestClient) -> None:
    """Y6：409 `ALREADY_EXISTS`，与 PUT 的 `REVISION_CONFLICT` 不同码。"""
    assert _post(client, {"template": "blank", "graph_id": "dup-id"})[0] == 200
    status, body = _post(client, {"template": "blank", "graph_id": "dup-id"})
    assert status == 409
    assert body["error"]["code"] == "ALREADY_EXISTS"
    assert "hint" in body["error"]["details"]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"template": "nope"}, 404),
        ({"template": "blank", "graph_id": "Bad Id"}, 422),
        ({"template": "blank", "label": ""}, 422),
        ({}, 422),
    ],
)
def test_post_error_mapping(client: TestClient, body: dict[str, object], expected: int) -> None:
    assert _post(client, body)[0] == expected


def test_core_channel_specs_are_the_l0_reference() -> None:
    assert set(CORE_CHANNEL_SPECS) == {"messages", "task", "thread_id", "status", "warnings"}


def test_put_bumps_revision_and_keeps_label(client: TestClient, settings: Settings) -> None:
    """Y5：base_revision 匹配 → 200 revision+1；label 取 document.label（D61）。"""
    created = _post(client, {"template": "blank", "graph_id": "put-basic"})[1]
    document = client.get("/api/graphs/put-basic").json()["document"]
    assert created["revision"] == 1
    document["label"] = "改名后的图"
    document["nodes"][0]["title"] = "终态"

    response = client.put(
        "/api/graphs/put-basic",
        json={"document": document, "base_revision": 1},
    )
    assert response.status_code == 200
    summary = response.json()
    assert summary["revision"] == 2
    assert summary["label"] == "改名后的图"

    second = client.get("/api/graphs/put-basic").json()
    assert second["revision"] == 2 == second["latest_revision"]
    assert second["document"]["nodes"][0]["title"] == "终态"
    assert graph_file_path(settings.graphs_dir, "put-basic", 2).exists()
    assert graph_file_path(settings.graphs_dir, "put-basic", 1).exists()
    assert second["document"]["revision"] == 2, "服务端覆写 revision（D61）"


def test_put_revision_conflict_carries_current_revision(client: TestClient) -> None:
    """Y5 / D62：stale base_revision → 409 REVISION_CONFLICT + details.current_revision。"""
    _post(client, {"template": "blank", "graph_id": "put-conflict"})
    document = client.get("/api/graphs/put-conflict").json()["document"]
    client.put("/api/graphs/put-conflict", json={"document": document, "base_revision": 1})

    stale = client.put(
        "/api/graphs/put-conflict",
        json={"document": document, "base_revision": 1},
    )
    assert stale.status_code == 409
    error = stale.json()["error"]
    assert error["code"] == "REVISION_CONFLICT"
    assert error["details"]["current_revision"] == 2
    assert "基于最新重试" in error["details"]["hint"]


def test_put_rejects_graph_id_mismatch_and_missing_graph(client: TestClient) -> None:
    document = instantiate("blank", graph_id="other-id", label="甲").model_dump(mode="json")

    mismatch = client.put(
        "/api/graphs/put-conflict",
        json={"document": document, "base_revision": 1},
    )
    assert mismatch.status_code == 422
    assert "不一致" in mismatch.json()["error"]["message"]
    UpdateGraphRequest.model_validate({"document": document, "base_revision": 1})

    missing = client.put(
        "/api/graphs/never-created",
        json={
            "document": {**document, "graph_id": "never-created"},
            "base_revision": 1,
        },
    )
    assert missing.status_code == 404
    assert client.put(
        "/api/graphs/put-conflict",
        json={"document": {**document, "graph_id": "put-conflict"}, "base_revision": 0},
    ).status_code == 422


def test_validate_missing_core_channel_does_not_block_put(client: TestClient) -> None:
    """Y7：L0 报缺核心通道，但 PUT 仍成功（草稿自由，Q1 §10.4）。"""
    _post(client, {"template": "blank", "graph_id": "draft-1"})
    payload = client.get("/api/graphs/draft-1").json()["document"]
    del payload["state"]["channels"]["warnings"]

    validated = client.post(
        "/api/graphs/validate", json={"document": payload, "level": "full"}
    )
    assert validated.status_code == 200
    result = ValidateResult.model_validate(validated.json())
    assert result.ok is False
    missing = [item for item in result.errors if item.code == "STATE_CORE_CHANNEL_MISSING"]
    assert missing and missing[0].field == "state.channels.warnings"
    # Q9 L3：删掉 warnings 通道后，terminal 的可选输入也报"取默认"warning（不再是空列表）
    assert all(item.level == "warning" for item in result.warnings)

    saved = client.put(
        "/api/graphs/draft-1",
        json={"document": payload, "base_revision": 1},
    )
    assert saved.status_code == 200
    assert saved.json()["revision"] == 2

    with pytest.raises(ValueError):
        ValidateGraphRequest.model_validate({"document": payload, "level": "deep"})


def test_validate_rejects_structurally_invalid_document(client: TestClient) -> None:
    document = instantiate("linear", graph_id="bad-shape", label="甲").model_dump(mode="json")
    document["python_module"] = "os"
    response = client.post("/api/graphs/validate", json={"document": document})
    assert response.status_code == 422, "结构不合法属请求体校验（Q1 §12.4）"


def test_get_and_list_after_put(client: TestClient) -> None:
    _post(client, {"template": "linear", "graph_id": "list-x", "label": "甲图"})
    _post(client, {"template": "react", "graph_id": "list-y", "label": "乙图"})
    document = client.get("/api/graphs/list-x").json()["document"]
    client.put("/api/graphs/list-x", json={"document": document, "base_revision": 1})

    detail = client.get("/api/graphs/list-x?revision=1").json()
    assert detail["revision"] == 1 and detail["latest_revision"] == 2
    assert client.get("/api/graphs/list-x?revision=9").status_code == 404

    body = client.get("/api/graphs").json()
    assert body["total"] == 2
    assert {item["graph_id"] for item in body["graphs"]} == {"list-x", "list-y"}
    assert body["graphs"][0]["graph_id"] == "list-x", "list-x 刚被 PUT，updated_at 最新"
    assert client.get("/api/graphs?limit=0").status_code == 422


def test_missing_graph_file_is_404(client: TestClient, settings: Settings) -> None:
    _post(client, {"template": "linear", "graph_id": "file-gone"})
    path = graph_file_path(settings.graphs_dir, "file-gone", 1)
    path.unlink()
    response = client.get("/api/graphs/file-gone")
    assert response.status_code == 404
    assert "graph 文件缺失" in response.json()["error"]["message"]


def test_conflict_compensates_newly_written_file(tmp_path: Path, registry: object) -> None:
    """Y4：文件是本次新建但事务失败 → 删除该文件，索引不重复。"""
    from app.storage.db import connect
    from app.storage.migrate import migrate

    data_dir = tmp_path / "data"
    graphs_dir = data_dir / "graphs"
    graphs_dir.mkdir(parents=True)
    connection = connect(data_dir / "index.sqlite")
    migrate(
        connection,
        db_path=data_dir / "index.sqlite",
        blobs_dir=data_dir / "blobs",
        backups_dir=data_dir / "backups",
    )
    lock = threading.Lock()
    doc = instantiate("react", graph_id="comp-file", label="甲")

    save_graph(
        connection,
        lock,
        doc=doc,
        graphs_dir=graphs_dir,
        registry=registry,  # type: ignore[arg-type]
    )
    assert graph_file_path(graphs_dir, "comp-file", 1).exists()

    # 模拟旁路：文件被外部删除，索引仍在 → 重写文件（created=True）后事务必然冲突
    graph_file_path(graphs_dir, "comp-file", 1).unlink()
    with pytest.raises(GraphConflictError):
        save_graph(
            connection,
            lock,
            doc=doc,
            graphs_dir=graphs_dir,
            registry=registry,  # type: ignore[arg-type]
        )
    assert not graph_file_path(graphs_dir, "comp-file", 1).exists(), "新建文件必须被补偿删除"
    assert connection.execute("SELECT COUNT(*) AS n FROM graphs").fetchone()["n"] == 1
    assert (
        connection.execute("SELECT COUNT(*) AS n FROM blob_refs").fetchone()["n"] == 0
    ), "graph 不写 blob_refs（O1）"
    connection.close()


def test_write_graph_file_is_content_addressed(tmp_path: Path) -> None:
    doc = instantiate("linear", graph_id="hash-only", label="甲")
    first_path, created_first, digest_first = write_graph_file(tmp_path, doc)
    second_path, created_second, digest_second = write_graph_file(tmp_path, doc)
    assert created_first and not created_second
    assert first_path == second_path
    assert digest_first == digest_second and len(digest_first) == 64


def test_migration_005_renames_column_on_existing_db(tmp_path: Path) -> None:
    """Y3：001→005 升级后 `content_hash` 存在且 graph 类 blob_refs 被清空。"""
    from app.storage.db import connect
    from app.storage.migrate import _statements, current_version, migrate, migration_files

    db_path = tmp_path / "index.sqlite"
    connection = connect(db_path)
    for script in migration_files()[:4]:
        for statement in _statements(script.read_text(encoding="utf-8")):
            connection.execute(statement)
    connection.execute("PRAGMA user_version = 4")
    connection.execute(
        "INSERT INTO graphs (graph_id, revision, label, config_hash, blob_hash, created_at,"
        " updated_at) VALUES ('legacy', 1, '旧图', 'cfg', 'deadbeef',"
        " '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')"
    )
    with connection:
        connection.execute(
            "INSERT INTO blob_refs (hash, owner_kind, owner_id) VALUES (?,?,?)",
            ("deadbeef", "graph", "legacy@1"),
        )
    connection.commit()

    assert (
        migrate(
            connection,
            db_path=db_path,
            blobs_dir=tmp_path / "blobs",
            backups_dir=tmp_path / "backups",
        )
        == 9
    )
    assert current_version(connection) == 9
    columns = {row[1] for row in connection.execute("PRAGMA table_info(graphs)")}
    assert "content_hash" in columns and "blob_hash" not in columns
    assert connection.execute("SELECT COUNT(*) AS n FROM blob_refs").fetchone()["n"] == 0
    row = connection.execute("SELECT content_hash FROM graphs WHERE graph_id='legacy'").fetchone()
    assert row["content_hash"] == "deadbeef"
    connection.close()


def test_delete_graph_removes_versions_and_files(client: TestClient, settings: Settings) -> None:
    """删除工作流：图文件、版本索引和列表项都消失，后续读取 404。"""
    created = client.post("/api/graphs", json={"template": "linear", "graph_id": "delete-me"})
    assert created.status_code == 200, created.text
    graph_dir = settings.graphs_dir / "delete-me"
    assert graph_dir.is_dir()
    info = client.get("/api/graphs/delete-me/delete-info")
    assert info.status_code == 200, info.text
    assert info.json()["versions"] >= 1
    assert info.json()["runs"] == 0
    assert info.json()["references"] == []

    deleted = client.delete("/api/graphs/delete-me")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["status"] == "deleted"
    assert not graph_dir.exists()
    assert client.get("/api/graphs/delete-me").status_code == 404
    listed = client.get("/api/graphs").json()["graphs"]
    assert all(item["graph_id"] != "delete-me" for item in listed)


def test_delete_graph_refuses_referenced_subgraph(client: TestClient) -> None:
    """父图通过 subagent 引用的子图不能直接删，避免多图工作流被拆断。"""
    assert (
        client.post(
            "/api/graphs", json={"template": "linear", "graph_id": "ref-child"}
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/graphs", json={"template": "blank", "graph_id": "ref-parent"}
        ).status_code
        == 200
    )
    parent = client.get("/api/graphs/ref-parent").json()["document"]
    parent["nodes"].append(
        {
            "id": "child",
            "part": "subagent",
            "version": 1,
            "title": "子 Agent",
            "config": {"graph_id": "ref-child"},
        }
    )
    parent["ui"]["layout"]["child"] = [300, 300]
    saved = client.put(
        "/api/graphs/ref-parent",
        json={"document": parent, "base_revision": parent["revision"]},
    )
    assert saved.status_code == 200, saved.text

    info = client.get("/api/graphs/ref-child/delete-info")
    assert info.status_code == 200, info.text
    assert info.json()["references"] == [
        {"graph_id": "ref-parent", "node_id": "child", "kind": "subagent"}
    ]
    blocked = client.delete("/api/graphs/ref-child")
    assert blocked.status_code == 422, blocked.text
    assert client.get("/api/graphs/ref-child").status_code == 200

    # 清理：先删父图，再删子图。
    assert client.delete("/api/graphs/ref-parent").status_code == 200
    assert client.delete("/api/graphs/ref-child").status_code == 200
