r"""人格路由：GET /api/persona、POST /api/persona 及人设卡片导出/预览/导入。"""

from __future__ import annotations

from services import persona_card

from .http import json_reply, read_json


def register(router) -> None:
    router.get("/api/persona")(get_persona)
    router.post("/api/persona")(update_persona)
    router.post("/api/persona/card/export")(export_card)
    router.post("/api/persona/card/preview")(preview_card)
    router.post("/api/persona/card/import")(import_card)


def get_persona(handler) -> None:
    json_reply(handler, handler.bridge.persona_view())


def update_persona(handler) -> None:
    ok, error, view, status = handler.bridge.update_persona(read_json(handler))
    if ok:
        json_reply(handler, {"ok": True, "persona": view})
    else:
        json_reply(handler, {"error": error}, status)


def export_card(handler) -> None:
    payload = read_json(handler)
    bridge = getattr(handler, "bridge", None)
    default_key = getattr(bridge, "active_key", "") if bridge is not None else ""
    session_key = str(payload.get("session_key") or default_key or "")
    try:
        card, warnings, filename = persona_card.export_card(
            session_key,
            name=str(payload.get("name") or ""),
            author=str(payload.get("author") or ""),
            tagline=str(payload.get("tagline") or ""),
            tags=payload.get("tags"),
            include_avatar=bool(payload.get("include_avatar", True)),
            include_appearance=bool(payload.get("include_appearance", True)),
        )
    except ValueError as exc:
        json_reply(handler, {"ok": False, "error": str(exc)}, 400)
        return
    if payload.get("pick_folder"):
        chosen = persona_card.pick_export_folder("选择人设卡片导出文件夹")
        if not chosen:
            json_reply(handler, {"ok": True, "cancelled": True})
            return
        try:
            saved = persona_card.save_card_to_dir(card, chosen, filename)
        except (OSError, ValueError) as exc:
            json_reply(handler, {"ok": False, "error": f"写入失败：{exc}"}, 400)
            return
        json_reply(
            handler,
            {"ok": True, "saved_path": str(saved), "filename": saved.name, "warnings": warnings},
        )
        return
    json_reply(handler, {"ok": True, "card": card, "warnings": warnings, "filename": filename})


def preview_card(handler) -> None:
    payload = read_json(handler)
    raw = payload.get("card") if "card" in payload else payload
    parsed, err = persona_card.parse_card(raw)
    if parsed is None:
        json_reply(handler, {"ok": False, "error": err}, 400)
        return
    json_reply(handler, {"ok": True, "card": parsed})


def import_card(handler) -> None:
    payload = read_json(handler)
    raw = payload.get("card")
    if raw is None:
        json_reply(handler, {"ok": False, "error": "缺少卡片内容（card）"}, 400)
        return
    bridge = getattr(handler, "bridge", None)
    ok, err, result = persona_card.import_card(
        raw,
        mode=str(payload.get("mode") or "new"),
        target_session_key=str(payload.get("session_key") or ""),
        apply_appearance=bool(payload.get("apply_appearance", False)),
        bridge=bridge,
    )
    if not ok:
        json_reply(handler, {"ok": False, "error": err}, 400)
        return
    json_reply(handler, {"ok": True, **result})
