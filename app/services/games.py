"""「游戏」面板的数据层：哪些扩展是游戏脚本、现在在跑没有、怎么停。

约定：manifest 里写了 `"game": "arknights"` 的扩展就是游戏脚本，
值同时是 `data\\config\\game-auto.lock` 里的 game 名（见 services/game_lock.py）。
"""

from __future__ import annotations

from services import extensions as ext_assets
from services import game_lock


def _running() -> tuple[dict, int]:
    """当前锁，以及它是不是真的活着。"""
    lock = game_lock.current()
    pid = int(lock.get("pid") or 0)
    return (lock, pid) if pid and game_lock.alive(pid) else ({}, 0)


def view() -> dict:
    """给面板用：每个游戏脚本一条 + 全局锁状态。"""
    lock, pid = _running()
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
    return {
        "items": items,
        "running": bool(pid),
        "holder": holder if pid else "",
        "pid": pid,
        "started": str(lock.get("started") or "") if pid else "",
        "stray": bool(pid) and not any(item["running"] for item in items),
    }


def stop(name: str = "") -> tuple[bool, str]:
    """停掉正在跑的那一轮。

    `name` 给了就只停这个扩展（且游戏名要对得上）；空 = 停当前持锁的那个。
    """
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
