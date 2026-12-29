r"""对话相关核心路由：页面、静态资源、元信息、用量、SSE、发消息、重试、取消、清空、心跳。

桌宠、会话、语音（ASR/TTS）与媒体头像路由分别拆在
`routes_pet.py` / `routes_sessions.py` / `routes_tts.py` / `routes_media.py`。
"""

from __future__ import annotations

import json
import logging
import queue
import threading
from urllib.parse import parse_qs, unquote, urlparse

from paths import WEB_DIR
from services import bg_tasks
from services import chat_media
from services import usage as usage_service

from .http import (
    json_reply,
    read_json,
    send_bytes,
    serve_file,
    serve_html,
    static_asset_version,
)

logger = logging.getLogger("routes.chat")

PAGE_PATHS = ("/", "/index.html", "/chat.html")

STATIC_DIR = WEB_DIR / "static"
STATIC_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
    ".wasm": "application/wasm",
}


def register(router) -> None:
    router.prefix("/static/")(static)
    for path in PAGE_PATHS:
        router.get(path)(page)
    router.get("/manifest.webmanifest")(manifest)
    router.get("/sw.js")(service_worker)
    router.get("/api/meta")(meta)
    router.get("/api/health")(health)
    router.get("/api/usage")(usage_view)
    router.get("/api/tools")(tools)
    router.get("/api/events")(events)
    router.get("/api/turn-state")(turn_state)
    router.get("/api/bg-tasks")(bg_task_list)
    router.prefix("/api/bg-tasks/")(bg_task_action)
    router.post("/api/send")(send)
    router.post("/api/regenerate")(regenerate)
    router.post("/api/cancel")(cancel)
    router.post("/api/tool/confirm")(tool_confirm)
    router.post("/api/reset")(reset)
    router.post("/api/ping")(ping)
    router.post("/api/quit")(quit_app)


# —— GET ——


def page(handler) -> None:
    serve_html(handler, WEB_DIR / "chat.html", STATIC_DIR)


def manifest(handler) -> None:
    """PWA manifest；Chrome 靠它判断能不能装到桌面。"""
    serve_file(
        handler,
        WEB_DIR / "manifest.webmanifest",
        "application/manifest+json; charset=utf-8",
    )


def service_worker(handler) -> None:
    """根作用域的 service worker（安装 PWA 的硬性条件之一）。"""
    try:
        data = (WEB_DIR / "sw.js").read_bytes()
    except OSError:
        handler.send_error(404)
        return
    handler.send_response(200)
    handler.send_header("Content-Type", "application/javascript; charset=utf-8")
    handler.send_header("Service-Worker-Allowed", "/")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def static(handler) -> None:
    """web\\static 下的静态资源；做了目录穿越检查。"""
    name = handler.path.split("?", 1)[0][len("/static/") :]
    root = STATIC_DIR.resolve()
    target = (root / name).resolve()
    if root != target and root not in target.parents:
        handler.send_error(404)
        return
    if not target.is_file():
        handler.send_error(404)
        return
    try:
        data = target.read_bytes()
    except OSError:
        handler.send_error(404)
        return
    query = parse_qs(urlparse(handler.path).query)
    req_ver = (query.get("v") or [""])[0]
    if req_ver and req_ver == static_asset_version(target):
        cache = "public, max-age=31536000, immutable"
    elif target.suffix.lower() in {".js", ".css", ".html"}:
        cache = "no-store"
    else:
        cache = "max-age=60"
    send_bytes(
        handler,
        data,
        STATIC_TYPES.get(target.suffix.lower(), "application/octet-stream"),
        cache=cache,
    )


def meta(handler) -> None:
    json_reply(handler, handler.bridge.meta())


def usage_view(handler) -> None:
    """用量与花费：按天聚合，外加累计和分模型。"""
    query = parse_qs(urlparse(handler.path).query)
    try:
        days = int((query.get("days") or ["7"])[0])
    except (TypeError, ValueError):
        days = 7
    json_reply(handler, usage_service.summary(days))


def health(handler) -> None:
    """公开探针：单实例检测用，不含任何数据。"""
    json_reply(handler, {"ok": True, "app": "Veyra"})


def tools(handler) -> None:
    json_reply(handler, handler.bridge.tools_view())


def _resume_cursor(handler) -> int | None:
    """读取 Last-Event-ID 或 ?since=，取较大的有效正整数；没有则不续传历史。"""
    candidates: list[int] = []
    query = parse_qs(urlparse(handler.path).query)
    for raw in query.get("since") or []:
        try:
            value = int(str(raw).strip())
        except (TypeError, ValueError):
            continue
        if value > 0:
            candidates.append(value)
    headers = getattr(handler, "headers", None)
    if headers is not None and callable(getattr(headers, "get", None)):
        raw = headers.get("Last-Event-ID") or headers.get("last-event-id") or ""
        try:
            value = int(str(raw).strip())
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            candidates.append(value)
    return max(candidates) if candidates else None


