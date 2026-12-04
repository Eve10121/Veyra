"""现场拉模型列表：认三种形状、过滤非聊天模型、失败要能安静地退回静态列表。"""

from __future__ import annotations

from services import model_catalog


class FakeResponse:
    def __init__(self, status_code: int, payload=None) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class FakeRequest:
    def __init__(self, response) -> None:
        self.response = response
        self.calls: list[tuple[str, str, dict | None]] = []

    def __call__(self, method: str, url: str, *, headers=None):
        self.calls.append((method, url, headers))
        return self.response


def test_openai_shape_and_source_url():
    fake = FakeRequest(FakeResponse(200, {"data": [{"id": "deepseek-flash", "name": "DeepSeek-V4.1-Flash"}, {"id": "deepseek-v4-pro"}]}))
    result = model_catalog.fetch("https://api.deepseek.com/v1/", "sk-x", request=fake)
    assert result["ok"] is True
    assert [m["id"] for m in result["models"]] == ["deepseek-flash", "deepseek-v4-pro"]
    assert result["models"][0]["name"] == "DeepSeek-V4.1-Flash"
    assert "name" not in result["models"][1]
    method, url, headers = fake.calls[0]
    assert (method, url) == ("GET", "https://api.deepseek.com/v1/models")
    assert headers["Authorization"] == "Bearer sk-x"


def test_no_key_means_no_auth_header():
    fake = FakeRequest(FakeResponse(200, {"data": [{"id": "m"}]}))
    model_catalog.fetch("https://openrouter.ai/api/v1", "", request=fake)
    assert "Authorization" not in (fake.calls[0][2] or {})


def test_filters_non_chat_models():
    payload = {
        "data": [
            {"id": "gpt-5.6-luna"},
            {"id": "text-embedding-3-large"},
            {"id": "gpt-image-1"},
            {"id": "gemini-3.8-flash-tts"},
            {"id": "some-rerank-model"},
            {"id": "grok-4.7"},
        ]
    }
    result = model_catalog.fetch("https://x/v1", "k", request=FakeRequest(FakeResponse(200, payload)))
    assert [m["id"] for m in result["models"]] == ["gpt-5.6-luna", "grok-4.7"]


def test_dedupes_and_keeps_order():
    payload = {"data": [{"id": "b"}, {"id": "a"}, {"id": "b"}]}
    result = model_catalog.fetch("https://x/v1", "k", request=FakeRequest(FakeResponse(200, payload)))
    assert [m["id"] for m in result["models"]] == ["b", "a"]


def test_drops_openrouter_batch_variants():
    payload = {"data": [{"id": "deepseek/deepseek-v4.1-flash"}, {"id": "deepseek/deepseek-v4.1-flash:batch"}]}
    result = model_catalog.fetch("https://openrouter.ai/api/v1", "", request=FakeRequest(FakeResponse(200, payload)))
    assert [m["id"] for m in result["models"]] == ["deepseek/deepseek-v4.1-flash"]


def test_ollama_and_bare_list_shapes():
    ollama = FakeRequest(FakeResponse(200, {"models": [{"name": "llama3"}, {"name": "qwen3"}]}))
    result = model_catalog.fetch("https://x/v1", "", request=ollama)
    assert [m["id"] for m in result["models"]] == ["llama3", "qwen3"]

    bare = FakeRequest(FakeResponse(200, ["m1", "m2"]))
    result = model_catalog.fetch("https://x/v1", "", request=bare)
    assert [m["id"] for m in result["models"]] == ["m1", "m2"]


def test_caps_at_500():
    payload = {"data": [{"id": f"m{i}"} for i in range(600)]}
    result = model_catalog.fetch("https://x/v1", "k", request=FakeRequest(FakeResponse(200, payload)))
    assert result["ok"] is True
    assert result["count"] == 600
    assert len(result["models"]) == 500


def test_error_paths():
    assert model_catalog.fetch("", "k", request=FakeRequest(FakeResponse(200, {})))["ok"] is False
    assert model_catalog.fetch("ftp://x", "k", request=FakeRequest(FakeResponse(200, {})))["ok"] is False
    assert model_catalog.fetch("https://x/v1", "k", request=FakeRequest(FakeResponse(401)))["ok"] is False
    assert model_catalog.fetch("https://x/v1", "k", request=FakeRequest(FakeResponse(500)))["ok"] is False
    # 200 但不是 JSON / 不是认识的形状
    assert model_catalog.fetch("https://x/v1", "k", request=FakeRequest(FakeResponse(200)))["ok"] is False
    assert model_catalog.fetch("https://x/v1", "k", request=FakeRequest(FakeResponse(200, {"nope": 1})))["ok"] is False
    # 全是非聊天模型 → 等于没拉到
    only_embed = FakeRequest(FakeResponse(200, {"data": [{"id": "text-embedding-3"}]}))
    assert model_catalog.fetch("https://x/v1", "k", request=only_embed)["ok"] is False


def test_network_error_is_readable():
    def boom(method, url, *, headers=None):
        raise OSError("connection refused")

    result = model_catalog.fetch("https://x/v1", "k", request=boom)
    assert result["ok"] is False
    assert "连不上" in result["error"]


def test_same_base():
    assert model_catalog.same_base("https://a/v1/", "https://a/v1") is True
    assert model_catalog.same_base("https://a/v1", "https://b/v1") is False
    assert model_catalog.same_base("", "") is True


def test_strips_chat_completions_suffix_when_fetching():
    fake = FakeRequest(FakeResponse(200, {"data": [{"id": "custom-model"}]}))
    result = model_catalog.fetch("https://relay.example/v1/chat/completions/", "sk-x", request=fake)
    assert result["ok"] is True
    assert [m["id"] for m in result["models"]] == ["custom-model"]
    assert fake.calls[0][1] == "https://relay.example/v1/models"


def test_reads_camel_case_display_name():
    fake = FakeRequest(FakeResponse(200, {"data": [{"id": "models/gemini-3.8-flash", "displayName": "Gemini 3.8 Flash"}]}))
    result = model_catalog.fetch("https://generativelanguage.googleapis.com/v1beta/openai", "gk", request=fake)
    assert result["ok"] is True
    assert result["models"] == [{"id": "models/gemini-3.8-flash", "name": "Gemini 3.8 Flash"}]
