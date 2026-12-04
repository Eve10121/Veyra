r"""混合语义记忆检索（FTS5 + 云端 Embedding + RRF 融合）单元测试。"""

from __future__ import annotations

import json
import sqlite3
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import httpx

import config_overlay
from agent_core import recall, recall_index
from agent_core.embeddings import EmbeddingClient, embedding_client
from agent_core.session import Conversation
from services import memory_recall


def _write_batches(path: Path, batches: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(batches, ensure_ascii=False), encoding="utf-8")
    return path


class _FakeEmbedder:
    """按语义主题给出确定性 4 维向量的测试桩。"""

    def __init__(self, *, model: str = "fake-embed-v1", fail: bool = False) -> None:
        self.model = model
        self.fail = fail
        self.calls: list[list[str]] = []

    def _vec_for(self, text: str) -> list[float]:
        t = str(text or "")
        # 维度0: 情绪安慰, 维度1: 火锅美食, 维度2: 编程工作, 维度3: 通用偏置
        v = [0.05, 0.05, 0.05, 0.05]
        if any(k in t for k in ("难过", "崩溃", "大哭", "安慰", "心情很差", "陪着你", "低落")):
            v[0] = 0.98
        if any(k in t for k in ("火锅", "涮锅", "毛肚", "麻辣")):
            v[1] = 0.98
        if any(k in t for k in ("代码", "bug", "部署", "服务器")):
            v[2] = 0.98
        return v

    async def embed_texts(self, texts):
        self.calls.append(list(texts))
        if self.fail:
            raise RuntimeError("embed down")
        return [self._vec_for(t) for t in texts]

    async def embed_one(self, text: str):
        if self.fail:
            return None
        return self._vec_for(text)


def test_pack_unpack_and_cosine_similarity():
    blob = recall_index.pack_vector([1.0, 0.0, -0.5])
    restored = list(recall_index.unpack_vector(blob))
    assert len(restored) == 3
    assert abs(restored[0] - 1.0) < 1e-6
    assert abs(restored[2] + 0.5) < 1e-6
    assert abs(recall_index.cosine_similarity([1.0, 0.0], [1.0, 0.0]) - 1.0) < 1e-6
    assert abs(recall_index.cosine_similarity([1.0, 0.0], [0.0, 1.0])) < 1e-6
    assert recall_index.cosine_similarity([1.0], [1.0, 2.0]) == 0.0
    assert recall_index.cosine_similarity([0.0, 0.0], [1.0, 0.0]) == 0.0


async def test_embedding_client_disabled_by_default_and_parses_openai_response(make_settings):
    assert embedding_client(make_settings()) is None

    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        body = json.loads(request.content.decode("utf-8"))
        # 故意乱序返回，验证按 index 排序
        data = [
            {"index": i, "embedding": [float(i + 1), 0.5]}
            for i in reversed(range(len(body["input"])))
        ]
        return httpx.Response(200, json={"data": data})

    client = EmbeddingClient(
        base_url="https://api.example.com/v1",
        api_key="sk-test",
        model="text-embedding-3-small",
        transport=httpx.MockTransport(handler),
    )
    vecs = await client.embed_texts(["第一句", "第二句"])
    assert seen_urls == ["https://api.example.com/v1/embeddings"]
    assert vecs == [[1.0, 0.5], [2.0, 0.5]]

    broken = EmbeddingClient(
        base_url="https://api.example.com",
        api_key="sk-test",
        transport=httpx.MockTransport(lambda req: httpx.Response(500, text="boom")),
    )
    assert await broken.embed_one("你好") is None


async def test_hybrid_search_recalls_abstract_cross_word_memory():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        arch = _write_batches(
            root / "archive" / "web_main.json",
            [
                {
                    "archived_at": "2026-12-01 21:00:00",
                    "turns": [
                        {"role": "user", "content": "那天崩溃大哭，感觉什么都做不好"},
                        {"role": "assistant", "content": "没关系，慢慢来，我一直陪着你"},
                    ],
                },
                {
                    "archived_at": "2026-12-02 12:00:00",
                    "turns": [
                        {"role": "user", "content": "今天去吃了重庆火锅和毛肚"},
                        {"role": "assistant", "content": "香迷糊了"},
                    ],
                },
            ],
        )
        # 纯字面 FTS5 对零重词抽象查询查不到
        query = "上次我心情很差时你安慰我的话"
        assert recall.search_paths([arch], query) == []

        # 建立向量后，RRF 混合检索命中抽象情绪回忆
        embedder = _FakeEmbedder()
        indexed = await recall.index_embeddings([arch], embedder)
        assert indexed == 4
        qvec = await embedder.embed_one(query)
        hits = recall.search_paths([arch], query, query_vec=qvec, embed_model=embedder.model)
        assert hits
        assert any("陪着你" in h["content"] or "崩溃大哭" in h["content"] for h in hits)
        assert hits[0].get("semantic_sim", 0.0) > 0.9


