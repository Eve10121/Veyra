r"""通用 MCP 服务注册中心。

配置：`data\config\mcp_servers.json`（社区通用 `mcpServers` 格式 + 少量控制字段）。
- stdio 传输复用 `services\mcp_client.py`；
- 启动 `build_agent()` 时只读 `mcp_tools_cache.json` 挂工具，不拉起子进程（懒启动）；
- 工具名统一映射为 `mcp_<server>__<tool>`，调用时还原；
- 危险工具 / 对话模式隔离 / 子工具禁用都在这一层处理。
"""

from __future__ import annotations

import atexit
import hashlib
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from paths import CONFIG_DIR
from services import mcp_client

logger = logging.getLogger("mcp_hub")

CONFIG_FILE = CONFIG_DIR / "mcp_servers.json"
CACHE_FILE = CONFIG_DIR / "mcp_tools_cache.json"

NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,32}$")
_CLEAN_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")

_lock = threading.RLock()
_clients: dict[str, Any] = {}
_status: dict[str, dict[str, Any]] = {}
_cache: dict[str, Any] | None = None


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _expand(value: str) -> str:
    """只展开 ${ENV}；没定义就留空（比把字面量传给程序更好排障）。"""
    return _VAR_RE.sub(lambda m: os.environ.get(m.group(1), ""), str(value or ""))


def _expand_map(mapping: dict[str, str] | None) -> dict[str, str]:
    return {str(k): _expand(str(v)) for k, v in (mapping or {}).items()}


def _str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if str(item).strip()]


