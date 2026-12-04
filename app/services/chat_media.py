r"""聊天图片缓存：把用户发的图、她生成的图落到 data\media\chat\。

会话 JSON 里只存图片引用（id / mime），页面通过 `/api/media/<id>` 取图；
这样重进软件、换手机、翻历史都还能看到图。

注意：这个模块只负责「存/取/给 URL」，不判断谁能看——鉴权仍由
`services/auth.py` 的 `/api/*` 令牌统一负责。
"""

from __future__ import annotations

import os
import re
import secrets
import time
from pathlib import Path

from paths import DATA_DIR

MEDIA_DIR = DATA_DIR / "media" / "chat"
# id = 16 位十六进制时间戳 + 8 位随机 + 扩展名；只允许这一种形状
SAFE_ID = re.compile(r"^[0-9a-f]{16,32}\.(png|jpg|jpeg|webp|gif)$")

MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def _sniff_ext(data: bytes) -> str:
    """按文件头判断格式；判断不出就看是不是 JPEG 之外的常见图。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return "png"


def save(data: bytes, mime: str = "") -> dict:
    """写一张图，返回可塞进会话 JSON 的引用。"""
    ext = _sniff_ext(data)
    name = f"{int(time.time() * 1000):x}{secrets.token_hex(4)}.{ext}"
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    target = MEDIA_DIR / name
    tmp = MEDIA_DIR / (name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)
    return {"id": name, "mime": mime or MIME_BY_EXT.get(f".{ext}", "image/png"), "bytes": len(data)}


def url(ref) -> str:
    """引用 → 页面能直接放进 <img src> 的地址。"""
    name = ref.get("id") if isinstance(ref, dict) else str(ref)
    return f"/api/media/{name}"


def resolve(name: str) -> Path | None:
    """id → 文件路径；不合法/不存在都返回 None。"""
    if not SAFE_ID.match(name or ""):
        return None
    root = MEDIA_DIR.resolve()
    target = (root / name).resolve()
    if root not in target.parents:
        return None
    return target if target.is_file() else None


def stats() -> dict:
    """图片缓存有多少张、占多少字节。"""
    try:
        files = [path for path in MEDIA_DIR.iterdir() if path.is_file()]
    except OSError:
        files = []
    total = 0
    for path in files:
        try:
            total += path.stat().st_size
        except OSError:
            pass
    return {"count": len(files), "bytes": total, "path": str(MEDIA_DIR)}


def clear() -> int:
    """删掉缓存目录里的所有文件，返回删掉的个数。"""
    try:
        files = [path for path in MEDIA_DIR.iterdir() if path.is_file()]
    except OSError:
        return 0
    removed = 0
    for path in files:
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def mime_for(path: Path) -> str:
    return MIME_BY_EXT.get(path.suffix.lower(), "application/octet-stream")


__all__ = ["MEDIA_DIR", "save", "url", "resolve", "mime_for", "stats", "clear"]
