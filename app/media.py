r"""静态媒体：立绘文件查找与图片 MIME。

`chat_web`（`/api/meta` 里报告有没有头像）和 `server/routes_chat`（发文件）共用，
免得两边各写一份扩展名判断。
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from paths import ASSETS_DIR, DATA_DIR

AVATAR_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif")

# 每个会话自己的头像：data\media\avatars\<sha1(key)[:16]>.png
SESSION_AVATAR_DIR = Path(DATA_DIR) / "media" / "avatars"

# Windows 的 mimetypes 经常不认识 .webp（会退成 image/png），这里自己定死
IMAGE_MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def avatar_file() -> Path | None:
    for suffix in AVATAR_EXTS:
        candidate = ASSETS_DIR / f"figure{suffix}"
        if candidate.is_file():
            return candidate
    return None


def session_avatar_name(key: str) -> str:
    return hashlib.sha1(str(key or "").strip().encode("utf-8")).hexdigest()[:16] + ".png"


def session_avatar_file(key: str) -> Path | None:
    """某个会话自己的头像（PNG）；没有返回 None。"""
    text = str(key or "").strip()
    if not text:
        return None
    path = SESSION_AVATAR_DIR / session_avatar_name(text)
    return path if path.is_file() else None


def avatar_for(key: str = "") -> Path | None:
    """这个会话实际用的头像：会话自己的 > 全局立绘。"""
    return session_avatar_file(key) or avatar_file()


def mime_for(path: str | Path, default: str = "application/octet-stream") -> str:
    return IMAGE_MIME.get(Path(path).suffix.lower(), default)


# —— 主人的头像（2026-11-30）——
# 她自己的头像按会话存在 data\media\avatars，主人的只有一份（单用户），放这里。
# 没有这个文件 = 回到 emoji（🐾）。
USER_AVATAR = Path(DATA_DIR) / "media" / "user-avatar.png"


def user_avatar_file() -> Path | None:
    try:
        return USER_AVATAR if USER_AVATAR.is_file() else None
    except OSError:
        return None


def save_user_avatar(data: bytes) -> Path:
    """原子写：先写 .tmp 再替换，页面不会读到半张图。"""
    USER_AVATAR.parent.mkdir(parents=True, exist_ok=True)
    tmp = USER_AVATAR.with_suffix(".png.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, USER_AVATAR)
    return USER_AVATAR


def clear_user_avatar() -> bool:
    """删掉自定义头像，回到 🐾。本来就没有也返回 False（不报错）。"""
    try:
        USER_AVATAR.unlink()
        return True
    except OSError:
        return False
