"""DeepSeek 客户端。

DeepSeek 的接口与 OpenAI 兼容，所以直接用 httpx 打 /chat/completions，
不额外引入 SDK，依赖更少、出错时更好排查。
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
from contextvars import ContextVar
from typing import Any, Awaitable, Callable, Sequence

import httpx

from . import proxy as net_proxy
from .config import Settings, completions_url

logger = logging.getLogger("agent_core.llm")

Message = dict[str, str]

_stream_sink: ContextVar[Callable[[str], None] | None] = ContextVar(
    "llm_stream_sink", default=None
)


def set_stream_sink(fn: Callable[[str], None] | None):
    """为当前异步上下文设置文本增量回调，返回用于还原的 token。"""
    return _stream_sink.set(fn)


def reset_stream_sink(token) -> None:
    try:
        _stream_sink.reset(token)
    except (ValueError, LookupError):
        pass


def _emit_delta(sink: Callable[[str], None] | None, piece: str) -> None:
    if sink is None or not piece:
        return
    try:
        sink(piece)
    except Exception:  # noqa: BLE001 - 界面回调异常绝不能中断模型回复
        logger.debug("流式文本回调异常（忽略）", exc_info=True)


class LLMError(RuntimeError):
    """调用模型失败，message 是可以直接回给用户的友好文案。"""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        kind: str = "unknown",
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.kind = kind
        self.retryable = retryable


_PROVIDER_HOSTS = (
    ("api.deepseek.com", "DeepSeek"),
    ("generativelanguage.googleapis.com", "Gemini"),
    ("api.openai.com", "OpenAI"),
    ("openrouter.ai", "OpenRouter"),
    ("opencode.ai", "OpenCode"),
    ("dashscope.aliyuncs.com", "通义千问"),
    ("api.moonshot.cn", "Kimi"),
    ("open.bigmodel.cn", "智谱"),
    ("ark.cn-beijing.volces.com", "豆包"),
    ("api.minimaxi.com", "MiniMax"),
    ("api.stepfun.com", "阶跃星辰"),
    ("qianfan.baidubce.com", "百度千帆"),
    ("api.x.ai", "xAI"),
)


def _provider_name(base_url: str) -> str:
    lowered = (base_url or "").lower()
    for host, name in _PROVIDER_HOSTS:
        if host in lowered:
            return name
    return "模型服务"


def _friendly(status: int, provider: str = "模型服务") -> LLMError:
    if status == 400:
        return LLMError("请求格式有问题，检查模型名是否正确", status=status, kind="bad_request")
    if status == 401:
        return LLMError(f"{provider} 鉴权失败：API Key 无效或已停用", status=status, kind="auth")
    if status == 402:
        return LLMError(f"{provider} 账户余额不足，请充值后再试", status=status, kind="balance")
    if status == 422:
        return LLMError("请求参数不被接受，检查 SYSTEM_PROMPT 或模型名", status=status, kind="invalid")
    if status == 429:
        return LLMError("请求太频繁，稍后再试", status=status, kind="rate_limit", retryable=True)
    if status >= 500:
        return LLMError(f"{provider} 服务暂时不可用（{status}），稍后再试", status=status, kind="server", retryable=True)
    return LLMError(f"{provider} 返回异常状态码 {status}", status=status, kind="http")


def _supports_thinking(model: str) -> bool:
    """只有 Flash / V4 系列认识 thinking 参数，老模型传了可能报错。"""
    name = (model or "").lower()
    return name.startswith("deepseek-flash") or name.startswith("deepseek-v4")


class DeepSeekClient:
    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
    ) -> None:
        self.settings = settings
        self._client = client
        self._owns_client = client is None
        self._sleep = sleep
        # 最近一次调用的 token 用量，给 /ctx 用
        self.last_usage: dict = {}
        # 允许指向别家供应商（比如豆包走火山方舟），协议都是 OpenAI 兼容的
        self._base_url = (base_url or settings.base_url).rstrip("/")
        self._api_key = api_key or settings.api_key
        self._model = model or settings.model

    @property
    def url(self) -> str:
        return completions_url(self._base_url)

    def _headers(self, *, json_body: bool = False) -> dict[str, str]:
        """请求头。OpenCode 的网关要求 `x-opencode-session`，少了会 400：

        Request is missing x-opencode-session and cannot be routed efficiently.
        """
        headers = {"Authorization": f"Bearer {self._api_key}"}
        if json_body:
            headers["Content-Type"] = "application/json"
        if "opencode.ai" in str(getattr(self.settings, "base_url", "") or ""):
            headers["x-opencode-session"] = "veyra"
        return headers

    async def balance(self) -> dict:
        """查账户余额（GET /user/balance）。"""
        client = await self._ensure_client()
        url = self._base_url + "/user/balance"
        headers = self._headers()
        try:
            response = await client.get(url, headers=headers)
        except httpx.HTTPError as exc:
            raise LLMError(f"查余额失败：{exc}", kind="network") from exc
        if response.status_code == 401:
            raise LLMError("API Key 无效，查不了余额", kind="auth")
        if response.status_code != 200:
            raise LLMError(f"查余额失败（HTTP {response.status_code}）", kind="http")
        try:
            return response.json()
        except ValueError as exc:
            raise LLMError("余额接口返回的不是 JSON", kind="decode") from exc

    @property
    def model(self) -> str:
        return self._model

    async def __aenter__(self) -> "DeepSeekClient":
        await self._ensure_client()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            try:
                self._client = httpx.AsyncClient(
                    timeout=httpx.Timeout(self.settings.request_timeout, connect=15.0),
                    headers={"User-Agent": "qq-deepseek-bot/1.0"},
                    **net_proxy.httpx_kwargs(
                        self.url,
                        mode=getattr(self.settings, "proxy_mode", "system"),
                        proxy_url=getattr(self.settings, "proxy_url", ""),
                    ),
                )
            except httpx.InvalidURL as exc:
                # 典型：NO_PROXY 里带 "[::1]"，httpx 把它当代理规则解析就炸了
                raise LLMError(
                    "网络环境变量有问题：NO_PROXY 里有 httpx 解析不了的条目（例如 [::1]）。"
                    "桌面版启动时会自动清理；命令行请清掉该条目后再试。",
                    kind="network",
                ) from exc
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    def _payload(
        self,
        messages: Sequence[Message],
        *,
        temperature: float | None,
        max_tokens: int | None,
        model: str | None = None,
        thinking: str | None = None,
        json_mode: bool = False,
        stream: bool = False,
    ) -> dict[str, Any]:
        name = model or self._model
        body: dict[str, Any] = {
            "model": name,
            "messages": list(messages),
            "temperature": self.settings.temperature if temperature is None else temperature,
            "max_tokens": self.settings.max_tokens if max_tokens is None else max_tokens,
            "stream": bool(stream),
        }
        # 单次调用可以覆盖思考开关（比如对方说「认真想想」时只开这一条）
        mode = thinking if thinking in {"enabled", "disabled"} else self.settings.thinking
        if mode in {"enabled", "disabled"} and _supports_thinking(name):
            body["thinking"] = {"type": mode}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        return body

    async def chat_raw(
        self,
        messages: Sequence[Message],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        model: str | None = None,
        tools: Sequence[dict] | None = None,
        thinking: str | None = None,
        json_mode: bool = False,
        on_delta: Callable[[str], None] | None = None,
    ) -> dict:
        """返回 choices[0].message 原始结构，可能带 tool_calls。"""
        if not messages:
            raise LLMError("没有可发送的消息", kind="empty_input")

        sink = on_delta if on_delta is not None else _stream_sink.get()
        use_stream = sink is not None and not json_mode

        client = await self._ensure_client()
        payload = self._payload(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            model=model,
            thinking=thinking,
            json_mode=json_mode,
            stream=use_stream,
        )
        if tools:
            payload["tools"] = list(tools)
            payload["tool_choice"] = "auto"
        headers = self._headers(json_body=True)
        url = self.url
        provider = _provider_name(self._base_url)
        attempts = max(1, self.settings.max_retries)
        last_error: LLMError | None = None

        for attempt in range(1, attempts + 1):
            emitted = [False]
            try:
                if use_stream:
                    async with client.stream("POST", url, json=payload, headers=headers) as response:
                        if response.status_code == 200:
                            ctype = (response.headers.get("content-type") or "").lower()
                            if "text/event-stream" not in ctype and "application/json" in ctype:
                                await response.aread()
                                msg = self._message(response)
                                content = str(msg.get("content") or "")
                                if content and not msg.get("tool_calls"):
                                    emitted[0] = True
                                    _emit_delta(sink, content)
                                return msg
                            return await self._read_stream(response, sink, emitted)
                        await response.aread()
                        error = _friendly(response.status_code, provider)
                        logger.warning(
                            "HTTP %s（第 %s 次）：%s", response.status_code, attempt, response.text[:300]
                        )
                        if not error.retryable:
                            raise error
                        last_error = error
                else:
                    response = await client.post(url, json=payload, headers=headers)
                    if response.status_code == 200:
                        return self._message(response)
                    error = _friendly(response.status_code, provider)
                    logger.warning(
                        "HTTP %s（第 %s 次）：%s", response.status_code, attempt, response.text[:300]
                    )
                    if not error.retryable:
                        raise error
                    last_error = error
            except httpx.TimeoutException as exc:
                last_error = LLMError("模型响应超时，稍后再试", kind="timeout", retryable=True)
                logger.warning("请求超时（第 %s 次）：%s", attempt, exc)
                if emitted[0]:
                    raise last_error from exc
            except httpx.HTTPError as exc:
                last_error = LLMError(f"连不上 {provider}，检查服务器网络或代理", kind="network", retryable=True)
                logger.warning("网络错误（第 %s 次）：%s", attempt, exc)
                if emitted[0]:
                    raise last_error from exc

            if attempt < attempts:
                delay = min(8.0, 1.5 ** (attempt - 1)) + random.uniform(0, 0.3)
                await self._sleep(delay)

        raise last_error or LLMError("模型调用失败")

    async def _read_stream(
        self,
        response: httpx.Response,
        sink: Callable[[str], None] | None,
        emitted: list[bool],
    ) -> dict:
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_calls_map: dict[int, dict[str, Any]] = {}
        stream_usage: dict | None = None

        async for raw_line in response.aiter_lines():
            line = raw_line.strip()
            if not line or line.startswith(":") or not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if not data_str:
                continue
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
            except ValueError:
                continue
            if not isinstance(chunk, dict):
                continue
            if isinstance(chunk.get("usage"), dict) and chunk["usage"]:
                stream_usage = dict(chunk["usage"])
            choices = chunk.get("choices") or []
            if not choices:
                if isinstance(chunk.get("error"), dict):
                    err = chunk["error"]
                    raise LLMError(str(err.get("message") or "模型返回错误"), kind="server")
                continue
            delta = choices[0].get("delta") or choices[0].get("message") or {}
            raw_tcs = delta.get("tool_calls")
            if isinstance(raw_tcs, list):
                for tc in raw_tcs:
                    if not isinstance(tc, dict):
                        continue
                    idx = int(tc.get("index", len(tool_calls_map)))
                    entry = tool_calls_map.get(idx)
                    if entry is None:
                        entry = {
                            "id": "",
                            "type": "function",
                            "function": {"name": "", "arguments": ""},
                        }
                        tool_calls_map[idx] = entry
                    if tc.get("id"):
                        entry["id"] = str(tc["id"])
                    if tc.get("type"):
                        entry["type"] = str(tc["type"])
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        entry["function"]["name"] += str(fn["name"])
                    if fn.get("arguments"):
                        entry["function"]["arguments"] += str(fn["arguments"])
            if delta.get("reasoning_content"):
                reasoning_parts.append(str(delta["reasoning_content"]))
            if delta.get("content"):
                piece = str(delta["content"])
                content_parts.append(piece)
                if not tool_calls_map:
                    emitted[0] = True
                    _emit_delta(sink, piece)

        if stream_usage:
            self.last_usage = stream_usage
            logger.info(
                "tokens: prompt=%s completion=%s total=%s",
                stream_usage.get("prompt_tokens"),
                stream_usage.get("completion_tokens"),
                stream_usage.get("total_tokens"),
            )

        msg: dict[str, Any] = {"role": "assistant", "content": "".join(content_parts)}
        if reasoning_parts:
            msg["reasoning_content"] = "".join(reasoning_parts)
        if tool_calls_map:
            msg["tool_calls"] = [tool_calls_map[idx] for idx in sorted(tool_calls_map)]
        return msg

    async def chat(
        self,
        messages: Sequence[Message],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        model: str | None = None,
        thinking: str | None = None,
        json_mode: bool = False,
        on_delta: Callable[[str], None] | None = None,
    ) -> str:
        message = await self.chat_raw(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            model=model,
            thinking=thinking,
            json_mode=json_mode,
            on_delta=on_delta,
        )
        content = str(message.get("content") or "").strip()
        if content:
            return content

        if message.get("reasoning_content"):
            raise LLMError(
                "模型把 token 都用去想问题了，没输出正文。把 MAX_TOKENS 调大，"
                "或在 .env 里设 DEEPSEEK_THINKING=disabled",
                kind="reasoning_ate_tokens",
            )
        raise LLMError("模型返回了空内容", kind="empty_content", retryable=True)

    def _message(self, response: httpx.Response) -> dict:
        provider = _provider_name(self._base_url)
        try:
            data = response.json()
        except ValueError as exc:
            raise LLMError(f"{provider} 返回的不是合法 JSON", kind="decode") from exc

        choices = data.get("choices") or []
        if not choices:
            raise LLMError(f"{provider} 没有返回任何回答", kind="empty_choices", retryable=True)

        usage = data.get("usage") or {}
        if usage:
            self.last_usage = usage
            logger.info(
                "tokens: prompt=%s completion=%s total=%s",
                usage.get("prompt_tokens"),
                usage.get("completion_tokens"),
                usage.get("total_tokens"),
            )
        return choices[0].get("message") or {}
