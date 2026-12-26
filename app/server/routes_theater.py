r"""剧场模式（Theater / RP）HTTP 与流式 SSE 路由。

与伙伴主路由完全独立，不触碰 Bridge.submit / EventBus / 主记忆。
所有接口由 chat_web.Handler.auth.guard 自动保护（Token + Host/Origin 校验）。
"""

from __future__ import annotations

import json
import logging
from urllib.parse import parse_qs, unquote, urlparse

from services import theater, theater_extensions, theater_lorebooks, theater_presets

from .http import json_reply, read_json, send_bytes

logger = logging.getLogger("routes.theater")


def register(router) -> None:
    router.get("/api/theater/cards")(list_cards)
    router.post("/api/theater/cards/save")(save_card)
    router.post("/api/theater/cards/delete")(delete_card)

    router.get("/api/theater/sessions")(list_sessions)
    router.get("/api/theater/session")(get_session)
    router.post("/api/theater/sessions/save")(save_session)
    router.post("/api/theater/sessions/delete")(delete_session)

    router.get("/api/theater/config")(get_config)
    router.post("/api/theater/config")(save_config)
    router.post("/api/theater/config/test")(test_connection)
    router.post("/api/theater/models")(list_models)

    router.post("/api/theater/chat/stream")(chat_stream)
    router.post("/api/theater/chat/abort")(chat_abort)
    router.post("/api/theater/chat/complete")(chat_complete)

    router.post("/api/theater/sync/diff")(sync_diff)
    router.post("/api/theater/sync/push")(sync_push)
    router.get("/api/theater/sync/export-api")(sync_export_api)

    # 世界书（Lorebook / World Info）
    router.get("/api/theater/lorebooks")(list_lorebooks)
    router.post("/api/theater/lorebooks")(save_lorebook)
    router.prefix("/api/theater/lorebooks/")(dispatch_lorebook_item)

    # 酒馆预设（Chat Completion Preset）
    router.get("/api/theater/presets")(list_presets)
    router.post("/api/theater/presets")(save_preset)
    router.prefix("/api/theater/presets/")(dispatch_preset_item)

    # SillyTavern 剧场扩展托管与全局设置
    router.get("/api/theater/extensions")(list_extensions)
    router.post("/api/theater/extensions/install")(install_extension)
    router.prefix("/api/theater/extensions/")(dispatch_extension_subpath)

    router.get("/api/theater/extension-settings")(get_extension_settings)
    router.put("/api/theater/extension-settings")(save_extension_settings)
    router.post("/api/theater/extension-settings")(save_extension_settings)

    # SillyTavern 副 API 服务端转发兼容
    router.post("/api/backends/chat-completions/generate")(proxy_st_generate)


def list_cards(handler) -> None:
    json_reply(handler, {"ok": True, "cards": theater.list_cards()})


def save_card(handler) -> None:
    body = read_json(handler)
    try:
        card = theater.save_card(body)
    except ValueError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
        return
    json_reply(handler, {"ok": True, "card": card})


def delete_card(handler) -> None:
    body = read_json(handler)
    card_id = str(body.get("id") or "").strip()
    if not card_id:
        json_reply(handler, {"ok": False, "error": "缺少角色卡 id"}, status=400)
        return
    try:
        removed = theater.delete_card(card_id)
    except ValueError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
        return
    json_reply(handler, {"ok": True, "deleted": removed})


def list_sessions(handler) -> None:
    query = parse_qs(urlparse(handler.path).query)
    card_id = (query.get("card_id") or [""])[0]
    json_reply(handler, {"ok": True, "sessions": theater.list_sessions(card_id=card_id)})


def get_session(handler) -> None:
    query = parse_qs(urlparse(handler.path).query)
    session_id = (query.get("id") or [""])[0]
    if not session_id:
        json_reply(handler, {"ok": False, "error": "缺少会话 id"}, status=400)
        return
    try:
        session = theater.get_session(session_id)
    except ValueError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
        return
    if session is None or session.get("deleted"):
        json_reply(handler, {"ok": False, "error": "会话不存在"}, status=404)
        return
    json_reply(handler, {"ok": True, "session": session})