async def test_hybrid_rrf_boosts_items_matching_both_fts_and_vector():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        arch = _write_batches(
            root / "archive" / "web_main.json",
            [
                {
                    "archived_at": "2026-12-01 18:00:00",
                    "turns": [
                        {"role": "user", "content": "晚上吃了毛肚"},  # 仅向量命中
                        {"role": "user", "content": "晚上吃了麻辣火锅和毛肚"},  # FTS + 向量双命中
                    ],
                }
            ],
        )
        embedder = _FakeEmbedder()
        await recall.index_embeddings([arch], embedder)
        qvec = await embedder.embed_one("火锅")
        hits = recall.search_paths([arch], "火锅", query_vec=qvec, embed_model=embedder.model)
        assert len(hits) >= 2
        assert "麻辣火锅" in hits[0]["content"]


async def test_hybrid_respects_recency_decay_and_file_rewrite_cleans_vectors():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        old_stamp = (datetime.now() - timedelta(days=200)).strftime("%Y-%m-%d %H:%M:%S")
        new_stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        arch = _write_batches(
            root / "archive" / "web_main.json",
            [
                {"archived_at": old_stamp, "turns": [{"role": "user", "content": "旧的崩溃大哭记录"}]},
                {"archived_at": new_stamp, "turns": [{"role": "user", "content": "新的崩溃大哭记录"}]},
            ],
        )
        embedder = _FakeEmbedder()
        await recall.index_embeddings([arch], embedder)
        qvec = await embedder.embed_one("安慰")
        hits = recall.search_paths([arch], "安慰", query_vec=qvec, embed_model=embedder.model)
        assert hits and "新的崩溃大哭记录" in hits[0]["content"]

        # 覆写文件应清理旧向量行
        _write_batches(
            arch,
            [{"archived_at": new_stamp, "turns": [{"role": "user", "content": "全新内容"}]}],
        )
        recall.search_paths([arch], "全新内容")
        db_path = recall_index.index_path_for([arch])
        con = sqlite3.connect(str(db_path))
        try:
            vec_count = con.execute("SELECT COUNT(*) FROM turns_vec").fetchone()[0]
        finally:
            con.close()
        assert vec_count == 0


async def test_memory_recall_prepare_uses_hybrid_embedder_and_degrades_cleanly():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        session_dir = root / "sessions"
        imported_dir = root / "imported"
        session_dir.mkdir()
        imported_dir.mkdir()
        _write_batches(
            root / "archive" / "web_main.json",
            [
                {
                    "archived_at": "2026-12-01 22:00:00",
                    "turns": [
                        {"role": "user", "content": "那天加班崩溃大哭"},
                        {"role": "assistant", "content": "抱抱你，没事的"},
                    ],
                }
            ],
        )
        conv = Conversation("web:main")
        embedder = _FakeEmbedder()
        await memory_recall.prepare(
            conv,
            "还记得上次我心情很差时你安慰我的话吗",
            session_dir=session_dir,
            imported_dir=imported_dir,
            embedder=embedder,
        )
        assert "崩溃大哭" in conv._recall_note or "抱抱你" in conv._recall_note

        # 编码服务故障时静默退回，不抛异常
        conv2 = Conversation("web:main")
        await memory_recall.prepare(
            conv2,
            "还记得上次加班崩溃大哭吗",
            session_dir=session_dir,
            imported_dir=imported_dir,
            embedder=_FakeEmbedder(fail=True),
        )
        assert "崩溃大哭" in conv2._recall_note


def test_config_overlay_validates_and_exposes_embedding_fields(make_settings):
    with tempfile.TemporaryDirectory() as tmp:
        data_dir = Path(tmp)
        cleaned, errs = config_overlay.clean(
            {
                "embedding_enabled": True,
                "embedding_base_url": "https://api.example.com/v1/",
                "embedding_model": "text-embedding-3-small",
            }
        )
        assert errs == []
        overrides = config_overlay.write_overrides(data_dir, cleaned)
        secret = config_overlay.save_secret(data_dir, {"embedding_api_key": "sk-embed-12345678"})
        merged = config_overlay.apply(make_settings(), overrides, secret)
        assert merged.embedding_enabled is True
        assert merged.embedding_base_url == "https://api.example.com/v1"
        assert merged.embedding_model == "text-embedding-3-small"
        assert merged.embedding_api_key == "sk-embed-12345678"
        desc = config_overlay.describe(merged, data_dir)
        assert desc["embedding_enabled"] is True
        assert desc["has_embedding_key"] is True
        assert "sk-embed-12345678" not in desc["embedding_api_key"]
