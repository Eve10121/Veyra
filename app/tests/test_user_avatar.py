"""主人头像的存取（2026-11-30）。

只有一份（单用户），放在 `data\\media\\user-avatar.png`；没有这个文件就回到 🐾。
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import media
from tests.support import test_tmp_root


def _tmp(name: str) -> Path:
    base = test_tmp_root() / f"user_avatar_{name}"
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True, exist_ok=True)
    return base


def test_user_avatar_roundtrip():
    base = _tmp("roundtrip")
    real = media.USER_AVATAR
    media.USER_AVATAR = base / "user-avatar.png"
    try:
        assert media.user_avatar_file() is None
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
        path = media.save_user_avatar(png)
        assert path.is_file() and path.read_bytes() == png
        assert media.user_avatar_file() == path
        assert media.clear_user_avatar() is True
        assert media.user_avatar_file() is None
        # 本来就没有时，clear 返回 False 而不是报错
        assert media.clear_user_avatar() is False
    finally:
        media.USER_AVATAR = real
        shutil.rmtree(base, ignore_errors=True)


def test_save_overwrites_and_leaves_no_tmp():
    base = _tmp("overwrite")
    real = media.USER_AVATAR
    media.USER_AVATAR = base / "user-avatar.png"
    try:
        media.save_user_avatar(b"a")
        media.save_user_avatar(b"b")
        assert media.USER_AVATAR.read_bytes() == b"b"
        assert not media.USER_AVATAR.with_suffix(".png.tmp").exists()
    finally:
        media.USER_AVATAR = real
        shutil.rmtree(base, ignore_errors=True)
