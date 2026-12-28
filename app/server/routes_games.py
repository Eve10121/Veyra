r"""游戏面板 HTTP 路由：兼容旧版 `/api/games` 与 `/api/games/stop`，扩展多游戏管家与队列控制。"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import parse_qs, unquote

from paths import WORKSPACE
from services import folder_picker, game_installer, game_queue, game_reports, games

from .http import json_reply, read_json


def register(router) -> None:
    router.get("/api/games")(list_games)
    router.post("/api/games/stop")(stop_game)
    router.get("/api/games/catalog")(get_catalog)
    router.post("/api/games/scan")(scan_games)
    router.post("/api/games/add")(add_game)
    router.post("/api/games/pick-dir")(pick_dir)
    router.post("/api/games/check-updates")(check_updates)
    router.get("/api/games/install-status")(install_status)
    router.post("/api/games/install-cancel")(cancel_install)
    router.get("/api/games/mirrorchyan")(get_mirrorchyan)
    router.post("/api/games/mirrorchyan")(save_mirrorchyan)
    router.post("/api/games/queue/order")(save_queue_order)
    router.post("/api/games/queue/start")(start_queue)
    router.post("/api/games/queue/skip")(skip_queue)
    router.post("/api/games/queue/stop")(stop_queue)
    router.get("/api/games/reports")(list_reports)
    # 项级操作：DELETE /api/games/<id>、POST /api/games/<id>/run|gui|update
    router.prefix("/api/games/")(game_item_action)


def _runner_of(handler):
    bridge = getattr(handler, "bridge", None)
    return getattr(bridge, "_proactive", None) if bridge is not None else None


def _query(handler) -> dict[str, str]:
    raw = handler.path.split("?", 1)
    if len(raw) < 2:
        return {}
    parsed = parse_qs(raw[1], keep_blank_values=True)
    return {k: (v[0] if v else "") for k, v in parsed.items()}


def list_games(handler) -> None:
    json_reply(handler, games.view())


def stop_game(handler) -> None:
    payload = read_json(handler)
    name = str(payload.get("name") or "")
    ok, message = games.stop(name)
    json_reply(handler, {"ok": ok, "message": message, "games": games.view()})


def get_catalog(handler) -> None:
    json_reply(
        handler,
        {
            "ok": True,
            "items": game_queue.QUEUE.catalog_view(),
            # 在线安装的默认根目录与“不建议装进工作区”的判定基准，交给前端预填与告警。
            "managed_dir": str(game_queue.MANAGED_DIR),
            "legacy_managed_dir": str(game_queue.LEGACY_MANAGED_DIR),
            "workspace": str(WORKSPACE),
        },
    )


def pick_dir(handler) -> None:
    """弹宿主原生的文件夹选择框，返回绝对路径。

    浏览器拿不到用户所选目录的真实路径（`<input type="file">` 只给文件名，
    `showDirectoryPicker` 在 WebView2 里不可用），所以只能由宿主进程弹框。
    """
    try:
        payload = read_json(handler)
    except Exception:  # noqa: BLE001
        payload = {}
    title = str(payload.get("title") or "").strip() or "选择游戏安装目录"
    initial_dir = str(payload.get("initial_dir") or "").strip()
    status, chosen = folder_picker.pick_folder_status(title, initial_dir=initial_dir)
    if status == "unsupported":
        json_reply(
            handler,
            {"ok": False, "error": "当前系统不支持原生目录选择，请手动填写路径。"},
            400,
        )
        return
    if status == "failed":
        json_reply(
            handler,
            {"ok": False, "error": "没能打开文件夹选择框（可能被安全软件拦截），请直接手动填写路径。"},
            500,
        )
        return
    if status == "cancelled" or not chosen:
        json_reply(handler, {"ok": True, "cancelled": True, "path": ""})
        return
    json_reply(handler, {"ok": True, "cancelled": False, "path": chosen})


def scan_games(handler) -> None:
    res = game_queue.scan_local_games(auto_bind=True)
    added = res.get("added") or []
    if added:
        names = "、".join(item["name"] for item in added)
        msg = f"扫描完成：自动发现并绑定 {len(added)} 款已安装脚本（{names}）。"
    else:
        msg = "扫描完成：未发现新的本地已安装游戏脚本。"
    json_reply(
        handler,
        {
            "ok": True,
            "message": msg,
            "found": res.get("found") or [],
            "added": added,
            "games": games.view(),
        },
    )


def add_game(handler) -> None:
    payload = read_json(handler)
    game_id = str(payload.get("id") or payload.get("game_id") or "").strip()
    mode = str(payload.get("mode") or "link").strip().lower()
    if mode == "custom":
        ok, message, entry = game_queue.add_custom_game(
            str(payload.get("name") or ""),
            path=str(payload.get("path") or ""),
            cli_exe=str(payload.get("cli_exe") or ""),
            cli_args=payload.get("cli_args") or "",
            gui_exe=str(payload.get("gui_exe") or ""),
            requires_admin=bool(payload.get("requires_admin", False)),
            in_queue=bool(payload.get("in_queue", True)),
            game_id=game_id,
        )
        if not ok:
            json_reply(handler, {"ok": False, "error": message}, 400)
            return
        json_reply(handler, {"ok": True, "message": message, "entry": entry, "games": games.view()})
        return
    if mode == "install":
        source_pref = str(payload.get("source") or "auto").strip().lower()
        managed_dir: Path | None = None
        raw_dir = str(payload.get("dir") or payload.get("managed_dir") or "").strip()
        if raw_dir:
            candidate = Path(os.path.expandvars(os.path.expanduser(raw_dir)))
            if not candidate.is_absolute():
                json_reply(
                    handler,
                    {"ok": False, "error": "安装目录请填绝对路径，例如 D:\\Games\\Veyra。"},
                    400,
                )
                return
            try:
                candidate.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                json_reply(handler, {"ok": False, "error": f"无法创建安装目录：{exc}"}, 400)
                return
            managed_dir = candidate
        ok, message = game_installer.start_install(
            game_id,
            source_pref=source_pref,
            in_queue=bool(payload.get("in_queue", True)),
            managed_dir=managed_dir,
        )
        json_reply(
            handler,
            {
                "ok": ok,
                "message": message,
                "install": game_installer.status(),
                "games": games.view(),
            },
            200 if ok else 409,
        )
        return
    ok, message, entry = game_queue.add_game(
        game_id,
        mode=mode,
        path=str(payload.get("path") or ""),
        in_queue=bool(payload.get("in_queue", True)),
        version=str(payload.get("version") or ""),
    )
    if not ok:
        json_reply(handler, {"ok": False, "error": message}, 400)
        return
    json_reply(handler, {"ok": True, "message": message, "entry": entry, "games": games.view()})


def save_queue_order(handler) -> None:
    payload = read_json(handler)
    items = payload.get("items")
    if not isinstance(items, list):
        items = []
    reset_hour = payload.get("reset_hour")
    auto_cleanup = payload.get("auto_cleanup") if "auto_cleanup" in payload else None
    ok, message = game_queue.save_queue_order(
        items, reset_hour=reset_hour, auto_cleanup=auto_cleanup
    )
    if not ok:
        json_reply(handler, {"ok": False, "error": message}, 400)
        return
    json_reply(handler, {"ok": True, "message": message, "games": games.view()})


def start_queue(handler) -> None:
    payload = read_json(handler)
    raw_games = payload.get("games")
    wanted: list[str] | None = None
    if isinstance(raw_games, list):
        wanted = [str(g).strip() for g in raw_games if str(g).strip()]
    elif isinstance(raw_games, str) and raw_games.strip():
        wanted = [seg.strip() for seg in raw_games.replace("，", ",").split(",") if seg.strip()]
    force = bool(payload.get("force", False))
    ok, message = game_queue.QUEUE.start(wanted, force=force, proactive=_runner_of(handler), source="manager")
    status = 200 if ok else 409
    json_reply(handler, {"ok": ok, "message": message, "games": games.view()}, status)


def skip_queue(handler) -> None:
    ok, message = game_queue.QUEUE.skip_current()
    json_reply(handler, {"ok": ok, "message": message, "games": games.view()}, 200 if ok else 409)


def stop_queue(handler) -> None:
    ok, message = game_queue.QUEUE.stop()
    json_reply(handler, {"ok": ok, "message": message, "games": games.view()})


def list_reports(handler) -> None:
    q = _query(handler)
    game_id = q.get("game_id", "")
    try:
        days = int(q.get("days") or game_reports.RETENTION_DAYS)
    except ValueError:
        days = game_reports.RETENTION_DAYS
    try:
        limit = int(q.get("limit") or 50)
    except ValueError:
        limit = 50
    items = game_reports.list_reports(game_id=game_id, days=days, limit=limit,
                                      owner=getattr(handler.bridge, "active_key", ""))
    json_reply(handler, {"ok": True, "items": items})


def check_updates(handler) -> None:
    payload = read_json(handler)
    raw_ids = payload.get("ids")
    ids = [str(x).strip() for x in raw_ids if str(x).strip()] if isinstance(raw_ids, list) else None
    results = game_installer.check_updates(ids)
    has_cnt = sum(1 for item in results.values() if item.get("has_update"))
    msg = (
        f"检查完成：发现 {has_cnt} 款托管游戏有新版本。"
        if results
        else "当前没有托管安装的游戏需要检查更新。"
    )
    json_reply(handler, {"ok": True, "message": msg, "results": results, "games": games.view()})


def install_status(handler) -> None:
    json_reply(handler, {"ok": True, "install": game_installer.status()})


def cancel_install(handler) -> None:
    ok, message = game_installer.cancel()
    json_reply(
        handler,
        {"ok": ok, "message": message, "install": game_installer.status()},
        200 if ok else 409,
    )


def get_mirrorchyan(handler) -> None:
    json_reply(handler, {"ok": True, **game_installer.mirrorchyan_status()})


def save_mirrorchyan(handler) -> None:
    payload = read_json(handler)
    cdk = str(payload.get("cdk") or "")
    info = game_installer.set_mirrorchyan_cdk(cdk)
    msg = "Mirror酱 CDK 已保存到本机 secret.json（不会进入备份）。" if info["configured"] else "已清除 Mirror酱 CDK。"
    json_reply(handler, {"ok": True, "message": msg, **info})


def _segment(handler) -> tuple[str, str]:
    raw = handler.path.split("?", 1)[0]
    tail = unquote(raw[len("/api/games/") :]).strip("/")
    parts = [p for p in tail.split("/") if p]
    game_id = parts[0] if parts else ""
    action = parts[1] if len(parts) > 1 else ""
    return game_id, action


def game_item_action(handler) -> None:
    game_id, action = _segment(handler)
    if not game_id:
        json_reply(handler, {"ok": False, "error": "缺少游戏 ID"}, 400)
        return
    method = str(getattr(handler, "command", "POST") or "POST").upper()

    if method == "DELETE" and not action:
        q = _query(handler)
        payload = read_json(handler)
        delete_files = bool(
            payload.get("delete_files")
            or str(q.get("delete_files", "")).lower() in ("1", "true", "yes")
        )
        ok, message = game_queue.remove_game(game_id, delete_files=delete_files)
        json_reply(handler, {"ok": ok, "message": message, "games": games.view()}, 200 if ok else 400)
        return

    if method == "POST" and action == "run":
        payload = read_json(handler)
        force = bool(payload.get("force", True))
        ok, message = game_queue.QUEUE.run_single(
            game_id, force=force, proactive=_runner_of(handler)
        )
        json_reply(handler, {"ok": ok, "message": message, "games": games.view()}, 200 if ok else 409)
        return

    if method == "POST" and action == "gui":
        ok, message = game_queue.launch_gui(game_id)
        json_reply(handler, {"ok": ok, "message": message}, 200 if ok else 400)
        return

    if method == "POST" and action == "setup":
        ok, message = game_queue.launch_setup(game_id)
        json_reply(handler, {"ok": ok, "message": message}, 200 if ok else 400)
        return

    if method == "POST" and action == "update":
        payload = read_json(handler)
        source_pref = str(payload.get("source") or "auto").strip().lower()
        ok, message = game_installer.start_update(game_id, source_pref=source_pref)
        json_reply(
            handler,
            {
                "ok": ok,
                "message": message,
                "install": game_installer.status(),
                "games": games.view(),
            },
            200 if ok else 400,
        )
        return

    json_reply(handler, {"ok": False, "error": "不认识的游戏操作"}, 404)
