"""OpenAI 兼容 /v1/embeddings 客户端（复用现有 httpx，零额外依赖）。

默认关闭（settings.embedding_enabled == False），开启后用于：
1. 归档完成时异步批量编码新增记忆并写入 SQLite turns_vec；
2. 翻旧账检索时对用户查询编码，与 FTS5 一起做 RRF 混合融合排序。
"""

from __future__ import annotations

import logging
from typing import Sequence

import httpx

from . import proxy as net_proxy

logger = logging.getLogger("agent_core.embeddings")

DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"
MAX_BATCH_SIZE = 32
MAX_TEXT_CHARS = 1500


class EmbeddingError(RuntimeError):
    """调用云端 Embedding 接口失败。"""


def _endpoint_for(base_url: str) -> str:
    base = str(base_url or "").strip().rstrip("/")
    if not base:
        return ""
    if base.endswith("/embeddings"):
        return base
    if base.endswith("/v1"):
        return f"{base}/embeddings"
    return f"{base}/v1/embeddings"


class EmbeddingClient:
    """最小 OpenAI 兼容 Embeddings 异步客户端。"""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str = DEFAULT_EMBEDDING_MODEL,
        timeout: float = 12.0,
        proxy_mode: str = "system",
        proxy_url: str = "",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = str(base_url or "").strip().rstrip("/")
        self.endpoint = _endpoint_for(self.base_url)
        self.api_key = str(api_key or "").strip()
        self.model = str(model or DEFAULT_EMBEDDING_MODEL).strip() or DEFAULT_EMBEDDING_MODEL
        self.timeout = max(2.0, float(timeout))
        self._proxy_mode = proxy_mode
        self._proxy_url = proxy_url
        self._transport = transport

    def _client_kwargs(self) -> dict:
        kwargs: dict = {"timeout": self.timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
            return kwargs
        kwargs.update(
            net_proxy.httpx_kwargs(mode=self._proxy_mode, custom_url=self._proxy_url)
        )
        return kwargs

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        """批量编码文本列表，返回与输入等长的浮点向量列表。"""
        items = [str(t or "").strip()[:MAX_TEXT_CHARS] for t in texts]
        if not items:
            return []
        if not self.endpoint or not self.api_key:
            raise EmbeddingError("未配置 Embedding 接口地址或 API Key")

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        vectors: list[list[float]] = []
        async with httpx.AsyncClient(**self._client_kwargs()) as client:
            for start in range(0, len(items), MAX_BATCH_SIZE):
                chunk = items[start : start + MAX_BATCH_SIZE]
                payload = {"model": self.model, "input": chunk}
                try:
                    resp = await client.post(self.endpoint, headers=headers, json=payload)
                except httpx.HTTPError as exc:
                    raise EmbeddingError(f"Embedding 请求失败：{exc}") from exc
                if resp.status_code >= 400:
                    detail = resp.text[:200].strip()
                    raise EmbeddingError(f"Embedding HTTP {resp.status_code}：{detail}")
                try:
                    data = resp.json()
                except ValueError as exc:
                    raise EmbeddingError("Embedding 返回不是合法 JSON") from exc
                rows = data.get("data") if isinstance(data, dict) else None
                if not isinstance(rows, list) or len(rows) != len(chunk):
                    raise EmbeddingError("Embedding 返回数量与输入不匹配")
                ordered = sorted(
                    (r for r in rows if isinstance(r, dict)),
                    key=lambda r: int(r.get("index", 0)),
                )
                for row in ordered:
                    vec = row.get("embedding")
                    if not isinstance(vec, list) or not vec:
                        raise EmbeddingError("Embedding 返回缺少向量数据")
                    vectors.append([float(v) for v in vec])
        return vectors

    async def embed_one(self, text: str) -> list[float] | None:
        """单条编码，失败时记日志并返回 None（调用方自动退回纯 FTS5）。"""
        cleaned = str(text or "").strip()
        if not cleaned:
            return None
        try:
            vecs = await self.embed_texts([cleaned])
            return vecs[0] if vecs else None
        except EmbeddingError as exc:
            logger.info("语义向量编码失败（退回 FTS5）：%s", exc)
            return None


def embedding_client(settings) -> EmbeddingClient | None:
    """按 Settings 构造 EmbeddingClient；未开启或缺少凭据时返回 None。"""
    if not getattr(settings, "embedding_enabled", False):
        return None
    base = (
        (getattr(settings, "embedding_base_url", "") or "").strip()
        or (getattr(settings, "summary_base_url", "") or "").strip()
        or (getattr(settings, "base_url", "") or "").strip()
    ).rstrip("/")
    if not base:
        return None
    key = (getattr(settings, "embedding_api_key", "") or "").strip()
    if not key:
        if base == (getattr(settings, "summary_base_url", "") or "").strip().rstrip("/"):
            key = (getattr(settings, "summary_api_key", "") or "").strip()
        if not key and base == (getattr(settings, "base_url", "") or "").strip().rstrip("/"):
            key = (getattr(settings, "api_key", "") or "").strip()
    if not key:
        logger.warning("语义记忆已开启但未配置可用 API Key，暂退回纯 FTS5")
        return None
    model = (
        (getattr(settings, "embedding_model", "") or "").strip()
        or DEFAULT_EMBEDDING_MODEL
    )
    return EmbeddingClient(
        base_url=base,
        api_key=key,
        model=model,
        proxy_mode=str(getattr(settings, "proxy_mode", "system") or "system"),
        proxy_url=str(getattr(settings, "proxy_url", "") or ""),
    )
