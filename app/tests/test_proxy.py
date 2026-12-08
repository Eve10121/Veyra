"""模型网络代理：支持跟随系统代理 / 直连 / 自定义 HTTP 代理，同时不被畸形绕过规则弄崩。"""

from __future__ import annotations

from unittest import mock

import config_overlay
from agent_core import proxy as net_proxy
from services import onboarding
from tests.support import default_settings


def test_direct_mode_ignores_system_proxy():
    fake_get = lambda: {"https": "127.0.0.1:7897", "http": "127.0.0.1:7897"}
    got = net_proxy.resolve_proxy(
        "https://generativelanguage.googleapis.com/v1beta/openai",
        mode="direct",
        getproxies_fn=fake_get,
    )
    assert got is None


def test_system_mode_reads_host_port_and_adds_http_scheme():
    fake_get = lambda: {"https": "127.0.0.1:7897"}
    got = net_proxy.resolve_proxy(
        "https://generativelanguage.googleapis.com/v1beta/openai",
        mode="system",
        getproxies_fn=fake_get,
    )
    assert got == "http://127.0.0.1:7897"


def test_system_mode_ignores_malformed_ipv6_and_local_in_no_proxy():
    fake_get = lambda: {
        "https": "http://127.0.0.1:7897",
        "no": "localhost;127.*;[::1];<local>",
    }
    got = net_proxy.resolve_proxy(
        "https://generativelanguage.googleapis.com/v1beta/openai",
        mode="system",
        getproxies_fn=fake_get,
    )
    assert got == "http://127.0.0.1:7897"


def test_system_mode_respects_valid_no_proxy_and_loopback():
    fake_get = lambda: {
        "https": "http://127.0.0.1:7897",
        "no": "api.deepseek.com,*.internal.local",
    }
    assert net_proxy.resolve_proxy("https://api.deepseek.com/v1", getproxies_fn=fake_get) is None
    assert net_proxy.resolve_proxy("http://127.0.0.1:8765/api/health", getproxies_fn=fake_get) is None
    assert net_proxy.resolve_proxy("https://localhost:8000/v1", getproxies_fn=fake_get) is None
    assert net_proxy.resolve_proxy("https://sub.internal.local/v1", getproxies_fn=fake_get) is None
    assert net_proxy.resolve_proxy("https://api.openai.com/v1", getproxies_fn=fake_get) == "http://127.0.0.1:7897"


def test_system_mode_handles_socks_proxy_with_and_without_socksio():
    fake_get = lambda: {"all": "socks5://127.0.0.1:1080", "https": "127.0.0.1:7897"}
    assert net_proxy.resolve_proxy("https://api.openai.com/v1", getproxies_fn=fake_get) == "http://127.0.0.1:7897"

    only_socks = lambda: {"all": "socks5://127.0.0.1:1080"}
    with mock.patch.object(net_proxy, "socks_supported", return_value=True):
        assert net_proxy.resolve_proxy("https://api.openai.com/v1", getproxies_fn=only_socks) == "socks5://127.0.0.1:1080"
    with mock.patch.object(net_proxy, "socks_supported", return_value=False):
        assert net_proxy.resolve_proxy("https://api.openai.com/v1", getproxies_fn=only_socks) is None


def test_custom_mode_uses_proxy_url_and_validates_scheme():
    got = net_proxy.resolve_proxy(
        "https://generativelanguage.googleapis.com/v1beta/openai",
        mode="custom",
        proxy_url="http://127.0.0.1:7897/",
    )
    assert got == "http://127.0.0.1:7897"
    assert net_proxy.resolve_proxy("http://127.0.0.1:11434/v1", mode="custom", proxy_url="http://127.0.0.1:7897") is None

    with mock.patch.object(net_proxy, "socks_supported", return_value=True):
        clean_url, err = net_proxy.validate_proxy_url("socks5://127.0.0.1:7897/")
        assert clean_url == "socks5://127.0.0.1:7897" and err == ""

    with mock.patch.object(net_proxy, "socks_supported", return_value=False):
        clean_url, err = net_proxy.validate_proxy_url("socks5://127.0.0.1:7897")
        assert clean_url == "" and err

    bad_url, bad_err = net_proxy.validate_proxy_url("ftp://127.0.0.1:7897")
    assert bad_url == "" and bad_err


def test_httpx_kwargs_always_disables_trust_env():
    fake_get = lambda: {"https": "http://127.0.0.1:7897"}
    kwargs_sys = net_proxy.httpx_kwargs("https://api.openai.com/v1", mode="system", getproxies_fn=fake_get)
    assert kwargs_sys == {"trust_env": False, "proxy": "http://127.0.0.1:7897"}

    kwargs_direct = net_proxy.httpx_kwargs("https://api.openai.com/v1", mode="direct", getproxies_fn=fake_get)
    assert kwargs_direct == {"trust_env": False}


def test_config_overlay_validates_proxy_fields():
    values, errors = config_overlay.clean({"proxy_mode": "CUSTOM", "proxy_url": "http://127.0.0.1:7897/"})
    assert errors == []
    assert values == {"proxy_mode": "custom", "proxy_url": "http://127.0.0.1:7897"}

    bad_values, bad_errors = config_overlay.clean({"proxy_mode": "auto", "proxy_url": "ftp://127.0.0.1:7897"})
    assert bad_values == {}
    assert len(bad_errors) == 2


def test_onboarding_payload_applies_temporary_proxy_without_mutating_settings():
    base_settings = default_settings()
    seen: list[tuple[str, str]] = []

    def fake(method, url, *, json=None, headers=None):
        seen.append((method, url))
        return type("Resp", (), {"status_code": 200, "json": lambda self: {"balance": "10"}})()

    res = onboarding.test_payload(
        base_settings,
        {"proxy_mode": "custom", "proxy_url": "http://127.0.0.1:7897"},
        request=fake,
    )
    assert res["ok"] is True
    assert base_settings.proxy_mode == "system"
    assert base_settings.proxy_url == ""

    bad = onboarding.test_payload(base_settings, {"proxy_mode": "custom", "proxy_url": ""})
    assert bad["ok"] is False
    assert "代理地址" in bad["message"]
