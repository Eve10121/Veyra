r"""事实档案的 TTL（2026-11-27）。

「进行中 / 约定」是最容易留状态残留的两类：随口说一句「这周末重构前端」，
周末过去了没人删，半年后她还以为你要重构。这里给它们加一个**按天**的过期：

- `seen_at`：最后一次被这批对话提到的时间（`refresh_seen` 刷新）；
- 超过 `TTL_DAYS[槽位]` 没再提到 → 标 `retired`：**不删**，只是不再注入提示词，
  面板里还能看到「（已过期）」，用户可以手动取消；
- `pinned` 永不淘汰；
- 面板保存只带 slot/text/at/pinned，所以 `save()` 按「同槽位 + 同文本」继承 TTL 状态，
  否则用户点一次保存就把过期标记全抹了。
"""

from __future__ import annotations

import os
from pathlib import Path

from services import memory_profile
from tests.support import test_tmp_root


def _tmp() -> Path:
    base = test_tmp_root() / "fact_ttl_test"
    base.mkdir(parents=True, exist_ok=True)
    for path in base.rglob("*"):
        if path.is_file():
            path.unlink()
    memory_profile.PROFILE_DIR = base
    return base


NOW = 1_800_000_000.0
DAY = 86400.0


def test_retire_stale_marks_old_in_progress():
    _tmp()
    memory_profile.save(
        "web:main", [{"slot": "进行中", "text": "周末重构前端", "at": NOW - 40 * DAY}]
    )

    retired = memory_profile.retire_stale("web:main", now=NOW)

    assert retired == ["周末重构前端"]
    assert memory_profile.items("web:main")[0]["retired"] is True


def test_retire_stale_keeps_recent():
    _tmp()
    memory_profile.save(
        "web:main", [{"slot": "进行中", "text": "周末重构前端", "at": NOW - 5 * DAY}]
    )
    assert memory_profile.retire_stale("web:main", now=NOW) == []


def test_retire_stale_never_touches_pinned():
    _tmp()
    memory_profile.save(
        "web:main",
        [{"slot": "进行中", "text": "周末重构前端", "at": NOW - 400 * DAY, "pinned": True}],
    )
    assert memory_profile.retire_stale("web:main", now=NOW) == []


def test_retire_stale_ignores_preference_slot():
    _tmp()
    memory_profile.save(
        "web:main", [{"slot": "偏好", "text": "爱喝可乐", "at": NOW - 400 * DAY}]
    )
    assert memory_profile.retire_stale("web:main", now=NOW) == []


def test_refresh_seen_keeps_it_alive():
    _tmp()
    memory_profile.save(
        "web:main", [{"slot": "进行中", "text": "周末重构前端", "at": NOW - 40 * DAY}]
    )

    touched = memory_profile.refresh_seen("web:main", "前端重构终于收尾了", now=NOW)

    assert touched == ["周末重构前端"]
    assert memory_profile.retire_stale("web:main", now=NOW) == []


def test_render_for_skips_retired_but_render_shows_it():
    _tmp()
    memory_profile.save(
        "web:main",
        [
            {"slot": "进行中", "text": "周末重构前端", "at": NOW - 40 * DAY},
            {"slot": "偏好", "text": "怕冷", "at": NOW},
        ],
    )
    memory_profile.retire_stale("web:main", now=NOW)

    injected = memory_profile.render_for("web:main", "今天有点怕冷", limit=600)
    assert "周末重构前端" not in injected
    assert "怕冷" in injected

    panel = memory_profile.render("web:main")
    assert "周末重构前端" in panel and "已过期" in panel


def test_save_preserves_ttl_state():
    _tmp()
    memory_profile.save(
        "web:main", [{"slot": "进行中", "text": "周末重构前端", "at": NOW - 40 * DAY}]
    )
    memory_profile.retire_stale("web:main", now=NOW)
    row = memory_profile.items("web:main")[0]
    assert row["retired"] is True

    # 面板保存只带 slot/text/at/pinned —— retired 要按「同槽位 + 同文本」继承回来
    memory_profile.save(
        "web:main", [{"slot": "进行中", "text": "周末重构前端", "at": row["at"]}]
    )
    assert memory_profile.items("web:main")[0]["retired"] is True
