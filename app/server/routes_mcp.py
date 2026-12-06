"""通用 MCP 服务配置与测试接口。"""

from __future__ import annotations

from urllib.parse import unquote

from services import mcp_hub

from .http import json_reply, read_json


def register(router) -> None:
    router.get("/api/mcp/servers")(list_servers)
    router.post("/api/mcp/servers")(save_servers)
    # 带服务名的动作用前缀路由：/api/mcp/servers/<name>/{test,toggle}
    router.prefix("/api/mcp/servers/")(server_action)


def _view() -> dict:
    view = mcp_hub.public_view()
    view["file"] = str(mcp_hub.CONFIG_FILE)
    return view


def _rebuild(handler) -> dict:
    bridge = getattr(handler, "bridge", None)
    if bridge is None:
        return {"agent_rebuilt": False, "rebuild_error": "没有可重建的 Agent"}
    ok, error, _view_data, status = bridge.rebuild_mcp()
    return {
        "agent_rebuilt": bool(ok),
        "rebuild_error": "" if ok else error,
        "rebuild_status": 200 if ok else status,
    }


def list_servers(handler) -> None:
    json_reply(handler, _view())


def _extract_servers(payload: dict) -> dict:
    for key in ("servers", "mcpServers"):
        servers = payload.get(key)
        if isinstance(servers, dict):
            return servers
    if payload.get("name"):
        return {str(payload["name"]): payload}
    # 也允许直接贴 {name: {...}} 这种
    if payload and all(isinstance(value, dict) for value in payload.values()):
        return payload
    return {}


def save_servers(handler) -> None:
    payload = read_json(handler)
    servers = _extract_servers(payload)
    if not servers:
        json_reply(handler, {"ok": False, "error": "没有找到 mcpServers 配置"}, 400)
        return
    saved: list[str] = []
    errors: list[str] = []
    for name, raw in servers.items():
        ok, error, _item = mcp_hub.save_server(str(name), raw if isinstance(raw, dict) else {})
        if ok:
            saved.append(str(name))
        else:
            errors.append(f"{name}: {error}")
    if errors:
        json_reply(handler, {"ok": False, "error": "；".join(errors), "saved": saved}, 400)
        return
    info = _rebuild(handler)
    if not info.get("agent_rebuilt"):
        json_reply(
            handler,
            {"ok": False, "error": info.get("rebuild_error") or "配置已保存，但 Agent 没重建",
             "saved": saved, "servers": _view()["servers"]},
            409,
        )
        return
    json_reply(handler, {"ok": True, "saved": saved, **_view()})


def _segment(handler) -> tuple[str, str]:
    raw = handler.path.split("?", 1)[0]
    tail = unquote(raw[len("/api/mcp/servers/"):]).strip("/")
    parts = [part for part in tail.split("/") if part]
    name = parts[0] if parts else ""
    action = parts[1] if len(parts) > 1 else ""
    return name, action


def server_action(handler) -> None:
    name, action = _segment(handler)
    if not name:
        json_reply(handler, {"ok": False, "error": "缺少服务名"}, 400)
        return
    method = str(getattr(handler, "command", "POST") or "POST").upper()

    if method == "DELETE" and not action:
        ok, error = mcp_hub.remove_server(name)
        if not ok:
            json_reply(handler, {"ok": False, "error": error}, 404)
            return
        info = _rebuild(handler)
        json_reply(handler, {"ok": True, "removed": name, **_view(), **info})

    elif method == "POST" and action == "toggle":
        payload = read_json(handler)
        ok, error, _item = mcp_hub.set_enabled(name, bool(payload.get("enabled")))
        if not ok:
            json_reply(handler, {"ok": False, "error": error}, 400)
            return
        info = _rebuild(handler)
        json_reply(handler, {"ok": True, **_view(), **info})

    elif method == "POST" and action == "test":
        result = mcp_hub.test_server(name)
        info = _rebuild(handler) if result.get("ok") else {"agent_rebuilt": False}
        json_reply(
            handler,
            {"ok": bool(result.get("ok")), **result, "servers": _view()["servers"], **info},
            200 if result.get("ok") else 400,
        )

    else:
        json_reply(handler, {"ok": False, "error": "不认识的操作"}, 404)
