r"""主动开口 + 宿主通知：`/api/proactive`（设置）、`/api/host/notice`（宿主轮询）。

- 决策在 `services\proactive_web.py`，真的说一句在 `chat_web.Bridge._proactive_say`；
- `/api/host/notice` 给窗口宿主用：它每 3 秒问一次，拿到新 id 就在**窗口不在前台**时
  弹托盘气泡（见 `tools\webview-host\host.cs` 的 `CheckTrayNotice`）。
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from .http import json_reply, read_json


def register(router) -> None:
    router.get("/api/proactive")(get_proactive)
    router.post("/api/proactive")(set_proactive)
    router.get("/api/host/notice")(host_notice)


def _bridge(handler):
    return getattr(handler, "bridge", None)


def get_proactive(handler) -> None:
    bridge = _bridge(handler)
    if bridge is None:
        json_reply(handler, {"error": "服务未初始化"}, 500)
        return
    json_reply(handler, bridge.proactive_view())


def set_proactive(handler) -> None:
    bridge = _bridge(handler)
    if bridge is None:
        json_reply(handler, {"error": "服务未初始化"}, 500)
        return
    json_reply(handler, bridge.set_proactive(read_json(handler)))


def host_notice(handler) -> None:
    """宿主轮询用；`?since=` 是它手里最后一条的序号。"""
    bridge = _bridge(handler)
    if bridge is None:
        json_reply(handler, {"error": "服务未初始化"}, 500)
        return
    query = parse_qs(urlparse(handler.path).query)
    try:
        since = int((query.get("since") or ["0"])[0])
    except (TypeError, ValueError):
        since = 0
    json_reply(handler, bridge.tray_notice(since))
