r"""游戏面板路由：列出游戏脚本 + 一键停掉正在跑的那一轮。"""

from __future__ import annotations

from services import games

from .http import json_reply, read_json


def register(router) -> None:
    router.get("/api/games")(list_games)
    router.post("/api/games/stop")(stop_game)


def list_games(handler) -> None:
    json_reply(handler, games.view())


def stop_game(handler) -> None:
    payload = read_json(handler)
    name = str(payload.get("name") or "")
    ok, message = games.stop(name)
    json_reply(handler, {"ok": ok, "message": message, "games": games.view()})
