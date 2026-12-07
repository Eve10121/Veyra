"""聊天气泡偏好（2026-11-28）的清洗规则。

面板上「跟主题 / 单色 / 渐变」存的是 `bubble_style`，单色存 `bubble_color`，
渐变站点存 `bubble_stops`（`#rrggbb@位置`，逗号分隔，2~6 段）。
"""

from __future__ import annotations

from services import ui_prefs


def test_bubble_style_accepts_three_values():
    for style in ("accent", "solid", "gradient"):
        values, errors = ui_prefs.clean({"bubble_style": style})
        assert errors == []
        assert values["bubble_style"] == style


def test_bubble_style_rejects_unknown():
    values, errors = ui_prefs.clean({"bubble_style": "rainbow"})
    assert "bubble_style" not in values
    assert errors and "bubble_style" in errors[0]


def test_bubble_color_takes_hex_and_empty():
    values, errors = ui_prefs.clean({"bubble_color": "#A1B2C3"})
    assert errors == []
    assert values["bubble_color"] == "#a1b2c3"

    values, errors = ui_prefs.clean({"bubble_color": "  "})
    assert errors == []
    assert values["bubble_color"] == ""


def test_bubble_color_rejects_short_or_named():
    for bad in ("#abc", "red", "#12345"):
        values, errors = ui_prefs.clean({"bubble_color": bad})
        assert "bubble_color" not in values, f"{bad} 不该被收下"
        assert errors and "bubble_color" in errors[0]


def test_bubble_stops_accepts_two_to_six():
    values, errors = ui_prefs.clean({"bubble_stops": "#4F556D@0, #FF8A3D@100"})
    assert errors == []
    assert values["bubble_stops"] == "#4f556d@0,#ff8a3d@100", "空格去掉、转小写"

    values, errors = ui_prefs.clean({"bubble_stops": "#000000@0,#ffffff@50,#ff0000@100"})
    assert errors == []
    assert values["bubble_stops"] == "#000000@0,#ffffff@50,#ff0000@100"


def test_bubble_stops_empty_means_auto():
    values, errors = ui_prefs.clean({"bubble_stops": ""})
    assert errors == []
    assert values["bubble_stops"] == ""


def test_bubble_stops_rejects_bad_shapes():
    bad_cases = (
        "#4f556d@0",                        # 只有一个点
        "#4f556d@0,#ff8a3d@100,#000000@50,#ffffff@20,#ff0000@80,#00ff00@10,#123456@60",  # 七个
        "#4f556d,#ff8a3d",                  # 没有位置
        "red@0,blue@100",                   # 不是 hex
        "#4f556d@101,#ff8a3d@0",            # 位置越界
    )
    for bad in bad_cases:
        values, errors = ui_prefs.clean({"bubble_stops": bad})
        assert "bubble_stops" not in values, f"{bad} 不该被收下"
        assert errors and "bubble_stops" in errors[0]


def test_pet_width_dip_range_and_legacy_migration():
    import tempfile
    from pathlib import Path

    assert ui_prefs.DEFAULTS["pet_width"] == 200
    assert ui_prefs.RANGES["pet_width"] == (120, 360)
    assert ui_prefs.DEFAULTS["pet_roam_enabled"] is True

    values, errors = ui_prefs.clean({"pet_width": 150, "pet_roam_enabled": False})
    assert errors == []
    assert values["pet_width"] == 150
    assert values["pet_roam_enabled"] is False

    # 旧版物理像素值（>360）在 load() 时平滑换算为 DIP
    orig_file = ui_prefs.FILE
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "ui.json"
        ui_prefs.FILE = cfg
        try:
            cfg.write_text('{"pet_width": 420}', encoding="utf-8")
            loaded = ui_prefs.load()
            assert loaded["pet_width"] == 280

            cfg.write_text('{"pet_width": 720}', encoding="utf-8")
            loaded = ui_prefs.load()
            assert loaded["pet_width"] == 360
        finally:
            ui_prefs.FILE = orig_file
