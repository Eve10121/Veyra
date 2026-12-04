"""手机访问地址可以手动指定（ui_prefs.remote_url）。

背景：自动探测只给一个地址（Tailscale / 局域网二选一），多网卡或虚拟网卡时
那个地址可能从手机根本连不上，用户又改不了（输入框是 readonly）。
现在允许自己填；留空 = 回到自动探测。
"""

from __future__ import annotations

from services import ui_prefs


def test_remote_url_defaults_to_empty():
    assert ui_prefs.DEFAULTS.get("remote_url") == ""


def test_remote_url_is_trimmed_text():
    values, errors = ui_prefs.clean({"remote_url": "  http://192.168.1.9:8766/?t=abc  "})
    assert errors == []
    assert values["remote_url"] == "http://192.168.1.9:8766/?t=abc"


def test_remote_url_drops_control_chars_and_caps_length():
    values, _ = ui_prefs.clean({"remote_url": "http://x/\r\n\t" + "a" * 800})
    stored = values["remote_url"]
    assert "\n" not in stored and "\r" not in stored and "\t" not in stored
    assert len(stored) <= 500


def test_empty_remote_url_means_auto():
    values, errors = ui_prefs.clean({"remote_url": ""})
    assert errors == []
    assert values["remote_url"] == ""
