"""SSE 断线续传：EventBus 序号/环形缓冲、since 续传与 turn-state 快照。"""

from __future__ import annotations

import asyncio
import http.client
import json
import threading
import time
from urllib.parse import quote

from services.event_bus import EventBus
from tests.test_http_routes import _json, _live_server, _req


def test_event_bus_sequence_replay_overflow_and_restart():
    bus = EventBus()
    ch = bus.listen()
    try:
        bus.emit({"type": "delta", "text": "a"})
        bus.emit({"type": "delta", "text": "b"})
        bus.emit({"type": "reply", "text": "ab"})
        assert bus.latest_seq() == 3
        assert ch.get_nowait()["_seq"] == 1
        assert ch.get_nowait()["_seq"] == 2
        assert ch.get_nowait()["_seq"] == 3

        events, overflow = bus.replay_since(1)
        assert overflow is False
        assert [ev["_seq"] for ev in events] == [2, 3]
        assert [ev["type"] for ev in events] == ["delta", "reply"]

        events0, overflow0 = bus.replay_since(0)
        assert overflow0 is False and len(events0) == 3

        _events, future = bus.replay_since(99)
        assert future is True
    finally:
        bus.unlisten(ch)

    # 超过 400 条环形缓冲后，太旧的游标要溢出
    small = EventBus(history_limit=3)
    for i in range(5):
        small.emit({"type": "delta", "text": str(i), "_seq": 999})
    assert small.latest_seq() == 5
    _old, overflow = small.replay_since(1)
    assert overflow is True
    events, overflow2 = small.replay_since(2)
    assert overflow2 is False
    assert [ev["_seq"] for ev in events] == [3, 4, 5]


def _sse_frames(port: int, token: str, query: str = "", headers: dict | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    path = f"/api/events?t={quote(token)}" + (f"&{query}" if query else "")
    try:
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        assert resp.status == 200
        hello = resp.fp.readline().decode("utf-8")
        blank = resp.fp.readline().decode("utf-8")
        assert hello.startswith(": hello")
        assert blank in ("\n", "\r\n")
        return conn, resp
    except Exception:
        conn.close()
        raise


def _read_frame(resp) -> tuple[str, dict]:
    frame_id = ""
    data = None
    deadline = time.monotonic() + 5
    while True:
        raw = resp.fp.readline()
        assert raw and time.monotonic() < deadline, "SSE 连接已关闭或仅收到心跳"
        line = raw.decode("utf-8").strip()
        if line.startswith("id:"):
            frame_id = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data = json.loads(line.split(":", 1)[1].strip())
        elif line == "" and data is not None:
            return frame_id, data


def test_http_sse_resume_with_since_and_last_event_id():
    with _live_server() as (port, tok, bridge, _hb):
        bridge.bus.emit({"type": "delta", "text": "1"})
        bridge.bus.emit({"type": "delta", "text": "2"})
        bridge.bus.emit({"type": "reply", "text": "12"})

        conn, resp = _sse_frames(port, tok, query="since=1")
        try:
            frame_id, data = _read_frame(resp)
            assert frame_id == "2" and data["type"] == "delta" and data["_seq"] == 2
            frame_id2, data2 = _read_frame(resp)
            assert frame_id2 == "3" and data2["type"] == "reply" and data2["_seq"] == 3
            # 实时事件继续接着发
            bridge.bus.emit({"type": "status", "state": "idle"})
            frame_id3, data3 = _read_frame(resp)
            assert frame_id3 == "4" and data3["type"] == "status"
        finally:
            conn.close()

        # Last-Event-ID 请求头续传，且与 ?since= 取较大值
        conn2, resp2 = _sse_frames(
            port, tok, query="since=1", headers={"Last-Event-ID": "2"}
        )
        try:
            frame_id, data = _read_frame(resp2)
            assert frame_id == "3" and data["_seq"] == 3
        finally:
            conn2.close()


def test_http_sse_overflow_emits_resync_required():
    with _live_server() as (port, tok, bridge, _hb):
        for i in range(405):
            bridge.bus.emit({"type": "delta", "text": str(i)})
        conn, resp = _sse_frames(port, tok, query="since=1")
        try:
            _frame_id, data = _read_frame(resp)
            assert _frame_id == "" and data["type"] == "resync_required"
        finally:
            conn.close()


def test_http_sse_restart_accepts_live_events_after_resync():
    with _live_server() as (port, tok, bridge, _hb):
        conn, resp = _sse_frames(port, tok, query="since=400")
        try:
            assert _read_frame(resp)[1]["type"] == "resync_required"
            bridge.bus.emit({"type": "reply", "text": "重启后的第一条回复"})
            frame_id, data = _read_frame(resp)
            assert frame_id == "1" and data["type"] == "reply"
        finally:
            conn.close()


def test_http_turn_state_route():
    with _live_server() as (port, tok, bridge, _hb):
        h = {"X-Auth-Token": tok}
        status, _headers, body = _req(port, "GET", "/api/turn-state", headers=h)
        assert status == 200
        data = _json(body)
        assert data["busy"] is False and data["stream_text"] == ""
        assert "latest_seq" in data

        def fake_state():
            return {
                "turn_id": "chat-abc",
                "active_key": "web:main",
                "busy": True,
                "stream_text": "已经说了一半",
                "steps": [{"id": 1, "kind": "think", "status": "running"}],
                "latest_seq": 42,
            }

        bridge.turn_state = fake_state
        status2, _headers2, body2 = _req(port, "GET", "/api/turn-state", headers=h)
        assert status2 == 200
        data2 = _json(body2)
        assert data2["busy"] is True and data2["stream_text"] == "已经说了一半"
        assert data2["latest_seq"] == 42 and data2["active_key"] == "web:main"


def test_bridge_turn_state_snapshot_tracks_stream_and_clears(make_settings):
    from agent_core.engine.context import Reply, Stimulus
    from agent_core.llm import _stream_sink
    from agent_core.session import SessionStore
    from services.chat_bridge import Bridge

    class SlowAgent:
        class _Mem:
            summarizer = None
            prompt_tokens: dict[str, int] = {}

        class _Tools:
            runtimes: list = []

        memory = _Mem()
        tools = _Tools()
        persona = None
        started = threading.Event()

        async def turn(self, stim: Stimulus, channel, conversation):
            sink = _stream_sink.get()
            if sink:
                sink("已经说出的一半")
            self.started.set()
            await asyncio.sleep(30)
            return Reply(text="不会走到这里")

    settings = make_settings()
    bridge = Bridge(settings, SlowAgent(), SessionStore())
    bridge._apply_persona = lambda mode=None, key=None: None
    events = bridge.listen()
    try:
        ok, err = bridge.submit("你好")
        assert ok and not err
        assert SlowAgent.started.wait(3.0)
        snap = bridge.turn_state()
        assert snap["busy"] is True
        assert snap["turn_id"]
        assert snap["active_key"] == bridge.active_key
        assert snap["stream_text"] == "已经说出的一半"
        assert snap["latest_seq"] >= 1
        assert isinstance(snap["steps"], list)

        assert bridge.cancel()["ok"] is True
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if not bridge.turn_state()["busy"]:
                break
            time.sleep(0.02)
        idle = bridge.turn_state()
        assert idle["busy"] is False
        assert idle["stream_text"] == "" and idle["steps"] == []
    finally:
        bridge.unlisten(events)
        bridge.shutdown(timeout=2.0)
