r"""Jev 决策小模型：端点解析、配置校验、HTTP 判定与 Agent 回退测试。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

import config_overlay
from agent_core.decision import (
    DecisionClient,
    DecisionError,
    JevDecisionClient,
    TurnDecision,
    _TimingTrace,
    decision_client,
    endpoint_for,
    test_payload,
)
from agent_core.engine.agent import Agent
from agent_core.engine.context import Stimulus
from agent_core.session import Conversation
from tests.support import test_tmp_root


def _dir() -> Path:
    base = test_tmp_root() / "decision_api_test"
    base.mkdir(parents=True, exist_ok=True)
    for path in base.glob("*"):
        if path.is_file():
            path.unlink()
    return base


def test_endpoint_for_handles_openrouter_typesafe_and_custom_gateways():
    assert endpoint_for("https://openrouter.ai/api/v1") == "https://openrouter.ai/api/v1/systemone"
    assert endpoint_for("https://openrouter.ai/api/alpha") == "https://openrouter.ai/api/alpha/decisions"
    assert endpoint_for("https://api.typesafe.ai/v1/") == "https://api.typesafe.ai/v1/systemone"
    assert endpoint_for("https://gw.example.com") == "https://gw.example.com/v1/systemone"
    assert (
        endpoint_for("https://gw.example.com/custom/decisions")
        == "https://gw.example.com/custom/decisions"
    )
    assert (
        endpoint_for("https://gw.example.com/custom/systemone")
        == "https://gw.example.com/custom/systemone"
    )


def test_config_overlay_cleans_and_validates_decision_fields():
    values, errors = config_overlay.clean(
        {
            "decision_enabled": "true",
            "decision_base_url": "https://openrouter.ai/api/v1/",
            "decision_model": "typesafe/jev-1.14",
            "decision_threshold": "0.7",
            "decision_timeout": "2.5",
        }
    )
    assert errors == []
    assert values["decision_enabled"] is True
    assert values["decision_base_url"] == "https://openrouter.ai/api/v1"
    assert values["decision_model"] == "typesafe/jev-1.14"
    assert values["decision_threshold"] == 0.7
    assert values["decision_timeout"] == 2.5

    bad_vals, bad_errs = config_overlay.clean(
        {
            "decision_base_url": "ftp://bad",
            "decision_threshold": 0.99,
            "decision_timeout": 99,
        }
    )
    assert len(bad_errs) == 3
    assert "decision_base_url" not in bad_vals
    assert "decision_threshold" not in bad_vals
    assert "decision_timeout" not in bad_vals


def test_decision_key_is_secret_and_masked(make_settings):
    assert "decision_api_key" in config_overlay.SECRET_KEYS
    settings = make_settings(
        decision_enabled=True,
        decision_api_key="sk-or-v1-12345678",
    )
    view = config_overlay.describe(settings, _dir())
    assert view["decision_enabled"] is True
    assert view["has_decision_key"] is True
    assert view["decision_api_key"] == "sk-o…5678"
    assert "sk-or-v1-12345678" not in str(view)


def test_decision_client_factory_rules(make_settings):
    assert decision_client(make_settings(decision_enabled=False, decision_api_key="sk-1")) is None
    assert (
        decision_client(
            make_settings(
                base_url="https://api.deepseek.com/v1",
                api_key="sk-chat",
                decision_enabled=True,
                decision_base_url="https://openrouter.ai/api/v1",
                decision_api_key="",
            )
        )
        is None
    )
    reused = decision_client(
        make_settings(
            base_url="https://openrouter.ai/api/v1/",
            api_key="sk-or-shared",
            decision_enabled=True,
            decision_base_url="https://openrouter.ai/api/v1",
            decision_api_key="",
        )
    )
    assert reused is not None
    assert reused.api_key == "sk-or-shared"
    assert reused.endpoint == "https://openrouter.ai/api/v1/systemone"


def test_jev_client_decide_turn_parses_noul_scores():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "model": "typesafe/jev-1.14",
                "answers": {
                    "needs_thinking": {"type": "noul", "noul": 0.82},
                    "wants_search": {"type": "noul", "noul": 0.91},
                    "wants_power": {"type": "noul", "noul": 0.05},
                    "wants_action": {"type": "noul", "noul": 0.12},
                },
            },
        )

    client = JevDecisionClient(
        base_url="https://openrouter.ai/api/v1",
        api_key="sk-or-test",
        model="typesafe/jev-1.14",
        threshold=0.65,
        transport=httpx.MockTransport(handler),
    )
    result = asyncio.run(client.decide_turn("帮我分析下今天国际金价走势"))
    assert captured["url"] == "https://openrouter.ai/api/v1/systemone"
    assert captured["auth"] == "Bearer sk-or-test"
    assert captured["body"]["model"] == "typesafe/jev-1.14"
    assert result is not None
    assert result.needs_thinking is True
    assert result.wants_search is True
    assert result.wants_power is False
    assert result.wants_action is False
    assert result.scores["wants_search"] == 0.91


def test_jev_client_returns_none_on_http_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="gateway unavailable")

    client = JevDecisionClient(
        base_url="https://openrouter.ai/api/v1",
        api_key="sk-or-test",
        transport=httpx.MockTransport(handler),
    )
    assert asyncio.run(client.decide_turn("你好")) is None


class _DummyLLM:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def chat(self, messages, **kwargs) -> str:
        self.calls.append({"method": "chat", "kwargs": kwargs})
        return "ok"

    async def chat_raw(self, messages, **kwargs) -> dict:
        self.calls.append({"method": "chat_raw", "kwargs": kwargs})
        return {"content": "ok"}


class _DummyChannel:
    async def send_image(self, png: bytes, *, max_width: int = 800) -> bool:
        return True


def test_agent_turn_uses_jev_decision_and_falls_back_on_error(make_settings):
    settings = make_settings(thinking="disabled", strip_markdown=False)

    class _StubDecision:
        async def decide_turn(self, text: str, *, recent_context: str = ""):
            return TurnDecision(
                needs_thinking=True,
                wants_search=False,
                wants_power=False,
                wants_action=False,
                scores={"needs_thinking": 0.9},
            )

    llm = _DummyLLM()
    agent = Agent(settings, llm, decision_llm=_StubDecision())
    convo = Conversation("web:test")
    asyncio.run(agent.turn(Stimulus(session_key="web:test", text="写个红黑树"), _DummyChannel(), convo))
    assert llm.calls[-1]["kwargs"]["thinking"] == "enabled"

    class _FailingDecision:
        async def decide_turn(self, text: str, *, recent_context: str = ""):
            raise RuntimeError("boom")

    llm2 = _DummyLLM()
    agent2 = Agent(settings, llm2, decision_llm=_FailingDecision())
    convo2 = Conversation("web:test2")
    asyncio.run(
        agent2.turn(Stimulus(session_key="web:test2", text="认真想想这个问题"), _DummyChannel(), convo2)
    )
    # 决策器异常时自动回退到关键词规则（THINK_WORDS 命中「认真想想」）
    assert llm2.calls[-1]["kwargs"]["thinking"] == "enabled"


def test_decision_test_payload_returns_scores_and_latency(make_settings):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "answers": {
                    "needs_thinking": {"type": "noul", "noul": 0.78},
                    "wants_search": {"type": "noul", "noul": 0.92},
                    "wants_power": {"type": "noul", "noul": 0.02},
                    "wants_action": {"type": "noul", "noul": 0.08},
                }
            },
        )

    settings = make_settings(decision_api_key="sk-saved")
    res = test_payload(
        settings,
        {
            "decision_base_url": "https://openrouter.ai/api/v1",
            "decision_model": "typesafe/jev-1.14",
            "decision_threshold": 0.65,
        },
        transport=httpx.MockTransport(handler),
    )
    assert res["ok"] is True
    assert res["scores"]["wants_search"] == 0.92
    assert res["decision"]["wants_search"] is True
    assert "连接正常" in res["message"]
    assert "搜索 0.92" in res["message"]


def test_decision_test_payload_rejects_missing_key_and_http_error(make_settings):
    settings = make_settings(base_url="https://api.deepseek.com/v1", api_key="sk-chat", decision_api_key="")
    missing = test_payload(settings, {"decision_base_url": "https://openrouter.ai/api/v1"})
    assert missing["ok"] is False
    assert "API Key" in missing["message"]

    def bad_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="invalid key")

    failed = test_payload(
        settings,
        {
            "decision_base_url": "https://openrouter.ai/api/v1",
            "decision_api_key": "sk-bad",
        },
        transport=httpx.MockTransport(bad_handler),
    )
    assert failed["ok"] is False
    assert "HTTP 401" in failed["message"]


def test_jev_client_builds_real_proxy_kwargs_without_transport():
    client = JevDecisionClient(
        base_url="https://anyaigc.ai/v1",
        api_key="sk-test",
        proxy_mode="direct",
        proxy_url="",
    )
    kwargs = client._client_kwargs()
    assert kwargs["trust_env"] is False
    assert kwargs["timeout"] == client.timeout
    assert "proxy" not in kwargs

    custom = JevDecisionClient(
        base_url="https://anyaigc.ai/v1",
        api_key="sk-test",
        proxy_mode="custom",
        proxy_url="http://127.0.0.1:7897",
    )
    custom_kwargs = custom._client_kwargs()
    assert custom_kwargs["proxy"] == "http://127.0.0.1:7897"


def test_jev_client_reuses_persistent_async_client():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "answers": {
                    "needs_thinking": {"type": "noul", "noul": 0.1},
                    "wants_search": {"type": "noul", "noul": 0.1},
                    "wants_power": {"type": "noul", "noul": 0.1},
                    "wants_action": {"type": "noul", "noul": 0.1},
                }
            },
        )

    client = JevDecisionClient(
        base_url="https://anyaigc.ai/v1",
        api_key="sk-test",
        transport=httpx.MockTransport(handler),
    )

    async def _run():
        await client.decide_turn("第一句")
        first = client._client
        assert first is not None and not first.is_closed
        await client.decide_turn("第二句")
        assert client._client is first
        await client.aclose()
        assert client._client is None and first.is_closed

    asyncio.run(_run())


def test_timing_trace_splits_connect_and_reused():
    cold = _TimingTrace()
    cold("connection.connect_tcp.started", {})
    cold("connection.connect_tcp.complete", {})
    cold("http11.send_request_headers.started", {})
    connect_ms, server_ms, reused = cold.summary(0.0, 1.0)
    assert reused is False
    assert connect_ms >= 0 and server_ms >= 0

    warm = _TimingTrace()
    warm("http11.send_request_headers.started", {})
    connect_ms2, server_ms2, reused2 = warm.summary(0.0, 1.0)
    assert reused2 is True
    assert connect_ms2 == 0 and server_ms2 >= 0


def test_decision_client_choice_parses_dict_and_list_probabilities():
    def dict_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        assert isinstance(body["state"], dict)
        assert body["questions"]["action"]["type"] == "choice"
        return httpx.Response(
            200,
            json={
                "model": "jev-1.14.0",
                "answers": {
                    "action": {
                        "type": "choice",
                        "choice": "a2",
                        "confidence": 0.86,
                        "probabilities": {"a0": 0.08, "a1": 0.05, "a2": 0.86, "end": 0.01},
                    }
                },
            },
        )

    c1 = DecisionClient(
        base_url="https://api.typesafe.ai/v1/systemone",
        api_key="sk-test",
        transport=httpx.MockTransport(dict_handler),
    )
    r1 = asyncio.run(
        c1.choice({"hp": "58/80"}, "Pick best move", {"a0": "Bash", "a1": "Strike", "a2": "Defend", "end": "End"})
    )
    assert r1.value == "a2"
    assert r1.confidence == 0.86
    assert r1.probabilities["a2"] == 0.86

    def list_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "answers": {
                    "action": {
                        "type": "choice",
                        "choice": "a0",
                        "confidence": 0.72,
                        "probabilities": [
                            {"value": "a0", "probability": 0.72},
                            {"value": "a1", "probability": 0.28},
                        ],
                    }
                }
            },
        )

    c2 = DecisionClient(
        base_url="https://openrouter.ai/api/v1",
        api_key="sk-test",
        transport=httpx.MockTransport(list_handler),
    )
    r2 = asyncio.run(c2.choice("combat state", "Pick", {"a0": "Attack", "a1": "Block"}))
    assert r2.value == "a0"
    assert r2.probabilities["a0"] == 0.72


def test_decision_client_noul_returns_result():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"answers": {"answer": {"type": "noul", "noul": 0.91}}},
        )

    client = DecisionClient(
        base_url="https://api.typesafe.ai/v1/systemone",
        api_key="sk-test",
        transport=httpx.MockTransport(handler),
    )
    res = asyncio.run(client.noul("need web search?", "Does this need search?"))
    assert res.value == 0.91
    assert res.confidence == 0.91
    assert res.probabilities["yes"] == 0.91


def test_decision_client_score_returns_result():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "answers": {
                    "rating": {
                        "type": "score",
                        "score": 2.45,
                        "confidence": 0.88,
                        "probabilities": {"low": 0.05, "medium": 0.15, "high": 0.80},
                    }
                }
            },
        )

    client = DecisionClient(
        base_url="https://api.typesafe.ai/v1/systemone",
        api_key="sk-test",
        transport=httpx.MockTransport(handler),
    )
    res = asyncio.run(
        client.score("risk state", "Rate danger", ["low", "medium", "high"])
    )
    assert res.value == 2.45
    assert res.confidence == 0.88
    assert res.probabilities["high"] == 0.80


def test_decision_client_raises_clear_error_on_timeout_or_missing_key():
    no_key = DecisionClient(base_url="https://api.typesafe.ai/v1/systemone", api_key="")
    try:
        asyncio.run(no_key.noul("hi", "test"))
        raise AssertionError("应抛出 DecisionError")
    except DecisionError as exc:
        assert "API Key" in str(exc)

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    slow = DecisionClient(
        base_url="https://api.typesafe.ai/v1/systemone",
        api_key="sk-test",
        timeout=1.0,
        transport=httpx.MockTransport(timeout_handler),
    )
    try:
        asyncio.run(slow.choice("state", "pick", {"a0": "one"}))
        raise AssertionError("应抛出 DecisionError")
    except DecisionError as exc:
        assert "请求失败" in str(exc)
