r"""人格路由：GET /api/persona（读）、POST /api/persona（保存 / 恢复默认）。"""

from __future__ import annotations

from .http import json_reply, read_json


def register(router) -> None:
    router.get("/api/persona")(get_persona)
    router.post("/api/persona")(update_persona)


def get_persona(handler) -> None:
    json_reply(handler, handler.bridge.persona_view())


def update_persona(handler) -> None:
    ok, error, view, status = handler.bridge.update_persona(read_json(handler))
    if ok:
        json_reply(handler, {"ok": True, "persona": view})
    else:
        json_reply(handler, {"error": error}, status)
