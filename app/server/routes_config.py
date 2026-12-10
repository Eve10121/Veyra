r"""设置相关路由：GET /api/config（读）、POST /api/config（改 / 恢复默认 / 换 key）。"""

from __future__ import annotations

import config_overlay

from .http import json_reply, read_json


def register(router) -> None:
    router.get("/api/config")(get_config)
    router.post("/api/config")(update_config)
    router.post("/api/config/decision/test")(test_decision)
    router.post("/api/models")(list_models)


def get_config(handler) -> None:
    view = dict(handler.bridge.config_view())
    view["providers"] = config_overlay.PROVIDERS
    json_reply(handler, view)


def list_models(handler) -> None:
    """按页面给的地址 + key 现场拉模型列表；拉不到就 400，前端退回静态列表。"""
    result = handler.bridge.fetch_models(read_json(handler))
    json_reply(handler, result, 200 if result.get("ok") else 400)


def update_config(handler) -> None:
    ok, error, view, status = handler.bridge.update_config(read_json(handler))
    if ok:
        json_reply(handler, {"ok": True, "config": view})
    else:
        json_reply(handler, {"error": error}, status)


def test_decision(handler) -> None:
    """用页面当前表单里的地址/模型/Key 实测一次 Jev 决策调用（不改已保存配置）。"""
    result = handler.bridge.test_decision(read_json(handler))
    json_reply(handler, result, 200 if result.get("ok") else 400)
