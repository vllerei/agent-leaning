"""S10+S11 存储层测试（Q10 §2.1/§3.1：T4 / T5 / T7 的夹具面，真实 curl 见 verify_s10.py）。"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app.contracts.packs import CapabilityPack, ToolDef
from app.core.config import Settings
from app.main import create_app
from app.parts.registry import Registry
from app.runtime.retention import run_retention
from app.runtime.snapshots import compare, identity_for
from app.storage.db import connect
from app.storage.repositories.runs import recover_interrupted


def _run(client: TestClient, graph_id: str, task: str = "甲") -> str:
    created = client.post("/api/graphs", json={"template": "linear", "graph_id": graph_id})
    assert created.status_code == 200, created.text
    response = client.post(
        f"/api/graphs/{graph_id}/run", json={"mode": "mock", "input": {"task": task}}
    )
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    for _ in range(200):
        if client.get(f"/api/runs/{run_id}").json()["status"] != "running":
            break
        import time

        time.sleep(0.02)
    return run_id


def _run_existing(client: TestClient, graph_id: str, task: str = "甲") -> str:
    """在已存在的图上再跑一次（ret-cap 需要 17 条同图运行）。"""
    response = client.post(
        f"/api/graphs/{graph_id}/run", json={"mode": "mock", "input": {"task": task}}
    )
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    import time

    for _ in range(200):
        if client.get(f"/api/runs/{run_id}").json()["status"] != "running":
            break
        time.sleep(0.02)
    return run_id


def test_run_detail_exposes_snapshot_identity(client: TestClient) -> None:
    """GET /runs/{id} 现在给快照身份 + 兼容判定 + 回收标志（Q10 §2.1）。"""
    run_id = _run(client, "snap-detail")
    detail = client.get(f"/api/runs/{run_id}").json()
    assert detail["snapshot_identity"] and len(detail["snapshot_identity"]) == 64
    assert detail["compatible"] is True and detail["incompatible_reason"] is None
    assert detail["trace_deleted"] is False and detail["checkpoint_deleted"] is False
    assert detail["pending_interrupt"] is None  # S12 前恒 None，但不省略键


def test_detail_incompatible_after_graph_edit(client: TestClient) -> None:
    """改图后旧 run 的快照身份与当前图不一致 → 兼容判定为 False（回放仍可用）。"""
    run_id = _run(client, "snap-edit")
    doc = client.get("/api/graphs/snap-edit").json()["document"]
    # 语义改动（reducer 进 state_schema_hash），同时保持 L0–L4 合法
    doc["state"]["channels"]["answer"]["reducer"] = "replace"
    saved = client.put("/api/graphs/snap-edit", json={"document": doc, "base_revision": 1})
    assert saved.status_code == 200, saved.text

    detail = client.get(f"/api/runs/{run_id}").json()
    assert detail["compatible"] is False
    assert "config_hash" in (detail["incompatible_reason"] or "")

    restore = client.post(f"/api/runs/{run_id}/restore").json()
    assert restore["revision"] == 1, "restore 必须给快照当时的 revision"
    assert restore["document"]["label"] == "线性"
    assert restore["compatible"] is False


def test_restore_missing_graph_is_404(client: TestClient) -> None:
    run_id = _run(client, "snap-404")
    assert client.post("/api/runs/run_missing/restore").status_code == 404
    assert client.get(f"/api/runs/{run_id}").status_code == 200


def test_pin_limit_is_per_graph(client: TestClient, settings: Settings) -> None:
    """T4 + S7（D123）：上限是**每张图** 5 条；同图第 6 个 409，另一张图照样能 pin。"""
    same_graph = [_run_existing_setup(client, "pin-graph") for _ in range(settings.pin_limit + 1)]
    codes = [
        client.post(f"/api/runs/{run_id}/pin", json={"pinned": True}).status_code
        for run_id in same_graph
    ]
    assert codes[: settings.pin_limit] == [200] * settings.pin_limit
    assert codes[settings.pin_limit] == 409, codes
    over = client.post(f"/api/runs/{same_graph[-1]}/pin", json={"pinned": True}).json()
    assert over["error"]["code"] == "PIN_LIMIT_EXCEEDED"
    assert "pin-graph" in over["error"]["message"]

    # 另一张图不受这张图的配额影响
    other = _run_existing_setup(client, "pin-other")
    response = client.post(f"/api/runs/{other}/pin", json={"pinned": True})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["pinned_count"] == 1 and body["limit"] == settings.pin_limit

    protected = client.delete(f"/api/runs/{same_graph[0]}")
    assert protected.status_code == 422, protected.text
    assert "pinned" in protected.json()["error"]["message"]

    unpinned = client.post(f"/api/runs/{same_graph[0]}/pin", json={"pinned": False})
    assert unpinned.status_code == 200
    assert unpinned.json()["pinned_count"] == settings.pin_limit - 1
    assert client.delete(f"/api/runs/{same_graph[0]}").status_code == 200
    assert client.get(f"/api/runs/{same_graph[0]}").status_code == 404
    assert not (settings.runs_dir / same_graph[0]).exists()
    assert not (settings.traces_dir / f"{same_graph[0]}.jsonl").exists()


def _run_existing_setup(client: TestClient, graph_id: str) -> str:
    """在指定图上跑一次（图不存在就先建）。"""
    created = client.post("/api/graphs", json={"template": "linear", "graph_id": graph_id})
    assert created.status_code in (200, 409), created.text
    return _run_existing(client, graph_id)


def test_pinned_flag_syncs_into_meta_json(client: TestClient, settings: Settings) -> None:
    run_id = _run(client, "pin-meta")
    client.post(f"/api/runs/{run_id}/pin", json={"pinned": True})
    meta = json.loads((settings.runs_dir / run_id / "meta.json").read_text(encoding="utf-8"))
    assert meta["pinned"] is True
    assert meta["snapshot_identity"] and len(meta["snapshot_identity"]) == 64


def test_retention_two_phases_with_pinned_exemption(
    client: TestClient, settings: Settings
) -> None:
    """T5 夹具面：7 天/15 条走阶段①，30 天走阶段②；pinned 全程豁免。"""
    connection = connect(settings.db_path)
    write_lock = __import__("threading").Lock()

    old_run = _run(client, "ret-old")
    pinned_run = _run(client, "ret-pinned")
    fresh_run = _run(client, "ret-fresh")
    client.post(f"/api/runs/{pinned_run}/pin", json={"pinned": True})

    long_ago = (datetime.now(UTC) - timedelta(days=45)).isoformat()
    with connection:
        for run_id in (old_run, pinned_run):
            connection.execute(
                "UPDATE runs SET created_at = ? WHERE run_id = ?", (long_ago, run_id)
            )

    stats = run_retention(connection, write_lock, settings)
    assert stats.skipped_pinned >= 1, stats
    assert stats.traces_deleted == 1, stats  # 只有到期的 old_run
    assert stats.checkpoints_deleted >= 0

    row = connection.execute(
        "SELECT trace_deleted, checkpoint_deleted FROM runs WHERE run_id = ?", (old_run,)
    ).fetchone()
    assert bool(row["trace_deleted"]) is True
    assert not (settings.traces_dir / f"{old_run}.jsonl").exists()
    assert not (settings.runs_dir / old_run).exists()

    # pinned 与新鲜的运行都完整保留
    kept = connection.execute(
        "SELECT trace_deleted FROM runs WHERE run_id IN (?, ?)", (pinned_run, fresh_run)
    ).fetchall()
    assert [bool(item["trace_deleted"]) for item in kept] == [False, False]
    assert (settings.traces_dir / f"{fresh_run}.jsonl").exists()

    missing = client.get(f"/api/runs/{old_run}/trace")
    assert missing.status_code == 404
    assert "回收" in missing.json()["error"]["message"]


def test_checkpoint_phase_evicts_beyond_limit(client: TestClient, settings: Settings) -> None:
    """阶段①的"每 graph 只留 15 条"：造 17 条同图运行，最旧 2 条被标记。"""
    connection = connect(settings.db_path)
    write_lock = __import__("threading").Lock()
    created = client.post("/api/graphs", json={"template": "linear", "graph_id": "ret-cap"})
    assert created.status_code == 200, created.text
    ids = [_run_existing(client, "ret-cap") for _ in range(17)]
    # created_at 相同会打乱排名，这里显式递增
    base = datetime.now(UTC) - timedelta(hours=2)
    with connection:
        for index, run_id in enumerate(ids):
            connection.execute(
                "UPDATE runs SET created_at = ? WHERE run_id = ?",
                ((base + timedelta(minutes=index)).isoformat(), run_id),
            )
    stats = run_retention(connection, write_lock, settings)
    assert stats.checkpoints_deleted == 2, stats
    flags = connection.execute(
        "SELECT run_id, checkpoint_deleted FROM runs WHERE graph_id = 'ret-cap'"
        " ORDER BY created_at ASC LIMIT 3"
    ).fetchall()
    assert [bool(item["checkpoint_deleted"]) for item in flags] == [True, True, False]
    # 阶段①不删 trace，也不动 meta.json（快照身份要一直说得清）
    assert (settings.traces_dir / f"{ids[0]}.jsonl").exists()
    assert (settings.runs_dir / ids[0] / "meta.json").exists()


def test_blob_gc_removes_unreferenced_files(client: TestClient, settings: Settings) -> None:
    connection = connect(settings.db_path)
    write_lock = __import__("threading").Lock()
    pack = CapabilityPack(
        slug="demo-pack",
        label="示例包",
        tools=[ToolDef(id="echo_tool", schema_ref="s.json", impl_ref="echo")],
    )
    body = pack.model_dump(mode="json")
    response = client.put("/api/packs/demo-pack", json=body)
    assert response.status_code == 200, response.text
    on_disk = list(settings.blobs_dir.glob("*.json"))
    assert on_disk, "包体应落 blob"

    with connection:
        connection.execute("DELETE FROM blob_refs WHERE owner_kind = 'pack'")
    stats = run_retention(connection, write_lock, settings)
    assert stats.blobs_deleted == 1, stats
    assert list(settings.blobs_dir.glob("*.json")) == []
    assert connection.execute("SELECT COUNT(*) AS n FROM blobs").fetchone()["n"] == 0


def test_packs_endpoints_reject_unknown_impl_ref(client: TestClient) -> None:
    """D22：能力包只能引用已注册工具名，写入时就拒。"""
    bad = CapabilityPack(
        slug="bad-pack",
        label="坏包",
        tools=[ToolDef(id="x", schema_ref="s.json", impl_ref="not_registered")],
    ).model_dump(mode="json")
    response = client.put("/api/packs/bad-pack", json=bad)
    assert response.status_code == 422
    assert "not_registered" in response.json()["error"]["message"]

    mismatch = client.put("/api/packs/other-slug", json={**bad, "slug": "bad-pack"})
    assert mismatch.status_code == 422

    good = {"slug": "ok-pack", "label": "好包", "tools": []}
    assert client.put("/api/packs/ok-pack", json=good).status_code == 200
    listed = client.get("/api/packs").json()
    assert [item["slug"] for item in listed["packs"]] == ["ok-pack"]
    assert listed["total"] == 1
    echo = client.get("/api/packs/ok-pack").json()
    assert echo["label"] == "好包"
    assert client.get("/api/packs/missing").status_code == 404


def test_versions_and_diff_endpoints(client: TestClient) -> None:
    _run(client, "ver-diff")
    doc = client.get("/api/graphs/ver-diff").json()["document"]
    doc["label"] = "第二版"
    doc["ui"]["layout"] = {"agent": [999.0, 999.0]}  # 只挪布局：不该进 diff
    del doc["state"]["channels"]["warnings"]
    saved = client.put("/api/graphs/ver-diff", json={"document": doc, "base_revision": 1})
    assert saved.status_code == 200 and saved.json()["revision"] == 2

    versions = client.get("/api/graphs/ver-diff/versions").json()
    assert [item["revision"] for item in versions["versions"]] == [2, 1]
    assert versions["latest_revision"] == 2

    diff = client.get("/api/graphs/ver-diff/diff?from_revision=1&to_revision=2").json()
    assert diff["changed"] is True
    paths = {item["path"] for item in diff["entries"]}
    assert "state.channels[warnings]" in paths
    # Q11 D125：label 属于语义，要出现在 diff 里；布局不属于
    assert "label" in paths
    assert not any(path.startswith("ui.") for path in paths)
    label_entry = next(item for item in diff["entries"] if item["path"] == "label")
    assert label_entry["before"] == "线性" and label_entry["after"] == "第二版"
    removed = next(item for item in diff["entries"] if item["path"] == "state.channels[warnings]")
    assert removed["change"] == "removed"

    same = client.get("/api/graphs/ver-diff/diff?from_revision=2&to_revision=2").json()
    assert same["changed"] is False and same["entries"] == []
    missing = client.get("/api/graphs/ver-diff/diff?from_revision=1&to_revision=9")
    assert missing.status_code == 404


def test_crash_recovery_marks_running_as_interrupted(settings: Settings) -> None:
    """T7 夹具面：重启时残留 running/awaiting_input 一律写 interrupted（Q1 D19）。"""
    connection = connect(settings.db_path)
    write_lock = __import__("threading").Lock()
    with TestClient(create_app(settings, registry=Registry())) as boot:
        created = boot.post("/api/graphs", json={"template": "linear", "graph_id": "crash"})
        assert created.status_code == 200

    # 模拟"进程被 kill 时还有在跑的运行"：直接写两行非终态记录
    from app.contracts.runs import RunRecord
    from app.storage.repositories.runs import insert_run

    now = datetime.now(UTC)
    for index, status in enumerate(("running", "awaiting_input")):
        insert_run(
            connection,
            write_lock,
            RunRecord(
                run_id=f"run_crash{index}",
                graph_id="crash",
                revision=1,
                config_hash="c" * 64,
                state_schema_hash="s" * 64,
                parts_versions={},
                mode="mock",
                scenario_hash="e" * 64,
                trace_hash=None,
                status=status,  # type: ignore[arg-type]
                created_at=now,
                updated_at=now,
            ),
        )

    recovered = recover_interrupted(connection, write_lock, now=now.isoformat())
    assert sorted(recovered) == ["run_crash0", "run_crash1"]
    rows = connection.execute("SELECT run_id, status FROM runs ORDER BY run_id").fetchall()
    assert [row["status"] for row in rows] == ["interrupted", "interrupted"]
    # 再跑一次是幂等的：没有残留就不写任何行
    assert recover_interrupted(connection, write_lock, now=now.isoformat()) == []


def test_compare_and_identity_helpers_refuse_missing_trace_hash(client: TestClient) -> None:
    from app.contracts.runs import RunRecord

    run_id = _run(client, "snap-helper")
    detail = client.get(f"/api/runs/{run_id}").json()
    record = RunRecord.model_validate(
        {
            **{
                key: detail[key]
                for key in (
                    "run_id",
                    "graph_id",
                    "revision",
                    "config_hash",
                    "state_schema_hash",
                    "parts_versions",
                    "mode",
                    "scenario_hash",
                    "created_at",
                    "updated_at",
                )
            },
            "status": "completed",
            "trace_hash": None,
        }
    )
    assert identity_for(record) is None  # D42：没有 trace_hash 就不编造身份
    assert compare(record, None).compatible is False
