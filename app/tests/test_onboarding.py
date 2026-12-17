"""首次引导的「测试连接」：第三方兼容服务没有 /user/balance 时不能报假错。"""

from __future__ import annotations

from services import onboarding


class FakeResponse:
    def __init__(self, status_code: int, payload=None) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class FakeRequest:
    """按 (method, url) 查表返回响应，并记下每次调用。"""

    def __init__(self, routes: dict) -> None:
        self.routes = routes
        self.calls: list[tuple[str, str, dict | None]] = []

    def __call__(self, method: str, url: str, *, json=None, headers=None):
        self.calls.append((method, url, json))
        try:
            return self.routes[(method, url)]
        except KeyError:  # pragma: no cover - 用例写错时给个明确报错
            raise AssertionError(f"没有为 {method} {url} 准备响应") from None


def _settings(**overrides):
    from tests.support import make_settings

    base = {"api_key": "sk-test-1234567890", "base_url": "https://third.party/v1", "model": "some-model"}
    base.update(overrides)
    return make_settings(**base)


BALANCE = "https://third.party/v1/user/balance"
CHAT = "https://third.party/v1/chat/completions"


def test_balance_ok_reports_balance():
    fake = FakeRequest({("GET", BALANCE): FakeResponse(200, {"balance_infos": [{"total_balance": "12.30"}]})})
    result = onboarding.test(_settings(), request=fake)
    assert result["ok"] is True
    assert result["method"] == "balance"
    assert "余额信息" in result["message"]
    assert [call[0] for call in fake.calls] == ["GET"]  # 有余额接口就不该再打对话


def test_balance_401_is_bad_key():
    fake = FakeRequest({("GET", BALANCE): FakeResponse(401)})
    result = onboarding.test(_settings(), request=fake)
    assert result["ok"] is False
    assert result["status"] == 401
    assert "API Key 无效" in result["message"]


def test_no_balance_endpoint_falls_back_to_chat():
    fake = FakeRequest(
        {
            ("GET", BALANCE): FakeResponse(404),
            ("POST", CHAT): FakeResponse(200, {"choices": [{"message": {"content": "hi"}}]}),
        }
    )
    result = onboarding.test(_settings(), request=fake)
    assert result["ok"] is True, result
    assert result["method"] == "chat"
    assert result["balance_status"] == 404
    assert "余额查询" in result["message"]
    assert "连接正常" in result["message"]
    # 探测请求必须是很小的一次真实对话，且模型名/地址都对
    method, url, payload = fake.calls[-1]
    assert (method, url) == ("POST", CHAT)
    assert payload["model"] == "some-model"
    # 2026-11-20：从 8 抬到 256 —— 推理模型会把 max_tokens 先花在思考上
    # （gemini-3.8-flash 实测 max_tokens=8 → 5 个思考 token、正文 0 字），
    # 探针得留出正文的量；256 仍然很便宜。
    assert 32 <= payload["max_tokens"] <= 512


def test_balance_5xx_also_falls_back():
    fake = FakeRequest(
        {
            ("GET", BALANCE): FakeResponse(500),
            ("POST", CHAT): FakeResponse(200, {}),
        }
    )
    result = onboarding.test(_settings(), request=fake)
    assert result["ok"] is True, result
    assert result["method"] == "chat"


def test_fallback_chat_401_still_bad():
    fake = FakeRequest(
        {
            ("GET", BALANCE): FakeResponse(404),
            ("POST", CHAT): FakeResponse(401, {"error": {"message": "invalid key"}}),
        }
    )
    result = onboarding.test(_settings(), request=fake)
    assert result["ok"] is False
    assert result["status"] == 401


def test_fallback_chat_404_points_at_url():
    fake = FakeRequest(
        {
            ("GET", BALANCE): FakeResponse(404),
            ("POST", CHAT): FakeResponse(404),
        }
    )
    result = onboarding.test(_settings(), request=fake)
    assert result["ok"] is False
    assert result["status"] == 404
    assert CHAT in result["message"]


