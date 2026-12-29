"""流式输出（SSE chunk 解析 / 回调注入 / 内部调用屏蔽）与中途取消单元测试。"""

from __future__ import annotations

import asyncio
import json
import queue
import threading
import time

import httpx

from agent_core.engine.agent import Agent
from agent_core.engine.context import Reply, Stimulus
from agent_core.config import Settings
from agent_core.llm import (
    DeepSeekClient,
    LLMError,
    reset_stream_sink,
    set_stream_sink,
)
from agent_core.session import SessionStore
from chat_web import Bridge
from tests.support import raises


def _sse_response(events: list[str], *, status: int = 200) -> httpx.Response:
    body = "".join(f"data: {item}\n\n" for item in events).encode("utf-8")
    return httpx.Response(
        status,
        content=body,
        headers={"content-type": "text/event-stream; charset=utf-8"},
    )


def _client(handler, **overrides) -> tuple[DeepSeekClient, list[float]]:
    delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)

    settings = Settings(api_key="sk-test", **overrides)
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return DeepSeekClient(settings, client=http, sleep=fake_sleep), delays


async def test_llm_stream_content_and_usage():
    seen_body: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_body.update(json.loads(request.content))
        return _sse_response(
            [
                json.dumps({"choices": [{"delta": {"role": "assistant", "content": "你好"}}]}),
                json.dumps({"choices": [{"delta": {"content": "，世界"}}]}),
                json.dumps(
                    {
                        "choices": [{"delta": {}}],
                        "usage": {"prompt_tokens": 11, "completion_tokens": 4, "total_tokens": 15},
                    }
                ),
                "[DONE]",
            ]
        )

    client, _ = _client(handler)
    chunks: list[str] = []
    text = await client.chat([{"role": "user", "content": "hi"}], on_delta=chunks.append)
    await client.aclose()

    assert seen_body["stream"] is True
    assert text == "你好，世界"
    assert chunks == ["你好", "，世界"]
    assert client.last_usage == {"prompt_tokens": 11, "completion_tokens": 4, "total_tokens": 15}


async def test_llm_stream_tool_calls_merged_by_index():
    def handler(request: httpx.Request) -> httpx.Response:
        return _sse_response(
            [
                json.dumps(
                    {
                        "choices": [
                            {
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_1",
                                            "type": "function",
                                            "function": {"name": "get_wea", "arguments": '{"city":'},
                                        }
                                    ]
                                }
                            }
                        ]
                    }
                ),
                json.dumps(
                    {
                        "choices": [
                            {
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "function": {"name": "ther", "arguments": '"北京"}'},
                                        }
                                    ]
                                }
                            }
                        ]
                    }
                ),
                "[DONE]",
            ]
        )

    client, _ = _client(handler)
    chunks: list[str] = []
    token = set_stream_sink(chunks.append)
    try:
        msg = await client.chat_raw([{"role": "user", "content": "北京天气"}])
    finally:
        reset_stream_sink(token)
        await client.aclose()

    assert chunks == []
    assert msg["tool_calls"] == [
        {
            "id": "call_1",
            "type": "function",
            "function": {"name": "get_weather", "arguments": '{"city":"北京"}'},
        }
    ]


async def test_llm_stream_falls_back_when_server_returns_json():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "整包回退内容"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
            },
        )

    client, _ = _client(handler)
    chunks: list[str] = []
    text = await client.chat([{"role": "user", "content": "hi"}], on_delta=chunks.append)
    await client.aclose()

    assert text == "整包回退内容"
    assert chunks == ["整包回退内容"]


async def test_llm_stream_does_not_retry_after_partial_emit():
    calls = 0

    class BrokenStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"choices":[{"delta":{"content":"\xe5\x8d\x8a\xe6\x88\xaa"}}]}\n\n'
            raise httpx.ReadTimeout("stream stalled")

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream; charset=utf-8"},
            stream=BrokenStream(),
        )

    client, delays = _client(handler, max_retries=3)
    chunks: list[str] = []
    with raises(LLMError) as info:
        await client.chat([{"role": "user", "content": "hi"}], on_delta=chunks.append)
    await client.aclose()

    assert calls == 1
    assert delays == []
    assert chunks == ["半截"]
    assert info.value.kind == "timeout"


async def test_describe_images_suspends_stream_sink(make_settings):
    seen_sinks: list = []

    class DummyVision:
        async def chat(self, messages, **kwargs):
            from agent_core.llm import _stream_sink

            seen_sinks.append(_stream_sink.get())
            return "一只橘猫在沙发上"

        async def aclose(self):
            return None

    settings = make_settings(vision_describe=True, vision_model="vision-test-model")
    vision = DummyVision()
    agent = Agent(settings, vision, vision_llm=vision)

    outer_chunks: list[str] = []
    token = set_stream_sink(outer_chunks.append)
    try:
        desc = await agent.describe_images(
            [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}}],
            "看看这是啥",
        )
        from agent_core.llm import _stream_sink

        assert _stream_sink.get() == outer_chunks.append
    finally:
        reset_stream_sink(token)

    assert desc == "一只橘猫在沙发上"
    assert seen_sinks == [None]
    assert outer_chunks == []


