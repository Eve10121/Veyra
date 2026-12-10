"""多游戏 AI 游玩 HTTP 路由：step / status / mode。"""

from __future__ import annotations

from urllib.parse import parse_qs, unquote, urlparse

from services import game_play

from .http import json_reply, read_json


def register(router) -> None:
    router.get("/api/game-play/status")(get_status)
    router.post("/api/game-play/mode")(set_mode)
    # POST /api/game-play/<game_id>/step
    router.prefix("/api/game-play/")(game_play_prefix)


def _settings_and_bubble(handler):
    bridge = getattr(handler, "bridge", None)
    settings = getattr(bridge, "settings", None) if bridge is not None else None
    bubble = getattr(bridge, "publish_pet_bubble", None) if bridge is not None else None
    return settings, bubble


def get_status(handler) -> None:
    qs = parse_qs(urlparse(handler.path).query)
    game_id = (qs.get("game_id") or [""])[0]
    json_reply(handler, game_play.status(game_id))


def set_mode(handler) -> None:
    payload = read_json(handler)
    game_id = str(payload.get("game_id") or "").strip()
    mode = str(payload.get("mode") or "").strip()
    if not game_id or not mode:
        json_reply(handler, {"ok": False, "error": "需要 game_id 和 mode"}, 400)
        return
    ok, msg = game_play.set_mode(game_id, mode)
    if not ok:
        json_reply(handler, {"ok": False, "error": msg}, 400)
        return
    json_reply(handler, {"ok": True, "message": msg, **game_play.status(game_id)})


def game_play_prefix(handler) -> None:
    method = str(getattr(handler, "command", "POST") or "POST").upper()
    raw_path = handler.path.split("?", 1)[0]
    tail = unquote(raw_path[len("/api/game-play/") :]).strip("/")
    parts = [p for p in tail.split("/") if p]
    if method == "POST" and len(parts) == 2 and parts[1] == "step":
        game_id = parts[0]
        payload = read_json(handler)
        settings, bubble = _settings_and_bubble(handler)
        result = game_play.step(game_id, payload, settings=settings, bubble_sink=bubble)
        json_reply(handler, result, 200 if result.get("ok") else 404)
        return
    json_reply(handler, {"ok": False, "error": "未知游戏游玩接口"}, 404)