def _str_map(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {str(k): str(v) for k, v in value.items() if str(k).strip()}


def _raw_config() -> dict[str, Any]:
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    servers = raw.get("mcpServers") if isinstance(raw, dict) else None
    if isinstance(servers, dict):
        return servers
    # 也允许直接是 {name: {...}}，方便手改
    return raw if isinstance(raw, dict) else {}


def normalize_server(name: str, raw: Any, *, existing: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
    """校验并补齐一个 server 配置；返回 (spec, error)。"""
    server = str(name or "").strip()
    if not NAME_RE.fullmatch(server):
        return None, "名称只能包含字母、数字、下划线、短横线，最长 32 字"
    if not isinstance(raw, dict):
        return None, "配置必须是一个对象"
    transport = str(raw.get("transport") or ("http" if raw.get("url") else "stdio")).strip().lower()
    if transport not in ("stdio", "http"):
        return None, "transport 只能是 stdio 或 http"

    command = str(raw.get("command") or "").strip()
    args = _str_list(raw.get("args"))
    url = str(raw.get("url") or "").strip()
    if transport == "stdio" and not command:
        return None, "stdio 传输必须填 command"
    if transport == "http":
        if not url.lower().startswith(("http://", "https://")):
            return None, "http 传输必须填 http(s):// 地址"

    old_env = _str_map((existing or {}).get("env"))
    old_headers = _str_map((existing or {}).get("headers"))
    env = _str_map(raw.get("env"))
    headers = _str_map(raw.get("headers"))
    # GET 返回的是 ***；原样提交回来时保留旧值，避免编辑其他字段把 token 清掉
    if existing:
        for key, value in list(env.items()):
            if value == "***" and key in old_env:
                env[key] = old_env[key]
        for key, value in list(headers.items()):
            if value == "***" and key in old_headers:
                headers[key] = old_headers[key]

    try:
        timeout = float(raw.get("timeout_seconds") or 60)
    except (TypeError, ValueError):
        timeout = 60.0

    risk = str(raw.get("risk") or "safe").strip().lower()
    if risk not in ("safe", "confirm"):
        risk = "safe"
    if "disabled_tools" in raw:
        disabled_tools = _str_list(raw.get("disabled_tools"))
    else:
        disabled_tools = _str_list((existing or {}).get("disabled_tools"))
    spec = {
        "enabled": bool(raw.get("enabled", True)),
        "transport": transport,
        "command": command,
        "args": args,
        "cwd": str(raw.get("cwd") or "").strip(),
        "env": env,
        "url": url,
        "headers": headers,
        "timeout_seconds": round(min(600.0, max(1.0, timeout)), 1),
        "risk": risk,
        "chat_safe": bool(raw.get("chat_safe", False)),
        "disabled_tools": disabled_tools,
    }
    return spec, ""


def save_server(name: str, raw: dict[str, Any]) -> tuple[bool, str, dict[str, Any] | None]:
    """新增/更新一个 server；密钥填 *** 时保留旧值。"""
    server = str(name or "").strip()
    with _lock:
        existing = _raw_config().get(server)
        spec, error = normalize_server(server, raw, existing=existing if isinstance(existing, dict) else None)
        if spec is None:
            return False, error, None
        data = _raw_config()
        old = data.get(server) if isinstance(data.get(server), dict) else {}
        data[server] = spec
        _atomic_write(CONFIG_FILE, json.dumps({"mcpServers": data}, ensure_ascii=False, indent=2) + "\n")
        # 命令/传输改了就别拿旧工具缓存骗模型
        if old.get("command") != spec["command"] or old.get("args") != spec["args"] or old.get("url") != spec["url"]:
            _drop_cache(server)
        close_client(server)
    return True, "", public_server(server)


def set_enabled(name: str, enabled: bool) -> tuple[bool, str, dict[str, Any] | None]:
    server = str(name or "").strip()
    with _lock:
        data = _raw_config()
        if server not in data:
            return False, f"没有这个 MCP 服务：{server}", None
        spec, error = normalize_server(server, data[server], existing=data[server])
        if spec is None:
            return False, error, None
        spec["enabled"] = bool(enabled)
        data[server] = spec
        _atomic_write(CONFIG_FILE, json.dumps({"mcpServers": data}, ensure_ascii=False, indent=2) + "\n")
        if not enabled:
            close_client(server)
    return True, "", public_server(server)


def remove_server(name: str) -> tuple[bool, str]:
    server = str(name or "").strip()
    with _lock:
        data = _raw_config()
        if server not in data:
            return False, f"没有这个 MCP 服务：{server}"
        data.pop(server, None)
        _atomic_write(CONFIG_FILE, json.dumps({"mcpServers": data}, ensure_ascii=False, indent=2) + "\n")
        close_client(server)
        _drop_cache(server)
        _status.pop(server, None)
    return True, ""


# —— 工具缓存 ——

def _load_cache() -> dict[str, Any]:
    global _cache
    with _lock:
        if _cache is not None:
            return _cache
        try:
            raw = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        servers = raw.get("servers") if isinstance(raw, dict) else None
        _cache = servers if isinstance(servers, dict) else {}
        return _cache


def _save_cache() -> None:
    with _lock:
        _atomic_write(
            CACHE_FILE,
            json.dumps({"version": 1, "servers": _cache or {}}, ensure_ascii=False, indent=2) + "\n",
        )


def _drop_cache(name: str) -> None:
    global _cache
    with _lock:
        data = _load_cache()
        if name in data:
            data.pop(name, None)
            _save_cache()


def _cache_tools(name: str) -> list[dict[str, Any]]:
    entry = _load_cache().get(name)
    tools = entry.get("tools") if isinstance(entry, dict) else None
    return [item for item in tools if isinstance(item, dict)] if isinstance(tools, list) else []


# —— 子进程 ——

def _client_for(name: str, spec: dict[str, Any]):
    client = _clients.get(name)
    if client is None:
        if spec["transport"] == "http":
            client = mcp_client.HttpMcpServer(
                spec["url"],
                _expand_map(spec.get("headers")),
                name=f"mcp_hub:{name}",
                call_timeout=float(spec["timeout_seconds"]),
            )
        else:
            client = mcp_client.get(
                f"mcp_hub:{name}",
                spec["command"],
                spec["args"],
                call_timeout=float(spec["timeout_seconds"]),
                env=_expand_map(spec.get("env")),
                cwd=_expand(spec.get("cwd") or "") or None,
            )
        _clients[name] = client
    return client


def close_client(name: str) -> None:
    with _lock:
        client = _clients.pop(name, None)
    if client is None:
        return
    try:
        if isinstance(client, mcp_client.McpServer):
            mcp_client.reset(f"mcp_hub:{name}")
        else:
            client.close()
    except Exception:  # noqa: BLE001
        logger.debug("关闭 MCP 客户端失败：%s", name, exc_info=True)


def close_all() -> None:
    with _lock:
        names = list(_clients)
    for name in names:
        close_client(name)


def reset_for_tests() -> None:
    """测试用：清进程、内存缓存与状态（不动磁盘文件）。"""
    global _cache
    close_all()
    with _lock:
        _cache = None
        _status.clear()


def _status_of(name: str) -> dict[str, Any]:
    return dict(_status.get(name) or {})


def test_server(name: str) -> dict[str, Any]:
    """拉起一个 server，刷新 tools 缓存。失败只返回错误，不抛。"""
    server = str(name or "").strip()
    data = _raw_config()
    raw = data.get(server)
    if not isinstance(raw, dict):
        return {"ok": False, "error": f"没有这个 MCP 服务：{server}", "tools": []}
    spec, error = normalize_server(server, raw, existing=raw)
    if spec is None:
        return {"ok": False, "error": error, "tools": []}
    close_client(server)
    started = time.time()
    try:
        client = _client_for(server, spec)
        if not client.alive:
            client.start()
        tools = client.list_tools(refresh=True)
        _cache_tools_set = [item for item in tools if isinstance(item, dict)]
        with _lock:
            _load_cache()[server] = {"tools": _cache_tools_set, "updated_at": time.time()}
            _save_cache()
            _status[server] = {
                "state": "running",
                "error": "",
                "stderr": client.stderr_tail(),
                "checked_at": time.time(),
            }
        return {
            "ok": True,
            "error": "",
            "tools": _cache_tools_set,
            "count": len(_cache_tools_set),
            "elapsed_ms": int((time.time() - started) * 1000),
            "stderr": client.stderr_tail(),
        }
    except Exception as exc:  # noqa: BLE001
        tail = ""
        client = _clients.get(server)
        if client is not None:
            tail = client.stderr_tail()
        close_client(server)
        with _lock:
            _status[server] = {
                "state": "error",
                "error": str(exc),
                "stderr": tail,
                "checked_at": time.time(),
            }
        return {"ok": False, "error": str(exc), "tools": [], "stderr": tail}


def call_tool(server: str, raw_tool: str, args: dict[str, Any] | None = None) -> tuple[str, bytes | None, bool]:
    data = _raw_config()
    raw = data.get(server)
    if not isinstance(raw, dict):
        return f"没有这个 MCP 服务：{server}", None, False
    spec, error = normalize_server(server, raw, existing=raw)
    if spec is None:
        return f"MCP 配置错误：{error}", None, False
    try:
        client = _client_for(server, spec)
        if not client.alive:
            client.start()
        payload = (client.call(raw_tool, args or {}, timeout=float(spec["timeout_seconds"])).get("result") or {})
        text = mcp_client.text_of(payload)
        if payload.get("isError"):
            return f"MCP「{server}」工具 {raw_tool} 报错：{text or '（没有说明）'}", None, False
        png = mcp_client.png_of(payload)
        return (text or "（没有返回内容）", png, bool(png))
    except Exception as exc:  # noqa: BLE001
        tail = ""
        client = _clients.get(server)
        if client is not None:
            tail = client.stderr_tail()
        message = f"MCP「{server}」调用 {raw_tool} 失败：{exc}"
        if tail:
            message += f"\n（stderr：{tail}）"
        return message, None, False


# —— 工具包装 ——

def _clean(text: str) -> str:
    return _CLEAN_RE.sub("_", str(text or "")).strip("_") or "tool"


def _exposed_name(server: str, raw_tool: str, used: set[str]) -> str:
    base = f"mcp_{_clean(server)}__{_clean(raw_tool)}"
    if len(base) > 64:
        digest = hashlib.sha1(f"{server}:{raw_tool}".encode("utf-8")).hexdigest()[:6]
        base = base[:57].rstrip("_-") + "_" + digest
    candidate = base
    index = 2
    while candidate in used:
        suffix = hashlib.sha1(f"{base}:{index}".encode("utf-8")).hexdigest()[:4]
        candidate = f"{base[:58]}_{suffix}"
        index += 1
    used.add(candidate)
    return candidate


class McpTool:
    """一个外部 MCP 工具的轻量包装，接口对齐 ExtensionTool。"""

    def __init__(self, server: str, raw_name: str, exposed: str, info: dict[str, Any], risk: str) -> None:
        self.server = server
        self.raw_name = raw_name
        self.name = exposed
        self.info = dict(info or {})
        self.risk = "confirm" if str(risk) == "confirm" else "safe"

    def schema(self) -> dict[str, Any]:
        raw = self.info.get("inputSchema")
        params = raw if isinstance(raw, dict) else {}
        properties = params.get("properties") if isinstance(params.get("properties"), dict) else {}
        required = [str(item) for item in (params.get("required") or []) if str(item) in properties]
        schema = {
            "type": "object",
            "properties": properties,
            "required": required,
        }
        for key in ("additionalProperties", "definitions", "$defs"):
            if key in params:
                schema[key] = params[key]
        description = str(self.info.get("description") or "").strip()[:1500]
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": description or f"{self.server} / {self.raw_name}",
                "parameters": schema,
            },
        }

    async def call(self, args: dict) -> tuple[str, bytes | None, bool]:
        return call_tool(self.server, self.raw_name, args)


