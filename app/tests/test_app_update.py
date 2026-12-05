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


def test_install_mode_detection():
    import os
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        if os.name != "nt":
            assert app_update.install_mode(root) == "unsupported"
            return

        assert app_update.install_mode(root) == "unsupported"
        (root / "Veyra.exe").write_bytes(b"MZ")
        assert app_update.install_mode(root) == "portable"
        (root / "unins000.exe").write_bytes(b"MZ")
        assert app_update.install_mode(root) == "installer"
        (root / ".git").mkdir()
        assert app_update.install_mode(root) == "git"


def test_pick_asset_and_can_apply():
    assets = [
        {
            "name": "Veyra-0.2.0-win64-setup.exe",
            "browser_download_url": "https://github.com/Eve10121/Veyra/releases/download/v0.2.0/Veyra-0.2.0-win64-setup.exe",
            "size": 24_000_000,
        },
        {
            "name": "Veyra-0.2.0-win64-portable.zip",
            "browser_download_url": "https://github.com/Eve10121/Veyra/releases/download/v0.2.0/Veyra-0.2.0-win64-portable.zip",
            "size": 26_000_000,
        },
    ]
    inst = app_update._pick_asset(assets, "installer")
    assert inst["name"].endswith("-win64-setup.exe")
    port = app_update._pick_asset(assets, "portable")
    assert port["name"].endswith("-win64-portable.zip")
    assert app_update._pick_asset(assets, "git") == {}


def test_validate_package_checks_pe_and_zip():
    import tempfile
    import zipfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        bad_exe = root / "bad.exe"
        bad_exe.write_bytes(b"NO" + b"\x00" * (120 * 1024))
        ok, _ = app_update._validate_package(bad_exe, "installer")
        assert not ok

        good_exe = root / "good.exe"
        good_exe.write_bytes(b"MZ" + b"\x00" * (120 * 1024))
        ok2, err2 = app_update._validate_package(good_exe, "installer")
        assert ok2 and not err2

        good_zip = root / "good.zip"
        with zipfile.ZipFile(good_zip, "w") as zf:
            zf.writestr("Veyra.exe", b"MZ" + b"\x00" * (120 * 1024))
        ok3, err3 = app_update._validate_package(good_zip, "portable")
        assert ok3 and not err3


def test_build_apply_script_contains_safety_flags():
    inst_script = app_update._build_apply_script(
        "installer",
        Path(r"C:\Temp\Veyra-0.2.0-win64-setup.exe"),
        Path(r"C:\Users\alice\AppData\Local\Veyra"),
        Path(r"C:\Users\alice\AppData\Local\Veyra\data\logs\update.log"),
        12345,
    )
    assert "/VERYSILENT" in inst_script
    assert "/DIR=C:\\Users\\alice\\AppData\\Local\\Veyra" in inst_script
    assert "old pid=12345" in inst_script

    port_script = app_update._build_apply_script(
        "portable",
        Path(r"C:\Temp\Veyra-0.2.0-win64-portable.zip"),
        Path(r"D:\Apps\Veyra"),
        Path(r"D:\Apps\Veyra\data\logs\update.log"),
        12345,
    )
    assert "Expand-Archive" in port_script
    assert "$_.Name -eq '.env'" in port_script
    assert "$_.Name -eq 'data'" in port_script
