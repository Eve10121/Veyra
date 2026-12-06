"""MCP 配置接口：批量导入、测试/启停/删除的最小路由测试。"""

from __future__ import annotations

import io
import json

from server import routes_mcp
from services import mcp_hub


class _Handler:
    def __init__(self, path: str, method: str = "POST", body: dict | None = None, bridge=None) -> None:
        self.path = path
        self.command = method
        self.bridge = bridge
        raw = json.dumps(body or {}).encode("utf-8")
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.status: int | None = None

    def send_response(self, code: int) -> None:
        self.status = code

    def send_header(self, key: str, value: str) -> None:
        return None

    def end_headers(self) -> None:
        return None


class _Bridge:
    def __init__(self) -> None:
        self.calls = 0

    def rebuild_mcp(self):
        self.calls += 1
        return True, "", {}, 200


def test_mcp_save_route_accepts_mcpservers_json():
    saved = []
    old_save, old_view = mcp_hub.save_server, mcp_hub.public_view
    mcp_hub.save_server = lambda name, raw: (saved.append(name) or True, "", {"name": name})
    mcp_hub.public_view = lambda: {"servers": [{"name": "demo"}], "file": "x"}
    bridge = _Bridge()
    handler = _Handler(
        "/api/mcp/servers",
        body={"mcpServers": {"demo": {"command": "echo", "enabled": True}}},
        bridge=bridge,
    )
    try:
        routes_mcp.save_servers(handler)
    finally:
        mcp_hub.save_server, mcp_hub.public_view = old_save, old_view
    assert handler.status == 200
    assert saved == ["demo"]
    assert bridge.calls == 1
    payload = json.loads(handler.wfile.getvalue().decode("utf-8"))
    assert payload["ok"] is True
    assert payload["servers"][0]["name"] == "demo"


def test_mcp_action_routes_test_toggle_delete():
    calls: list[tuple] = []
    old_test, old_toggle, old_remove, old_view = (
        mcp_hub.test_server, mcp_hub.set_enabled, mcp_hub.remove_server, mcp_hub.public_view,
    )
    mcp_hub.test_server = lambda name: (calls.append(("test", name)) or {"ok": True, "tools": []})
    mcp_hub.set_enabled = lambda name, enabled: (
        calls.append(("toggle", name, enabled)) or (True, "", {"name": name})
    )
    mcp_hub.remove_server = lambda name: (calls.append(("remove", name)) or (True, ""))
    mcp_hub.public_view = lambda: {"servers": [], "file": "x"}
    bridge = _Bridge()
    try:
        test_h = _Handler("/api/mcp/servers/demo/test", method="POST", bridge=bridge)
        routes_mcp.server_action(test_h)
        assert test_h.status == 200

        toggle_h = _Handler(
            "/api/mcp/servers/demo/toggle", method="POST",
            body={"enabled": False}, bridge=bridge,
        )
        routes_mcp.server_action(toggle_h)
        assert toggle_h.status == 200

        delete_h = _Handler("/api/mcp/servers/demo", method="DELETE", bridge=bridge)
        routes_mcp.server_action(delete_h)
        assert delete_h.status == 200
    finally:
        (mcp_hub.test_server, mcp_hub.set_enabled,
         mcp_hub.remove_server, mcp_hub.public_view) = (
            old_test, old_toggle, old_remove, old_view,
        )
    assert calls == [("test", "demo"), ("toggle", "demo", False), ("remove", "demo")]
    assert bridge.calls == 3