def test_bridge_cancel_aborts_running_turn_and_saves_partial(make_settings):
    from agent_core.llm import _stream_sink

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
                sink("[[emotion:ha")
            self.started.set()
            await asyncio.sleep(30)
            return Reply(text="不会走到这里")

    settings = make_settings()
    bridge = Bridge(settings, SlowAgent(), SessionStore())
    bridge._apply_persona = lambda mode=None, key=None: None
    events = bridge.listen()

    try:
        ok, err = bridge.submit("你好", call_id="voice17")
        assert ok and not err
        assert SlowAgent.started.wait(3.0)

        res = bridge.cancel()
        assert res["ok"] is True
        assert res["cancelled"] is True

        # 等 _turn 退出释放 _busy
        deadline = time.monotonic() + 3.0
        while bridge._busy.locked() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not bridge._busy.locked()

        drained: list[dict] = []
        while True:
            try:
                drained.append(events.get_nowait())
            except queue.Empty:
                break

        types = [item.get("type") for item in drained]
        assert "delta" in types
        assert all(item.get("call_id") == "voice17" for item in drained
                   if item.get("type") in {"user", "delta", "cancelled"})
        assert "cancelled" in types
        assert ("status", "idle") in [
            (item.get("type"), item.get("state")) for item in drained
        ]
        cancelled_ev = [item for item in drained if item.get("type") == "cancelled"][-1]
        assert cancelled_ev["text"] == "已经说出的一半"

        conv = bridge.sessions.get(bridge.active_key)
        assert conv.turns[-1]["role"] == "assistant"
        assert conv.turns[-1]["content"] == "已经说出的一半"
    finally:
        bridge.unlisten(events)
        bridge.shutdown(timeout=2.0)


def test_bridge_cancel_when_idle_returns_false(make_settings):
    class IdleAgent:
        class _Mem:
            summarizer = None
            prompt_tokens: dict[str, int] = {}

        class _Tools:
            runtimes: list = []

        memory = _Mem()
        tools = _Tools()
        persona = None

    bridge = Bridge(make_settings(), IdleAgent(), SessionStore())
    try:
        res = bridge.cancel()
        assert res["ok"] is False
        assert res["cancelled"] is False
    finally:
        bridge.shutdown(timeout=2.0)


def test_bridge_regenerate_drops_last_reply_and_resubmits(make_settings):
    class EchoAgent:
        class _Mem:
            summarizer = None
            prompt_tokens: dict[str, int] = {}

            def schedule_summary(self, _conversation):
                pass

        class _Tools:
            runtimes: list = []

        memory = _Mem()
        tools = _Tools()
        llm = None
        persona = None
        prompts: list[str] = []
        done = threading.Event()

        async def turn(self, stim: Stimulus, channel, conversation):
            self.prompts.append(stim.text)
            conversation.add_user(stim.text)
            reply = f"重答:{stim.text}"
            conversation.add_assistant(reply)
            self.done.set()
            return Reply(text=reply)

    store = SessionStore()
    conv = store.get("web:main")
    conv.add_user("第一问")
    conv.add_assistant("第一答")
    conv.add_user("第二问")
    conv.add_assistant("第二答")

    bridge = Bridge(make_settings(), EchoAgent(), store)
    bridge._apply_persona = lambda mode=None, key=None: None
    try:
        ok, err, payload, status = bridge.regenerate()
        assert ok is True and not err and status == 200
        assert payload["text"] == "第二问"
        assert payload["removed"] == 2
        assert len(payload["history"]) == 2
        assert EchoAgent.done.wait(3.0)
        deadline = time.monotonic() + 2.0
        while bridge._busy.locked() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert EchoAgent.prompts == ["第二问"]
        assert [t["content"] for t in conv.turns] == ["第一问", "第一答", "第二问", "重答:第二问"]
        replay, _ = bridge.replay_since(0)
        chat = [event for event in replay if event["type"] in {"user", "reply"}]
        assert [event["at"] for event in chat] == [item["at"] for item in bridge.history()[-2:]]
        assert not any("call_id" in event for event in chat)
        EchoAgent.done.clear()
        assert bridge.submit("下一句", call_id="voice18")[0]
        assert EchoAgent.done.wait(3.0)
        deadline = time.monotonic() + 2.0
        while bridge._busy.locked() and time.monotonic() < deadline:
            time.sleep(0.02)
        replay, _ = bridge.replay_since(0)
        assert [ev["type"] for ev in replay if ev.get("call_id") == "voice18"] == ["user", "reply"]
    finally:
        bridge.shutdown(timeout=2.0)


def test_bridge_regenerate_with_edited_text_preserves_archived_turns(make_settings):
    class EditAgent:
        class _Mem:
            summarizer = None
            prompt_tokens: dict[str, int] = {}

        class _Tools:
            runtimes: list = []

        memory = _Mem()
        tools = _Tools()
        persona = None
        done = threading.Event()

        async def turn(self, stim: Stimulus, channel, conversation):
            conversation.add_user(stim.text)
            conversation.add_assistant("新的回答")
            self.done.set()
            return Reply(text="新的回答")

    store = SessionStore()
    conv = store.get("web:main")
    conv.add_user("归档问")
    conv.add_assistant("归档答")
    conv.mark_archived(list(conv.turns))
    conv.add_user("原始问题")
    conv.add_assistant("旧回答")

    bridge = Bridge(make_settings(), EditAgent(), store)
    bridge._apply_persona = lambda mode=None, key=None: None
    try:
        ok, _err, payload, status = bridge.regenerate("编辑后的新问题")
        assert ok is True and status == 200
        assert payload["text"] == "编辑后的新问题"
        assert EditAgent.done.wait(3.0)
        deadline = time.monotonic() + 2.0
        while bridge._busy.locked() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert [t["content"] for t in conv.turns] == ["归档问", "归档答", "编辑后的新问题", "新的回答"]

        # 若全部非归档对话都被删空，只剩归档轮时不允许越界重试
        conv.remove_turns([2, 3])
        ok_bad, _err_bad, _p_bad, st_bad = bridge.regenerate()
        assert ok_bad is False and st_bad == 400
    finally:
        bridge.shutdown(timeout=2.0)
