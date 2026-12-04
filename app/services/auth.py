r"""本地访问保护：Host / Origin 校验 + 启动令牌。

只挡"本机上的浏览器网页"这类最常见的攻击面（任意网站都能 POST 到 127.0.0.1），
不假装能挡住本机管理员。

- Host 必须是本机 / 局域网 / Tailscale（或 .env 的 REMOTE_HOSTS）——
  防 DNS rebinding，也让手机能连进来；
- 带 Origin 的请求必须来自自己（防 CSRF）；
- `/api/*` 除 `/api/health` 外要令牌：cookie `ma_token`、`X-Auth-Token` 头，或
  打开页面时 URL 上的 `?t=`。
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import secrets
from urllib.parse import parse_qs, urlparse

from paths import CONFIG_DIR

logger = logging.getLogger("auth")

TOKEN_FILE = CONFIG_DIR / "server.token"
COOKIE_NAME = "ma_token"
PUBLIC_PATHS = {"/api/health"}
OK_HOSTS = {"127.0.0.1", "localhost", "::1"}
# Tailscale 的地址段（CGNAT 100.64.0.0/10）。手机走 Tailscale 时 Host 会是 100.x。
TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")


def _extra_hosts() -> set[str]:
    """额外放行的域名（给 Cloudflare Tunnel 之类用）。

    在 .env 里写 REMOTE_HOSTS=veyra.example.com 即可；不写就只放行
    本机 / 局域网 / Tailscale。
    """
    raw = os.environ.get("REMOTE_HOSTS", "")
    return {
        item.strip().lower().rstrip(".")
        for item in raw.split(",")
        if item.strip()
    }


def _host_allowed(name: str) -> bool:
    """Host/Origin 的主机名是否放行。

    只放行本机、局域网、Tailscale，以及 .env 里显式列出的域名；
    不因为「绑了 0.0.0.0」就把整个公网都放进来。
    """
    name = (name or "").strip().lower().rstrip(".")
    if not name:
        return False
    if name in OK_HOSTS or name in _extra_hosts():
        return True
    if name.endswith(".ts.net"):
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False
    if ip.is_loopback or ip.is_private:
        return True
    return ip.version == 4 and ip in TAILSCALE_NET

_token: str | None = None


def token() -> str:
    """进程内固定的令牌；第一次用时生成并写盘，重启后继续用同一个。"""
    global _token
    if _token:
        return _token
    try:
        existing = TOKEN_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        existing = ""
    if not existing:
        existing = secrets.token_urlsafe(24)
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = TOKEN_FILE.with_suffix(".token.tmp")
        tmp.write_text(existing + "\n", encoding="utf-8")
        os.replace(tmp, TOKEN_FILE)
    _token = existing
    return _token


def url_with_token(url: str) -> str:
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}t={token()}"


# —— 校验 ——


def _host_ok(handler) -> bool:
    host = (handler.headers.get("Host") or "").strip()
    if not host:
        return True  # HTTP/1.0 客户端不带 Host 时放过，令牌仍然要
    name = host.rsplit(":", 1)[0].strip("[]").lower()
    return _host_allowed(name)


def _origin_ok(handler) -> bool:
    origin = (handler.headers.get("Origin") or "").strip()
    if not origin:
        return True
    parsed = urlparse(origin)
    if parsed.scheme not in {"http", "https"}:
        return False
    return _host_allowed((parsed.hostname or "").lower())


def _cookie_token(handler) -> str:
    raw = handler.headers.get("Cookie") or ""
    for part in raw.split(";"):
        name, _, value = part.strip().partition("=")
        if name == COOKIE_NAME:
            return value.strip()
    return ""


def _request_token(handler, query: dict[str, list[str]]) -> str:
    header = (handler.headers.get("X-Auth-Token") or "").strip()
    if header:
        return header
    cookie = _cookie_token(handler)
    if cookie:
        return cookie
    return (query.get("t") or [""])[0]


def guard(handler) -> bool:
    """通过返回 True；不通过时已经写好响应。"""
    if not _host_ok(handler):
        _deny(handler, 403, "Host 不允许")
        return False
    if not _origin_ok(handler):
        _deny(handler, 403, "Origin 不允许")
        return False
    parsed = urlparse(handler.path)
    if not parsed.path.startswith("/api/") or parsed.path in PUBLIC_PATHS:
        return True
    query = parse_qs(parsed.query)
    if secrets.compare_digest(_request_token(handler, query), token()):
        return True
    _deny(handler, 401, "缺少访问令牌：请用桌面快捷方式打开，或用带 ?t= 的链接")
    return False


def _deny(handler, status: int, message: str) -> None:
    body = json.dumps({"error": message}, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)