def _run_tool_list(spec: dict[str, Any], tools: list[dict[str, Any]]) -> list[McpTool]:
    disabled = set(spec.get("disabled_tools") or [])
    used: set[str] = set()
    wrapped: list[McpTool] = []
    for item in tools:
        raw = str(item.get("name") or "").strip()
        if not raw:
            continue
        exposed = _exposed_name(spec["_name"], raw, used)
        if raw in disabled or exposed in disabled:
            continue
        wrapped.append(McpTool(spec["_name"], raw, exposed, item, spec.get("risk", "safe")))
    return wrapped


def active_runtimes() -> list[Any]:
    """给 build_agent 用：只读缓存，不拉起任何子进程。"""
    from services.extensions import ExtensionRuntime

    runtimes = []
    for name, raw in _raw_config().items():
        if not isinstance(raw, dict):
            continue
        spec, error = normalize_server(name, raw, existing=raw)
        if spec is None or not spec.get("enabled"):
            continue
        tools = _cache_tools(name)
        if not tools:
            continue
        spec["_name"] = name
        wrapped = _run_tool_list(spec, tools)
        if not wrapped:
            continue
        runtimes.append(
            ExtensionRuntime(
                name=f"mcp_{name}",
                version="mcp",
                description=f"外部 MCP：{name}",
                chat_safe=bool(spec.get("chat_safe")),
                hide_tools=[],
                tools=wrapped,
            )
        )
    return runtimes


