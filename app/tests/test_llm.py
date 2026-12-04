from __future__ import annotations

import httpx

from agent_core.llm import DeepSeekClient, LLMError
from tests.support import raises

MESSAGES = [{"role": "user", "content": "你好"}]


def make_client(handler, **overrides) -> tuple[DeepSeekClient, list[float]]:
    delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)

    settings = overrides.pop("settings", None)
    if settings is None:
        from agent_core.config import Settings

        settings = Settings(api_key="sk-test", **overrides)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = DeepSeekClient(settings, client=http, sleep=fake_sleep)
    return client, delays


def ok_response(content: str = "你好呀") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        },
    )


async def test_chat_success():
    client, _ = make_client(lambda request: ok_response("答案是 2"))
    assert await client.chat(MESSAGES) == "答案是 2"
    await client.aclose()


async def test_request_payload_is_openai_compatible():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return ok_response()

    client, _ = make_client(handler, model="deepseek-chat")
    await client.chat(MESSAGES, max_tokens=64)
    await client.aclose()

    assert seen["url"] == "https://api.deepseek.com/chat/completions"
    assert seen["auth"] == "Bearer sk-test"
    assert seen["body"]["model"] == "deepseek-chat"
    assert seen["body"]["max_tokens"] == 64
    assert seen["body"]["stream"] is False
    assert seen["body"]["messages"] == MESSAGES


async def test_401_is_not_retried():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(401, json={"error": "bad key"})

    client, delays = make_client(handler)
    with raises(LLMError) as info:
        await client.chat(MESSAGES)
    await client.aclose()

    assert "API Key" in str(info.value)
    assert len(calls) == 1
    assert delays == []


async def test_402_balance_message():
    client, _ = make_client(lambda request: httpx.Response(402, json={}))
    with raises(LLMError) as info:
        await client.chat(MESSAGES)
    await client.aclose()
    assert "余额" in str(info.value)


async def test_429_retries_then_succeeds():
    responses = [httpx.Response(429, json={}), ok_response("第二次成功")]

    def handler(request: httpx.Request) -> httpx.Response:
        return responses.pop(0)

    client, delays = make_client(handler)
    assert await client.chat(MESSAGES) == "第二次成功"
    await client.aclose()
    assert len(delays) == 1


async def test_500_exhausts_retries():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(503, json={})

    client, _ = make_client(handler, max_retries=3)
    with raises(LLMError) as info:
        await client.chat(MESSAGES)
    await client.aclose()
    assert len(calls) == 3
    assert "暂时不可用" in str(info.value)


async def test_network_error_is_friendly():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    client, delays = make_client(handler, max_retries=2)
    with raises(LLMError) as info:
        await client.chat(MESSAGES)
    await client.aclose()
    assert "网络" in str(info.value)
    assert len(delays) == 1


async def test_empty_content_raises():
    client, _ = make_client(lambda request: ok_response("   "), max_retries=1)
    with raises(LLMError) as info:
        await client.chat(MESSAGES)
    await client.aclose()
    assert info.value.kind == "empty_content"


async def test_no_choices_raises():
    client, _ = make_client(
        lambda request: httpx.Response(200, json={"choices": []}), max_retries=1
    )
    with raises(LLMError):
        await client.chat(MESSAGES)
    await client.aclose()


async def test_empty_messages_rejected():
    client, _ = make_client(lambda request: ok_response())
    with raises(LLMError):
        await client.chat([])
    await client.aclose()


async def test_model_override():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen.update(json.loads(request.content))
        return ok_response()

    client, _ = make_client(handler, model="deepseek-chat", vision_model="deepseek-flash")
    await client.chat(MESSAGES, model="deepseek-flash")
    await client.aclose()
    assert seen["model"] == "deepseek-flash"


async def test_thinking_omitted_for_legacy_model():
    """deepseek-chat 不认识 thinking 参数，传了可能报错。"""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen.update(json.loads(request.content))
        return ok_response()

    client, _ = make_client(handler, model="deepseek-chat", thinking="disabled")
    await client.chat(MESSAGES)
    await client.aclose()
    assert "thinking" not in seen


async def test_thinking_sent_for_flash():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen.update(json.loads(request.content))
        return ok_response()

    client, _ = make_client(handler, model="deepseek-flash", thinking="disabled")
    await client.chat(MESSAGES)
    await client.aclose()
    assert seen["thinking"] == {"type": "disabled"}


async def test_provider_override():
    """可以把一个客户端指向别家供应商（豆包/通义），协议都是 OpenAI 兼容。"""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen.update(json.loads(request.content))
        return ok_response("图里是一只猫")

    settings = make_client_settings()
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = DeepSeekClient(
        settings,
        client=http,
        base_url="https://ark.example.com/api/v3",
        api_key="sk-ark",
        model="Doubao-Seed-2.1-turbo",
    )
    reply = await client.chat(MESSAGES)
    await client.aclose()

    assert reply == "图里是一只猫"
    assert seen["url"] == "https://ark.example.com/api/v3/chat/completions"
    assert seen["auth"] == "Bearer sk-ark"
    assert seen["model"] == "Doubao-Seed-2.1-turbo"
    assert "thinking" not in seen  # 别家模型不认识这个参数


def make_client_settings():
    from agent_core.config import Settings

    return Settings(api_key="sk-main")


async def test_thinking_disabled_is_sent():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen.update(json.loads(request.content))
        return ok_response()

    client, _ = make_client(handler, thinking="disabled", model="deepseek-flash")
    await client.chat(MESSAGES)
    await client.aclose()
    assert seen["thinking"] == {"type": "disabled"}


async def test_thinking_auto_omits_field():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen.update(json.loads(request.content))
        return ok_response()

    client, _ = make_client(handler, thinking="auto")
    await client.chat(MESSAGES)
    await client.aclose()
    assert "thinking" not in seen


async def test_reasoning_ate_all_tokens():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"role": "assistant", "content": "", "reasoning_content": "想了很久"},
                    }
                ]
            },
        )

    client, _ = make_client(handler, max_retries=1)
    with raises(LLMError) as info:
        await client.chat(MESSAGES)
    await client.aclose()
    assert info.value.kind == "reasoning_ate_tokens"
    assert "THINKING" in str(info.value)


async def test_error_message_uses_actual_provider_name():
    client, _ = make_client(
        lambda request: httpx.Response(503, json={"error": {"message": "overloaded"}}),
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        max_retries=1,
    )
    with raises(LLMError) as info:
        await client.chat(MESSAGES)
    await client.aclose()
    msg = str(info.value)
    assert "Gemini" in msg
    assert "503" in msg
    assert "DeepSeek" not in msg


async def test_error_message_falls_back_for_custom_provider():
    client, _ = make_client(
        lambda request: httpx.Response(401, json={}),
        base_url="https://relay.example.com/v1",
        max_retries=1,
    )
    with raises(LLMError) as info:
        await client.chat(MESSAGES)
    await client.aclose()
    msg = str(info.value)
    assert "模型服务" in msg
    assert "DeepSeek" not in msg