def _replay_events(bridge, cursor: int) -> tuple[list[dict], bool]:
    bus = getattr(bridge, "_events", None) or getattr(bridge, "bus", None)
    replay = getattr(bus, "replay_since", None) if bus is not None else None
    if not callable(replay):
        replay = getattr(bridge, "replay_since", None)
    if not callable(replay):
        return [], False
    try:
        return replay(cursor)
    except Exception:  # noqa: BLE001 - 续传查询失败退回实时流
        logger.debug("SSE 续传查询失败", exc_info=True)
        return [], False


def _sse_frame(event: dict) -> bytes:
    seq = 0
    try:
        seq = int(event.get("_seq") or 0)
    except (TypeError, ValueError):
        seq = 0
    payload = json.dumps(event, ensure_ascii=False)
    prefix = f"id: {seq}\n" if seq > 0 else ""
    return (prefix + f"data: {payload}\n\n").encode("utf-8")


def events(handler) -> None:
    """SSE：status / delta / step / image / reply / reset；带 seq 可断线续传。"""
    bridge = handler.bridge
    channel = bridge.listen()
    cursor = _resume_cursor(handler)
    replay_events: list[dict] = []
    overflow = False
    if cursor is not None:
        replay_events, overflow = _replay_events(bridge, cursor)
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("Connection", "close")
    handler.end_headers()
    last_sent = int(cursor or 0)

    def _write(chunk: bytes) -> None:
        handler.wfile.write(chunk)
        handler.wfile.flush()

    try:
        _write(b": hello\n\n")
        if overflow:
            _write(b'data: {"type": "resync_required"}\n\n')
        else:
            for event in replay_events:
                try:
                    seq = int(event.get("_seq") or 0)
                except (TypeError, ValueError):
                    seq = 0
                if seq > 0 and seq <= last_sent:
                    continue
                if not event.get("owner") or event["owner"] == getattr(bridge, "active_key", ""):
                    _write(_sse_frame(event))
                if seq > last_sent:
                    last_sent = seq
        while True:
            try:
                event = channel.get(timeout=3)
            except queue.Empty:
                _write(b": ping\n\n")
                continue
            try:
                seq = int(event.get("_seq") or 0)
            except (TypeError, ValueError):
                seq = 0
            if seq > 0 and seq <= last_sent:
                continue
            if not event.get("owner") or event["owner"] == getattr(bridge, "active_key", ""):
                _write(_sse_frame(event))
            if seq > last_sent:
                last_sent = seq
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    finally:
        bridge.unlisten(channel)


def turn_state(handler) -> None:
    """当前进行中轮次的轻量只读快照（断线重连/锁屏恢复补全用）。"""
    bridge = handler.bridge
    getter = getattr(bridge, "turn_state", None)
    if callable(getter):
        json_reply(handler, getter())
        return
    json_reply(
        handler,
        {
            "turn_id": "",
            "active_key": str(getattr(bridge, "active_key", "") or ""),
            "busy": False,
            "stream_text": "",
            "steps": [],
            "latest_seq": 0,
        },
    )


# —— 后台任务（长耗时工具运行条）——


def bg_task_list(handler) -> None:
    owner = getattr(handler.bridge, "active_key", "")
    json_reply(handler, {"ok": True, "tasks": bg_tasks.list_active(owner=owner)})


def bg_task_action(handler) -> None:
    path = handler.path.split("?", 1)[0]
    prefix = "/api/bg-tasks/"
    suffix = "/stop"
    if handler.command.upper() != "POST" or not path.startswith(prefix) or not path.endswith(suffix):
        handler.send_error(404)
        return
    task_id = unquote(path[len(prefix) : -len(suffix)].strip("/"))
    owner = getattr(handler.bridge, "active_key", "")
    ok, message = bg_tasks.stop(task_id, owner=owner)
    if ok:
        status = 200
    elif "没有这个" in message or "缺少" in message:
        status = 404
    else:
        status = 409
    json_reply(
        handler,
        {"ok": ok, "message": message, "tasks": bg_tasks.list_active(owner=owner)},
        status,
    )


# —— POST ——


MAX_IMAGES = 4
MAX_IMAGE_BYTES = 5 * 1024 * 1024


