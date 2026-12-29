"""当前伙伴的委托草稿、逐步确认和日常执行记录。"""

from __future__ import annotations

from services import game_queue, game_tasks, task_plans
from services.task_manager import Conflict

from .http import json_reply, read_json


def register(router) -> None:
    router.get("/api/tasks")(tasks)
    router.prefix("/api/tasks/")(tasks)


def _plan_action(bridge, manager, tid, action, body):
    version = body.get("version")
    if type(version) is not int:
        raise Conflict("请刷新后操作")
    if action == "save":
        return manager.save(tid, version, body)
    if action == "discard":
        manager.discard(tid)
        return ""
    current = manager.detail(tid, game_queue.QUEUE.reports_dir)
    if current["kind"] != "personal" or version != current["version"]:
        raise Conflict("请刷新后操作")
    if action in ("cancel", "pause", "resume"):
        manager.transition(tid, action, version=version)
        if action == "cancel":
            for run in current["runs"]:
                if run["tool"] == "game_queue_run" and run["status"] == "running":
                    game_queue.QUEUE.stop(run_id=run["id"])
    elif action == "mute_today":
        manager.mute_today(tid, version)
    elif action == "snooze":
        manager.snooze(tid, version)
    elif action == "reschedule":
        if "when" not in body or not isinstance(body["when"], str):
            raise ValueError("请指定跟进时间或明确关闭")
        manager.reschedule(tid, version, body["when"])
    elif action == "complete":
        manager.complete_human(tid, version)
    elif action == "review":
        manager.retry_interrupted(tid, version)
    elif action == "advance":
        step = manager.next_step(tid, version)
        if step["tool"] == "kb_read":
            manager.start_analysis(tid, version, bridge)
        elif step["tool"] == "game_queue_run":
            ok, message = game_queue.QUEUE.start(plan_game=game_tasks.PlanGame(tid, version))
            if not ok:
                raise Conflict(message)
        else:
            updated = manager.participate(tid, version)
            ok, message = bridge.submit("继续这项委托，开始当前需要我参与的对话。",
                                        display=f"继续「{current['goal']}」 · {step['title']}",
                                        task_context=(manager.owner, tid, updated))
            if not ok:
                raise Conflict(message)
    else:
        raise LookupError("没有此操作")
    return tid


def tasks(handler) -> None:
    bridge = handler.bridge
    try:
        manager = bridge.personal_tasks()
    except RuntimeError as exc:
        return json_reply(handler, {"ok": False, "error": str(exc)}, 503)
    path = handler.path.split("?", 1)[0].removeprefix("/api/tasks").strip("/")
    parts = path.split("/")
    store = bridge.task_store
    try:
        if handler.command == "POST" and path == "settings":
            body = read_json(handler)
            try:
                settings = store.set_enabled(body.get("enabled"), body.get("revision"))
            except ValueError as exc:
                raise Conflict(str(exc)) from exc
            bridge.emit({"type": "task_card", "action": "settings", **settings})
            return json_reply(handler, {"ok": True, **settings})
        if handler.command == "GET" and not path:
            with store.transaction(write=False):
                settings = store.settings()
                rows = manager.queue_list() + manager.plans(drafts=True)
            rows.sort(key=lambda t: t["updated_at"], reverse=True)
            return json_reply(handler, {"ok": True, "tasks": rows, **settings})
        settings = store.settings()
        stop = len(parts) == 4 and parts[1] == "runs" and parts[3] == "stop"
        if not settings["enabled"] and (path == "options" or (handler.command == "POST" and not stop)):
            raise PermissionError("伙伴委托已关闭，可在任务中心重新开启")
        if handler.command == "GET" and path == "options":
            return json_reply(handler, {"ok": True, "options": task_plans.options(manager.owner)})
        if handler.command == "POST" and path == "drafts":
            did = manager.draft({"steps": [{}]})
            return json_reply(handler, {"ok": True, "id": did})
        if handler.command == "GET" and len(parts) == 1:
            task = manager.detail(path, game_queue.QUEUE.reports_dir)
            return json_reply(handler, {"ok": True, "task": task, **settings})
        if handler.command == "POST" and len(parts) == 2:
            tid = _plan_action(bridge, manager, *parts, read_json(handler))
            if parts[1] != "advance" or manager.get(tid)["status"] == "running":
                task_plans.notify(bridge, manager.owner, tid, action="refresh")
            return json_reply(handler, {"ok": True, "id": tid})
        if handler.command != "POST" or len(parts) != 4 or parts[1] != "runs":
            raise LookupError("没有此操作")
        task_id, _, run_id, action = parts
        body = read_json(handler)
        if action == "stop":
            manager.check_running(task_id, run_id)
            ok, message = game_queue.QUEUE.stop(run_id=run_id)
        elif action == "retry":
            retry = game_tasks.Retry(task_id, run_id, body.get("version"))
            manager.retry_games(retry)
            ok, message = game_queue.QUEUE.start(retry=retry, source="retry")
        elif action == "handle":
            handled = body.get("handled")
            manager.handle_game(task_id, run_id, version=body.get("version"),
                                game_id=body.get("game_id"), handled=handled)
            ok, message = True, "已标记为手动处理，原战报已保留" if handled else "已撤销，游戏已回到待处理列表"
        elif action == "review":
            manager.review_game(task_id, run_id, version=body.get("version"),
                                game_id=body.get("game_id"), succeeded=body.get("succeeded"))
            ok, message = True, "核对结果已保存"
        else:
            raise LookupError("没有此操作")
        if not ok:
            raise Conflict(message)
        if action == "review" and manager.get(task_id)["source_ref"] == "personal":
            task_plans.notify(bridge, manager.owner, task_id, action="refresh")
        json_reply(handler, {"ok": True, "message": message})
    except LookupError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, 404)
    except PermissionError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, 403)
    except ValueError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, 409 if isinstance(exc, Conflict) else 400)
