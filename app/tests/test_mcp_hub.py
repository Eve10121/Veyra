r"""通用 MCP Hub：stdio 闭环、命名空间、缓存、工具过滤与密钥脱敏。"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import asyncio

from ext_tools import ExtToolRegistry
from services import mcp_hub, session_mode

from tests.support import temp_dir
from tests.support_agent import make_stimulus

FAKE_SERVER = r'''
import json
import sys

def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        msg = json.loads(line)
    except ValueError:
        continue
    if "id" not in msg:
        continue
    method = msg.get("method")
    if method == "initialize":
        result = {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "serverInfo": {"name": "fake", "version": "1"},
        }
    elif method == "tools/list":
        result = {"tools": [
            {
                "name": "echo",
                "description": "echo text",
                "inputSchema": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
            },
            {
                "name": "delete_file",
                "description": "danger",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "this_is_a_really_really_really_really_really_really_long_tool_name",
                "description": "long",
                "inputSchema": {"type": "object", "properties": {}},
            },
        ]}
    elif method == "tools/call":
        result = {"content": [
            {"type": "text", "text": "echo:" + json.dumps(msg.get("params", {}).get("arguments"), ensure_ascii=False)}
        ]}
    else:
        result = {}
    send({"jsonrpc": "2.0", "id": msg["id"], "result": result})
'''

BROKEN_SERVER = r'''
import sys
sys.stderr.write("fake startup boom\n")
sys.stderr.flush()
sys.exit(3)
'''


def _use_tmp(base: Path) -> None:
    mcp_hub.CONFIG_FILE = base / "mcp_servers.json"
    mcp_hub.CACHE_FILE = base / "mcp_tools_cache.json"
    mcp_hub.reset_for_tests()


def test_stdio_roundtrip_namespacing_and_disabled_tools():
    with temp_dir("mcp_hub_ok") as base:
        _use_tmp(base)
        script = base / "fake_mcp.py"
        script.write_text(FAKE_SERVER, encoding="utf-8")
        ok, error, _item = mcp_hub.save_server(
            "demo",
            {
                "enabled": True,
                "transport": "stdio",
                "command": sys.executable,
                "args": ["-u", str(script)],
                "risk": "confirm",
                "chat_safe": True,
            },
        )
        assert ok, error
        tested = mcp_hub.test_server("demo")
        assert tested["ok"], tested
        assert tested["count"] == 3

        view = mcp_hub.public_view()["servers"][0]
        assert view["state"] == "running"
        assert view["risk"] == "confirm" and view["chat_safe"] is True

        runtimes = mcp_hub.active_runtimes()
        assert len(runtimes) == 1
        runtime = runtimes[0]
        names = [tool.name for tool in runtime.tools]
        assert "mcp_demo__echo" in names
        assert all(len(name) <= 64 for name in names)
        assert runtime.chat_safe is True

        # 禁用子工具后不再出现在工具表里
        ok, error, _ = mcp_hub.save_server(
            "demo",
            {
                "enabled": True,
                "command": sys.executable,
                "args": ["-u", str(script)],
                "risk": "confirm",
                "chat_safe": True,
                "disabled_tools": ["delete_file"],
            },
        )
        assert ok, error
        names = [tool.name for tool in mcp_hub.active_runtimes()[0].tools]
        assert "mcp_demo__delete_file" not in names

        # 缓存可以直接挂载，调用时才真正跑子进程
        echo = next(tool for tool in mcp_hub.active_runtimes()[0].tools if tool.name == "mcp_demo__echo")
        schema = echo.schema()
        assert schema["function"]["parameters"]["properties"]["text"]["type"] == "string"
        mcp_hub.close_all()
        mcp_hub.reset_for_tests()
        text, png, send = __import__("asyncio").run(echo.call({"text": "你好"}))
        assert "echo:" in text and "你好" in text
        assert png is None and send is False
        mcp_hub.close_all()


def test_broken_server_does_not_raise_and_reports_stderr():
    with temp_dir("mcp_hub_broken") as base:
        _use_tmp(base)
        script = base / "broken_mcp.py"
        script.write_text(BROKEN_SERVER, encoding="utf-8")
        ok, error, _ = mcp_hub.save_server(
            "broken",
            {
                "enabled": True,
                "command": sys.executable,
                "args": ["-u", str(script)],
            },
        )
        assert ok, error
        result = mcp_hub.test_server("broken")
        assert result["ok"] is False
        assert "fake startup boom" in result["stderr"]
        assert mcp_hub.active_runtimes() == []
        mcp_hub.close_all()


def test_public_view_masks_secrets():
    with temp_dir("mcp_hub_mask") as base:
        _use_tmp(base)
        ok, error, item = mcp_hub.save_server(
            "masked",
            {
                "enabled": False,
                "command": "echo",
                "env": {"TOKEN": "plain-secret", "REF": "${MCP_TOKEN}"},
                "headers": {"Authorization": "Bearer plain-secret"},
            },
        )
        assert ok, error
        assert item["env"]["TOKEN"] == "***"
        assert item["env"]["REF"] == "${MCP_TOKEN}"
        assert item["headers"]["Authorization"] == "***"

        text = mcp_hub.redact_config_for_backup(
            mcp_hub.CONFIG_FILE.read_text(encoding="utf-8")
        )
        assert "plain-secret" not in text
        assert "${MCP_TOKEN}" in text
        data = json.loads(text)
        assert data["mcpServers"]["masked"]["env"]["TOKEN"] == "***"


async def test_mcp_tools_enter_ext_registry(make_settings):
    with temp_dir("mcp_hub_registry") as base:
        _use_tmp(base)
        script = base / "fake_mcp.py"
        script.write_text(FAKE_SERVER, encoding="utf-8")
        ok, error, _ = mcp_hub.save_server(
            "demo",
            {
                "command": sys.executable,
                "args": ["-u", str(script)],
                "chat_safe": False,
            },
        )
        assert ok, error
        assert mcp_hub.test_server("demo")["ok"]
        runtime = mcp_hub.active_runtimes()[0]
        registry = ExtToolRegistry(make_settings(), runtimes=[runtime])
        token = session_mode.set_current(session_mode.WORK)
        try:
            schemas = registry.schemas(make_stimulus("hi"))
            names = [item["function"]["name"] for item in schemas]
            assert "mcp_demo__echo" in names
            result = await registry.run(
                {
                    "function": {
                        "name": "mcp_demo__echo",
                        "arguments": json.dumps({"text": "registry"}),
                    }
                },
                make_stimulus("hi"),
            )
            assert "echo:" in result[0] and "registry" in result[0]
        finally:
            session_mode.reset(token)
            mcp_hub.close_all()


class _McpHttpHandler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        try:
            msg = json.loads(self.rfile.read(length).decode("utf-8"))
        except ValueError:
            self.send_error(400)
            return
        method = str(msg.get("method") or "")
        if method == "initialize":
            result = {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "serverInfo": {"name": "http-fake", "version": "1"},
            }
        elif method == "tools/list":
            result = {"tools": [{
                "name": "echo",
                "description": "http echo",
                "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}},
            }]}
        elif method == "tools/call":
            result = {"content": [{"type": "text", "text": "http:" + json.dumps(msg.get("params", {}).get("arguments"))}]}
        else:
            result = {}
        body = json.dumps({"jsonrpc": "2.0", "id": msg.get("id"), "result": result}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


async def test_http_transport_roundtrip():
    with temp_dir("mcp_hub_http") as base:
        _use_tmp(base)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _McpHttpHandler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{httpd.server_address[1]}/mcp"
            ok, error, _ = mcp_hub.save_server(
                "remote",
                {"transport": "http", "url": url, "chat_safe": True},
            )
            assert ok, error
            tested = mcp_hub.test_server("remote")
            assert tested["ok"], tested
            runtime = mcp_hub.active_runtimes()[0]
            tool = next(t for t in runtime.tools if t.name == "mcp_remote__echo")
            text, png, send = await tool.call({"text": "http"})
            assert "http:" in text and "http" in text
            assert png is None and send is False
        finally:
            mcp_hub.close_all()
            httpd.shutdown()
            httpd.server_close()