def _decode_images(raw, detail: str = "high") -> tuple[list[dict], list[dict]]:
    """把页面传来的 dataURL 列表转成模型要的 image block；坏的直接跳过。"""
    import base64
    import binascii

    from agent_core.images import sniff_mime, to_block

    detail = str(detail or "high")
    blocks: list[dict] = []
    refs: list[dict] = []
    for item in (raw or [])[:MAX_IMAGES]:
        if not isinstance(item, str) or "," not in item:
            continue
        header, _, payload = item.partition(",")
        if not header.startswith("data:image/"):
            continue
        try:
            data = base64.b64decode(payload, validate=True)
        except (binascii.Error, ValueError):
            continue
        if not data or len(data) > MAX_IMAGE_BYTES:
            continue
        mime = sniff_mime(data) or header[5:].split(";")[0]
        blocks.append(to_block(data, mime, detail=detail))
        try:
            refs.append(chat_media.save(data, mime))
        except OSError:
            logger.warning("聊天图片落盘失败（这一张不进历史）", exc_info=True)
    return blocks, refs


def _decode_docs(raw) -> tuple[str, str, list[str]]:
    """把页面传来的文档附件抽成文字。"""
    import base64
    import binascii

    from services import doc_extract

    blocks: list[str] = []
    chips: list[str] = []
    errors: list[str] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "附件").strip()[:80]
        data_url = str(item.get("data") or "")
        if not data_url:
            continue
        try:
            payload = data_url.split(",", 1)[1] if "," in data_url else data_url
            data = base64.b64decode(payload, validate=True)
        except (ValueError, binascii.Error):
            errors.append(f"{name}：这文件读不出来")
            continue
        if len(data) > 20 * 1024 * 1024:
            errors.append(f"{name}：超过 20MB 了")
            continue
        result = doc_extract.extract(name, data)
        if not result["text"]:
            errors.append(f"{name}：{result['error'] or '没有读到内容'}")
            continue
        blocks.append(f"【附件：{name}】\n{result['text']}")
        chips.append(f"📄 {name}（{result['chars']} 字）")
    return "\n\n".join(blocks), "\n".join(chips), errors


def send(handler) -> None:
    payload = read_json(handler)
    call_id = str(payload.get("call_id") or "")
    if call_id:
        if len(call_id) > 64 or not call_id.isascii() or not call_id.isalnum():
            json_reply(handler, {"error": "通话轮次编号无效"}, 400)
            return
        if payload.get("session_key") != handler.bridge.active_key:
            json_reply(handler, {"error": "伙伴已切换，请重新通话"}, 409)
            return
    text = str(payload.get("text") or "").strip()
    settings = getattr(getattr(handler, "bridge", None), "settings", None)
    detail = str(getattr(settings, "vision_detail", "") or "high")
    images, image_refs = _decode_images(payload.get("images"), detail=detail)
    doc_block, doc_chips, doc_errors = _decode_docs(payload.get("docs"))
    if not text and not images and not doc_block:
        json_reply(handler, {"error": "说点什么吧"}, 400)
        return
    display = "\n".join(part for part in (text, doc_chips) if part).strip() or "[附件]"
    model_text = "\n\n".join(part for part in (text, doc_block) if part).strip()
    if not text and not images and not model_text:
        model_text = "[附件]"
    ok, error = handler.bridge.submit(
        model_text,
        images=images,
        image_refs=image_refs,
        display=display,
        **({"call_id": call_id} if call_id else {}),
    )
    if ok and doc_errors:
        handler.emit({"type": "notice", "text": "；".join(doc_errors)})
    json_reply(handler, {"ok": True} if ok else {"error": error}, 200 if ok else 409)


def cancel(handler) -> None:
    json_reply(handler, handler.bridge.cancel())


def tool_confirm(handler) -> None:
    """高危工具人工确认答复：{"id": "...", "decision": "allow|deny|allow_session"}。"""
    payload = read_json(handler) or {}
    allow = payload.get("allow") if "allow" in payload else None
    result = handler.bridge.note_tool_confirm(
        str(payload.get("id") or ""),
        str(payload.get("decision") or ""),
        allow=bool(allow) if allow is not None else None,
        remember_session=bool(payload.get("remember_session")),
    )
    json_reply(handler, result, 200 if result.get("ok") else 400)


def regenerate(handler) -> None:
    payload = read_json(handler)
    raw = payload.get("text") if isinstance(payload, dict) else None
    text = str(raw) if raw is not None else None
    ok, error, data, status = handler.bridge.regenerate(text=text)
    json_reply(handler, data if ok else {"error": error}, status)


def reset(handler) -> None:
    handler.bridge.reset()
    json_reply(handler, {"ok": True})


def ping(handler) -> None:
    if handler.heartbeat is not None:
        handler.heartbeat.touch()
    json_reply(handler, {"ok": True})


def quit_app(handler) -> None:
    """托盘「退出」先打这里，宿主拿到 200 再自己关。"""
    json_reply(handler, {"ok": True})
    threading.Timer(0.2, handler.bridge.request_shutdown).start()
