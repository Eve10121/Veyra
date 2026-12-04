r"""会话管理与历史消息路由：列表、切换、新建、重命名、删会话、改模式、历史与删消息。"""

from __future__ import annotations

from .http import json_reply, read_json


def register(router) -> None:
    router.get("/api/sessions")(sessions)
    router.post("/api/sessions/switch")(switch_session)
    router.post("/api/sessions/new")(new_session)
    router.post("/api/sessions/rename")(rename_session)
    router.post("/api/sessions/delete")(delete_session)
    router.post("/api/sessions/mode")(session_mode_set)
    router.get("/api/history")(history)
    router.post("/api/messages/delete")(delete_messages)


def sessions(handler) -> None:
    json_reply(handler, handler.bridge.sessions_view())


def _session_reply(handler, result) -> None:
    ok, error, view, status = result
    if ok:
        json_reply(handler, {"ok": True, "sessions": view})
    else:
        json_reply(handler, {"error": error}, status)


def switch_session(handler) -> None:
    _session_reply(handler, handler.bridge.switch_session(read_json(handler)))


def new_session(handler) -> None:
    """新建会话；可以带 {"title": "..."} 直接起名字。"""
    _session_reply(handler, handler.bridge.new_session(read_json(handler)))


def rename_session(handler) -> None:
    """给会话起名字：{"key": "...", "title": "..."}（title 空 = 恢复显示 key）。"""
    _session_reply(handler, handler.bridge.rename_session(read_json(handler)))


def delete_session(handler) -> None:
    """删掉一个会话：{"key": "..."}（正文/摘要/资料本/归档/人设/导入副本一起没）。"""
    _session_reply(handler, handler.bridge.delete_session(read_json(handler)))


def session_mode_set(handler) -> None:
    """切换会话模式：{"mode": "chat"|"work", "key"?: "..."}（key 不填 = 当前会话）。"""
    _session_reply(handler, handler.bridge.set_session_mode(read_json(handler)))


def history(handler) -> None:
    json_reply(handler, {"items": handler.bridge.history()})


def delete_messages(handler) -> None:
    """右键删除 / 多选删除：{"ids": [下标, ...]}"""
    payload = read_json(handler)
    ids = payload.get("ids") if isinstance(payload, dict) else None
    result = handler.bridge.delete_messages(ids)
    json_reply(handler, result, 200 if result.get("ok") else 400)
