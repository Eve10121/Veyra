r"""桌面端更新检查：问 GitHub Releases 要最新版本，跟本地 `APP_VERSION` 比。

- 纯标准库（urllib），不引第三方依赖；离线 / 代理挂了就返回 `ok=False`，不抛异常。
- 结果缓存 10 分钟：未认证的 GitHub API 是 60 次/小时，不能每次开设置都打。
- 仓库默认 `Eve10121/Veyra`，fork 可以用环境变量 `VEYRA_RELEASES_REPO` 覆盖。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

from version import APP_VERSION

REPO = os.environ.get("VEYRA_RELEASES_REPO", "Eve10121/Veyra").strip() or "Eve10121/Veyra"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
TIMEOUT = 6.0
CACHE_TTL = 600.0

_cache: dict = {"at": 0.0, "data": None}


def parse_version(text: str) -> tuple[int, ...]:
    """`v0.1.10` / `0.1.9-beta` → `(0, 1, 10)`；认不出来返回空元组。"""
    raw = str(text or "").strip().lstrip("vV")
    parts: list[int] = []
    for chunk in raw.split("."):
        digits = ""
        for char in chunk:
            if not char.isdigit():
                break
            digits += char
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def is_newer(latest: str, current: str) -> bool:
    """按数字段比较版本；任一侧认不出来就当「不是新版」。"""
    new, old = parse_version(latest), parse_version(current)
    if not new or not old:
        return False
    width = max(len(new), len(old))
    return new + (0,) * (width - len(new)) > old + (0,) * (width - len(old))


def _fetch() -> dict:
    request = urllib.request.Request(
        API,
        headers={
            "User-Agent": f"Veyra/{APP_VERSION}",
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def check(refresh: bool = False) -> dict:
    now = time.time()
    cached = _cache.get("data")
    if not refresh and isinstance(cached, dict) and now - float(_cache.get("at") or 0) < CACHE_TTL:
        return dict(cached)

    result: dict = {
        "ok": True,
        "current": APP_VERSION,
        "latest": "",
        "has_update": False,
        "url": "",
        "published_at": "",
        "notes": "",
        "error": "",
    }
    try:
        data = _fetch()
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        result["ok"] = False
        result["error"] = str(exc) or "网络不可用"
        return result

    if not isinstance(data, dict):
        result["ok"] = False
        result["error"] = "GitHub 返回格式不对"
        return result

    tag = str(data.get("tag_name") or "")
    result["latest"] = tag.lstrip("vV")
    result["url"] = str(data.get("html_url") or "")
    result["published_at"] = str(data.get("published_at") or "")
    result["notes"] = str(data.get("body") or "").strip()[:600]
    result["has_update"] = bool(result["latest"]) and is_newer(tag, APP_VERSION)
    _cache.update({"at": now, "data": dict(result)})
    return result
