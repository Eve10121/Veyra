r"""手机端壳的发版信息：读 `mobile\dist\version.json` + 那个 APK。

壳（Capacitor）启动 / 回前台时问 `/api/app/version`，发现 `versionCode` 比本地大就提示更新；
点更新时下 `/api/app/apk`（同样要令牌，不然谁都能拿你的安装包），下完调系统安装器。

`mobile\build-apk.ps1` 每次打包都会把 versionCode 加一，并在这里写一份 `version.json`。
"""

from __future__ import annotations

import json
from pathlib import Path

from paths import WORKSPACE

DIST_DIR = WORKSPACE / "mobile" / "dist"
APK_FILE = DIST_DIR / "veyra-debug.apk"
VERSION_FILE = DIST_DIR / "version.json"

APK_URL = "/api/app/apk"


def release() -> dict:
    """给客户端的发版信息；没打过包就返回 available=False（客户端就当没有更新）。"""
    info: dict = {"available": False, "url": APK_URL}
    try:
        # utf-8-sig：PowerShell 的 Set-Content -Encoding utf8 会带 BOM，普通 utf-8 读会炸
        raw = json.loads(VERSION_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return info
    if not isinstance(raw, dict):
        return info
    try:
        code = int(raw.get("versionCode") or 0)
    except (TypeError, ValueError):
        code = 0
    if code <= 0 or not APK_FILE.is_file():
        return info
    info.update(
        {
            "available": True,
            "versionCode": code,
            "versionName": str(raw.get("versionName") or ""),
            "notes": str(raw.get("notes") or ""),
            "size": APK_FILE.stat().st_size,
            "builtAt": str(raw.get("builtAt") or ""),
        }
    )
    return info


def apk_bytes() -> bytes | None:
    """安装包内容；没有就返回 None（路由那边回 404 + 说明）。"""
    try:
        return APK_FILE.read_bytes()
    except OSError:
        return None
