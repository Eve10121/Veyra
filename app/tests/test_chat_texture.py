"""聊天纹理 + 透明度（2026-11-28）的清洗规则。

- `chat_texture`：只能是空串（不铺）或 styles/themes.css 里定义过的几个 id；
- `chat_texture_opacity`：数值型，超界夹到 0~60（别让人拉到 100 把字盖住）。
"""

from __future__ import annotations

from services import ui_prefs


def test_texture_accepts_known_ids_and_empty():
    for texture in ("", "dots", "grid", "diagonal", "paper"):
        values, errors = ui_prefs.clean({"chat_texture": texture})
        assert errors == []
        assert values["chat_texture"] == texture


def test_texture_rejects_unknown_id():
    values, errors = ui_prefs.clean({"chat_texture": "rainbow"})
    assert "chat_texture" not in values
    assert errors and "chat_texture" in errors[0]


def test_texture_opacity_clamps_to_range():
    values, errors = ui_prefs.clean({"chat_texture_opacity": 30})
    assert errors == []
    assert values["chat_texture_opacity"] == 30.0

    values, _ = ui_prefs.clean({"chat_texture_opacity": 999})
    assert values["chat_texture_opacity"] == 80.0, "上限 80"

    values, _ = ui_prefs.clean({"chat_texture_opacity": -5})
    assert values["chat_texture_opacity"] == 0.0, "下限 0"


def test_chat_bg_style_accepts_three_values():
    for style in ("", "solid", "gradient"):
        values, errors = ui_prefs.clean({"chat_bg_style": style})
        assert errors == []
        assert values["chat_bg_style"] == style

    values, errors = ui_prefs.clean({"chat_bg_style": "rainbow"})
    assert "chat_bg_style" not in values
    assert errors and "chat_bg_style" in errors[0]


def test_chat_bg_stops_uses_the_same_validator():
    values, errors = ui_prefs.clean({"chat_bg_stops": "#000000@0, #FFFFFF@100"})
    assert errors == []
    assert values["chat_bg_stops"] == "#000000@0,#ffffff@100"

    values, errors = ui_prefs.clean({"chat_bg_stops": "#000000@0"})
    assert "chat_bg_stops" not in values, "只有一个站点不该被收下"
    assert errors and "chat_bg_stops" in errors[0]


def test_gradient_angles_clamp():
    for key in ("bubble_angle", "chat_bg_angle"):
        values, errors = ui_prefs.clean({key: 90})
        assert errors == []
        assert values[key] == 90.0

        values, _ = ui_prefs.clean({key: 999})
        assert values[key] == 360.0, "上限 360"

        values, _ = ui_prefs.clean({key: -20})
        assert values[key] == 0.0, "下限 0"
