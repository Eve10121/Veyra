r"""极薄的 HTTP 层：路由表 + JSON / 文件 / SSE 工具。

只做协议转换，不写业务：业务在 `services/`，路由在 `server/routes_*.py`。
详见 `docs/ARCHITECTURE.md` §2。
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qsl, urlencode

_STATIC_REF_RE = re.compile(
    r"""(?P<prefix>(?:src|href)\s*=\s*["'])(?P<url>/static/[^"'?#]+)(?P<query>\?[^"']*)?(?P<suffix>["'])""",
    re.IGNORECASE,
)
_ASSET_HASH_CACHE: dict[str, tuple[int, int, str]] = {}


class Router:
    """(方法, 路径) → 处理函数；处理函数只接一个参数：HTTP handler。"""

    def __init__(self) -> None:
        self._routes: dict[tuple[str, str], Callable] = {}
        self._prefixes: dict[str, Callable] = {}

    def get(self, path: str):
        return self._register("GET", path)

    def post(self, path: str):
        return self._register("POST", path)

    def put(self, path: str):
        return self._register("PUT", path)

    def delete(self, path: str):
        return self._register("DELETE", path)

    def prefix(self, prefix: str):
        """前缀路由（静态资源用）；匹配时取最长前缀。"""

        def decorator(func: Callable) -> Callable:
            self._prefixes[prefix] = func
            return func

        return decorator

    def _register(self, method: str, path: str):
        def decorator(func: Callable) -> Callable:
            self._routes[(method, path)] = func
            return func

        return decorator

    def dispatch(self, handler, method: str) -> None:
        path = handler.path.split("?", 1)[0]
        func = self._routes.get((method, path))
        if func is None:
            for prefix in sorted(self._prefixes, key=len, reverse=True):
                if path.startswith(prefix):
                    func = self._prefixes[prefix]
                    break
        if func is None:
            handler.send_error(404)
            return
        func(handler)


def json_reply(handler, payload: dict, status: int = 200) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(data)


def read_json(handler) -> dict:
    try:
        length = int(handler.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        payload = json.loads(handler.rfile.read(length).decode("utf-8"))
        return payload if isinstance(payload, dict) else {}
    except (ValueError, UnicodeDecodeError):
        return {}


def send_bytes(handler, data: bytes, content_type: str, cache: str = "no-store",
               filename: str | None = None) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", cache)
    if filename:
        # 带上这个头浏览器才会「下载」而不是打开；文件名都是 backup-*.zip 这类 ASCII
        handler.send_header("Content-Disposition", f'attachment; filename="{filename}"')
    handler.end_headers()
    handler.wfile.write(data)


def static_asset_version(path: Path) -> str:
    """按文件 (mtime_ns, size) 缓存前 8 位 SHA1，文件修改后自动失效。"""
    try:
        stat = path.stat()
    except OSError:
        return ""
    key = str(path.resolve())
    cached = _ASSET_HASH_CACHE.get(key)
    if cached and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
        return cached[2]
    try:
        digest = hashlib.sha1(path.read_bytes()).hexdigest()[:8]
    except OSError:
        return ""
    _ASSET_HASH_CACHE[key] = (stat.st_mtime_ns, stat.st_size, digest)
    return digest


def inject_static_versions(html: str, static_dir: Path) -> str:
    """为 HTML 中的 /static/ 资源自动注入 ?v=<hash>，避免手改版本号。"""
    root = static_dir.resolve()

    def _replace(match: re.Match[str]) -> str:
        url = match.group("url")
        rel = url[len("/static/") :]
        target = (root / rel).resolve()
        if root != target and root not in target.parents:
            return match.group(0)
        if not target.is_file():
            return match.group(0)
        version = static_asset_version(target)
        if not version:
            return match.group(0)
        raw_query = (match.group("query") or "").lstrip("?")
        params = [(k, v) for k, v in parse_qsl(raw_query, keep_blank_values=True) if k != "v"]
        params.append(("v", version))
        query = urlencode(params)
        return f"{match.group('prefix')}{url}?{query}{match.group('suffix')}"

    return _STATIC_REF_RE.sub(_replace, html)


def serve_file(handler, path: Path, content_type: str) -> None:
    try:
        data = path.read_bytes()
    except OSError:
        handler.send_error(500, "chat.html 不见了")
        return
    send_bytes(handler, data, content_type)


def serve_html(handler, path: Path, static_dir: Path) -> None:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        handler.send_error(500, f"{path.name} 不见了")
        return
    rendered = inject_static_versions(text, static_dir)
    send_bytes(handler, rendered.encode("utf-8"), "text/html; charset=utf-8", cache="no-store")


__all__ = [
    "Router",
    "inject_static_versions",
    "json_reply",
    "read_json",
    "send_bytes",
    "serve_file",
    "serve_html",
    "static_asset_version",
]
