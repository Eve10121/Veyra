"""本地知识库挂载、同步与试搜 HTTP 接口。"""

from __future__ import annotations

import asyncio
from urllib.parse import unquote

from services import kb_index
from services import memory_profile

from .http import json_reply, read_json


def register(router) -> None:
    router.get("/api/kb")(list_kbs)
    router.post("/api/kb")(save_kb)
    router.post("/api/kb/search")(search_kb)
    # /api/kb/<id>、/api/kb/<id>/sync、/api/kb/<id>/toggle
    router.prefix("/api/kb/")(kb_action)


def _settings_of(handler):
    bridge = getattr(handler, "bridge", None)
    return getattr(bridge, "settings", None) if bridge is not None else None


def _view() -> dict:
    view = kb_index.public_view()
    view["active_scope"] = memory_profile.active_key()
    return view


def list_kbs(handler) -> None:
    json_reply(handler, {"ok": True, **_view()})


def save_kb(handler) -> None:
    payload = read_json(handler)
    ok, error, item = kb_index.upsert_base(payload)
    if not ok or item is None:
        json_reply(handler, {"ok": False, "error": error or "保存失败"}, 400)
        return
    sync = kb_index.start_sync(item["id"], rebuild=False, settings=_settings_of(handler))
    json_reply(handler, {"ok": True, "base": item, "sync": sync, **_view()})


def search_kb(handler) -> None:
    payload = read_json(handler)
    query = str(payload.get("query") or "").strip()
    if not query:
        json_reply(handler, {"ok": False, "error": "请输入检索关键词"}, 400)
        return
    kb_id = str(payload.get("kb") or payload.get("kb_id") or "").strip()
    scope = str(payload.get("scope") or "").strip()
    try:
        limit = max(1, min(20, int(payload.get("limit") or 5)))
    except (TypeError, ValueError):
        limit = 5

    settings = _settings_of(handler)
    if settings is not None and getattr(settings, "embedding_enabled", False):
        try:
            hits = asyncio.run(
                kb_index.search_kb_async(
                    query,
                    kb_id=kb_id,
                    scope=scope,
                    limit=limit,
                    settings=settings,
                )
            )
        except Exception:  # noqa: BLE001 - 失败退回纯 FTS5
            hits = kb_index.search_kb(query, kb_id=kb_id, scope=scope, limit=limit)
    else:
        hits = kb_index.search_kb(query, kb_id=kb_id, scope=scope, limit=limit)

    json_reply(handler, {"ok": True, "query": query, "hits": hits})


def _segment(handler) -> tuple[str, str]:
    raw = handler.path.split("?", 1)[0]
    tail = unquote(raw[len("/api/kb/") :]).strip("/")
    parts = [part for part in tail.split("/") if part]
    kb_id = parts[0] if parts else ""
    action = parts[1] if len(parts) > 1 else ""
    return kb_id, action


def kb_action(handler) -> None:
    kb_id, action = _segment(handler)
    if not kb_id:
        json_reply(handler, {"ok": False, "error": "缺少知识库 ID"}, 400)
        return
    method = str(getattr(handler, "command", "POST") or "POST").upper()

    if method == "DELETE" and not action:
        ok, error = kb_index.remove_base(kb_id)
        if not ok:
            json_reply(handler, {"ok": False, "error": error}, 404)
            return
        json_reply(handler, {"ok": True, "removed": kb_id, **_view()})

    elif method == "POST" and action == "sync":
        if kb_index.get_base(kb_id) is None:
            json_reply(handler, {"ok": False, "error": f"找不到知识库：{kb_id}"}, 404)
            return
        payload = read_json(handler)
        rebuild = bool(payload.get("rebuild", False))
        sync = kb_index.start_sync(kb_id, rebuild=rebuild, settings=_settings_of(handler))
        json_reply(handler, {"ok": True, "sync": sync, **_view()})

    elif method == "POST" and action == "toggle":
        payload = read_json(handler)
        ok, error, item = kb_index.toggle_base(kb_id, bool(payload.get("enabled")))
        if not ok:
            json_reply(handler, {"ok": False, "error": error}, 404)
            return
        json_reply(handler, {"ok": True, "base": item, **_view()})

    else:
        json_reply(handler, {"ok": False, "error": "不认识的操作"}, 404)
