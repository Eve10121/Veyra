r"""版本历史的路由：看历史、回滚。

只做协议转换，逻辑在 `services/versions.py`。
"""

from __future__ import annotations

from .http import json_reply, read_json


def register(router) -> None:
    router.get("/api/versions")(history)
    router.post("/api/versions/restore")(restore)
    router.post("/api/versions/snapshot")(save_now)


def history(handler) -> None:
    from services import versions  # 局部导入：避免模块级循环

    query = handler.path.split("?", 1)[1] if "?" in handler.path else ""
    limit = 20
    for part in query.split("&"):
        key, _, value = part.partition("=")
        if key == "limit":
            try:
                limit = int(value)
            except ValueError:
                pass
    json_reply(handler, {"snapshots": versions.history(limit), "status": versions.status()})


def restore(handler) -> None:
    from services import persona, versions

    payload = read_json(handler)
    snapshot_id = str(payload.get("id") or "").strip()
    if not snapshot_id:
        json_reply(handler, {"error": "缺少要回滚的版本 id"}, status=400)
        return
    try:
        result = versions.restore(snapshot_id)
    except KeyError:
        json_reply(handler, {"error": f"找不到版本 {snapshot_id}"}, status=404)
        return
    # 人设可能被写回去了，热替换一下，不用重启
    try:
        text, _source = persona.load()
        ok, why = handler.bridge.agent_service.reload_persona(text)
        result["persona_reloaded"] = bool(ok)
        if not ok:
            result["persona_error"] = why
    except Exception:  # noqa: BLE001 - 热替换失败不该让回滚报错
        result["persona_reloaded"] = False
    result["ok"] = True
    result["history"] = versions.history(20)
    json_reply(handler, result)


def save_now(handler) -> None:
    from services import versions

    entry = versions.snapshot("manual")
    json_reply(
        handler,
        {
            "ok": True,
            "saved": bool(entry),
            "snapshot": None if not entry else {"id": entry["id"], "ts": entry["ts"]},
            "history": versions.history(20),
        },
    )
