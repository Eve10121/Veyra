r"""摘要专用接口（副 API）：地址/模型可单独配，key 单独存、只回掩码。"""

from __future__ import annotations

import os
from pathlib import Path

import config_overlay
from agent_setup import summary_client
from tests.support import test_tmp_root


def _dir() -> Path:
    base = test_tmp_root() / "summary_api_test"
    base.mkdir(parents=True, exist_ok=True)
    for path in base.glob("*"):
        if path.is_file():
            path.unlink()
    return base


def test_clean_accepts_summary_fields():
    values, errors = config_overlay.clean(
        {"summary_base_url": "https://api.deepseek.com/v1/", "summary_model": "deepseek-flash"}
    )
    assert errors == []
    assert values["summary_base_url"] == "https://api.deepseek.com/v1"
    assert values["summary_model"] == "deepseek-flash"


def test_clean_allows_empty_summary_base():
    values, errors = config_overlay.clean({"summary_base_url": "", "summary_model": ""})
    assert errors == []
    assert values["summary_base_url"] == ""


def test_clean_rejects_bad_summary_base():
    values, errors = config_overlay.clean({"summary_base_url": "ftp://x"})
    assert errors
    assert "summary_base_url" not in values


def test_summary_key_is_secret_and_masked(make_settings):
    assert "summary_api_key" in config_overlay.SECRET_KEYS
    settings = make_settings(summary_api_key="sk-sum-12345678")
    view = config_overlay.describe(settings, _dir())
    assert view["has_summary_key"] is True
    assert view["summary_api_key"] == "sk-s…5678"
    assert "sk-sum-12345678" not in str(view)


def test_apply_maps_summary_fields(make_settings):
    applied = config_overlay.apply(
        make_settings(),
        {"summary_base_url": "https://x/v1", "summary_model": "m"},
        {"summary_api_key": "sk-k"},
    )
    assert applied.summary_base_url == "https://x/v1"
    assert applied.summary_model == "m"
    assert applied.summary_api_key == "sk-k"


def test_summary_client_builds_own_connection(make_settings):
    settings = make_settings(
        summary_base_url="https://api.deepseek.com/v1",
        summary_model="deepseek-flash",
        summary_api_key="sk-sum",
    )
    client = summary_client(settings)
    assert client is not None
    assert client.model == "deepseek-flash"
    assert client.url == "https://api.deepseek.com/v1/chat/completions"


def test_summary_client_empty_base_means_chat(make_settings):
    assert summary_client(make_settings(summary_base_url="")) is None


def test_summary_client_without_key_does_not_borrow_chat_key(make_settings):
    settings = make_settings(
        base_url="https://a/v1",
        api_key="sk-chat",
        summary_base_url="https://b/v1",
        summary_model="m",
    )
    assert summary_client(settings) is None, "不同家又没填 key，不能拿聊天的 key 去打"


def test_summary_client_same_host_reuses_chat_key(make_settings):
    settings = make_settings(
        base_url="https://a/v1",
        api_key="sk-chat",
        summary_base_url="https://a/v1/",
    )
    client = summary_client(settings)
    assert client is not None
    assert client.model == settings.model