def save_session(handler) -> None:
    body = read_json(handler)
    try:
        session = theater.save_session(body)
    except ValueError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
        return
    json_reply(handler, {"ok": True, "session": session})


def delete_session(handler) -> None:
    body = read_json(handler)
    session_id = str(body.get("id") or "").strip()
    if not session_id:
        json_reply(handler, {"ok": False, "error": "缺少会话 id"}, status=400)
        return
    try:
        removed = theater.delete_session(session_id)
    except ValueError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
        return
    json_reply(handler, {"ok": True, "deleted": removed})


def get_config(handler) -> None:
    json_reply(handler, {"ok": True, "config": theater.get_config()})


def save_config(handler) -> None:
    body = read_json(handler)
    try:
        cfg = theater.save_config(body)
    except ValueError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
        return
    json_reply(handler, {"ok": True, "config": cfg})


def list_models(handler) -> None:
    body = read_json(handler)
    bridge = getattr(handler, "bridge", None)
    res = theater.list_models(body, bridge=bridge)
    json_reply(handler, res)


def test_connection(handler) -> None:
    body = read_json(handler)
    bridge = getattr(handler, "bridge", None)
    res = theater.test_connection(body, bridge=bridge)
    json_reply(handler, res)


def chat_stream(handler) -> None:
    """以 SSE 流式返回剧场大模型生成结果（单次请求即流，不经过伙伴 EventBus）。"""
    body = read_json(handler)
    messages = body.get("messages")
    sampling = body.get("sampling") if isinstance(body.get("sampling"), dict) else {}
    request_id = str(body.get("request_id") or "").strip()

    if not isinstance(messages, list) or not messages:
        json_reply(handler, {"ok": False, "error": "messages 不能为空"}, status=400)
        return

    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Connection", "close")
    handler.end_headers()

    try:
        for ev_type, payload in theater.stream_completion(
            messages,
            sampling,
            request_id=request_id,
            bridge=getattr(handler, "bridge", None),
        ):
            frame = json.dumps({"type": ev_type, **payload}, ensure_ascii=False)
            handler.wfile.write(f"data: {frame}\n\n".encode("utf-8"))
            handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError):
        if request_id:
            theater.abort_request(request_id)
    except ValueError as exc:
        try:
            frame = json.dumps({"type": "error", "error": str(exc)}, ensure_ascii=False)
            handler.wfile.write(f"data: {frame}\n\n".encode("utf-8"))
            handler.wfile.flush()
        except OSError:
            pass


def chat_abort(handler) -> None:
    body = read_json(handler)
    request_id = str(body.get("request_id") or "").strip()
    aborted = theater.abort_request(request_id) if request_id else False
    json_reply(handler, {"ok": True, "aborted": aborted})


def sync_diff(handler) -> None:
    """增量同步第 1 步：比对客户端摘要与 PC 端记录（Last-Write-Wins）。"""
    body = read_json(handler)
    result = theater.compute_sync_diff(body)
    json_reply(handler, {"ok": True, **result})


def sync_push(handler) -> None:
    """增量同步第 2 步：接收客户端较新的角色卡与会话并按 LWW 落盘。"""
    body = read_json(handler)
    try:
        applied = theater.apply_sync_push(body)
    except ValueError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
        return
    json_reply(handler, {"ok": True, "applied": applied})


def sync_export_api(handler) -> None:
    """导出可供手机端一键导入的剧场 API 与偏好配置（受 Token 保护）。"""
    exported = theater.export_mobile_api_config(bridge=getattr(handler, "bridge", None))
    json_reply(handler, {"ok": True, "config": exported})


def list_lorebooks(handler) -> None:
    query = parse_qs(urlparse(handler.path).query)
    include_deleted = (query.get("include_deleted") or [""])[0].lower() in {"1", "true", "yes"}
    json_reply(handler, {
        "ok": True,
        "lorebooks": theater_lorebooks.list_lorebooks(include_deleted=include_deleted),
    })


def save_lorebook(handler) -> None:
    """新建 / 覆盖保存 / 导入酒馆世界书（同一个入口）。"""
    body = read_json(handler)
    try:
        book = theater_lorebooks.save_lorebook(body)
    except ValueError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
        return
    json_reply(handler, {"ok": True, "lorebook": book})


