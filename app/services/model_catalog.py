r"""现场拉服务商的模型列表（`GET {base}/models`）。

开始页的模型下拉不再靠手抄：点服务商时调这里，拿回**此刻真实可用**的 id。
必须走服务端——浏览器直连会被 CORS 挡掉，而且 key 不该出现在跨域请求里。

各家实现细节不一样，所以这里只做「尽力而为」：
拿不到、格式不认识、被限流，都返回 `{"ok": False, "error": ...}`，
前端静默退回代码里的静态列表，不影响手动填模型名。
"""

from __future__ import annotations

import logging
import re

import httpx

from agent_core import proxy as net_proxy

logger = logging.getLogger("model_catalog")

TIMEOUT = 10.0
MAX_MODELS = 500

# 一眼就不是聊天模型的，过滤掉，免得下拉里全是 embedding / 画图 / TTS
_SKIP_HINTS = (
    "embedding",
    "embed-",
    "rerank",
    "moderation",
    "whisper",
    "tts",
    "speech",
    "dall-e",
    "image",
    "video",
    "sora",
    "veo",
    "flux",
)


def same_base(a: str, b: str) -> bool:
    """两个接口地址是不是同一家（只去掉尾部斜杠比较，不做别的归一化）。"""
    return (a or "").strip().rstrip("/") == (b or "").strip().rstrip("/")


def fetch(
    base_url: str,
    api_key: str = "",
    *,
    proxy_mode: str = net_proxy.DEFAULT_MODE,
    proxy_url: str = "",
    request=None,
) -> dict:
    """返回 {ok, models: [{id, name?, context?}], count, source} 或 {ok: False, error}。"""
    if request is None:
        def request(method: str, url: str, *, headers=None) -> httpx.Response:
            return _request(
                method,
                url,
                headers=headers,
                proxy_mode=proxy_mode,
                proxy_url=proxy_url,
            )
    base = re.sub(r"/chat/completions/?$", "", (base_url or "").strip(), flags=re.IGNORECASE).rstrip("/")
    if not base:
        return {"ok": False, "error": "没有接口地址"}
    if not base.lower().startswith(("http://", "https://")):
        return {"ok": False, "error": "接口地址必须是 http:// 或 https://"}
    url = base + "/models"
    headers = {"Accept": "application/json"}
    key = (api_key or "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if "opencode.ai" in base.lower():
        headers["x-opencode-session"] = "veyra"
    try:
        response = request("GET", url, headers=headers)
    except Exception as exc:  # noqa: BLE001 - 网络/证书问题都变成可读提示
        logger.warning("拉模型列表失败 %s：%s", url, exc)
        return {"ok": False, "error": f"连不上：{exc}"}

    status = response.status_code
    if status == 401:
        return {"ok": False, "error": "API Key 无效（401）"}
    if status != 200:
        return {"ok": False, "error": f"服务返回 {status}"}
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001
        return {"ok": False, "error": "返回的不是 JSON"}

    models = _normalize(payload)
    if not models:
        return {"ok": False, "error": "这个地址没返回可用的模型"}
    return {"ok": True, "models": models[:MAX_MODELS], "count": len(models), "source": url}


def _normalize(payload) -> list[dict]:
    """认三种形状：OpenAI 的 {data:[...]}、Ollama 的 {models:[...]}、裸列表。"""
    if isinstance(payload, dict):
        for field in ("data", "models", "result"):
            items = payload.get(field)
            if isinstance(items, list):
                return _clean(items)
        return []
    if isinstance(payload, list):
        return _clean(payload)
    return []


def _clean(items: list) -> list[dict]:
    seen: set[str] = set()
    out: list[dict] = []
    for item in items:
        if isinstance(item, str):
            model_id, name, context = item, "", None
        elif isinstance(item, dict):
            model_id = item.get("id") or item.get("model") or item.get("name") or ""
            name = item.get("name") or item.get("display_name") or item.get("displayName") or ""
            context = (
                item.get("context_window")
                or item.get("context_length")
                or item.get("max_context_length")
                or None
            )
        else:
            continue
        model_id = str(model_id).strip()
        if not model_id or model_id in seen:
            continue
        lowered = model_id.lower()
        if any(hint in lowered for hint in _SKIP_HINTS):
            continue
        # OpenRouter 的 ":batch" 变体只能走 Batch API，chat/completions 用不了
        if lowered.endswith(":batch"):
            continue
        seen.add(model_id)
        entry = {"id": model_id}
        name = str(name).strip()
        if name and name != model_id:
            entry["name"] = name
        if isinstance(context, int) and context > 0:
            entry["context"] = context
        out.append(entry)
    return out


def _request(
    method: str,
    url: str,
    *,
    headers=None,
    proxy_mode: str = net_proxy.DEFAULT_MODE,
    proxy_url: str = "",
) -> httpx.Response:
    return httpx.request(
        method,
        url,
        headers=headers,
        timeout=TIMEOUT,
        **net_proxy.httpx_kwargs(url, mode=proxy_mode, proxy_url=proxy_url),
    )
