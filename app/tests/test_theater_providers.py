from __future__ import annotations

import json
import shutil
from contextlib import contextmanager

from services import theater, theater_providers
from tests.support import test_tmp_root


@contextmanager
def _isolated(name: str):
    root = test_tmp_root() / name
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    prev = theater.ROOT
    theater.ROOT = root
    try:
        yield root
    finally:
        theater.ROOT = prev


def _fake_stream(lines, captured):
    class FakeResp:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def iter_lines(self):
            for line in lines:
                yield line

    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method, url, headers=None, json=None):
            captured.update(method=method, url=url, headers=dict(headers or {}), json=json)
            return FakeResp()

    return FakeClient


def test_protocol_resolution_keeps_openai_compatible_gateways():
    assert theater_providers.resolve_protocol("https://api.anthropic.com", "", "auto") == "anthropic"
    assert theater_providers.resolve_protocol("https://generativelanguage.googleapis.com", "", "auto") == "gemini"
    assert theater_providers.resolve_protocol("https://generativelanguage.googleapis.com/v1beta/openai", "", "auto") == "openai"
    assert theater_providers.resolve_protocol("https://api.deepseek.com/v1", "gemini", "auto") == "openai"
    assert theater_providers.resolve_protocol("https://api.anthropic.com", "", "openai") == "openai"
    assert theater_providers.resolve_protocol("https://anthropic.com.evil.example/v1", "", "auto") == "openai"
    assert theater_providers.resolve_protocol("https://notanthropic.com/v1", "", "auto") == "openai"
    assert theater_providers.resolve_protocol("https://generativelanguage.googleapis.com.evil.example", "", "auto") == "openai"
    with _isolated("theater_mvu_extra_endpoint"):
        theater.save_config({
            "use_companion_api": False,
            "base_url": "https://api.deepseek.com/v1",
            "model": "main-model",
            "api_key": "sk-main",
            "mvu_api_key": "sk-mvu",
            "mvu_settings": {
                "更新方式": "额外模型解析",
                "额外模型解析配置": {
                    "模型来源": "自定义",
                    "api地址": "https://api.example.com/v1",
                    "接口协议": "openai",
                    "模型名称": "mvu-model",
                },
            },
        })
        custom = theater._resolve_extra_model_endpoint({
            "source": "custom",
            "base_url": "https://api.example.com/v1",
            "model": "mvu-model",
            "api_protocol": "openai",
        })
        assert custom["base_url"] == "https://api.example.com/v1"
        assert custom["api_key"] == "sk-mvu"
        assert custom["model"] == "mvu-model"
        same = theater._resolve_extra_model_endpoint({"source": "same", "model": "alt-model"})
        assert same["api_key"] == "sk-main"
        assert same["model"] == "alt-model"


def test_anthropic_native_stream_tools_thinking_and_request_body():
    lines = [
        "event: message_start",
        'data: {"type":"message_start","message":{"id":"msg_1","usage":{"input_tokens":3}}}',
        'data: {"type":"content_block_start","index":0,"content_block":{"type":"thinking","thinking":""}}',
        'data: {"type":"content_block_delta","index":0,"delta":{"type":"thinking_delta","thinking":"Let me think"}}',
        'data: {"type":"content_block_start","index":1,"content_block":{"type":"text","text":""}}',
        'data: {"type":"content_block_delta","index":1,"delta":{"type":"text_delta","text":"Hello"}}',
        'data: {"type":"content_block_start","index":2,"content_block":{"type":"tool_use","id":"toolu_1","name":"get_weather"}}',
        'data: {"type":"content_block_delta","index":2,"delta":{"type":"input_json_delta","partial_json":"{\\"city\\":"}}',
        'data: {"type":"content_block_delta","index":2,"delta":{"type":"input_json_delta","partial_json":"\\"Paris\\"}"}}',
        'data: {"type":"message_stop"}',
    ]
    captured = {}
    with _isolated("theater_anthropic_native"):
        theater.save_config({
            "use_companion_api": False,
            "base_url": "https://api.anthropic.com",
            "model": "claude-sonnet-4-5",
            "api_protocol": "anthropic",
            "api_key": "sk-ant-test",
        })
        events = list(theater.stream_completion(
            [
                {"role": "system", "content": "RP system"},
                {"role": "user", "content": "Weather?"},
                {"role": "assistant", "content": "", "tool_calls": [{"id": "call_1", "type": "function", "function": {"name": "get_weather", "arguments": '{"city":"Rome"}'}}]},
                {"role": "tool", "tool_call_id": "call_1", "name": "get_weather", "content": "sunny"},
            ],
            {
                "temperature": 0.4, "top_p": 0.9, "top_k": 50, "max_tokens": 2048,
                "reasoning_effort": "medium", "tool_choice": "auto",
                "tools": [{"type": "function", "function": {"name": "get_weather", "description": "weather", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}}}],
            },
            request_id="req_ant", client_factory=_fake_stream(lines, captured),
        ))
        assert captured["url"] == "https://api.anthropic.com/v1/messages"
        assert captured["headers"]["x-api-key"] == "sk-ant-test"
        assert captured["headers"]["anthropic-version"] == "2023-06-01"
        body = captured["json"]
        assert body["system"] == [{"type": "text", "text": "RP system"}]
        assert body["model"] == "claude-sonnet-4-5"
        assert body["stream"] is True
        assert body["tools"][0]["name"] == "get_weather"
        assert body["tools"][0]["input_schema"]["type"] == "object"
        assert body["tool_choice"] == {"type": "auto"}
        assert body["thinking"]["type"] == "enabled"
        assert body["thinking"]["budget_tokens"] == 2047
        assert "temperature" not in body and "top_p" not in body and "top_k" not in body
        # assistant tool_calls -> tool_use, tool role -> user tool_result
        roles = [m["role"] for m in body["messages"]]
        assert roles[0] == "user"
        assert any(block.get("type") == "tool_use" for m in body["messages"] for block in m["content"])
        assert any(block.get("type") == "tool_result" for m in body["messages"] for block in m["content"])
        kinds = [e[0] for e in events]
        assert kinds.count("reasoning") == 1
        assert kinds.count("delta") == 1
        assert kinds.count("tool_calls") == 3
        assert events[-1][0] == "done"
        assert events[-1][1]["text"] == "Hello"
        assert events[-1][1]["reasoning"] == "Let me think"


