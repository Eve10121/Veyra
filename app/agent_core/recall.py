"""翻旧账：在归档的旧对话里按关键词找。

归档文件是 state/archive/<会话>.json，结构：
    [{"archived_at": "...", "turns": [{"role": ..., "content": ...}]}, ...]
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from . import recall_index

logger = logging.getLogger("agent_core.recall")


# —— 时间衰减（2026-11-27）——
# 纯字面计数是「时间盲」：半年前一段吐槽 500 字，命中数永远压过昨天那 20 字，
# 于是她翻旧账总爱提很久以前的事。这里按**归档批次的时间戳**给命中打折。
# 半衰期 90 天：三个月前打对折、半年 1/4；再老就停在下限 0.25。
# 为什么留下限：字面极强但很旧的旧账（约定、名字、说好的事）不该被埋掉，
# 衰减只负责在**字面分接近**时把最近那条顶上来。
# 没有时间戳的条目（导入的旧记忆副本 `archived_at` 是空串）不打折 ——
# 否则会被当成 1970 年、权重直接归零。
DECAY_HALF_LIFE_DAYS = 90.0
DECAY_FLOOR = 0.25

_STAMP_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d")


def _stamp_to_epoch(value) -> float:
    """归档时间戳 → unix 秒。认 `"2026-11-04 12:33:39"` 字符串，也认数字。"""
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        pass
    for fmt in _STAMP_FORMATS:
        try:
            return datetime.strptime(text, fmt).timestamp()
        except ValueError:
            continue
    return 0.0


def recency_weight(stamp, *, now: float | None = None) -> float:
    """这条时间戳的衰减系数（DECAY_FLOOR ~ 1.0）；认不出来 → 1.0（不打折）。"""
    ts = _stamp_to_epoch(stamp)
    if ts <= 0:
        return 1.0
    current = time.time() if now is None else float(now)
    days = max(0.0, (current - ts) / 86400.0)
    return max(DECAY_FLOOR, 0.5 ** (days / DECAY_HALF_LIFE_DAYS))


def archive_root(session_dir: str | Path) -> Path:
    return Path(session_dir).parent / "archive"


def archive_path(session_dir: str | Path, key: str) -> Path:
    safe = key.replace(":", "_").replace("/", "_").replace("\\", "_")
    return archive_root(session_dir) / f"{safe}.json"


def load_entries(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.debug("归档文件读不出来：%s", path)
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def _keywords(query: str) -> list[str]:
    query = (query or "").strip()
    if not query:
        return []
    words = [w for w in query.split() if w]
    if len(words) > 1:
        return words
    # 中文没有空格，拆成两字片段来匹配
    text = words[0] if words else ""
    grams = [text[i : i + 2] for i in range(max(0, len(text) - 1))]
    return [text] + grams if len(text) > 2 else [text]


def _search_scan(path: Path, query: str, limit: int = 6) -> list[dict]:
    """纯 Python 线性扫描（供单字中文查询或 FTS5 异常时降级使用）。"""
    entries = load_entries(path)
    if not entries:
        return []

    words = _keywords(query)
    scored: list[tuple[float, int, float, str, dict]] = []
    for index, entry in enumerate(entries):
        stamp = str(entry.get("archived_at") or "")
        for turn in entry.get("turns") or []:
            content = str(turn.get("content") or "")
            if not content:
                continue
            score = sum(content.count(word) for word in words) if words else 0
            if words and score == 0:
                continue
            # 时间衰减：同分时最近的先出（2026-11-27）
            weight = score * recency_weight(stamp)
            scored.append((weight, score, index, stamp, turn))

    if not scored:
        return []

    scored.sort(key=lambda item: (item[0], item[2]), reverse=True)
    results = []
    for weight, score, _index, stamp, turn in scored[:limit]:
        results.append(
            {
                "at": stamp,
                "role": turn.get("role"),
                "content": str(turn.get("content") or "")[:200],
                "score": score,
                "weight": weight,
            }
        )
    return results


def search(path: Path, query: str, limit: int = 6) -> list[dict]:
    """返回命中最多 limit 条，优先复用 FTS5 索引，单字中文或空查询退回线性扫描。"""
    words = _keywords(query)
    if not words or any(len(w) == 1 and not w.isascii() for w in words):
        return _search_scan(path, query, limit=limit)
    hits = search_paths([path], query, limit=limit)
    return [
        {
            "at": item.get("at", ""),
            "role": item.get("role"),
            "content": item.get("content", ""),
            "score": int(item.get("count") or 0),
            "weight": float(item.get("score") or 0.0),
        }
        for item in hits
    ]


def format_results(results: list[dict]) -> str:
    if not results:
        return "翻了一下旧记录，没找到相关的。"
    lines = ["在旧对话里翻到这些："]
    for item in results:
        who = "对方" if item.get("role") == "user" else "她"
        at = (item.get("at") or "")[:10]
        lines.append(f"- [{at}] {who}：{item['content']}")
    return "\n".join(lines)


# —— 一个人格的多份记忆文件一起搜（2026-11-19）——
#
# `agent\tools.py` 里的 search_memory 只认「本会话的归档文件」；
# 但一个人格的记忆可能分散在：archive\<key>.json（归档批次）、
# imported\<key>.json（导入的旧记忆副本，结构是 {"key","turns":[…] }）。
# 这里给 app 侧用，**按 key 隔离**：`web:main` 绝不碰 `web:persona-a` 的文件。


def imported_path(imported_dir: str | Path, key: str) -> Path:
    safe = key.replace(":", "_").replace("/", "_").replace("\\", "_")
    return Path(imported_dir) / f"{safe}.json"


def persona_paths(session_dir: str | Path, key: str, imported_dir: str | Path) -> list[Path]:
    """这个人格的全部记忆文件（归档 + 导入副本），顺序即优先级。"""
    return [archive_path(session_dir, key), imported_path(imported_dir, key)]


def _entries_of(data) -> list[dict]:
    """归档是裸列表，导入副本是会话字典 —— 两种都认。"""
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        turns = data.get("turns") or []
        if isinstance(turns, list):
            return [{"archived_at": "", "turns": turns}]
    return []


def _length_factor(content: str) -> float:
    """温和的长度衰减：160 字以内不打折，超长长段落温和降权，避免埋没短关键句。"""
    excess = max(0, len(content) - 160)
    return 1.0 / (1.0 + excess / 400.0)


def _pair_for(turns: list[dict], idx: int, role: str) -> tuple[str, str]:
    """取相邻的问答配对轮次（user 配下一条 assistant，assistant 配上一条 user）。"""
    if role == "user":
        cand_idx, want_role = idx + 1, "assistant"
    elif role == "assistant":
        cand_idx, want_role = idx - 1, "user"
    else:
        return "", ""
    if 0 <= cand_idx < len(turns):
        neighbor = turns[cand_idx]
        if isinstance(neighbor, dict) and neighbor.get("role") == want_role:
            text = str(neighbor.get("content") or "").strip()
            if text:
                return want_role, text[:160]
    return "", ""


def search_paths(
    paths,
    query: str,
    limit: int = 6,
    *,
    query_vec=None,
    embed_model: str = "",
) -> list[dict]:
    """在多个记忆文件里搜同一句话，优先走 SQLite FTS5 + BM25（可选叠加向量 RRF 融合），异常时退回纯 Python 扫描。"""
    words = _keywords(query)
    if not words and not query_vec:
        return []
    try:
        if query_vec:
            return recall_index.search_paths_hybrid(
                paths,
                query,
                query_vec=query_vec,
                embed_model=embed_model,
                limit=limit,
                keywords_fn=_keywords,
                entries_fn=_entries_of,
                pair_fn=_pair_for,
                recency_fn=recency_weight,
                length_fn=_length_factor,
            )
        return recall_index.search_paths_fts(
            paths,
            query,
            limit=limit,
            keywords_fn=_keywords,
            entries_fn=_entries_of,
            pair_fn=_pair_for,
            recency_fn=recency_weight,
            length_fn=_length_factor,
        )
    except (sqlite3.Error, OSError) as exc:
        logger.debug("FTS5 记忆索引检索失败（退回 JSON 扫描）：%s", exc)

    scored: list[tuple[float, int, float, str, str, dict, str, str]] = []
    for order, path in enumerate(paths):
        path = Path(path)
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for batch_index, entry in enumerate(_entries_of(data)):
            stamp = str(entry.get("archived_at") or "")
            turns = entry.get("turns") or []
            for idx, turn in enumerate(turns):
                if not isinstance(turn, dict):
                    continue
                content = str(turn.get("content") or "")
                if not content:
                    continue
                score = sum(content.count(word) for word in words)
                if score <= 0:
                    continue
                weight = max(
                    0.0,
                    score * 2 * recency_weight(stamp) * _length_factor(content) - order,
                )
                pair_role, pair_content = _pair_for(turns, idx, str(turn.get("role") or ""))
                scored.append(
                    (weight, score, float(batch_index), stamp, path.name, turn, pair_role, pair_content)
                )

    if not scored:
        return []
    scored.sort(key=lambda item: (item[0], item[2]), reverse=True)
    out: list[dict] = []
    for weight, count, _batch, stamp, name, turn, pair_role, pair_content in scored[:limit]:
        entry_out: dict = {
            "at": stamp,
            "role": turn.get("role"),
            "content": str(turn.get("content") or "")[:200],
            # score 是加权后的排序分；count 是这条命中了几个词（调用方拿去设门槛）
            "score": weight,
            "count": count,
            "source": name,
        }
        if pair_content:
            entry_out["pair_role"] = pair_role
            entry_out["pair_content"] = pair_content
        out.append(entry_out)
    return out


def search_digests(paths, query: str, limit: int = 2) -> list[dict]:
    """在「批次摘要」里找（2026-11-20）。

    归档时每批会存一条 `digest`（这一批的一句话）。常驻摘要只写当前状态、不写历史，
    所以"那阵子发生了什么"要靠这些不可变的批次摘要按需取——它比原文短得多，
    又比常驻摘要具体。

    命中按关键词算；取**相关度最高的 limit 条**，再按时间正序返回（便于连起来读）。
    """
    words = _keywords(query)
    if not words:
        return []
    scored: list[tuple[int, str, str]] = []
    for path in paths:
        path = Path(path)
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for entry in _entries_of(data):
            digest = str(entry.get("digest") or "").strip()
            if not digest:
                continue  # 老批次没有 digest，跳过
            score = sum(digest.count(word) for word in words)
            if score > 0:
                stamp = str(entry.get("archived_at") or "")
                # 同样按时间打折：常驻摘要只写当前状态，历史全靠这批 digest，
                # 挑 2 条时优先最近的（2026-11-27）
                scored.append((score * recency_weight(stamp), stamp, digest))
    if not scored:
        return []
    scored.sort(key=lambda item: (-item[0], item[1]))
    picked = scored[:limit]
    picked.sort(key=lambda item: item[1])
    return [
        {"at": stamp, "digest": digest, "score": score}
        for score, stamp, digest in picked
    ]


async def index_embeddings(paths, embedder, *, limit: int = 128) -> int:
    """为指定记忆文件中尚未编码的历史轮次批量生成并持久化 float32 向量。"""
    if embedder is None:
        return 0
    model = str(getattr(embedder, "model", "") or "")
    try:
        pending = recall_index.unembedded_turns(
            paths,
            model=model,
            entries_fn=_entries_of,
            pair_fn=_pair_for,
            limit=limit,
        )
    except (sqlite3.Error, OSError) as exc:
        logger.debug("扫描待编码记忆失败：%s", exc)
        return 0
    if not pending:
        return 0
    try:
        vectors = await embedder.embed_texts([text for _row_id, text in pending])
    except Exception as exc:  # noqa: BLE001 - 编码失败绝不影响聊天与归档
        logger.info("归档记忆批量编码失败（保留 FTS5）：%s", exc)
        return 0
    pairs = [
        (row_id, vec)
        for (row_id, _text), vec in zip(pending, vectors)
        if vec
    ]
    if not pairs:
        return 0
    try:
        return recall_index.store_vectors(paths, pairs, model=model)
    except (sqlite3.Error, OSError) as exc:
        logger.debug("写入语义向量失败：%s", exc)
        return 0
