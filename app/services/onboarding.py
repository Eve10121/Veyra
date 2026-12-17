r"""首次启动引导：判断「接没接模型」，并提供一次真实连接测试。

配置本身仍走 `/api/config`（data\config 覆盖层），这里只回答两个问题：

- 配好了吗？→ `configured`（有 key + 有模型名）
- 真的能用吗？→ `test()` 分两步：

  1. 先打 DeepSeek 的 `GET /user/balance`：免费、不耗 token，顺手报个余额。
  2. 服务没有这个接口（第三方 OpenAI 兼容网关 / 中转站，返回 404/405/501/5xx）
     是**正常现象**，不是地址填错 —— 这时退回**一次最小对话**
     （`max_tokens=8`，一句话），以「真的能说话」为准。

第三方服务拿不到余额是常态（DeepSeek 的 `/user/balance` 不是 OpenAI 规范的一部分），
所以「不提供余额查询」只在**对话也失败**时才算错误。
"""

from __future__ import annotations

from dataclasses import replace
import logging
from pathlib import Path

import httpx

from agent_core import proxy as net_proxy
import config_overlay

logger = logging.getLogger("onboarding")

TIMEOUT = 30.0

BALANCE_PATH = "/user/balance"
# 探针：一句话 + 很小的 max_tokens，成本可以忽略，但能证明 key / 地址 / 模型名都对。
# 2026-11-20：8 太紧——`gemini-3.8-flash` 走代理要 12~14 s，用户看到的就是
# 「连不上：The read operation timed out」，其实 key 完全正常。放到 25 s。
# 另外推理模型会把 max_tokens 先花在 reasoning 上（实测 max_tokens=8 → 5 个思考 token、
# 正文 0 字），所以探针给 256，保证正文真的有字。
PROBE_TEXT = "ping"
PROBE_MAX_TOKENS = 256

# 这些状态码说明「这个服务没有余额接口」，而不是「地址填错了」
_NO_BALANCE = {404, 405, 501}


def status(settings) -> dict:
    has_key = bool((settings.api_key or "").strip())
    model = (settings.model or "").strip()
    missing = []
    if not has_key:
        missing.append("api_key")
    if not model:
        missing.append("model")
    return {
        "configured": not missing,
        "missing": missing,
        "model": model,
        "base_url": settings.base_url,
        "masked_key": _mask(settings.api_key),
        "has_key": has_key,
        "hint": "先填 API Key 和模型名，点「测试连接」通过后就能开始聊了。" if missing else "",
    }


def test_payload(
    settings,
    payload: dict | None = None,
    *,
    data_dir: Path | None = None,
    request=None,
) -> dict:
    """用页面当前表单里的地址/模型/key 临时测试连接（不改动已保存配置）。"""
    payload = payload if isinstance(payload, dict) else {}
    raw_base = str(payload.get("base_url") or "").strip()
    raw_model = str(payload.get("model") or "").strip()
    raw_key = str(payload.get("api_key") or "").strip()
    raw_proxy_mode = str(payload.get("proxy_mode") or "").strip()
    has_proxy_url = "proxy_url" in payload and payload.get("proxy_url") is not None
    if not (raw_base or raw_model or raw_key or raw_proxy_mode or has_proxy_url):
        return test(settings, request=request)

    base = raw_base or (settings.base_url or "")
    model = raw_model or (settings.model or "")
    proxy_mode = getattr(settings, "proxy_mode", net_proxy.DEFAULT_MODE)
    if raw_proxy_mode:
        low_mode = raw_proxy_mode.lower()
        if low_mode not in net_proxy.MODES:
            return {"ok": False, "status": 0, "message": "proxy_mode 只能是 system / direct / custom"}
        proxy_mode = low_mode
    proxy_url = getattr(settings, "proxy_url", "")
    if has_proxy_url:
        clean_proxy, err = net_proxy.validate_proxy_url(str(payload.get("proxy_url") or ""))
        if err:
            return {"ok": False, "status": 0, "message": err}
        proxy_url = clean_proxy
    if proxy_mode == "custom" and not proxy_url:
        return {"ok": False, "status": 0, "message": "自定义代理模式下请填写代理地址（例如 http://127.0.0.1:7897）"}

    if data_dir is not None:
        key, err = config_overlay.pick_key(
            data_dir,
            base_url=base,
            current_base_url=settings.base_url or "",
            current_key=settings.api_key or "",
            provided=raw_key,
        )
        if err:
            return {"ok": False, "status": 0, "message": err}
    elif raw_key:
        key = raw_key
    elif config_overlay.profile_key(base) == config_overlay.profile_key(settings.base_url or ""):
        key = settings.api_key or ""
    else:
        return {"ok": False, "status": 0, "message": "换了服务商，请填这一家的 API Key"}

    probe = replace(
        settings,
        base_url=base,
        model=model,
        api_key=key,
        proxy_mode=proxy_mode,
        proxy_url=proxy_url,
    )
    return test(probe, request=request)


