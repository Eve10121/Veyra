r"""界面偏好路由：GET /api/ui（读）、POST /api/ui（保存）。"""

from __future__ import annotations

import os
from urllib.parse import unquote

from services import i18n_packs, ui_prefs

from .http import json_reply, read_json, send_bytes


def register(router) -> None:
    router.get("/api/ui")(get_ui)
    router.post("/api/ui")(update_ui)
    router.get("/api/remote")(get_remote)
    router.post("/api/remote")(update_remote)
    router.get("/api/cache")(get_cache)
    router.post("/api/cache/clear")(clear_cache)
    # 语言包：/api/i18n/ja → data\i18n 或 app\i18n 下的 ja.json（合并后的）
    router.prefix("/api/i18n/")(get_i18n_pack)
    # 本地自定义字体：/api/fonts/<name>.ttf → data\fonts\<name>.ttf
    router.prefix("/api/fonts/")(get_font)


def get_ui(handler) -> None:
    json_reply(handler, ui_prefs.describe())


def get_i18n_pack(handler) -> None:
    """取一个语言包；代码不认识就 404（前端按「保持中文」处理）。"""
    code = handler.path.split("?", 1)[0][len("/api/i18n/"):].strip().strip("/")
    pack = i18n_packs.load_pack(code)
    if not pack:
        json_reply(handler, {"error": "没有这个语言包"}, 404)
        return
    json_reply(handler, pack)


def get_font(handler) -> None:
    """提供 data\\fonts 下的本地字体文件（强缓存，单段文件名防穿越）。"""
    raw = handler.path.split("?", 1)[0][len("/api/fonts/"):].strip().strip("/")
    name = unquote(raw)
    hit = ui_prefs.resolve_font(name)
    if not hit:
        json_reply(handler, {"error": "没有这个字体文件"}, 404)
        return
    path, mime = hit
    send_bytes(handler, path.read_bytes(), mime, cache="public, max-age=31536000, immutable")


def _bridge(handler):
    return getattr(handler, "bridge", None)


def get_cache(handler) -> None:
    bridge = _bridge(handler)
    if bridge is None:
        json_reply(handler, {"error": "服务未初始化"}, 500)
        return
    json_reply(handler, bridge.cache_stats())


def clear_cache(handler) -> None:
    bridge = _bridge(handler)
    if bridge is None:
        json_reply(handler, {"error": "服务未初始化"}, 500)
        return
    kind = str(read_json(handler).get("kind") or "").strip()
    if kind == "images":
        result = bridge.clear_image_cache()
    elif kind == "text":
        result = bridge.clear_text_cache()
    elif kind == "tts":
        result = bridge.clear_tts_cache()
    else:
        json_reply(handler, {"error": "kind 只能是 images / text / tts"}, 400)
        return
    result["stats"] = bridge.cache_stats()
    json_reply(handler, result, 200 if result.get("ok") else 409)


def _remote(handler):
    bridge = getattr(handler, "bridge", None)
    return getattr(bridge, "remote", None)


def get_remote(handler) -> None:
    remote = _remote(handler)
    prefs = ui_prefs.load()
    payload = {
        "enabled": bool(prefs.get("remote_access")),
        # 用户自己填的地址（留空 = 用自动探测的）
        "custom_url": str(prefs.get("remote_url") or ""),
    }
    if remote is None:
        payload.update({"running": False, "urls": [], "error": "远程服务未初始化"})
    else:
        payload.update(remote.status())
    json_reply(handler, payload)


def update_remote(handler) -> None:
    payload = read_json(handler)
    remote = _remote(handler)
    if remote is None:
        json_reply(handler, {"error": "远程服务未初始化"}, 500)
        return
    # 只改地址时不要顺手把开关关掉：enabled 缺省 = 不动
    if "url" in payload:
        try:
            ui_prefs.save({"remote_url": str(payload.get("url") or "")})
        except (ValueError, OSError) as exc:
            json_reply(handler, {"error": str(exc)}, 400)
            return
    if "enabled" in payload:
        enabled = bool(payload.get("enabled"))
        try:
            ui_prefs.save({"remote_access": enabled})
        except (ValueError, OSError) as exc:
            json_reply(handler, {"error": str(exc)}, 400)
            return
        if enabled and not remote.start(handler.__class__):
            # 端口全被占用：别留下「偏好开着但监听没起来」的假象
            try:
                ui_prefs.save({"remote_access": False})
            except (ValueError, OSError):
                pass
            json_reply(handler, {"error": remote.error or "端口被占用"}, 500)
            return
        if not enabled:
            remote.stop()
    prefs = ui_prefs.load()
    result = {"ok": True, "enabled": bool(prefs.get("remote_access"))}
    result.update(remote.status())
    result["custom_url"] = str(prefs.get("remote_url") or "")
    json_reply(handler, result)


BUBBLE_KEYS = ("pet_bubble_font", "pet_bubble_width", "pet_width", "pet_model", "pet_roam_enabled")


def update_ui(handler) -> None:
    patch = read_json(handler)
    # save() 返回的是「合并后的全量」，不能用它判断这次改了什么；先留一份旧的来比数值
    previous = ui_prefs.load()
    try:
        values = ui_prefs.save(patch)
    except ValueError as exc:
        json_reply(handler, {"error": str(exc)}, 400)
        return
    except OSError as exc:
        json_reply(handler, {"error": f"没写进 data\\config：{exc}"}, 500)
        return
    monitor = getattr(getattr(handler, "bridge", None), "hotkey_monitor", None)
    if monitor is not None:
        monitor.update_preferences(values)
    # 桌宠开关要立刻生效：开就拉起进程，关就结束它（仅 Windows 支持）
    bridge = getattr(handler, "bridge", None)
    if bridge is not None and "pet_enabled" in values:
        if os.name != "nt":
            shown = False
        else:
            try:
                shown = bridge.set_pet_enabled(bool(values["pet_enabled"]))
            except Exception:  # noqa: BLE001 - 桌宠出问题不能拖垮保存
                shown = False
        values["pet_shown"] = shown
    # 气泡字号/宽度/桌宠大小/形象都要重开桌宠才生效（窗宽和模型都是宿主启动时定的）。
    # 只有「这次提交了这些键、而且值真的变了」才重开：
    # 否则改个语言、或者原样点保存，都会白白把桌宠重启一次。
    # 注意这里直接比原值：pet_model 是字符串，不能 float()。
    changed_style = any(
        key in patch and values.get(key) != previous.get(key)
        for key in BUBBLE_KEYS
    )
    if bridge is not None and changed_style:
        try:
            values["pet_restarted"] = bridge.apply_pet_style()
        except Exception:  # noqa: BLE001
            values["pet_restarted"] = False
    payload = ui_prefs.describe()
    payload["ok"] = True
    payload["values"] = values
    json_reply(handler, payload)
