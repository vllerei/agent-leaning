"""EventBus 与 trace 单元测试（Q6 §4.4 / Z5-Z7 的机制层证据）。"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path

import pytest

from app.compiler.document import trace_hash
from app.core.clock import FrozenClock, SystemClock, utc_now
from app.runtime.event_bus import EventBus, EventFlowError
from app.runtime.trace import read_dicts, read_events, trace_path

START = utc_now()


def make_bus(tmp_path: Path, *, run_id: str = "run_bus") -> EventBus:
    return EventBus(run_id=run_id, mode="mock", clock=FrozenClock(START), traces_dir=tmp_path)


def test_seq_span_and_ts_are_derived_from_seq(tmp_path: Path) -> None:
    bus = make_bus(tmp_path)
    first = bus.publish("run_start", payload={"mode": "mock"})
    start = bus.publish("node_start", node_id="agent", part_id="model", part_version=1)
    delta = bus.publish("state_delta", node_id="agent", payload={"changes": {}})
    end = bus.publish("node_end", node_id="agent")

    assert [first.seq, start.seq, delta.seq, end.seq] == [1, 2, 3, 4]
    assert first.span_id is None and end.span_id == start.span_id == delta.span_id
    assert start.span_id == "sp_000000000001"
    assert first.ts == START + timedelta(milliseconds=1)
    assert delta.ts == START + timedelta(milliseconds=3)
    assert all(event.mock is True for event in (first, start))


def test_second_node_gets_next_span(tmp_path: Path) -> None:
    bus = make_bus(tmp_path)
    bus.publish("node_start", node_id="agent")
    second = bus.publish("node_start", node_id="tools")
    assert second.span_id == "sp_000000000002"


def test_trace_written_before_broadcast(tmp_path: Path) -> None:
    """Z7 的机制前提：先落 trace 再广播，回放与实时同源。"""
    bus = make_bus(tmp_path)
    path = trace_path(tmp_path, bus.run_id)
    assert path.exists(), "EventBus 构造即创建 trace 文件"

    async def scenario() -> None:
        _token, queue = bus.subscribe()
        published = bus.publish("log", payload={"level": "info", "message": "x"})
        assert len(read_events(path)) == 1, "广播前 trace 已写入该行"
        queued = await queue.get()
        assert queued.seq == published.seq

    asyncio.run(scenario())


def test_events_after_supports_reconnect(tmp_path: Path) -> None:
    bus = make_bus(tmp_path)
    for index in range(1, 6):
        bus.publish("log", payload={"level": "info", "message": f"m{index}"})

    assert [event.seq for event in bus.events_after(0)] == [1, 2, 3, 4, 5]
    assert [event.seq for event in bus.events_after(3)] == [4, 5]
    assert bus.events_after(99) == []
    assert [event.seq for event in bus.trace_events()] == [1, 2, 3, 4, 5]


def test_unknown_event_type_is_rejected(tmp_path: Path) -> None:
    bus = make_bus(tmp_path)
    with pytest.raises(EventFlowError):
        bus.publish("not_an_event")  # type: ignore[arg-type]


def test_close_sends_sentinel_to_subscribers(tmp_path: Path) -> None:
    bus = make_bus(tmp_path)

    async def scenario() -> None:
        token, queue = bus.subscribe()
        bus.publish("log", payload={"level": "info", "message": "x"})
        bus.close()
        assert (await queue.get()).event == "log"
        assert await queue.get() is None
        assert bus.closed
        bus.unsubscribe(token)

    asyncio.run(scenario())


def test_trace_round_trip_and_hash(tmp_path: Path) -> None:
    bus = make_bus(tmp_path)
    bus.publish("run_start", payload={"mode": "mock"})
    bus.publish("node_end", node_id="agent", payload={"duration_ms": None, "outputs": {}})

    path = trace_path(tmp_path, bus.run_id)
    events = read_events(path)
    assert len(events) == 2
    assert read_dicts(path)[1]["payload"]["duration_ms"] is None
    assert bus.trace_hash() == trace_hash(read_dicts(path))


def test_broken_trace_line_is_reported(tmp_path: Path) -> None:
    path = trace_path(tmp_path, "run_broken")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        read_events(path)


def test_clocks(tmp_path: Path) -> None:
    assert SystemClock().now().tzinfo is not None
    frozen = FrozenClock(START)
    before = frozen.now()
    assert frozen.now() == before, "now() 必须无副作用（D25）"
    bus = make_bus(tmp_path, run_id="run_clock")
    assert bus.publish("log", payload={}).ts == START + timedelta(milliseconds=1)
