"""定时任务与每日简报 HTTP 路由。"""

from __future__ import annotations

from urllib.parse import unquote

from services import scheduler

from .http import json_reply, read_json


def register(router) -> None:
    router.get("/api/schedules")(list_schedules)
    router.post("/api/schedules")(save_schedule)
    # /api/schedules/<id>、/api/schedules/<id>/toggle、/api/schedules/<id>/run
    router.prefix("/api/schedules/")(schedule_action)


def _runner_of(handler):
    bridge = getattr(handler, "bridge", None)
    return getattr(bridge, "_proactive", None) if bridge is not None else None


def _view(handler, changed=None):
    view = scheduler.public_view(owner=getattr(handler.bridge, "active_key", None))
    if changed is not None:
        view["task"] = next((t for t in view["tasks"] if t["id"] == changed["id"]), None)
    return view


def list_schedules(handler) -> None:
    json_reply(handler, {"ok": True, **_view(handler)})


def save_schedule(handler) -> None:
    payload = read_json(handler)
    ok, error, task = scheduler.upsert_task(payload)
    if not ok or task is None:
        json_reply(handler, {"ok": False, "error": error or "保存失败"}, 400)
        return
    json_reply(handler, {"ok": True, **_view(handler, task)})


def _segment(handler) -> tuple[str, str]:
    raw = handler.path.split("?", 1)[0]
    tail = unquote(raw[len("/api/schedules/") :]).strip("/")
    parts = [p for p in tail.split("/") if p]
    task_id = parts[0] if parts else ""
    action = parts[1] if len(parts) > 1 else ""
    return task_id, action


def schedule_action(handler) -> None:
    task_id, action = _segment(handler)
    if not task_id:
        json_reply(handler, {"ok": False, "error": "缺少任务 ID"}, 400)
        return
    method = str(getattr(handler, "command", "POST") or "POST").upper()

    if method == "DELETE" and not action:
        ok, error = scheduler.delete_task(task_id)
        if not ok:
            json_reply(handler, {"ok": False, "error": error}, 404)
            return
        json_reply(handler, {"ok": True, "removed": task_id, **_view(handler)})

    elif method == "POST" and action == "toggle":
        payload = read_json(handler)
        ok, error, task = scheduler.toggle_task(task_id, bool(payload.get("enabled")))
        if not ok or task is None:
            json_reply(handler, {"ok": False, "error": error}, 404)
            return
        json_reply(handler, {"ok": True, **_view(handler, task)})

    elif method == "POST" and action == "run":
        ok, error = scheduler.run_now_async(task_id, _runner_of(handler))
        if not ok:
            status = 404 if "找不到" in error else 409
            json_reply(handler, {"ok": False, "error": error}, status)
            return
        json_reply(handler, {"ok": True, "started": task_id, **_view(handler)})

    else:
        json_reply(handler, {"ok": False, "error": "不认识的操作"}, 404)
