r"""桌面端更新检查：版本号解析/比较，以及 `check()` 对 GitHub 返回与缓存的处理。"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

from services import app_update


def test_app_version_matches_pyproject():
    from version import APP_VERSION

    root = Path(__file__).resolve().parents[2]
    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(
        rf'(?m)^version\s*=\s*"{re.escape(APP_VERSION)}"', text
    ), f"pyproject.toml 的 version 与 app/version.py 的 {APP_VERSION} 不一致"


def test_bump_version_helpers():
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(
        "bump_version", root / "tools" / "bump-version.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.next_version("0.1.7", "patch") == "0.1.8"
    assert module.next_version("0.1.7", "minor") == "0.2.0"
    assert module.next_version("0.1.7", "major") == "1.0.0"


def test_parse_and_compare_versions():
    assert app_update.parse_version("v0.1.10") == (0, 1, 10)
    assert app_update.parse_version("0.1.9-beta") == (0, 1, 9)
    assert app_update.parse_version("") == ()
    assert app_update.is_newer("v0.1.10", "0.1.9")
    assert not app_update.is_newer("v0.1.9", "0.1.10")
    assert not app_update.is_newer("v0.1.9", "0.1.9")
    assert not app_update.is_newer("nonsense", "0.1.9")


def test_check_reports_update_caches_and_survives_failure():
    old_version, old_fetch = app_update.APP_VERSION, app_update._fetch
    calls = {"n": 0}

    def fake_fetch():
        calls["n"] += 1
        return {
            "tag_name": "v0.2.0",
            "html_url": "https://example.com/release",
            "published_at": "2026-12-05T00:00:00Z",
            "body": "notes",
        }

    def boom():
        raise OSError("offline")

    app_update.APP_VERSION = "0.1.7"
    app_update._fetch = fake_fetch
    app_update._cache.update({"at": 0.0, "data": None})
    try:
        first = app_update.check(refresh=True)
        assert first["ok"] and first["has_update"]
        assert first["latest"] == "0.2.0"
        assert first["url"].endswith("/release")

        # 10 分钟缓存内不再打 GitHub
        cached = app_update.check()
        assert cached["has_update"] and calls["n"] == 1

        # 网络失败要如实报错，且不覆盖缓存
        app_update._fetch = boom
        app_update._cache.update({"at": 0.0, "data": None})
        failed = app_update.check(refresh=True)
        assert not failed["ok"] and "offline" in failed["error"]
    finally:
        app_update.APP_VERSION = old_version
        app_update._fetch = old_fetch
        app_update._cache.update({"at": 0.0, "data": None})
