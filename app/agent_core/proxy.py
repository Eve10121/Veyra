"""模型网络代理工具：支持跟随系统代理、直连与自定义 HTTP/HTTPS/SOCKS5 代理。

背景：Windows 的系统代理绕过列表（ProxyOverride）经常含 `[::1]` 或 `<local>`，
httpx 默认的 `trust_env=True` 解析时可能直接抛 InvalidURL；另一方面，固定写死
`trust_env=False` 又会导致 Google Gemini 等海外接口无法走本地代理。

所以这里用标准库读取系统代理、过滤掉畸形绕过规则与回环地址，然后统一以
`trust_env=False` + 显式 `proxy=...` 传给 httpx。
"""

from __future__ import annotations

import importlib.util
import urllib.request
from urllib.parse import urlsplit

MODES = ("system", "direct", "custom")
DEFAULT_MODE = "system"
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
_HTTP_SCHEMES = ("http://", "https://")
_SOCKS_SCHEMES = ("socks5://", "socks5h://", "socks4://")


def socks_supported() -> bool:
    """检查当前运行环境是否安装了 socksio，避免 httpx 构造 SOCKS 代理时抛 ImportError。"""
    return importlib.util.find_spec("socksio") is not None


def normalize_mode(value: str | None) -> str:
    text = str(value or "").strip().lower()
    return text if text in MODES else DEFAULT_MODE


def validate_proxy_url(value: str | None) -> tuple[str, str]:
    """校验并规范化自定义代理地址，返回 (规范地址, 错误信息)。"""
    text = str(value or "").strip()
    if not text:
        return "", ""
    if len(text) > 256 or any(ch.isspace() for ch in text):
        return "", "代理地址不能含空格（最长 256 字）"
    lower = text.lower()
    if lower.startswith(_SOCKS_SCHEMES):
        if not socks_supported():
            return "", "当前环境未安装 socksio，暂仅支持 http:// 或 https:// 代理地址"
    elif not lower.startswith(_HTTP_SCHEMES):
        return "", "仅支持 http://、https:// 或 socks5:// 代理地址（例如 http://127.0.0.1:7897）"
    try:
        parsed = urlsplit(text)
    except ValueError:
        return "", "代理地址格式不对"
    if not parsed.hostname:
        return "", "代理地址缺少主机名或端口"
    return text.rstrip("/"), ""


def _is_loopback(host: str) -> bool:
    h = (host or "").strip().lower().strip("[]")
    return not h or h in _LOOPBACK_HOSTS or h.endswith(".localhost")


def _matches_no_proxy(host: str, no_proxy: str) -> bool:
    h = (host or "").strip().lower().strip("[]")
    if _is_loopback(h):
        return True
    if not no_proxy:
        return False
    for raw in no_proxy.replace(";", ",").split(","):
        token = raw.strip().lower()
        if not token:
            continue
        if token == "*":
            return True
        if token == "<local>":
            if "." not in h:
                return True
            continue
        # 跳过 [::1] 等会干扰解析的写法
        if "[" in token or "]" in token or any(ch.isspace() for ch in token):
            continue
        if "://" in token:
            token = urlsplit(token).hostname or ""
        if ":" in token:
            token = token.split(":", 1)[0]
        token = token.lstrip("*").lstrip(".")
        if not token:
            continue
        if h == token or h.endswith("." + token):
            return True
    return False


def _clean_proxy_candidate(raw: str | None) -> str | None:
    text = str(raw or "").strip().rstrip("/")
    if not text:
        return None
    if "://" not in text:
        text = "http://" + text
    lower = text.lower()
    if lower.startswith(_HTTP_SCHEMES):
        return text
    if lower.startswith(_SOCKS_SCHEMES) and socks_supported():
        return text
    return None


def system_proxy_for(target_url: str, *, getproxies_fn=None) -> str | None:
    """按目标 URL 解析当前系统代理；回环地址或命中绕过列表时返回 None。"""
    parts = urlsplit(target_url or "")
    scheme = (parts.scheme or "https").lower()
    host = (parts.hostname or "").lower()
    if _is_loopback(host):
        return None
    getter = getproxies_fn or urllib.request.getproxies
    try:
        proxies = getter() or {}
    except OSError:
        return None
    if _matches_no_proxy(host, str(proxies.get("no") or "")):
        return None
    for key in (scheme, "https", "http", "all", "socks"):
        candidate = _clean_proxy_candidate(proxies.get(key))
        if candidate:
            return candidate
    return None


def detect_system_proxy(*, getproxies_fn=None) -> str:
    """探测用于海外接口的当前系统代理地址（用于界面显示）。"""
    return system_proxy_for("https://generativelanguage.googleapis.com", getproxies_fn=getproxies_fn) or ""


def resolve_proxy(
    target_url: str,
    *,
    mode: str = DEFAULT_MODE,
    proxy_url: str = "",
    getproxies_fn=None,
) -> str | None:
    normalized = normalize_mode(mode)
    if normalized == "direct":
        return None
    if normalized == "custom":
        host = (urlsplit(target_url or "").hostname or "").lower()
        if _is_loopback(host):
            return None
        clean_url, err = validate_proxy_url(proxy_url)
        return clean_url if (clean_url and not err) else None
    return system_proxy_for(target_url, getproxies_fn=getproxies_fn)


def httpx_kwargs(
    target_url: str,
    *,
    mode: str = DEFAULT_MODE,
    proxy_url: str = "",
    getproxies_fn=None,
) -> dict:
    """返回可直接解包传给 httpx.request / httpx.AsyncClient 的代理参数。"""
    kwargs: dict = {"trust_env": False}
    resolved = resolve_proxy(target_url, mode=mode, proxy_url=proxy_url, getproxies_fn=getproxies_fn)
    if resolved:
        kwargs["proxy"] = resolved
    return kwargs
