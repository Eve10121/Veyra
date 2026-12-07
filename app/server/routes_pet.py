r"""桌宠与电脑操作确认路由：桌宠页面、状态轮询、动作事件与命令通道。"""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from media import mime_for
from paths import WEB_DIR

from .http import json_reply, read_json, send_bytes, serve_html

PET_PATHS = ("/pet", "/pet.html")


def register(router) -> None:
    for path in PET_PATHS:
        router.get(path)(pet_page)
    router.get("/api/pet/state")(pet_state)
    router.get("/api/pet/preview")(pet_preview)
    router.post("/api/pet/action")(pet_action)
    router.post("/api/pet/event")(pet_event)
    router.post("/api/pet/answer")(pet_answer)
    router.post("/api/pet/cmd")(pet_cmd)
    router.post("/api/cua/confirm")(cua_confirm)


def pet_page(handler) -> None:
    """桌宠舞台页：透明背景，只画身体和气泡（由 Veyra.exe --pet 承载）。"""
    serve_html(handler, WEB_DIR / "pet.html", WEB_DIR / "static")


def pet_state(handler) -> None:
    """桌宠气泡状态：正文就是气泡文字，序号和当前状态放在响应头。

    故意不用 JSON：宿主是 C# 原生窗，没有 JSON 库；返回「头里放序号/状态、正文放文字」
    最省事，中文按 UTF-8 原样塞进去。
    """
    seq, text, status = handler.bridge.pet_state_view()
    cmd, cmd_seq, cmd_arg = handler.bridge.pet_cmd_view()
    data = text.encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "text/plain; charset=utf-8")
    handler.send_header("X-Pet-Seq", str(seq))
    handler.send_header("X-Pet-Status", status or "")
    handler.send_header("X-Pet-Cmd", cmd or "")
    handler.send_header("X-Pet-Cmd-Seq", str(cmd_seq))
    handler.send_header("X-Pet-Cmd-Arg", cmd_arg or "")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(data)


def pet_preview(handler) -> None:
    """形象预览图（「形象」面板的卡片）。"""
    from services import live2d_models

    model_id = (parse_qs(urlparse(handler.path).query).get("id") or [""])[0]
    path = live2d_models.preview(model_id)
    if path is None:
        handler.send_error(404)
        return
    try:
        data = path.read_bytes()
    except OSError:
        handler.send_error(404)
        return
    send_bytes(handler, data, mime_for(path, "image/png"), cache="max-age=60")


def pet_action(handler) -> None:
    """桌宠右键菜单：只收一个动作名，行为在 Bridge.pet_action。"""
    payload = read_json(handler) or {}
    action = str(payload.get("action") or "")
    result = handler.bridge.pet_action(action)
    json_reply(handler, result, 200 if result.get("ok") else 400)


def pet_event(handler) -> None:
    """桌宠触摸互动：收事件名（poke / pat / throw）与可选部位（head / face / body）。"""
    payload = read_json(handler) or {}
    kind = str(payload.get("kind") or "")
    zone = str(payload.get("zone") or "")
    if zone:
        result = handler.bridge.note_pet_event(kind, zone=zone)
    else:
        result = handler.bridge.note_pet_event(kind)
    json_reply(handler, result, 200 if result.get("ok") else 400)


def pet_answer(handler) -> None:
    """桌宠回传「主人点了第几个选项」（pet_ask 的答案由这里进来）。"""
    payload = read_json(handler) or {}
    result = handler.bridge.note_pet_answer(
        str(payload.get("id") or ""), payload.get("index")
    )
    json_reply(handler, result, 200 if result.get("ok") else 400)


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def pet_cmd(handler) -> None:
    """手动下一条桌宠命令：验证「命令通道」的对照实验入口。"""
    payload = read_json(handler) or {}
    cmd = str(payload.get("cmd") or "").strip().lower()
    bridge = handler.bridge
    if cmd == "act":
        result = bridge.pet_act(
            str(payload.get("action") or ""), _num(payload.get("seconds")) or 0.0
        )
    elif cmd == "move_to":
        result = bridge.pet_move_to(
            str(payload.get("target") or ""),
            _num(payload.get("x")),
            _num(payload.get("y")),
        )
    elif cmd == "mouth":
        result = bridge.pet_mouth((_num(payload.get("seconds")) or 0.2) * 1000.0, source="manual")
    elif cmd == "ask":
        options = payload.get("options")
        if isinstance(options, str):
            options = [part for part in options.replace("|", "；").split("；")]
        result = bridge.pet_ask(
            str(payload.get("question") or ""),
            [str(item) for item in (options or [])],
            timeout=min(15.0, _num(payload.get("timeout")) or 15.0),
        )
    else:
        json_reply(handler, {"ok": False, "error": f"不认识的手动命令：{cmd!r}"}, 400)
        return
    json_reply(handler, result, 200 if result.get("ok") else 400)


def cua_confirm(handler) -> None:
    """PC 电脑操作「允许我操作吗」的答复：{"id": "...", "allow": true}。"""
    payload = read_json(handler) or {}
    result = handler.bridge.note_cua_confirm(
        str(payload.get("id") or ""), bool(payload.get("allow"))
    )
    json_reply(handler, result, 200 if result.get("ok") else 400)
