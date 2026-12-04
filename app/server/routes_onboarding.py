r"""首次引导路由：GET /api/onboarding（配好了吗）、POST /api/onboarding/test（真的能用吗）。"""

from __future__ import annotations

from .http import json_reply, read_json


def register(router) -> None:
    router.get("/api/onboarding")(status)
    router.post("/api/onboarding/test")(test)


def status(handler) -> None:
    json_reply(handler, handler.bridge.onboarding_view())


def test(handler) -> None:
    result = handler.bridge.test_connection(read_json(handler))
    json_reply(handler, result, 200 if result.get("ok") else 400)
