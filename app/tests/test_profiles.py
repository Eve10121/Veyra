"""服务商档案：每家一套地址/模型/key，切来切去不用重填，且 key 不下发明文。"""

from __future__ import annotations

import os
from pathlib import Path

import config_overlay
from tests.support import test_tmp_root


def _dir() -> Path:
    base = test_tmp_root() / "profiles_test"
    base.mkdir(parents=True, exist_ok=True)
    for path in base.glob("*"):
        if path.is_file():
            path.unlink()
    return base


def test_save_and_load_masks_key():
    data = _dir()
    config_overlay.save_profile(data, "https://a/v1/", "m-a", "sk-aaaaaaaa1111")
    config_overlay.save_profile(data, "https://b/v1", "m-b", "sk-bbbbbbbb2222")
    profiles = config_overlay.load_profiles(data)
    assert set(profiles) == {"https://a/v1", "https://b/v1"}
    assert profiles["https://a/v1"]["model"] == "m-a"
    assert profiles["https://a/v1"]["has_key"] is True
    assert profiles["https://a/v1"]["masked_key"] == "sk-a…1111"
    # 明文 key 绝不出现在给页面的数据里
    assert "sk-aaaaaaaa1111" not in str(profiles)


def test_save_without_key_keeps_old_key():
    data = _dir()
    config_overlay.save_profile(data, "https://a/v1", "m1", "sk-aaaaaaaa1111")
    config_overlay.save_profile(data, "https://a/v1", "m2")
    profiles = config_overlay.load_profiles(data)
    assert profiles["https://a/v1"]["model"] == "m2"
    assert profiles["https://a/v1"]["has_key"] is True
    assert config_overlay.profile_key_for(data, "https://a/v1/") == "sk-aaaaaaaa1111"


def test_pick_key_rules():
    data = _dir()
    config_overlay.save_profile(data, "https://b/v1", "m-b", "sk-bbbbbbbb2222")
    # 页面填了就听页面的
    key, error = config_overlay.pick_key(
        data, base_url="https://a/v1", current_base_url="https://b/v1", current_key="sk-old", provided="sk-new"
    )
    assert (key, error) == ("sk-new", "")
    # 地址没变：沿用当前 key（「留空 = 不修改」）
    key, error = config_overlay.pick_key(
        data, base_url="https://b/v1/", current_base_url="https://b/v1", current_key="sk-old"
    )
    assert (key, error) == ("sk-old", "")
    # 地址变了但这家存过：用存过的
    key, error = config_overlay.pick_key(
        data, base_url="https://b/v1", current_base_url="https://a/v1", current_key="sk-old"
    )
    assert (key, error) == ("sk-bbbbbbbb2222", "")
    # 地址变了、这家没存过：拒绝，别拿上一家的 key 去打新地址
    key, error = config_overlay.pick_key(
        data, base_url="https://c/v1", current_base_url="https://a/v1", current_key="sk-old"
    )
    assert key == ""
    assert "请填" in error


def test_describe_includes_masked_profiles(make_settings):
    data = _dir()
    config_overlay.save_profile(data, "https://a/v1", "m-a", "sk-aaaaaaaa1111")
    settings = make_settings(base_url="https://a/v1", model="m-a", api_key="sk-aaaaaaaa1111")
    view = config_overlay.describe(settings, data)
    assert "https://a/v1" in view["profiles"]
    assert view["profiles"]["https://a/v1"]["masked_key"] == "sk-a…1111"
    assert "sk-aaaaaaaa1111" not in str(view)