def _mask_map(mapping: dict[str, str]) -> dict[str, str]:
    return {
        key: (value if value.startswith("${") and value.endswith("}") else "***")
        for key, value in (mapping or {}).items()
    }


def public_server(name: str) -> dict[str, Any] | None:
    raw = _raw_config().get(name)
    if not isinstance(raw, dict):
        return None
    spec, error = normalize_server(name, raw, existing=raw)
    if spec is None:
        return {"name": name, "error": error, "enabled": False, "tools": []}
    client = _clients.get(name)
    status = _status_of(name)
    tools = _cache_tools(name)
    disabled = set(spec.get("disabled_tools") or [])
    return {
        "name": name,
        "enabled": spec["enabled"],
        "transport": spec["transport"],
        "command": spec["command"],
        "args": spec["args"],
        "cwd": spec["cwd"],
        "url": spec["url"],
        "timeout_seconds": spec["timeout_seconds"],
        "risk": spec["risk"],
        "chat_safe": spec["chat_safe"],
        "env": _mask_map(spec.get("env") or {}),
        "headers": _mask_map(spec.get("headers") or {}),
        "disabled_tools": spec.get("disabled_tools") or [],
        "state": "running" if (client is not None and client.alive) else status.get("state", "idle"),
        "error": status.get("error", ""),
        "stderr": status.get("stderr", ""),
        "checked_at": status.get("checked_at", 0),
        "tools": [
            {
                "name": str(item.get("name") or ""),
                "description": str(item.get("description") or "")[:600],
                "disabled": str(item.get("name") or "") in disabled,
            }
            for item in tools
        ],
    }


def public_view() -> dict[str, Any]:
    names = sorted(_raw_config())
    return {"servers": [item for name in names if (item := public_server(name)) is not None]}


def redact_config_for_backup(text: str) -> str:
    """备份用：把 mcp_servers.json 里的 env / headers 非 ${VAR} 值打码。"""
    try:
        data = json.loads(text)
    except ValueError:
        return text
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return text
    for raw in servers.values():
        if not isinstance(raw, dict):
            continue
        for key in ("env", "headers"):
            mapping = raw.get(key)
            if isinstance(mapping, dict):
                raw[key] = {
                    str(k): (str(v) if str(v).startswith("${") and str(v).endswith("}") else "***")
                    for k, v in mapping.items()
                }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


# 进程退出时别把 stdio MCP 子进程留在后台
atexit.register(close_all)

