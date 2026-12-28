r"""备份路由：GET /api/backup（列表）、POST /api/backup（立即备份）、
POST /api/backup/restore（恢复）。

逻辑都在 `services\backup.py`；这里只做协议转换（见 docs\ARCHITECTURE.md §2）。
"""

from __future__ import annotations

from contextlib import ExitStack
from urllib.parse import parse_qs, urlparse

from .http import json_reply, read_json, send_bytes


def register(router) -> None:
    router.get("/api/backup")(list_backups)
    router.get("/api/backup/download")(download_backup)
    router.post("/api/backup")(make_backup)
    router.post("/api/backup/restore")(restore_backup)


def _service():
    from services import backup  # 局部导入：避免模块级循环

    return backup


def list_backups(handler) -> None:
    json_reply(handler, _service().describe())


def download_backup(handler) -> None:
    """把某份备份当附件发给浏览器（拿去存网盘/换机器用）。"""
    backup = _service()
    query = parse_qs(urlparse(handler.path).query)
    path = backup.path_for((query.get("id") or [""])[0])
    if path is None:
        json_reply(handler, {"error": "找不到这份备份"}, 404)
        return
    try:
        data = path.read_bytes()
    except OSError as exc:
        json_reply(handler, {"error": f"读不出来：{exc}"}, 500)
        return
    send_bytes(handler, data, "application/zip", filename=path.name)


def make_backup(handler) -> None:
    backup = _service()
    reason = str(read_json(handler).get("reason") or "manual")
    try:
        item = backup.create(reason)
    except OSError as exc:
        json_reply(handler, {"error": f"备份没写成：{exc}"}, 500)
        return
    payload = backup.describe()
    payload["created"] = item
    payload["ok"] = True
    json_reply(handler, payload)


def restore_backup(handler) -> None:
    from services import game_queue, scheduler

    backup = _service()
    backup_id = str(read_json(handler).get("id") or "").strip()
    if not backup_id:
        json_reply(handler, {"error": "要指定备份 id"}, 400)
        return
    try:
        bridge = handler.bridge
        with ExitStack() as stack:
            if not bridge._busy.acquire(blocking=False):
                raise RuntimeError("正在对话或执行任务，请等待结束再恢复")
            stack.callback(bridge._busy.release)
            stack.enter_context(game_queue.QUEUE.idle_for_restore())
            store = bridge.task_store
            if store is not None:
                stack.enter_context(store.maintenance())
            stack.enter_context(scheduler.idle_for_restore())
            result = backup.restore(backup_id)
            if result["tasks_restored"]:
                bridge.emit({"type": "task_card", "action": "settings", "enabled": False})
    except FileNotFoundError:
        json_reply(handler, {"error": f"找不到备份 {backup_id}"}, 404)
        return
    except ValueError as exc:
        json_reply(handler, {"error": str(exc)}, 400)
        return
    except RuntimeError as exc:
        json_reply(handler, {"error": str(exc)}, 409)
        return
    except OSError as exc:
        json_reply(handler, {"error": f"恢复失败：{exc}"}, 500)
        return
    payload = backup.describe()
    payload.update(result)
    json_reply(handler, payload)
