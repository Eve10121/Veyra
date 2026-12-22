r"""桌面端更新检查：版本号解析/比较，以及 `check()` 对 GitHub 返回与缓存的处理。"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

from services import app_update


def test_app_version_matches_pyproject():
    import json
    from version import APP_VERSION

    root = Path(__file__).resolve().parents[2]
    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(
        rf'(?m)^version\s*=\s*"{re.escape(APP_VERSION)}"', text
    ), f"pyproject.toml 的 version 与 app/version.py 的 {APP_VERSION} 不一致"
    mobile_meta = json.loads((root / "mobile" / "version.json").read_text(encoding="utf-8-sig"))
    assert str(mobile_meta.get("versionName") or "").strip() == APP_VERSION, (
        f"mobile/version.json 的 versionName ({mobile_meta.get('versionName')}) "
        f"与 app/version.py 的 {APP_VERSION} 不一致"
    )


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


def test_proxy_config_is_used_for_update_downloads():
    old = dict(app_update._proxy_cfg)
    old_kwargs = app_update.net_proxy.httpx_kwargs
    try:
        app_update.set_proxy("custom", "http://127.0.0.1:7897")
        kwargs = app_update._proxy_kwargs("https://github.com/Eve10121/Veyra")
        assert kwargs["proxy"] == "http://127.0.0.1:7897"
        assert kwargs["trust_env"] is False

        app_update.set_proxy("direct")
        kwargs = app_update._proxy_kwargs("https://github.com/Eve10121/Veyra")
        assert "proxy" not in kwargs

        # 跟随系统代理、但系统没探测到：必须直连，不能拿手填地址兜底
        app_update.net_proxy.httpx_kwargs = lambda *a, **k: {"trust_env": False}
        app_update.set_proxy("system", "http://127.0.0.1:7897")
        kwargs = app_update._proxy_kwargs("https://github.com/Eve10121/Veyra")
        assert "proxy" not in kwargs

        # 系统探测到了才用系统代理
        app_update.net_proxy.httpx_kwargs = lambda *a, **k: {
            "trust_env": False,
            "proxy": "http://127.0.0.1:1080",
        }
        kwargs = app_update._proxy_kwargs("https://github.com/Eve10121/Veyra")
        assert kwargs["proxy"] == "http://127.0.0.1:1080"
    finally:
        app_update.net_proxy.httpx_kwargs = old_kwargs
        app_update._proxy_cfg.update(old)


def test_download_pause_resume_cancel_state():
    old_state = dict(app_update._state)
    old_token = app_update._dl_token
    try:
        app_update._state.update(
            state="downloading", downloaded=10, total=100, percent=10, version="0.2.0"
        )
        ok, _, st = app_update.pause_download()
        assert ok and st["state"] == "paused"

        ok, _, st = app_update.resume_download()
        assert ok and st["state"] == "downloading"

        ok, _, st = app_update.cancel_download()
        assert ok and st["state"] == "cancelled"

        ok, _, st = app_update.pause_download()
        assert not ok and st["state"] == "cancelled"
    finally:
        app_update._pause_event.clear()
        app_update._cancel_event.clear()
        app_update._dl_token = old_token
        app_update._state.clear()
        app_update._state.update(old_state)


def test_download_worker_pauses_and_resumes():
    import threading
    import time

    chunks = [b"x" * 65536 for _ in range(40)]
    old_stream = app_update.httpx.stream
    old_validate = app_update._validate_package
    old_token = app_update._dl_token
    old_state = dict(app_update._state)

    class _FakeResponse:
        status_code = 200
        headers = {"Content-Length": str(sum(len(c) for c in chunks))}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def iter_bytes(self, chunk_size=0):
            for chunk in chunks:
                time.sleep(0.02)
                yield chunk

        def close(self):
            pass

    app_update.httpx.stream = lambda *a, **k: _FakeResponse()
    app_update._validate_package = lambda path, mode: (True, "")
    app_update._dl_token = 1
    app_update._pause_event.clear()
    app_update._cancel_event.clear()
    app_update._state.update(
        state="downloading", downloaded=0, total=0, percent=0, version="0.2.0",
        mode="portable", asset_name="test-pause.zip", file_path="", error="",
    )
    worker = threading.Thread(
        target=app_update._download_worker,
        args=(1, "0.2.0", "portable", "test-pause.zip", "https://example.com/x.zip", 0),
        daemon=True,
    )
    worker.start()
    try:
        deadline = time.time() + 3
        while app_update.update_state()["downloaded"] == 0 and time.time() < deadline:
            time.sleep(0.01)
        assert app_update.pause_download()[0]
        deadline = time.time() + 1
        while app_update.update_state()["state"] != "paused" and time.time() < deadline:
            time.sleep(0.01)
        before = app_update.update_state()["downloaded"]
        time.sleep(0.15)
        assert app_update.update_state()["downloaded"] == before, "暂停后不应继续写入"

        assert app_update.resume_download()[0]
        worker.join(timeout=10)
        deadline = time.time() + 5
        while app_update.update_state()["state"] not in ("ready", "failed") and time.time() < deadline:
            time.sleep(0.02)
        st = app_update.update_state()
        assert st["state"] == "ready", st
        assert Path(st["file_path"]).is_file()
        Path(st["file_path"]).unlink(missing_ok=True)
    finally:
        app_update.httpx.stream = old_stream
        app_update._validate_package = old_validate
        app_update._pause_event.clear()
        app_update._cancel_event.clear()
        app_update._dl_token = old_token
        app_update._state.clear()
        app_update._state.update(old_state)


def test_build_apply_script_contains_safety_flags():
    inst_script = app_update._build_apply_script(
        "installer",
        Path(r"C:\Temp\Veyra-0.2.0-win64-setup.exe"),
        Path(r"C:\Users\alice\AppData\Local\Veyra"),
        Path(r"C:\Users\alice\AppData\Local\Veyra\data\logs\update.log"),
        12345,
    )
    assert "/VERYSILENT" in inst_script
    assert "'/DIR=\"' + 'C:\\Users\\alice\\AppData\\Local\\Veyra' + '\"'" in inst_script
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
