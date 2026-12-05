r"""桌面端更新提醒：跳过版本能存进 ui_prefs，前端据此不再弹同一版。"""

from __future__ import annotations

from services import ui_prefs


def test_update_skip_version_is_accepted():
    values, errors = ui_prefs.clean({"update_skip_version": " 0.1.16 "})
    assert not errors
    assert values["update_skip_version"] == "0.1.16"

    values, errors = ui_prefs.clean({"update_skip_version": ""})
    assert not errors
    assert values["update_skip_version"] == ""
