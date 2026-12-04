"""多模态模型：让它看见屏幕。

DeepSeek 的对话模型不吃图片输入，所以这一步必须换成视觉模型。
凡是兼容 OpenAI 接口的都能用，改三个环境变量即可：
    VLM_BASE_URL / VLM_API_KEY / VLM_MODEL
例如通义千问 qwen-vl-max、智谱 glm-4v、或 OpenAI gpt-4o。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, Sequence

import httpx

from .. import proxy as net_proxy
from ..config import Settings
from ..llm import _friendly, _supports_thinking
from . import imageutil

logger = logging.getLogger("agent_core.vision")


class VisionError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, kind: str = "unknown") -> None:
        super().__init__(message)
        self.status = status
        self.kind = kind


class VisionClient:
    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self.settings = settings
        self._client = client
        self._owns_client = client is None
        self._sleep = sleep

    @property
    def url(self) -> str:
        return self.settings.vlm_base_url.rstrip("/") + "/chat/completions"

    async def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.settings.vlm_timeout, connect=15.0),
                headers={"User-Agent": "qq-deepseek-bot/1.0"},
                **net_proxy.httpx_kwargs(
                    self.url,
                    mode=getattr(self.settings, "proxy_mode", "system"),
                    proxy_url=getattr(self.settings, "proxy_url", ""),
                ),
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    async def decide(
        self,
        *,
        system: str,
        prompt: str,
        image: bytes,
        mime: str = "image/jpeg",
        max_tokens: int = 1024,
    ) -> str:
        client = await self._ensure_client()
        payload: dict[str, Any] = {
            "model": self.settings.vlm_model,
            "temperature": 0.2,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": imageutil.data_url(image, mime)},
                        },
                    ],
                },
            ],
        }
        # deepseek-flash 默认开思考，思考会吃光 max_tokens 导致正文为空；
        # 别家模型不认识这个参数，所以只在支持的模型上带。
        if self.settings.thinking in {"enabled", "disabled"} and _supports_thinking(
            self.settings.vlm_model
        ):
            payload["thinking"] = {"type": self.settings.thinking}
        headers = {
            "Authorization": f"Bearer {self.settings.vlm_api_key}",
            "Content-Type": "application/json",
        }

        attempts = max(1, self.settings.max_retries)
        last: VisionError | None = None
        for attempt in range(1, attempts + 1):
            try:
                response = await client.post(self.url, json=payload, headers=headers)
            except httpx.TimeoutException:
                last = VisionError("视觉模型响应超时", kind="timeout")
            except httpx.HTTPError as exc:
                last = VisionError(f"连不上视觉模型：{exc}", kind="network")
            else:
                if response.status_code == 200:
                    return self._parse(response)
                error = _friendly(response.status_code)
                logger.warning("视觉模型 HTTP %s：%s", response.status_code, response.text[:200])
                if not error.retryable:
                    raise VisionError(str(error), status=response.status_code, kind=error.kind)
                last = VisionError(str(error), status=response.status_code, kind=error.kind)

            if attempt < attempts:
                await self._sleep(min(8.0, 1.5 ** (attempt - 1)))

        raise last or VisionError("视觉模型调用失败")

    @staticmethod
    def _parse(response: httpx.Response) -> str:
        try:
            data = response.json()
        except ValueError as exc:
            raise VisionError("视觉模型返回的不是 JSON", kind="decode") from exc

        choices = data.get("choices") or []
        if not choices:
            raise VisionError("视觉模型没有返回内容", kind="empty")
        choice = choices[0]
        message = choice.get("message") or {}
        content = message.get("content")
        if isinstance(content, list):
            parts: Sequence[Any] = content
            text = "".join(
                str(part.get("text", ""))
                for part in parts
                if isinstance(part, dict) and part.get("type") in {"text", "output_text"}
            )
        else:
            text = str(content or "")
        if not text.strip():
            if message.get("reasoning_content"):
                raise VisionError(
                    "视觉模型把 token 都用去想问题了，没有输出正文（关掉思考模式即可）",
                    kind="reasoning_ate_tokens",
                )
            if choice.get("finish_reason") == "length":
                raise VisionError("视觉模型的回复被 max_tokens 截断了", kind="truncated")
            raise VisionError("视觉模型返回了空内容", kind="empty")
        return text.strip()
