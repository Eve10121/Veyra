"""外部推送转发（ntfy / Bark / Webhook）单元测试。"""

from __future__ import annotations

from pathlib import Path
import tempfile

from services import push_relay


class _FakeResp:
    def __init__(self, status_code: int, text: str = "ok") -> None:
        self.status_code = status_code
        self.text = text


class _FakeClient:
    def __init__(self, status_code: int = 200, text: str = "ok", exc: Exception | None = None) -> None:
        self.status_code = status_code
        self.text = text
        self.exc = exc
        self.calls: list[tuple[str, str, dict]] = []

    def request(self, method: str, url: str, **kwargs):
        self.calls.append((method, url, kwargs))
        if self.exc is not None:
            raise self.exc
        return _FakeResp(self.status_code, self.text)


def _with_temp_config(fn):
    orig = push_relay.CONFIG_FILE
    with tempfile.TemporaryDirectory() as tmp:
        push_relay.CONFIG_FILE = Path(tmp) / "push_relay.json"
        push_relay.reset_cache()
        try:
            fn()
        finally:
            push_relay.CONFIG_FILE = orig
            push_relay.reset_cache()


def test_push_relay_validation_and_persistence():
    def _run():
        view = push_relay.describe()
        assert view["enabled"] is False
        assert view["provider"] == "ntfy"
        assert view["has_token"] is False

        ok, err, _ = push_relay.configure({"enabled": True, "provider": "ntfy", "url": ""})
        assert not ok and "地址" in err

        ok, err, _ = push_relay.configure({"enabled": False, "provider": "invalid", "url": ""})
        assert not ok and "通道" in err

        ok, err, _ = push_relay.configure({"enabled": True, "provider": "ntfy", "url": "ftp://bad"})
        assert not ok and "格式" in err

        ok, err, view = push_relay.configure(
            {
                "enabled": True,
                "provider": "bark",
                "url": "https://api.day.app/demo-key",
                "token": "secret-123",
                "title_prefix": "小V",
            }
        )
        assert ok and err == ""
        assert view["enabled"] is True
        assert view["provider"] == "bark"
        assert view["has_token"] is True
        assert "token" not in view

        # 留空 token 时保留原令牌
        ok, _, view2 = push_relay.configure({"url": "https://api.day.app/demo-key-2", "token": ""})
        assert ok and view2["has_token"] is True
        assert push_relay.load(force=True)["token"] == "secret-123"

        # 显式 clear_token 清除令牌
        ok, _, view3 = push_relay.configure({"clear_token": True})
        assert ok and view3["has_token"] is False

    _with_temp_config(_run)


def test_push_relay_build_request_for_all_providers():
    ntfy_req = push_relay.build_request(
        {"provider": "ntfy", "url": "https://ntfy.sh/veyra-test", "token": "tk", "title_prefix": "Veyra"},
        "早安简报已生成",
        source="定时任务",
    )
    assert ntfy_req["method"] == "POST"
    assert ntfy_req["url"] == "https://ntfy.sh/veyra-test"
    assert ntfy_req["headers"]["Authorization"] == "Bearer tk"
    assert ntfy_req["headers"]["Title"].isascii()
    assert ntfy_req["content"] == "早安简报已生成".encode("utf-8")

    bark_req = push_relay.build_request(
        {"provider": "bark", "url": "https://api.day.app/abc/", "token": "", "title_prefix": "Veyra"},
        "日常队列已完成",
        source="游戏日常",
    )
    assert bark_req["url"] == "https://api.day.app/abc"
    assert bark_req["json"]["title"] == "Veyra · 游戏日常"
    assert bark_req["json"]["body"] == "日常队列已完成"
    assert bark_req["json"]["group"] == "Veyra"

    hook_req = push_relay.build_request(
        {"provider": "webhook", "url": "https://example.com/hook", "token": "w1", "title_prefix": "Veyra"},
        "记得喝水",
        source="主动·idle",
    )
    assert hook_req["headers"]["Authorization"] == "Bearer w1"
    assert hook_req["json"]["app"] == "veyra"
    assert hook_req["json"]["text"] == "记得喝水"
    assert hook_req["json"]["source"] == "主动·idle"


def test_push_relay_send_sync_and_disabled_async():
    def _run():
        assert push_relay.notify_async("默认关闭不应发送", source="测试") is False

        cfg = {"provider": "webhook", "url": "https://example.com/hook", "token": "", "title_prefix": "Veyra"}
        ok_client = _FakeClient(200)
        res = push_relay.send_sync("你好", source="测试", cfg=cfg, client=ok_client)
        assert res["ok"] is True and res["status"] == 200
        assert len(ok_client.calls) == 1

        fail_client = _FakeClient(502, "bad gateway")
        res2 = push_relay.send_sync("你好", source="测试", cfg=cfg, client=fail_client)
        assert res2["ok"] is False and res2["status"] == 502 and "502" in res2["error"]

        err_client = _FakeClient(exc=RuntimeError("boom"))
        res3 = push_relay.send_sync("你好", source="测试", cfg=cfg, client=err_client)
        assert res3["ok"] is False and "boom" in res3["error"]

    _with_temp_config(_run)
