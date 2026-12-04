"""最小 MCP 客户端（stdio + 行式 JSON-RPC）。

只做我们需要的：连一个本地 MCP 服务器、列工具、调工具。
不引第三方依赖，协议按 MCP 2025-06-18 的 stdio 传输实现。

用途：`windows-mcp` 这类桌面自动化服务器，替掉我们原来的 `pc_cua`。
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
import time

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "2025-06-18"


class McpError(RuntimeError):
    pass


class McpServer:
    """一个常驻的 MCP 服务进程。所有调用串行（MCP 的桌面操作本来也不能并发）。"""

    def __init__(self, command: str, args: list[str] | None = None, *,
                 name: str = "mcp", call_timeout: float = 120.0) -> None:
        self.command = command
        self.args = list(args or [])
        self.name = name
        self.call_timeout = float(call_timeout)
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._replies: dict[int, dict] = {}
        self._next_id = 0
        self._reader: threading.Thread | None = None
        self._tools: list[dict] = []
        self._started_at = 0.0

    # —— 生命周期 ——

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> None:
        if self.alive:
            return
        self._proc = subprocess.Popen(
            [self.command, *self.args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            # 不弹黑框：宿主是 GUI 进程时，spawn 控制台程序会开一个新控制台窗口。
            # 2026-11-08 实测：忘了这个参数，截个图就蹦一个黑窗口出来。
            creationflags=(0x08000000 if os.name == "nt" else 0),  # CREATE_NO_WINDOW
        )
        self._replies.clear()
        self._reader = threading.Thread(target=self._pump, daemon=True)
        self._reader.start()
        init = self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "veyra", "version": "1"},
            },
            timeout=30,
        )
        info = (init.get("result") or {}).get("serverInfo") or {}
        logger.info("MCP 已连上：%s %s", info.get("name"), info.get("version"))
        self._notify("notifications/initialized", {})
        self._tools = []
        self._started_at = time.time()

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass

    # —— 传输 ——

    def _pump(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            rid = msg.get("id")
            if rid is None:
                continue  # 通知/日志，忽略
            self._replies[int(rid)] = msg

    def _notify(self, method: str, params: dict) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _send(self, payload: dict) -> None:
        if not self.alive:
            raise McpError("MCP 服务器没在跑")
        assert self._proc is not None and self._proc.stdin is not None
        with self._write_lock:
            self._proc.stdin.write(json.dumps(payload) + "\n")
            self._proc.stdin.flush()

    def request(self, method: str, params: dict, *, timeout: float | None = None) -> dict:
        with self._lock:
            self._next_id += 1
            rid = self._next_id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        deadline = time.time() + (timeout if timeout is not None else self.call_timeout)
        while time.time() < deadline:
            msg = self._replies.pop(rid, None)
            if msg is not None:
                if "error" in msg:
                    err = msg["error"] or {}
                    raise McpError(str(err.get("message") or err))
                return msg
            if not self.alive:
                raise McpError("MCP 服务器退出了")
            time.sleep(0.02)
        raise McpError(f"{method} 超时（{timeout or self.call_timeout:.0f}s）")

    # —— 工具 ——

    def list_tools(self, *, refresh: bool = False) -> list[dict]:
        if self._tools and not refresh:
            return self._tools
        data = self.request("tools/list", {}, timeout=30)
        self._tools = ((data.get("result") or {}).get("tools")) or []
        return self._tools

    def call(self, tool: str, arguments: dict, *, timeout: float | None = None) -> dict:
        return self.request(
            "tools/call", {"name": tool, "arguments": arguments or {}}, timeout=timeout
        )


_servers: dict[str, McpServer] = {}
_servers_lock = threading.Lock()


def get(name: str, command: str, args: list[str] | None = None, *,
        call_timeout: float = 120.0) -> McpServer:
    """按名字拿一个常驻服务器（第一次调用时启动）。"""
    with _servers_lock:
        server = _servers.get(name)
        if server is None:
            server = McpServer(command, args, name=name, call_timeout=call_timeout)
            _servers[name] = server
        return server


def reset(name: str) -> None:
    with _servers_lock:
        server = _servers.pop(name, None)
    if server is not None:
        server.close()


def text_of(result: dict) -> str:
    """把 MCP 的 content 数组拼成文本（图片另外走 png_of）。"""
    parts = []
    for block in (result.get("content") or []):
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
        elif block.get("type") == "image":
            parts.append(f"[图片 {block.get('mimeType') or 'image/png'}]")
    return "\n".join(p for p in parts if p).strip()


def png_of(result: dict) -> bytes | None:
    """取第一张图（Snapchat/Screenshot 用），给工具的 (文本, png, 发送) 三元组。"""
    import base64

    for block in (result.get("content") or []):
        if isinstance(block, dict) and block.get("type") == "image":
            try:
                return base64.b64decode(str(block.get("data") or ""))
            except Exception:  # noqa: BLE001
                return None
    return None