def test(settings, *, request=None) -> dict:
    """测一次能不能用；返回 {ok, status, message, method}。

    `request` 只为测试注入（默认走 httpx），签名同 `httpx.request`。
    """
    if request is None:
        mode = getattr(settings, "proxy_mode", net_proxy.DEFAULT_MODE)
        proxy_url = getattr(settings, "proxy_url", "")

        def request(method: str, url: str, *, json=None, headers=None) -> httpx.Response:
            return _request(
                method,
                url,
                json=json,
                headers=headers,
                proxy_mode=mode,
                proxy_url=proxy_url,
            )
    key = (settings.api_key or "").strip()
    if not key:
        return {"ok": False, "status": 0, "message": "还没有填 API Key"}
    model = (settings.model or "").strip()
    if not model:
        return {"ok": False, "status": 0, "message": "还没有填模型名"}
    base = (settings.base_url or "").rstrip("/")
    headers = {"Authorization": f"Bearer {key}"}
    if "opencode.ai" in base.lower():
        headers["x-opencode-session"] = "veyra"

    try:
        response = request("GET", base + BALANCE_PATH, headers=headers)
    except Exception as exc:  # noqa: BLE001 - 网络/证书/环境变量问题都要变成可读提示
        logger.warning("连接测试失败：%s", exc)
        return {"ok": False, "status": 0, "message": f"连不上：{exc}"}

    if response.status_code == 200:
        data = _as_json(response)
        balance = data.get("balance_infos") or data.get("balance") or ""
        return {
            "ok": True,
            "status": 200,
            "method": "balance",
            "message": "连接正常" + (f"（余额信息：{balance}）" if balance else ""),
        }
    if response.status_code == 401:
        return {"ok": False, "status": 401, "message": "API Key 无效（401）"}
    if response.status_code in _NO_BALANCE or response.status_code >= 500:
        # 第三方兼容服务：没有余额接口很正常，用一次最小对话确认真的能说话
        result = _probe_chat(
            request,
            settings=settings,
            base=base,
            model=model,
            headers=headers,
            note="该服务没有余额查询接口",
        )
        result["balance_status"] = response.status_code
        return result
    return {"ok": False, "status": response.status_code, "message": f"服务返回 {response.status_code}"}


def _probe_chat(request, *, settings, base: str, model: str, headers: dict, note: str) -> dict:
    """真打一次 /chat/completions（max_tokens=8）。返回同一套结构。"""
    url = _completions_url(settings, base)
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": PROBE_TEXT}],
        "max_tokens": PROBE_MAX_TOKENS,
        "stream": False,
    }
    try:
        response = request("POST", url, json=payload, headers=headers)
    except Exception as exc:  # noqa: BLE001
        logger.warning("对话探测失败：%s", exc)
        if isinstance(exc, httpx.TimeoutException):
            # 超时 ≠ key 错：慢代理、推理模型、排队都会这样
            return {
                "ok": False,
                "status": 0,
                "message": (
                    f"等了 {TIMEOUT:.0f} 秒还没回（慢代理/推理模型常见），"
                    "不一定是 key 的问题——可以直接点「保存并开始」发一句试试"
                ),
            }
        return {"ok": False, "status": 0, "message": f"连不上：{exc}"}

    status_code = response.status_code
    if status_code == 200:
        return {
            "ok": True,
            "status": 200,
            "method": "chat",
            "message": f"连接正常（{note}，已用一次最小对话验证）",
        }
    if status_code == 401:
        return {"ok": False, "status": 401, "message": "API Key 无效（401）"}
    if status_code == 402:
        return {"ok": False, "status": 402, "message": "账户余额不足（402）"}
    if status_code == 404:
        return {"ok": False, "status": 404, "message": f"接口地址不对（404）：{url}"}
    if status_code == 400:
        detail = _error_text(response)
        return {
            "ok": False,
            "status": 400,
            "message": "模型名可能不对（400）" + (f"：{detail}" if detail else ""),
        }
    if status_code == 429:
        # 能拿到 429 说明 key 与地址都是通的，只是当前被限流
        return {
            "ok": True,
            "status": 429,
            "method": "chat",
            "message": f"连接是通的（{note}），只是请求太频繁（429），过一会儿再试",
        }
    if status_code >= 500:
        return {"ok": False, "status": status_code, "message": f"服务返回 {status_code}，可能是临时故障"}
    return {"ok": False, "status": status_code, "message": f"服务返回 {status_code}"}


def _request(
    method: str,
    url: str,
    *,
    json=None,
    headers=None,
    proxy_mode: str = net_proxy.DEFAULT_MODE,
    proxy_url: str = "",
) -> httpx.Response:
    return httpx.request(
        method,
        url,
        json=json,
        headers=headers,
        timeout=TIMEOUT,
        **net_proxy.httpx_kwargs(url, mode=proxy_mode, proxy_url=proxy_url),
    )


def _completions_url(settings, base: str) -> str:
    """优先用 Settings 上的属性（和真正发消息时同一个函数），拿不到再就地补全。"""
    url = getattr(settings, "chat_completions_url", "") or ""
    if url:
        return url
    return base if base.endswith("/chat/completions") else base + "/chat/completions"


def _as_json(response) -> dict:
    try:
        data = response.json()
    except Exception:  # noqa: BLE001 - 不是 JSON 就当空字典
        return {}
    return data if isinstance(data, dict) else {}


def _error_text(response) -> str:
    data = _as_json(response)
    error = data.get("error")
    if isinstance(error, dict):
        text = error.get("message") or error.get("type") or ""
    else:
        text = str(error or data.get("message") or "")
    return str(text).strip()[:120]


def _mask(key: str) -> str:
    key = key or ""
    if len(key) > 8:
        return f"{key[:4]}…{key[-4:]}"
    return "***" if key else "(未设置)"
