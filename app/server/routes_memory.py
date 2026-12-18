r"""记忆路由：概览、会话正文、检索，以及记忆笔记（.md）的读写与导出。"""

from __future__ import annotations

import logging
from urllib.parse import parse_qs, urlparse

from services import memory, memory_notes, memory_profile

from .http import json_reply, read_json

logger = logging.getLogger("routes_memory")


def register(router) -> None:
    router.get("/api/memory")(overview)
    router.get("/api/memory/session")(session)
    router.get("/api/memory/search")(search)
    router.get("/api/memory/profile")(profile)
    router.post("/api/memory/profile")(save_profile)
    router.post("/api/memory/profile/undo")(undo_profile_item)
    router.post("/api/memory/profile/forget")(forget_profile_item)
    router.get("/api/memory/notes")(notes)
    router.get("/api/memory/note")(note)
    router.post("/api/memory/note")(save_note)
    router.post("/api/memory/export")(export_session)
    router.post("/api/memory/summary")(save_summary)
    router.post("/api/memory/preview")(preview)
    router.post("/api/memory/summary-test")(summary_test)


def preview(handler) -> None:
    """「这句话会注入什么」：{"text": "...", "key"?: "..."}（只读，不改任何状态）。"""
    payload = read_json(handler)
    result = handler.bridge.memory_preview(
        str(payload.get("text") or ""), str(payload.get("key") or "")
    )
    json_reply(handler, result, 200 if result.get("ok") else 400)


def summary_test(handler) -> None:
    """拿当前配置的摘要接口（可能走副 API）真跑一次压缩。"""
    result = handler.bridge.summary_test()
    json_reply(handler, result, 200 if result.get("ok") else 400)


def save_summary(handler) -> None:
    """手改摘要：{"key": "...", "text": "..."}。

    注意语义：摘要会被**下一次压缩**当底稿融合重写，所以它是"可改"而不是"钉死"。
    想钉死的内容应该写进长期档案（profile）。
    """
    payload = read_json(handler)
    result = handler.bridge.set_summary(
        str(payload.get("key") or ""), str(payload.get("text") or "")
    )
    json_reply(handler, result, 200 if result.get("ok") else 400)


def _query(handler, name: str) -> str:
    return (parse_qs(urlparse(handler.path).query).get(name) or [""])[0]


def overview(handler) -> None:
    # 「（当前）」必须按**真实**的 active_key 算：memory_service 只认文件，
    # 谁在台前只有 Bridge 知道（以前写死 web:main，切会话标签也不动）
    active = getattr(getattr(handler, "bridge", None), "active_key", None)
    payload = memory.overview(active)
    payload["notes"] = memory_notes.list_notes()
    json_reply(handler, payload)


def session(handler) -> None:
    key = _query(handler, "key")
    if not key:
        json_reply(handler, {"error": "缺少 key"}, 400)
        return
    detail = memory.session_detail(key)
    if detail is None:
        json_reply(handler, {"error": f"找不到会话：{key}"}, 404)
        return
    json_reply(handler, detail)


def search(handler) -> None:
    json_reply(handler, memory.search(_query(handler, "q")))


def profile(handler) -> None:
    """长期档案（按人格）：只读，给页面/调试看。"""
    key = _query(handler, "key") or memory_profile.active_key()
    json_reply(
        handler,
        {
            "key": key,
            "items": memory_profile.items(key),
            "text": memory_profile.render(key),
        },
    )


def save_profile(handler) -> None:
    """整份保存档案（面板来的）：{"key": "...", "items": [{slot,text,pinned}]}。

    只收这四类槽位，上限在 `memory_profile.save()` 里统一执行；
    面板误发空数组 = 清空，这是有意的（用户能自己删光）。
    """
    payload = read_json(handler)
    key = str(payload.get("key") or "").strip() or memory_profile.active_key()
    items = payload.get("items")
    if not isinstance(items, list):
        json_reply(handler, {"error": "items 必须是数组"}, 400)
        return
    before = len(memory_profile.items(key))
    try:
        saved = memory_profile.save(key, items)
    except OSError as exc:
        json_reply(handler, {"error": f"写不进 data\\memory\\profiles：{exc}"}, 500)
        return
    logger.info("档案保存：%s %d → %d 条", key, before, len(saved["items"]))
    json_reply(
        handler,
        {
            "ok": True,
            "key": key,
            "items": saved["items"],
            "text": memory_profile.render(key),
        },
    )