def dispatch_lorebook_item(handler) -> None:
    """分发 PUT / DELETE /api/theater/lorebooks/<book_id>。"""
    raw_path = handler.path.split("?", 1)[0]
    prefix = "/api/theater/lorebooks/"
    tail = raw_path[len(prefix):].strip("/")
    if not tail or "/" in tail:
        handler.send_error(404)
        return
    book_id = unquote(tail)
    method = getattr(handler, "command", "GET").upper()

    if method == "PUT":
        body = read_json(handler)
        if not isinstance(body, dict):
            json_reply(handler, {"ok": False, "error": "请求体必须是对象"}, status=400)
            return
        body = dict(body)
        body["id"] = book_id
        try:
            book = theater_lorebooks.save_lorebook(body)
        except ValueError as exc:
            json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
            return
        json_reply(handler, {"ok": True, "lorebook": book})
        return

    if method == "DELETE":
        try:
            removed = theater_lorebooks.delete_lorebook(book_id)
        except ValueError as exc:
            json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
            return
        json_reply(handler, {"ok": True, "deleted": removed})
        return

    handler.send_error(404)


def list_presets(handler) -> None:
    json_reply(handler, {"ok": True, "presets": theater_presets.list_presets()})


def save_preset(handler) -> None:
    """新建 / 覆盖保存 / 导入酒馆 Chat Completion 预设（同一个入口）。"""
    body = read_json(handler)
    try:
        preset = theater_presets.save_preset(body)
    except ValueError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
        return
    json_reply(handler, {"ok": True, "preset": preset})


def dispatch_preset_item(handler) -> None:
    """分发 PUT / DELETE /api/theater/presets/<preset_id>。"""
    raw_path = handler.path.split("?", 1)[0]
    prefix = "/api/theater/presets/"
    tail = raw_path[len(prefix):].strip("/")
    if not tail or "/" in tail:
        handler.send_error(404)
        return
    preset_id = unquote(tail)
    method = getattr(handler, "command", "GET").upper()

    if method == "PUT":
        body = read_json(handler)
        if not isinstance(body, dict):
            json_reply(handler, {"ok": False, "error": "请求体必须是对象"}, status=400)
            return
        body = dict(body)
        body["id"] = preset_id
        try:
            preset = theater_presets.save_preset(body)
        except ValueError as exc:
            json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
            return
        json_reply(handler, {"ok": True, "preset": preset})
        return

    if method == "DELETE":
        try:
            removed = theater_presets.delete_preset(preset_id)
        except ValueError as exc:
            json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
            return
        json_reply(handler, {"ok": True, "deleted": removed})
        return

    handler.send_error(404)


def chat_complete(handler) -> None:
    """一次性非流式剧场补全（供 ST 兼容层 generateRaw 使用）。"""
    body = read_json(handler)
    messages = body.get("messages")
    sampling = body.get("sampling") if isinstance(body.get("sampling"), dict) else {}
    endpoint = body.get("endpoint") if isinstance(body.get("endpoint"), dict) else None
    if not isinstance(messages, list) or not messages:
        json_reply(handler, {"ok": False, "error": "messages 不能为空"}, status=400)
        return
    try:
        text = theater.complete_once(
            messages,
            sampling,
            bridge=getattr(handler, "bridge", None),
            endpoint=endpoint,
        )
    except ValueError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
        return
    except Exception as exc:  # noqa: BLE001
        logger.warning("剧场一次性补全失败：%s", exc)
        json_reply(handler, {"ok": False, "error": f"生成失败：{exc}"}, status=502)
        return
    json_reply(handler, {"ok": True, "text": text})


def list_extensions(handler) -> None:
    json_reply(handler, {"ok": True, "extensions": theater_extensions.list_extensions()})


