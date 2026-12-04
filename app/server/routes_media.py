r"""头像、聊天缓存图片与图标路由：favicon、媒体缓存、角色与用户头像读写。"""

from __future__ import annotations

import base64
import logging
from urllib.parse import parse_qs, urlparse

from media import (
    SESSION_AVATAR_DIR,
    avatar_for,
    clear_user_avatar,
    mime_for,
    save_user_avatar,
    session_avatar_name,
    user_avatar_file,
)
from paths import ASSETS_DIR
from services import chat_media

from .http import json_reply, read_json, send_bytes

logger = logging.getLogger("routes.media")

AVATAR_PATHS = ("/avatar.png", "/avatar.jpg", "/figure")


def register(router) -> None:
    router.prefix("/api/media/")(media_asset)
    for path in AVATAR_PATHS:
        router.get(path)(avatar)
    router.post("/api/avatar")(upload_avatar)
    router.get("/user-avatar.png")(user_avatar)
    router.post("/api/user-avatar")(upload_user_avatar)
    router.get("/favicon.ico")(favicon)


def favicon(handler) -> None:
    """标签页 / Chrome 应用窗口的图标：统一发 `assets\\app.ico`。"""
    path = ASSETS_DIR / "app.ico"
    if not path.is_file():
        handler.send_error(204)
        return
    try:
        data = path.read_bytes()
    except OSError:
        handler.send_error(204)
        return
    send_bytes(handler, data, "image/x-icon", cache="max-age=300")


def media_asset(handler) -> None:
    """聊天图片缓存：/api/media/<id>（仍然走 /api 令牌）。"""
    name = handler.path.split("?", 1)[0][len("/api/media/") :]
    path = chat_media.resolve(name)
    if path is None:
        handler.send_error(404)
        return
    try:
        data = path.read_bytes()
    except OSError:
        handler.send_error(404)
        return
    send_bytes(handler, data, chat_media.mime_for(path), cache="max-age=86400")


def avatar(handler) -> None:
    # ?key=<会话> 就发那个会话自己的头像，没有就回落到全局立绘
    key = (parse_qs(urlparse(handler.path).query).get("key") or [""])[0]
    source = avatar_for(key)
    if source is None:
        handler.send_error(404)
        return
    try:
        data = source.read_bytes()
    except OSError:
        handler.send_error(404)
        return
    send_bytes(handler, data, mime_for(source), cache="max-age=300")


def upload_avatar(handler) -> None:
    """收一张裁剪好的 PNG，直接落成 assets\\figure.png（页面里的 /avatar.png 就是它）。"""
    payload = read_json(handler) or {}
    data = str(payload.get("data") or "")
    prefix = "data:image/png;base64,"
    if not data.startswith(prefix):
        json_reply(handler, {"error": "只收 PNG（前端裁剪后的图）"}, 400)
        return
    try:
        raw = base64.b64decode(data[len(prefix):], validate=True)
    except Exception:  # noqa: BLE001 - 解不开就是坏数据
        json_reply(handler, {"error": "图片数据解不开"}, 400)
        return
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        json_reply(handler, {"error": "这不是一张有效的 PNG"}, 400)
        return
    if len(raw) > 12 * 1024 * 1024:
        json_reply(handler, {"error": "图片太大了（超过 12MB）"}, 400)
        return
    key = str(payload.get("key") or "").strip()
    if key:
        try:
            target = SESSION_AVATAR_DIR / session_avatar_name(key)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        except OSError as exc:
            json_reply(handler, {"error": f"写不进 data：{exc}"}, 500)
            return
        logger.info("会话头像已更新：%s（%d 字节）", target, len(raw))
        json_reply(handler, {"ok": True, "bytes": len(raw), "session": key})
        return
    try:
        for ext in (".jpg", ".jpeg"):
            old = ASSETS_DIR / f"figure{ext}"
            if old.is_file():
                old.replace(old.with_name(f"figure{ext}.bak"))
        target = ASSETS_DIR / "figure.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    except OSError as exc:
        json_reply(handler, {"error": f"写不进 assets：{exc}"}, 500)
        return
    logger.info("头像已更新：%s（%d 字节）", target, len(raw))
    json_reply(handler, {"ok": True, "bytes": len(raw)})


def user_avatar(handler) -> None:
    """主人的头像：没有自定义就 404，页面回落到 🐾。"""
    source = user_avatar_file()
    if source is None:
        handler.send_error(404)
        return
    try:
        data = source.read_bytes()
    except OSError:
        handler.send_error(404)
        return
    send_bytes(handler, data, "image/png", cache="max-age=300")


def upload_user_avatar(handler) -> None:
    """换主人头像：`{"data": "data:image/png;base64,…"}`；`{"reset": true}` 回默认。"""
    payload = read_json(handler) or {}
    if payload.get("reset"):
        cleared = clear_user_avatar()
        logger.info("用户头像已恢复默认（%s）", "删掉了旧图" if cleared else "本来就没有")
        json_reply(handler, {"ok": True, "reset": True, "cleared": cleared})
        return
    data = str(payload.get("data") or "")
    prefix = "data:image/png;base64,"
    if not data.startswith(prefix):
        json_reply(handler, {"error": "只收 PNG（前端裁剪后的图）"}, 400)
        return
    try:
        raw = base64.b64decode(data[len(prefix):], validate=True)
    except Exception:  # noqa: BLE001 - 解不开就是坏数据
        json_reply(handler, {"error": "图片数据解不开"}, 400)
        return
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        json_reply(handler, {"error": "这不是一张有效的 PNG"}, 400)
        return
    if len(raw) > 12 * 1024 * 1024:
        json_reply(handler, {"error": "图片太大了（超过 12MB）"}, 400)
        return
    try:
        target = save_user_avatar(raw)
    except OSError as exc:
        json_reply(handler, {"error": f"写不进 data：{exc}"}, 500)
        return
    logger.info("用户头像已更新：%s（%d 字节）", target, len(raw))
    json_reply(handler, {"ok": True, "bytes": len(raw)})
