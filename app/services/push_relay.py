r"""可选外部推送转发：把主动开口、定时简报与游戏日常战报异步推给 ntfy / Bark / 通用 Webhook。

用于穿透国产安卓杀后台，以及让 iOS 设备在不装原生壳的情况下也能收到离线提醒。
默认关闭，零额外第三方依赖（直接复用项目已有的 httpx）。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from email.header import Header
import json
import logging
import os
from pathlib import Path
import threading
import time
from urllib.parse import urlparse

import httpx

from paths import CONFIG_DIR

logger = logging.getLogger("push_relay")

CONFIG_FILE = CONFIG_DIR / "push_relay.json"
VALID_PROVIDERS = ("ntfy", "bark", "webhook")
DEFAULT_TITLE = "Veyra"
HTTP_TIMEOUT = 8.0
MAX_BODY_CHARS = 300

_lock = threading.Lock()
_cached: dict | None = None
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="veyra-push")


def _default_config() -> dict:
    return {
        "enabled": False,
        "provider": "ntfy",
        "url": "",
        "token": "",
        "title_prefix": DEFAULT_TITLE,
    }


def _normalize_url(raw: str) -> tuple[str, str]:
    text = str(raw or "").strip()
    if not text:
        return "", ""
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return "", "推送地址格式不对，需以 http:// 或 https:// 开头"
    return text, ""


def _read_disk(path: Path = CONFIG_FILE) -> dict:
    base = _default_config()
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return base
    if not isinstance(raw, dict):
        return base
    provider = str(raw.get("provider") or "ntfy").strip().lower()
    if provider not in VALID_PROVIDERS:
        provider = "ntfy"
    base["enabled"] = bool(raw.get("enabled"))
    base["provider"] = provider
    base["url"] = str(raw.get("url") or "").strip()
    base["token"] = str(raw.get("token") or "").strip()
    prefix = str(raw.get("title_prefix") or DEFAULT_TITLE).strip()
    base["title_prefix"] = prefix[:32] or DEFAULT_TITLE
    return base


def _write_disk(cfg: dict, path: Path = CONFIG_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load(force: bool = False) -> dict:
    global _cached
    with _lock:
        if _cached is None or force:
            _cached = _read_disk(CONFIG_FILE)
        return dict(_cached)


def reset_cache() -> None:
    global _cached
    with _lock:
        _cached = None


def describe() -> dict:
    """返回前端展示用配置（令牌不回显明文）。"""
    cfg = load()
    return {
        "enabled": bool(cfg["enabled"]),
        "provider": cfg["provider"],
        "url": cfg["url"],
        "title_prefix": cfg["title_prefix"],
        "has_token": bool(cfg["token"]),
        "providers": list(VALID_PROVIDERS),
    }


def configure(payload: dict) -> tuple[bool, str, dict]:
    """更新配置并原子落盘。"""
    payload = payload or {}
    current = load()
    enabled = bool(payload.get("enabled", current["enabled"]))
    provider = str(payload.get("provider", current["provider"]) or "ntfy").strip().lower()
    if provider not in VALID_PROVIDERS:
        return False, f"不支持的推送通道：{provider}", describe()

    raw_url = str(payload.get("url", current["url"]) or "").strip()
    url, err = _normalize_url(raw_url)
    if err:
        return False, err, describe()
    if enabled and not url:
        return False, "开启外部推送前请先填写推送地址", describe()

    token = current["token"]
    if payload.get("clear_token"):
        token = ""
    elif "token" in payload:
        incoming = str(payload.get("token") or "").strip()
        if incoming:
            token = incoming

    prefix = str(payload.get("title_prefix", current["title_prefix"]) or DEFAULT_TITLE).strip()
    prefix = prefix[:32] or DEFAULT_TITLE

    updated = {
        "enabled": enabled,
        "provider": provider,
        "url": url,
        "token": token,
        "title_prefix": prefix,
    }
    global _cached
    with _lock:
        _write_disk(updated, CONFIG_FILE)
        _cached = dict(updated)
    return True, "", describe()


def _compose_title(prefix: str, source: str) -> str:
    clean_prefix = (prefix or DEFAULT_TITLE).strip() or DEFAULT_TITLE
    clean_source = " ".join(str(source or "").split())
    if clean_source:
        return f"{clean_prefix} · {clean_source}"
    return clean_prefix


def _encode_header_value(text: str) -> str:
    """HTTP 头仅允许 ASCII/Latin-1；含中文时用 RFC 2047 编码，ntfy 原生支持解码。"""
    try:
        text.encode("ascii")
        return text
    except UnicodeEncodeError:
        return Header(text, "utf-8").encode()


def build_request(cfg: dict, text: str, source: str = "") -> dict:
    """根据通道类型构造 HTTP 请求参数（纯函数，便于单测）。"""
    provider = str(cfg.get("provider") or "ntfy").strip().lower()
    url = str(cfg.get("url") or "").strip()
    token = str(cfg.get("token") or "").strip()
    title = _compose_title(str(cfg.get("title_prefix") or DEFAULT_TITLE), source)
    body = " ".join(str(text or "").split())[:MAX_BODY_CHARS]

    headers: dict[str, str] = {"User-Agent": "Veyra-PushRelay/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    if provider == "bark":
        target = url.rstrip("/")
        return {
            "method": "POST",
            "url": target,
            "headers": headers,
            "json": {
                "title": title,
                "body": body,
                "group": "Veyra",
            },
        }
    if provider == "webhook":
        return {
            "method": "POST",
            "url": url,
            "headers": headers,
            "json": {
                "app": "veyra",
                "title": title,
                "text": body,
                "source": str(source or ""),
                "timestamp": int(time.time()),
            },
        }
    # 默认 ntfy：直接 POST 到主题 URL，正文 UTF-8 纯文本
    headers["Title"] = _encode_header_value(title)
    headers["Content-Type"] = "text/plain; charset=utf-8"
    return {
        "method": "POST",
        "url": url,
        "headers": headers,
        "content": body.encode("utf-8"),
    }


def send_sync(text: str, source: str = "", *, cfg: dict | None = None, client=None) -> dict:
    """同步发送一次推送；返回 {"ok": bool, "status": int, "error": str}。"""
    active = dict(cfg) if cfg is not None else load()
    url, err = _normalize_url(active.get("url", ""))
    if err or not url:
        return {"ok": False, "status": 0, "error": err or "未配置推送地址"}
    body = " ".join(str(text or "").split())
    if not body:
        return {"ok": False, "status": 0, "error": "推送内容为空"}

    req = build_request(active, body, source=source)
    kwargs: dict = {"headers": req["headers"]}
    if "json" in req:
        kwargs["json"] = req["json"]
    if "content" in req:
        kwargs["content"] = req["content"]

    try:
        if client is not None:
            resp = client.request(req["method"], req["url"], **kwargs)
        else:
            with httpx.Client(timeout=HTTP_TIMEOUT, follow_redirects=True) as http:
                resp = http.request(req["method"], req["url"], **kwargs)
        status = int(getattr(resp, "status_code", 0) or 0)
        if 200 <= status < 300:
            return {"ok": True, "status": status, "error": ""}
        snippet = (getattr(resp, "text", "") or "").strip()[:120]
        return {"ok": False, "status": status, "error": f"HTTP {status}" + (f"：{snippet}" if snippet else "")}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": 0, "error": str(exc)}


def notify_async(text: str, source: str = "") -> bool:
    """热路径调用：未启用时立刻返回 False，启用时丢进后台线程池异步发出。"""
    cfg = load()
    if not cfg.get("enabled") or not cfg.get("url"):
        return False
    body = " ".join(str(text or "").split())
    if not body:
        return False

    def _run() -> None:
        res = send_sync(body, source=source, cfg=cfg)
        if not res.get("ok"):
            logger.warning("外部推送失败（%s）：%s", cfg.get("provider"), res.get("error"))
        else:
            logger.info("外部推送已发出（%s · %s）", cfg.get("provider"), source or "通知")

    try:
        _executor.submit(_run)
        return True
    except Exception:  # noqa: BLE001
        logger.debug("提交外部推送任务失败", exc_info=True)
        return False


def send_test() -> dict:
    """给设置页「发送测试推送」按钮用。"""
    cfg = load()
    if not cfg.get("url"):
        return {"ok": False, "status": 0, "error": "请先填写并保存推送地址"}
    return send_sync("这是一条来自 Veyra 的测试推送，外部通知通道已连通。", source="测试", cfg=cfg)


__all__ = [
    "CONFIG_FILE",
    "VALID_PROVIDERS",
    "build_request",
    "configure",
    "describe",
    "load",
    "notify_async",
    "reset_cache",
    "send_sync",
    "send_test",
]