def install_extension(handler) -> None:
    body = read_json(handler)
    url = str(body.get("url") or "").strip()
    branch = str(body.get("branch") or "").strip()
    try:
        ext = theater_extensions.install_extension(url, branch=branch)
    except ValueError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
        return
    except Exception as exc:  # noqa: BLE001
        logger.exception("安装剧场扩展失败")
        json_reply(handler, {"ok": False, "error": f"安装失败：{exc}"}, status=500)
        return
    json_reply(handler, {"ok": True, "extension": ext})


def dispatch_extension_subpath(handler) -> None:
    """分发 /api/theater/extensions/<ext_id>[/toggle|/update|/files/<path>] 动态路由。"""
    raw_path = handler.path.split("?", 1)[0]
    prefix = "/api/theater/extensions/"
    tail = raw_path[len(prefix):]
    if not tail:
        handler.send_error(404)
        return

    parts = tail.split("/", 2)
    ext_id = unquote(parts[0])
    method = getattr(handler, "command", "GET").upper()

    # DELETE /api/theater/extensions/<ext_id>
    if method == "DELETE" and len(parts) == 1:
        try:
            removed = theater_extensions.uninstall_extension(ext_id)
        except ValueError as exc:
            json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
            return
        json_reply(handler, {"ok": True, "deleted": removed})
        return

    # POST /api/theater/extensions/<ext_id>/toggle
    if method == "POST" and len(parts) == 2 and parts[1] == "toggle":
        body = read_json(handler)
        enabled = body.get("enabled") if "enabled" in body else None
        try:
            ext = theater_extensions.toggle_extension(ext_id, enabled=enabled)
        except ValueError as exc:
            json_reply(handler, {"ok": False, "error": str(exc)}, status=404)
            return
        json_reply(handler, {"ok": True, "extension": ext})
        return

    # POST /api/theater/extensions/<ext_id>/update
    if method == "POST" and len(parts) == 2 and parts[1] == "update":
        try:
            ext = theater_extensions.update_extension(ext_id)
        except ValueError as exc:
            json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
            return
        except Exception as exc:  # noqa: BLE001
            logger.exception("更新剧场扩展失败")
            json_reply(handler, {"ok": False, "error": f"更新失败：{exc}"}, status=500)
            return
        json_reply(handler, {"ok": True, "extension": ext})
        return

    # GET /api/theater/extensions/<ext_id>/bundle —— 手机离线轻量包
    if method == "GET" and len(parts) == 2 and parts[1] == "bundle":
        try:
            bundle = theater_extensions.build_extension_bundle(ext_id)
        except ValueError as exc:
            json_reply(handler, {"ok": False, "error": str(exc)}, status=404)
            return
        json_reply(handler, {"ok": True, **bundle})
        return

    # GET /api/theater/extensions/<ext_id>/files/<file_path>
    if method == "GET" and len(parts) == 3 and parts[1] == "files":
        rel_path = unquote(parts[2])
        try:
            resolved = theater_extensions.resolve_extension_file(ext_id, rel_path)
        except ValueError:
            resolved = None
        if resolved is None:
            handler.send_error(404)
            return
        target, mime = resolved
        try:
            data = target.read_bytes()
        except OSError:
            handler.send_error(404)
            return
        send_bytes(handler, data, mime, cache="no-store")
        return

    handler.send_error(404)


def get_extension_settings(handler) -> None:
    json_reply(handler, {"ok": True, "settings": theater_extensions.get_extension_settings()})


def save_extension_settings(handler) -> None:
    body = read_json(handler)
    settings = body.get("settings") if isinstance(body.get("settings"), dict) else body
    try:
        saved = theater_extensions.save_extension_settings(settings)
    except ValueError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
        return
    json_reply(handler, {"ok": True, "settings": saved})


def proxy_st_generate(handler) -> None:
    """兼容 SillyTavern POST /api/backends/chat-completions/generate 副 API 转发。"""
    body = read_json(handler)
    try:
        result = theater_extensions.proxy_st_chat_completions(
            body,
            bridge=getattr(handler, "bridge", None),
        )
    except ValueError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, status=400)
        return
    except Exception as exc:  # noqa: BLE001
        logger.warning("副 API 转发失败：%s", exc)
        json_reply(handler, {"ok": False, "error": f"副 API 转发失败：{exc}"}, status=502)
        return
    json_reply(handler, result)