def undo_profile_item(handler) -> None:
    """撤销一条刚自动写入的长期事实：{"key": "...", "text": "...", "slot"?: "..."}。"""
    payload = read_json(handler)
    target = str(payload.get("key") or "").strip() or memory_profile.active_key()
    text = str(payload.get("text") or "").strip()
    slot = str(payload.get("slot") or "").strip()
    if not text:
        json_reply(handler, {"error": "缺少要撤销的文本"}, 400)
        return
    try:
        removed = memory_profile.remove_item(target, text, slot=slot)
    except OSError as exc:
        json_reply(handler, {"error": f"写不进 data\\memory\\profiles：{exc}"}, 500)
        return
    json_reply(handler, {"ok": True, "removed": removed, "key": target})


def forget_profile_item(handler) -> None:
    """过程栏一键忘掉/撤销：{"key", "slot"?, "text", "action"?: "delete|retire", "undo"?: bool}。"""
    payload = read_json(handler) or {}
    bridge = getattr(handler, "bridge", None)
    active = str(getattr(bridge, "active_key", "") or "").strip() or memory_profile.active_key()
    target = str(payload.get("key") or "").strip() or active
    text = str(payload.get("text") or "").strip()
    if not text:
        json_reply(handler, {"ok": False, "error": "缺少要忘掉的文本"}, 400)
        return
    slot = str(payload.get("slot") or "").strip()
    action = str(payload.get("action") or "delete").strip().lower()
    if action not in ("delete", "retire"):
        action = "delete"
    undo = bool(payload.get("undo"))
    try:
        result = memory_profile.forget_item(
            target, text, slot, action=action, undo=undo
        )
    except OSError as exc:
        json_reply(handler, {"ok": False, "error": f"写不进 data\\memory\\profiles：{exc}"}, 500)
        return
    if undo:
        json_reply(
            handler,
            {
                "ok": True,
                "removed": False,
                "restored": bool(result.get("restored")),
                "key": target,
            },
        )
        return
    json_reply(
        handler,
        {"ok": True, "removed": bool(result.get("removed")), "key": target},
    )


# —— 记忆笔记（.md）——


def notes(handler) -> None:
    json_reply(handler, {"items": memory_notes.list_notes()})


def note(handler) -> None:
    name = _query(handler, "name")
    if not name:
        json_reply(handler, {"error": "缺少 name"}, 400)
        return
    try:
        found = memory_notes.read_note(name)
    except ValueError as exc:
        json_reply(handler, {"error": str(exc)}, 400)
        return
    if found is None:
        json_reply(handler, {"error": f"没有这个记忆文件：{name}"}, 404)
        return
    json_reply(handler, found)


def save_note(handler) -> None:
    payload = read_json(handler)
    try:
        if payload.get("delete"):
            ok = memory_notes.delete_note(str(payload.get("name") or ""))
            if not ok:
                json_reply(handler, {"error": "删不掉：文件不存在或没有权限"}, 404)
                return
            json_reply(handler, {"ok": True})
            return
        saved = memory_notes.save_note(
            str(payload.get("name") or ""), str(payload.get("text") or "")
        )
    except ValueError as exc:
        json_reply(handler, {"error": str(exc)}, 400)
        return
    except OSError as exc:
        json_reply(handler, {"error": f"没写进 data\\memory\\notes：{exc}"}, 500)
        return
    json_reply(handler, {"ok": True, "note": saved})


def export_session(handler) -> None:
    payload = read_json(handler)
    key = str(payload.get("key") or "web:main")
    try:
        limit = int(payload.get("limit") or 200)
    except (TypeError, ValueError):
        limit = 200
    try:
        saved = memory_notes.export_session(key, str(payload.get("name") or ""), limit=limit)
    except ValueError as exc:
        json_reply(handler, {"error": str(exc)}, 400)
        return
    except OSError as exc:
        json_reply(handler, {"error": f"没写进 data\\memory\\notes：{exc}"}, 500)
        return
    json_reply(handler, {"ok": True, "note": saved})
