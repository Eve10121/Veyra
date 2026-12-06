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
from collections import deque

import httpx

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "2025-06-18"


class McpError(RuntimeError):
    pass


class McpServer:
    """一个常驻的 MCP 服务进程。所有调用串行（MCP 的桌面操作本来也不能并发）。"""

    def __init__(self, command: str, args: list[str] | None = None, *,
                 name: str = "mcp", call_timeout: float = 120.0,
                 env: dict[str, str] | None = None,
                 cwd: str | None = None) -> None:
        self.command = command
        self.args = list(args or [])
        self.name = name
        self.call_timeout = float(call_timeout)
        self.env = {str(k): str(v) for k, v in (env or {}).items()}
        self.cwd = str(cwd or "").strip() or None
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._replies: dict[int, dict] = {}
        self._next_id = 0
        self._reader: threading.Thread | None = None
        self._stderr_reader: threading.Thread | None = None
        self._stderr_tail: deque[str] = deque(maxlen=20)
        self._tools: list[dict] = []
        self._started_at = 0.0

    # —— 生命周期 ——

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stderr_tail(self, limit: int = 20) -> str:
        return "\n".join(list(self._stderr_tail)[-max(1, int(limit)):]).strip()

    def start(self) -> None:
        if self.alive:
            return
        env = dict(os.environ)
        env.update(self.env)
        try:
            self._proc = subprocess.Popen(
                [self.command, *self.args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                cwd=self.cwd,
                # 不弹黑框：宿主是 GUI 进程时，spawn 控制台程序会开一个新控制台窗口。
                # 2026-11-08 实测：忘了这个参数，截个图就蹦一个黑窗口出来。
                creationflags=(0x08000000 if os.name == "nt" else 0),  # CREATE_NO_WINDOW
            )
        except OSError as exc:
            raise McpError(f"启动失败：{exc}") from exc
        self._replies.clear()
        self._stderr_tail.clear()
        self._reader = threading.Thread(target=self._pump, daemon=True)
        self._reader.start()
        if self._proc.stderr is not None:
            self._stderr_reader = threading.Thread(target=self._pump_stderr, daemon=True)
            self._stderr_reader.start()
        try:
            init = self.request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "veyra", "version": "1"},
                },
                timeout=30,
            )
        except Exception:
            self.close()
            raise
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

    def _pump_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        for line in proc.stderr:
            text = line.rstrip()
            if text:
                self._stderr_tail.append(text[:500])

    def _notify(self, method: str, params: dict) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _send(self, payload: dict) -> None:
        if not self.alive:
            tail = self.stderr_tail()
            raise McpError("MCP 服务器没在跑" + (f"（stderr：{tail}）" if tail else ""))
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
                tail = self.stderr_tail()
                raise McpError("MCP 服务器退出了" + (f"（stderr：{tail}）" if tail else ""))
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


class HttpMcpServer:
    """MCP Streamable HTTP 客户端（Phase 2）。

    兼容 `application/json` 与 `text/event-stream` 两种响应；维护 `Mcp-Session-Id`。
    接口与 McpServer 对齐，方便 hub 无感切换。
    """

    def __init__(self, url: str, headers: dict[str, str] | None = None, *,
                 name: str = "mcp", call_timeout: float = 120.0) -> None:
        self.url = str(url)
        self.headers = {str(k): str(v) for k, v in (headers or {}).items()}
        self.name = name
        self.call_timeout = float(call_timeout)
        self._ready = False
        self._session_id = ""
        self._lock = threading.Lock()
        self._next_id = 0
        self._tools: list[dict] = []

    @property
    def alive(self) -> bool:
        return self._ready

    def stderr_tail(self, limit: int = 20) -> str:
        return ""

    def start(self) -> None:
        self._ready = False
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
        logger.info("MCP HTTP 已连上：%s %s", info.get("name"), info.get("version"))
        self._notify("notifications/initialized", {})
        self._ready = True

    def close(self) -> None:
        self._ready = False
        self._session_id = ""

    def _headers(self) -> dict[str, str]:
        out = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **self.headers,
        }
        if self._session_id:
            out["Mcp-Session-Id"] = self._session_id
        return out

    def _post(self, payload: dict, timeout: float) -> dict:
        with httpx.Client(
            timeout=max(0.1, timeout), follow_redirects=True, trust_env=False
        ) as client:
            with client.stream("POST", self.url, json=payload, headers=self._headers()) as resp:
                session = resp.headers.get("mcp-session-id") or resp.headers.get("Mcp-Session-Id")
                if session:
                    self._session_id = str(session)
                if resp.status_code >= 400:
                    body = resp.read().decode("utf-8", errors="replace")
                    raise McpError(f"HTTP {resp.status_code}：{body[:500]}")
                ctype = str(resp.headers.get("content-type") or "").lower()
                if "text/event-stream" in ctype:
                    for line in resp.iter_lines():
                        text = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else str(line)
                        text = text.strip()
                        if not text.startswith("data:"):
                            continue
                        data = text[5:].strip()
                        if not data or data == "[DONE]":
                            continue
                        try:
                            message = json.loads(data)
                        except ValueError:
                            continue
                        if isinstance(message, dict) and message.get("id") == payload.get("id"):
                            return message
                    raise McpError("SSE 流结束但没收到响应")
                body = resp.read()
                try:
                    return json.loads(body.decode("utf-8"))
                except (UnicodeDecodeError, ValueError) as exc:
                    raise McpError(f"HTTP 返回不是 JSON：{body[:200]!r}") from exc

    def _notify(self, method: str, params: dict) -> None:
        try:
            self._post({"jsonrpc": "2.0", "method": method, "params": params}, 15)
        except McpError:
            logger.debug("MCP HTTP 通知发送失败：%s", method, exc_info=True)

    def request(self, method: str, params: dict, *, timeout: float | None = None) -> dict:
        with self._lock:
            self._next_id += 1
            rid = self._next_id
        message = self._post(
            {"jsonrpc": "2.0", "id": rid, "method": method, "params": params},
            timeout if timeout is not None else self.call_timeout,
        )
        if isinstance(message, dict) and "error" in message:
            err = message["error"] or {}
            raise McpError(str(err.get("message") or err))
        return message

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
        call_timeout: float = 120.0,
        env: dict[str, str] | None = None,
        cwd: str | None = None) -> McpServer:
    """按名字拿一个常驻服务器（第一次调用时启动）。"""
    with _servers_lock:
        server = _servers.get(name)
        if server is None:
            server = McpServer(
                command, args, name=name, call_timeout=call_timeout, env=env, cwd=cwd
            )
            _servers[name] = server
        return server


def reset(name: str) -> None:
    with _servers_lock:
        server = _servers.pop(name, None)
    if server is not None:
        server.close()


def close_all() -> None:
    with _servers_lock:
        servers = list(_servers.values())
        _servers.clear()
    for server in servers:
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
