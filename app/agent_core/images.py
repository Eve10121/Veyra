"""把图片变成模型能直接吃的 content block。

DeepSeek 的 `deepseek-flash` 原生支持图片（OpenAI 兼容格式），
所以这里不需要先"转述"再喂给文本模型，直接把图塞进同一条 user 消息即可：

    {"type": "image_url", "image_url": {"url": "data:image/png;base64,...", "detail": "auto"}}

好处：细节不丢、少一次调用、语气不会被转述带偏。
"""

from __future__ import annotations

import base64
import logging
from pathlib import Path
from typing import Iterable, Sequence

import httpx

from .config import Settings

logger = logging.getLogger("agent_core.images")

MAX_IMAGES = 3
MAX_BYTES = 8 * 1024 * 1024  # 官方上限 32MB，我们保守一点，避免请求体过大
SUPPORTED = {"image/jpeg", "image/png", "image/gif", "image/webp"}

_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"RIFF", "image/webp"),
)


def sniff_mime(data: bytes) -> str:
    for magic, mime in _MAGIC:
        if data.startswith(magic):
            return mime
    return ""


def image_refs(segments: Iterable[dict]) -> list[dict]:
    """挑出图片消息段。mface（表情包）没有信息量，跳过。"""
    refs: list[dict] = []
    for segment in segments or ():
        if segment.get("type") != "image":
            continue
        data = segment.get("data") or {}
        refs.append(
            {
                "url": str(data.get("url") or ""),
                "file": str(data.get("file") or ""),
            }
        )
    return refs


def to_block(data: bytes, mime: str, detail: str = "auto") -> dict:
    payload = base64.b64encode(data).decode("ascii")
    return {
        "type": "image_url",
        "image_url": {"url": f"data:{mime};base64,{payload}", "detail": detail},
    }


class ImageLoader:
    """把 OneBot 的图片段转成 content block。"""

    def __init__(self, settings: Settings, *, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._client = client
        self._owns_client = client is None

    async def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(30.0, connect=10.0),
                follow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0 (agent_core)"},
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    async def _fetch(self, ref: dict) -> bytes | None:
        url = ref.get("url") or ""
        file = ref.get("file") or ""

        if url.startswith(("http://", "https://")):
            try:
                response = await (await self._http()).get(url)
            except httpx.HTTPError as exc:
                logger.warning("下载图片失败：%s", exc)
                return None
            if response.status_code != 200:
                logger.warning("下载图片失败：HTTP %s", response.status_code)
                return None
            return response.content

        if file.startswith("base64://"):
            try:
                return base64.b64decode(file[len("base64://") :])
            except (ValueError, TypeError):
                return None

        if file:
            path = Path(file)
            if path.is_file():
                try:
                    return path.read_bytes()
                except OSError:
                    return None
        return None

    async def blocks(self, segments: Sequence[dict]) -> list[dict]:
        refs = image_refs(segments)[:MAX_IMAGES]
        blocks: list[dict] = []
        for ref in refs:
            data = await self._fetch(ref)
            if not data:
                continue

            mime = sniff_mime(data)
            if not mime or mime not in SUPPORTED:
                logger.info("不支持的图片格式，跳过（%s）", mime or "未知")
                continue
            if len(data) > MAX_BYTES:
                logger.info("图片太大，跳过：%.1fMB", len(data) / 1024 / 1024)
                continue

            blocks.append(to_block(data, mime, self.settings.vision_detail))
        return blocks


def text_with_images(text: str, blocks: Sequence[dict]) -> list[dict] | str:
    """图片和文字拼成一条 user 消息的 content。"""
    if not blocks:
        return text
    parts: list[dict] = []
    if text.strip():
        parts.append({"type": "text", "text": text})
    parts.extend(blocks)
    return parts
