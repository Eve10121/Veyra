"""「她叫你」「你的名字」可以留空（2026-11-22 用户要求）。

留空不是「没设置」，而是**明确不注入**：覆盖层里存空串，系统就不带这两个称呼，
称呼只写在人设提示词里。以前前后端都强制非空（`config_overlay.clean` 报
「不能为空」、`app.js` 弹「都要填」），用户改了人设想自己写称呼就没法留空。
"""

from __future__ import annotations

import config_overlay
from agent_core.config import Settings


def test_empty_owner_fields_are_accepted():
    """两项都能存成空串，且不报错。"""
    values, errors = config_overlay.clean({"owner_name": "", "owner_title": ""})
    assert not errors, errors
    assert values == {"owner_name": "", "owner_title": ""}


def test_owner_fields_still_have_length_limit():
    """留空可以，但不能变成长度无限制——面板上还是 16 字。"""
    _, errors = config_overlay.clean({"owner_name": "名" * 17})
    assert errors and "16" in errors[0]
    _, errors = config_overlay.clean({"owner_title": "称" * 17})
    assert errors and "16" in errors[0]


def test_blank_override_reaches_settings():
    """空串要真的盖掉默认值（默认是 饲养员 / master），否则留空等于没生效。"""
    settings = Settings(api_key="sk-test-1234567890")
    assert settings.owner_name and settings.owner_title, "默认值应该非空（改这个测试前先想清楚）"
    applied = config_overlay.apply(settings, {"owner_name": "", "owner_title": ""})
    assert applied.owner_name == ""
    assert applied.owner_title == ""
    # 原来的 Settings 对象不能被改（apply 是纯函数）
    assert settings.owner_name and settings.owner_title
