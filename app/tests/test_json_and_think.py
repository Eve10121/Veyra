from __future__ import annotations

import httpx

from agent_core.llm import DeepSeekClient

from tests.support_agent import AgentHarness, FakeLLM


class SpyLLM(FakeLLM):
    """记录每次调用带的 thinking / json_mode。"""

    def __init__(self, *replies):
        super().__init__(*replies)
        self.knobs: list[dict] = []

    async def chat(self, messages, **kwargs):
        self.knobs.append(dict(kwargs))
        return await super().chat(messages, **kwargs)

    async def chat_raw(self, messages, **kwargs):
        self.knobs.append(dict(kwargs))
        return await super().chat_raw(messages, **kwargs)


def build_harness(make_settings, llm, **overrides):
    overrides.setdefault("time_aware", False)
    settings = make_settings(rate_limit_seconds=0, **overrides)
    return AgentHarness(settings, llm)


# —— JSON 输出 ——


def test_payload_can_request_json_mode(make_settings):
    settings = make_settings(model="deepseek-flash")
    client = DeepSeekClient(settings)
    body = client._payload(
        [{"role": "user", "content": "x"}],
        temperature=None,
        max_tokens=None,
        json_mode=True,
    )
    assert body["response_format"] == {"type": "json_object"}


def test_payload_can_override_thinking(make_settings):
    settings = make_settings(thinking="disabled", model="deepseek-flash")
    client = DeepSeekClient(settings)
    body = client._payload(
        [{"role": "user", "content": "x"}],
        temperature=None,
        max_tokens=None,
        thinking="enabled",
    )
    assert body["thinking"] == {"type": "enabled"}


def test_payload_defaults_to_settings_thinking(make_settings):
    settings = make_settings(thinking="disabled", model="deepseek-flash")
    client = DeepSeekClient(settings)
    body = client._payload(
        [{"role": "user", "content": "x"}], temperature=None, max_tokens=None
    )
    assert body["thinking"] == {"type": "disabled"}


# —— 余额 ——


async def test_balance_parses_cny(make_settings):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "is_available": True,
                "balance_infos": [
                    {
                        "currency": "CNY",
                        "total_balance": "12.30",
                        "granted_balance": "2.30",
                        "topped_up_balance": "10.00",
                    }
                ],
            },
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    settings = make_settings(api_key="sk-test")
    client = DeepSeekClient(settings, client=http)
    data = await client.balance()
    await http.aclose()
    assert data["balance_infos"][0]["total_balance"] == "12.30"


# —— 思考模式开关 ——


async def test_think_word_enables_for_one_message_only(make_settings):
    llm = SpyLLM("嗯", "好")
    harness = build_harness(make_settings, llm)

    await harness.send("这题帮我认真想想")
    assert llm.knobs[0].get("thinking") == "enabled"

    await harness.send("那算了")
    assert llm.knobs[-1].get("thinking") is None


async def test_think_flag_keeps_it_enabled(make_settings):
    llm = SpyLLM("好", "好")
    harness = build_harness(make_settings, llm)

    await harness.send("随便聊聊", think=True)
    assert llm.knobs[-1].get("thinking") == "enabled"


async def test_think_flag_off_turns_it_back(make_settings):
    llm = SpyLLM("好", "好")
    harness = build_harness(make_settings, llm)

    await harness.send("随便聊聊", think=True)
    assert llm.knobs[-1].get("thinking") == "enabled"

    await harness.send("随便聊聊", think=False)
    assert llm.knobs[-1].get("thinking") is None


async def test_think_default_enabled_does_not_override(make_settings):
    llm = SpyLLM("好")
    harness = build_harness(make_settings, llm, thinking="enabled")

    await harness.send("这题帮我认真想想", think=True)
    assert llm.knobs[-1].get("thinking") is None