def test_fallback_chat_400_mentions_model():
    fake = FakeRequest(
        {
            ("GET", BALANCE): FakeResponse(404),
            ("POST", CHAT): FakeResponse(400, {"error": {"message": "model not found"}}),
        }
    )
    result = onboarding.test(_settings(), request=fake)
    assert result["ok"] is False
    assert result["status"] == 400
    assert "模型名" in result["message"]
    assert "model not found" in result["message"]


def test_missing_key_and_model():
    no_key = onboarding.test(_settings(api_key=""), request=FakeRequest({}))
    assert no_key["ok"] is False and "API Key" in no_key["message"]
    no_model = onboarding.test(_settings(model=""), request=FakeRequest({}))
    assert no_model["ok"] is False and "模型名" in no_model["message"]


def test_full_endpoint_url_is_not_doubled():
    """用户把地址填到 /chat/completions 时，探测不能再补一段。"""
    full = "https://third.party/v1/chat/completions"
    fake = FakeRequest(
        {
            ("GET", "https://third.party/v1/chat/completions/user/balance"): FakeResponse(404),
            ("POST", full): FakeResponse(200, {}),
        }
    )
    result = onboarding.test(_settings(base_url=full), request=fake)
    assert result["ok"] is True, result
    assert fake.calls[-1][1] == full


def test_payload_empty_uses_current_settings():
    fake = FakeRequest({("GET", BALANCE): FakeResponse(200, {"balance": "5"})})
    result = onboarding.test_payload(_settings(), {}, request=fake)
    assert result["ok"] is True
    assert fake.calls[-1][1] == BALANCE


def test_payload_overrides_endpoint_without_mutating_settings():
    base_settings = _settings()
    other_bal = "https://other.api/v1/user/balance"
    other_chat = "https://other.api/v1/chat/completions"
    fake = FakeRequest(
        {
            ("GET", other_bal): FakeResponse(404),
            ("POST", other_chat): FakeResponse(200, {"choices": [{"message": {"content": "ok"}}]}),
        }
    )
    result = onboarding.test_payload(
        base_settings,
        {"base_url": "https://other.api/v1", "model": "other-model", "api_key": "sk-other-9999"},
        request=fake,
    )
    assert result["ok"] is True, result
    assert fake.calls[-1][1] == other_chat
    assert fake.calls[-1][2]["model"] == "other-model"
    assert base_settings.base_url == "https://third.party/v1"
    assert base_settings.model == "some-model"


def test_payload_switches_provider_using_profile_or_rejects_missing_key():
    from pathlib import Path

    import config_overlay
    from tests.support import temp_dir

    with temp_dir() as td:
        tmp_dir = Path(td)
        config_overlay.save_profile(tmp_dir, "https://saved.api/v1", "saved-model", "sk-saved-123456")
        saved_bal = "https://saved.api/v1/user/balance"
        fake = FakeRequest({("GET", saved_bal): FakeResponse(200, {})})
        ok_res = onboarding.test_payload(
            _settings(),
            {"base_url": "https://saved.api/v1", "model": "saved-model"},
            data_dir=tmp_dir,
            request=fake,
        )
        assert ok_res["ok"] is True

        empty_calls = FakeRequest({})
        bad_res = onboarding.test_payload(
            _settings(),
            {"base_url": "https://brandnew.api/v1", "model": "m1"},
            data_dir=tmp_dir,
            request=empty_calls,
        )
        assert bad_res["ok"] is False
        assert "API Key" in bad_res["message"]
        assert empty_calls.calls == []


def test_opencode_probe_includes_session_header():
    seen_headers = []

    def fake(method, url, *, json=None, headers=None):
        seen_headers.append((method, url, dict(headers or {})))
        if method == "GET":
            return FakeResponse(404)
        return FakeResponse(200, {"choices": [{"message": {"content": "ok"}}]})

    res = onboarding.test(
        _settings(base_url="https://opencode.ai/inference/go/openai/v1", model="deepseek-v4.1-flash"),
        request=fake,
    )
    assert res["ok"] is True, res
    assert len(seen_headers) == 2
    assert seen_headers[1][2].get("x-opencode-session") == "veyra"
