from __future__ import annotations

import json

import httpx

from agent_core.android.vision import VisionClient, VisionError
from tests.support import raises

PNG = b"\x89PNG\r\n\x1a\n" + b"x"


def ok_response(text: str = '{"action":"tap","x":1,"y":2}') -> httpx.Response:
    return httpx.Response(
        200, json={"choices": [{"finish_reason": "stop", "message": {"content": text}}]}
    )


def build(handler, **overrides):
    from agent_core.config import Settings

    settings = Settings(api_key="sk-chat", **{"vlm_api_key": "sk-v", **overrides})
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return VisionClient(settings, client=http), http


async def test_payload_disables_thinking_for_deepseek():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return ok_response()

    client, http = build(handler, vlm_model="deepseek-flash")
    await client.decide(system="s", prompt="p", image=PNG)
    await http.aclose()

    assert seen["thinking"] == {"type": "disabled"}
    assert seen["max_tokens"] == 1024


async def test_payload_omits_thinking_for_other_providers():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return ok_response()

    client, http = build(handler, vlm_model="Doubao-Seed-2.1-turbo")
    await client.decide(system="s", prompt="p", image=PNG)
    await http.aclose()

    assert "thinking" not in seen


async def test_payload_shape():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return ok_response()

    client, http = build(handler, vlm_model="deepseek-flash")
    await client.decide(system="sys", prompt="看看屏幕", image=PNG, mime="image/png")
    await http.aclose()

    assert seen["messages"][0] == {"role": "system", "content": "sys"}
    parts = seen["messages"][1]["content"]
    assert parts[0] == {"type": "text", "text": "看看屏幕"}
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")


async def test_reasoning_ate_tokens_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"content": "", "reasoning_content": "想了很久"},
                    }
                ]
            },
        )

    client, http = build(handler, vlm_model="deepseek-flash")
    with raises(VisionError) as info:
        await client.decide(system="s", prompt="p", image=PNG)
    await http.aclose()

    assert info.value.kind == "reasoning_ate_tokens"
    assert "思考" in str(info.value)


async def test_empty_content_without_reasoning():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "   "}}]})

    client, http = build(handler, vlm_model="deepseek-flash")
    with raises(VisionError) as info:
        await client.decide(system="s", prompt="p", image=PNG)
    await http.aclose()

    assert info.value.kind == "empty"
