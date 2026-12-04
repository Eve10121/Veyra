"""发版信息：没有包 / 有包 / 坏 json / 缺 APK / versionCode 为 0 五种情况。"""

from __future__ import annotations

import json
from pathlib import Path

from services import app_release

from tests.test_persistence import scratch


def _use(tmp: Path) -> None:
    app_release.DIST_DIR = tmp
    app_release.VERSION_FILE = tmp / "version.json"
    app_release.APK_FILE = tmp / "veyra-debug.apk"


def test_no_release_when_nothing_built():
    _use(scratch())
    info = app_release.release()
    assert info["available"] is False
    assert info["url"] == "/api/app/apk"
    assert app_release.apk_bytes() is None


def test_release_reads_version_json():
    tmp = scratch()
    _use(tmp)
    (tmp / "veyra-debug.apk").write_bytes(b"PK\x03\x04fake")
    (tmp / "version.json").write_text(
        json.dumps(
            {
                "versionCode": 7,
                "versionName": "1.3",
                "notes": "修了切后台掉线",
                "builtAt": "2026-11-16T18:00:00",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    info = app_release.release()
    assert info["available"] is True
    assert info["versionCode"] == 7
    assert info["versionName"] == "1.3"
    assert info["notes"] == "修了切后台掉线"
    assert info["size"] == len(b"PK\x03\x04fake")
    assert app_release.apk_bytes() == b"PK\x03\x04fake"


def test_broken_json_means_no_release():
    tmp = scratch()
    _use(tmp)
    (tmp / "veyra-debug.apk").write_bytes(b"x")
    (tmp / "version.json").write_text("{ not json", encoding="utf-8")
    assert app_release.release()["available"] is False


def test_missing_apk_means_no_release():
    tmp = scratch()
    _use(tmp)
    (tmp / "version.json").write_text(
        json.dumps({"versionCode": 3, "versionName": "1.1"}), encoding="utf-8"
    )
    assert app_release.release()["available"] is False


def test_zero_version_code_is_ignored():
    tmp = scratch()
    _use(tmp)
    (tmp / "veyra-debug.apk").write_bytes(b"x")
    (tmp / "version.json").write_text(
        json.dumps({"versionCode": 0, "versionName": "0.1"}), encoding="utf-8"
    )
    assert app_release.release()["available"] is False


def test_version_json_with_bom_is_readable():
    """PowerShell 的 Set-Content -Encoding utf8 会带 BOM，不能因此读不出来。"""
    tmp = scratch()
    _use(tmp)
    (tmp / "veyra-debug.apk").write_bytes(b"PK")
    (tmp / "version.json").write_text(
        json.dumps({"versionCode": 9, "versionName": "1.5"}), encoding="utf-8-sig"
    )
    info = app_release.release()
    assert info["available"] is True
    assert info["versionCode"] == 9