def test_gemini_native_stream_tools_thinking_and_request_body():
    lines = [
        'data: {"candidates":[{"content":{"parts":[{"text":"Gemini thinking","thought":true}]}}]}',
        'data: {"candidates":[{"content":{"parts":[{"text":"Hi "}]},"finishReason":"STOP"}]}',
        'data: {"candidates":[{"content":{"parts":[{"text":"there"}]}}]}',
        'data: {"candidates":[{"content":{"parts":[{"functionCall":{"name":"get_weather","args":{"city":"Paris"}}}]}}]}',
    ]
    captured = {}
    with _isolated("theater_gemini_native"):
        theater.save_config({
            "use_companion_api": False,
            "base_url": "https://generativelanguage.googleapis.com",
            "model": "gemini-2.5-flash",
            "api_protocol": "gemini",
            "api_key": "gm-test",
        })
        events = list(theater.stream_completion(
            [
                {"role": "system", "content": "Gemini system"},
                {"role": "user", "content": "Say hi"},
            ],
            {
                "temperature": 0.2, "top_p": 0.85, "top_k": 20, "max_tokens": 1024,
                "reasoning_effort": "high", "tool_choice": "auto",
                "tools": [{"type": "function", "function": {"name": "get_weather", "description": "weather", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}}}],
            },
            request_id="req_gem", client_factory=_fake_stream(lines, captured),
        ))
        assert captured["url"] == "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:streamGenerateContent?alt=sse"
        assert captured["headers"]["x-goog-api-key"] == "gm-test"
        body = captured["json"]
        assert body["systemInstruction"] == {"parts": [{"text": "Gemini system"}]}
        assert body["contents"][0] == {"role": "user", "parts": [{"text": "Say hi"}]}
        gen = body["generationConfig"]
        assert gen["temperature"] == 0.2 and gen["topP"] == 0.85 and gen["topK"] == 20
        assert gen["maxOutputTokens"] == 1024
        assert gen["thinkingConfig"]["includeThoughts"] is True
        assert gen["thinkingConfig"]["thinkingBudget"] == 1023
        assert body["tools"][0]["functionDeclarations"][0]["name"] == "get_weather"
        assert body["toolConfig"]["functionCallingConfig"]["mode"] == "AUTO"
        kinds = [e[0] for e in events]
        assert kinds.count("reasoning") == 1
        assert kinds.count("delta") == 2
        assert kinds.count("tool_calls") == 1
        done = events[-1][1]
        assert events[-1][0] == "done"
        assert done["text"] == "Hi there"
        assert done["reasoning"] == "Gemini thinking"


def test_native_complete_once_and_model_listing_shapes():
    class Resp:
        status_code = 200

        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    class Client:
        def __init__(self, payload):
            self._payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            self.last = (url, headers, json)
            return Resp(self._payload)

    payload = {"content": [{"type": "thinking", "thinking": "hmm"}, {"type": "text", "text": "Done"}]}
    captured = {}
    with _isolated("theater_native_complete"):
        theater.save_config({
            "use_companion_api": False,
            "base_url": "https://api.anthropic.com",
            "model": "claude-sonnet-4-5",
            "api_protocol": "anthropic",
            "api_key": "sk-ant-test",
        })
        class Factory:
            def __call__(self):
                c = Client(payload)
                captured["client"] = c
                return c
        text = theater.complete_once([{"role": "user", "content": "Hi"}], client_factory=Factory())
        assert text == "Done"
        url, headers, body = captured["client"].last
        assert url == "https://api.anthropic.com/v1/messages"
        assert body["stream"] is False
        assert theater_providers.parse_models("anthropic", {"data": [{"id": "claude-sonnet-4-5"}]}) == ["claude-sonnet-4-5"]
        assert theater_providers.parse_models("gemini", {"models": [{"name": "models/gemini-2.5-flash"}]}) == ["gemini-2.5-flash"]
