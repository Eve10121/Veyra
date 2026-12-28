"""「游戏」面板的数据层：哪些扩展是游戏脚本、现在在跑没有、怎么停。

约定：manifest 里写了 `"game": "arknights"` 的扩展就是游戏脚本，
值同时是 `data\\config\\game-auto.lock` 里的 game 名（见 services/game_lock.py）。
"""

from __future__ import annotations

from services import extensions as ext_assets
from services import game_installer
from services import game_lock
from services import game_queue


def _running() -> tuple[dict, int]:
    """当前锁，以及它是不是真的活着。"""
    lock = game_lock.current()
    pid = int(lock.get("pid") or 0)
    return (lock, pid) if pid and game_lock.alive(pid) else ({}, 0)


def view() -> dict:
    """给面板用：每个游戏脚本一条 + 全局锁状态。"""
    lock, pid = _running()
    if game_queue.QUEUE.is_running() and not game_queue.QUEUE.visible():
        lock, pid = {}, 0
    holder = str(lock.get("game") or "")
    items = []
    for ext in ext_assets.discover():
        if not ext.game:
            continue
        mine = bool(pid) and holder == ext.game
        features = [
            {
                "key": key,
                "label": str(spec.get("label") or key),
                "hint": str(spec.get("hint") or ""),
                "value": bool(ext.config.get(key, spec.get("default"))),
            }
            for key, spec in ext.config_spec.items()
            if spec.get("feature")
        ]
        items.append(
            {
                "name": ext.name,
                "game": ext.game,
                "description": ext.description,
                "enabled": ext.enabled,
                "error": ext.error,
                "installed": ext_assets.install_ok(ext),
                "homepage": ext.homepage,
                "tools": [t.get("name", "") for t in ext.tools],
                "features": features,
                # 任务参数：manifest 的 config 里标了 "game_panel": true 的那些。
                # 连接类配置（maa_dir / adb_path / mode…）留在「扩展」页，别把游戏卡片撑爆。
                "config": [
                    {
                        "key": key,
                        "label": str(spec.get("label") or key),
                        "type": str(spec.get("type") or "string"),
                        "hint": str(spec.get("hint") or ""),
                        "value": ext.config.get(key, spec.get("default")),
                    }
                    for key, spec in ext.config_spec.items()
                    if spec.get("game_panel") and not spec.get("hidden")
                ],
                "running": mine,
                "pid": pid if mine else 0,
                "tool": str(lock.get("tool") or "") if mine else "",
                "started": str(lock.get("started") or "") if mine else "",
            }
        )
    items.sort(key=lambda item: item["name"])
    queue_status = game_queue.QUEUE.status()
    updates = game_installer.cached_updates()
    manager_items = game_queue.QUEUE.manager_items()
    for it in manager_items:
        upd = updates.get(it["id"]) or {}
        it["latest_version"] = str(upd.get("latest_version") or "")
        it["has_update"] = bool(upd.get("has_update", False))
        it["update_error"] = str(upd.get("error") or "")
    return {
        "items": items,
        "manager": manager_items,
        "queue": queue_status,
        "install": game_installer.status(),
        "mirrorchyan": game_installer.mirrorchyan_status(),
        "running": bool(pid) or bool(queue_status.get("running")),
        "holder": holder if pid else str(queue_status.get("current_id") or ""),
        "pid": pid,
        "started": str(lock.get("started") or "") if pid else str(queue_status.get("started_at") or ""),
        "stray": bool(pid) and not any(item["running"] for item in items) and not bool(queue_status.get("running")),
    }


def stop(name: str = "") -> tuple[bool, str]:
    """停掉正在跑的那一轮。

    `name` 给了就只停这个扩展（且游戏名要对得上）；空 = 停整个队列与当前持锁的脚本。
    """
    if game_queue.QUEUE.is_running():
        if not game_queue.QUEUE.visible():
            return False, "当前人格没有运行中的队列。"
        if not name:
            return game_queue.QUEUE.stop()
    lock, pid = _running()
    if not pid:
        game_lock.release(str(lock.get("game") or ""))
        return False, "现在没有在跑的游戏脚本。"

    holder = str(lock.get("game") or "")
    if name:
        found = next((e for e in ext_assets.discover() if e.name == name), None)
        if found is None:
            return False, f"没有这个扩展：{name}"
        if not found.game:
            return False, f"{name} 不是游戏脚本，这里不管它。"
        if holder and holder != found.game:
            return False, f"正在跑的是「{holder}」，不是「{found.game}」，没动它。"

    killed = game_lock.kill(pid)
    if not game_lock.alive(pid):
        game_lock.release(holder)
        return True, f"已停下（{holder or '未知'}，pid={pid}）。"
    return False, (
        f"发了结束信号但 pid={pid} 还活着"
        f"（TerminateProcess {'返回真' if killed else '失败'}），再点一次或者用任务管理器。"
    )
