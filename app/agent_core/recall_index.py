"""归档与导入记忆的本地 SQLite FTS5 + BM25 索引（零外部依赖）。"""

from __future__ import annotations

from array import array
import json
import logging
import math
import re
import sqlite3
from pathlib import Path
from typing import Sequence

logger = logging.getLogger("agent_core.recall_index")

_NON_WORD_RE = re.compile(r"[^0-9A-Za-z\u4e00-\u9fff]+")


def tokenize_for_fts(text: str) -> str:
    """将中英文文本切分为供 SQLite FTS5 `unicode61` 检索的词片。"""
    cleaned = _NON_WORD_RE.sub(" ", str(text or ""))
    tokens: list[str] = []
    for part in cleaned.split():
        if part.isascii():
            tokens.append(part.lower())
        elif len(part) == 1:
            tokens.append(part)
        else:
            for idx in range(len(part) - 1):
                tokens.append(part[idx : idx + 2])
    return " ".join(tokens)


def index_path_for(paths: list[Path]) -> Path:
    """定位 `recall_fts.sqlite3`（与 archive/imported 同级的记忆根目录下）。"""
    return paths[0].resolve().parent.parent / "recall_fts.sqlite3"


def _ensure_schema(con: sqlite3.Connection) -> None:
    con.execute("PRAGMA journal_mode=DELETE")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS indexed_files (
            path TEXT PRIMARY KEY,
            mtime_ns INTEGER NOT NULL,
            size INTEGER NOT NULL,
            batch_count INTEGER NOT NULL DEFAULT 0,
            tail_sig TEXT NOT NULL DEFAULT ''
        )
        """
    )
    cols = {
        str(row[1])
        for row in con.execute("PRAGMA table_info(indexed_files)").fetchall()
    }
    if "batch_count" not in cols:
        con.execute(
            "ALTER TABLE indexed_files ADD COLUMN batch_count INTEGER NOT NULL DEFAULT 0"
        )
    if "tail_sig" not in cols:
        con.execute(
            "ALTER TABLE indexed_files ADD COLUMN tail_sig TEXT NOT NULL DEFAULT ''"
        )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS turns_meta (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT NOT NULL,
            batch_index INTEGER NOT NULL,
            turn_index INTEGER NOT NULL,
            stamp TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            pair_role TEXT NOT NULL,
            pair_content TEXT NOT NULL
        )
        """
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_turns_meta_path ON turns_meta(path)")
    con.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts USING fts5(body, tokenize='unicode61')"
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS turns_vec (
            id INTEGER PRIMARY KEY,
            model TEXT NOT NULL DEFAULT '',
            dim INTEGER NOT NULL,
            vec BLOB NOT NULL
        )
        """
    )


def _batch_sig(entry: dict) -> str:
    """单个归档批次的轻量尾部指纹，用来校验历史批次未被篡改或截断。"""
    stamp = str(entry.get("archived_at") or "")
    turns = entry.get("turns") or []
    head = ""
    for turn in turns:
        if isinstance(turn, dict):
            content = str(turn.get("content") or "")
            if content:
                head = content[:32]
                break
    return f"{stamp}|{len(turns)}|{head}"


def _file_is_fresh(con: sqlite3.Connection, path: Path) -> bool:
    stat = path.stat()
    path_key = path.resolve().as_posix()
    row = con.execute(
        "SELECT mtime_ns, size FROM indexed_files WHERE path = ?",
        (path_key,),
    ).fetchone()
    return bool(
        row and int(row[0]) == int(stat.st_mtime_ns) and int(row[1]) == int(stat.st_size)
    )


def _sync_file(con: sqlite3.Connection, path: Path, entries_fn, pair_fn) -> None:
    stat = path.stat()
    path_key = path.resolve().as_posix()
    row = con.execute(
        "SELECT mtime_ns, size, batch_count, tail_sig FROM indexed_files WHERE path = ?",
        (path_key,),
    ).fetchone()
    if row and int(row[0]) == int(stat.st_mtime_ns) and int(row[1]) == int(stat.st_size):
        return

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None

    entries = entries_fn(data) if data is not None else []
    old_count = int(row[2] or 0) if row else 0
    old_sig = str(row[3] or "") if row else ""
    can_append = (
        data is not None
        and old_count > 0
        and len(entries) > old_count
        and _batch_sig(entries[old_count - 1]) == old_sig
    )

    if can_append:
        start_batch = old_count
    else:
        con.execute(
            "DELETE FROM turns_fts WHERE rowid IN (SELECT id FROM turns_meta WHERE path = ?)",
            (path_key,),
        )
        con.execute(
            "DELETE FROM turns_vec WHERE id IN (SELECT id FROM turns_meta WHERE path = ?)",
            (path_key,),
        )
        con.execute("DELETE FROM turns_meta WHERE path = ?", (path_key,))
        start_batch = 0

    meta_rows: list[tuple] = []
    fts_rows: list[tuple] = []
    if entries and start_batch < len(entries):
        next_id = (
            int(con.execute("SELECT COALESCE(MAX(id), 0) FROM turns_meta").fetchone()[0])
            + 1
        )
        for offset, entry in enumerate(entries[start_batch:]):
            batch_index = start_batch + offset
            stamp = str(entry.get("archived_at") or "")
            turns = entry.get("turns") or []
            for turn_index, turn in enumerate(turns):
                if not isinstance(turn, dict):
                    continue
                content = str(turn.get("content") or "")
                if not content:
                    continue
                role = str(turn.get("role") or "")
                pair_role, pair_content = pair_fn(turns, turn_index, role)
                row_id = next_id
                next_id += 1
                meta_rows.append(
                    (
                        row_id,
                        path_key,
                        batch_index,
                        turn_index,
                        stamp,
                        role,
                        content,
                        pair_role,
                        pair_content,
                    )
                )
                fts_body = tokenize_for_fts(content)
                if fts_body:
                    fts_rows.append((row_id, fts_body))

    if meta_rows:
        con.executemany(
            """
            INSERT INTO turns_meta (
                id, path, batch_index, turn_index, stamp, role, content, pair_role, pair_content
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            meta_rows,
        )
    if fts_rows:
        con.executemany(
            "INSERT INTO turns_fts(rowid, body) VALUES (?, ?)",
            fts_rows,
        )

    new_count = len(entries)
    new_sig = _batch_sig(entries[-1]) if entries else ""
    con.execute(
        """
        INSERT INTO indexed_files(path, mtime_ns, size, batch_count, tail_sig)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(path) DO UPDATE SET
            mtime_ns = excluded.mtime_ns,
            size = excluded.size,
            batch_count = excluded.batch_count,
            tail_sig = excluded.tail_sig
        """,
        (path_key, int(stat.st_mtime_ns), int(stat.st_size), new_count, new_sig),
    )


def search_paths_fts(
    paths,
    query: str,
    *,
    limit: int = 6,
    keywords_fn,
    entries_fn,
    pair_fn,
    recency_fn,
    length_fn,
) -> list[dict]:
    """用 SQLite FTS5 + BM25 在指定文件集合中检索，保持按文件列表隔离。"""
    existing: list[tuple[int, Path]] = []
    order_by_path: dict[str, int] = {}
    for order, raw_path in enumerate(paths):
        path = Path(raw_path)
        if not path.is_file():
            continue
        resolved = path.resolve()
        key = resolved.as_posix()
        if key in order_by_path:
            continue
        order_by_path[key] = order
        existing.append((order, resolved))

    if not existing:
        return []

    words = keywords_fn(query)
    if not words:
        return []

    qtoks = list(dict.fromkeys(tokenize_for_fts(query).split()))
    if not qtoks:
        return []

    match_expr = " OR ".join(f'"{tok}"' for tok in qtoks[:16])
    cand_limit = max(int(limit) * 10, 60)
    db_path = index_path_for([p for _order, p in existing])

    con = sqlite3.connect(str(db_path), timeout=2.0, isolation_level=None)
    try:
        _ensure_schema(con)
        dirty = [path for _order, path in existing if not _file_is_fresh(con, path)]
        if dirty:
            con.execute("BEGIN IMMEDIATE")
            try:
                for path in dirty:
                    _sync_file(con, path, entries_fn, pair_fn)
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise

        path_keys = [p.as_posix() for _order, p in existing]
        placeholders = ",".join("?" for _ in path_keys)
        sql = f"""
            SELECT m.path, m.batch_index, m.stamp, m.role, m.content, m.pair_role, m.pair_content, bm25(turns_fts)
            FROM turns_fts
            JOIN turns_meta m ON turns_fts.rowid = m.id
            WHERE turns_fts MATCH ? AND m.path IN ({placeholders})
            ORDER BY bm25(turns_fts) ASC
            LIMIT ?
        """
        rows = con.execute(sql, [match_expr, *path_keys, cand_limit]).fetchall()
    finally:
        con.close()

    scored: list[tuple[float, int, int, int, str, str, str, str, str, str]] = []
    for path_key, batch_index, stamp, role, content, pair_role, pair_content, raw_bm25 in rows:
        count = sum(content.count(word) for word in words)
        if count <= 0:
            continue
        order = order_by_path.get(path_key, 0)
        bm25_bonus = min(2.0, max(0.0, -float(raw_bm25)) * 0.25)
        weight = max(
            0.0,
            (count * 2 + bm25_bonus) * recency_fn(stamp) * length_fn(content) - order,
        )
        scored.append(
            (
                weight,
                -order,
                int(batch_index),
                count,
                stamp,
                Path(path_key).name,
                role,
                content,
                pair_role,
                pair_content,
            )
        )

    if not scored:
        return []

    scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    out: list[dict] = []
    for (
        weight,
        _neg_order,
        _batch,
        count,
        stamp,
        name,
        role,
        content,
        pair_role,
        pair_content,
    ) in scored[:limit]:
        entry_out: dict = {
            "at": stamp,
            "role": role,
            "content": str(content or "")[:200],
            "score": weight,
            "count": count,
            "source": name,
        }
        if pair_content:
            entry_out["pair_role"] = pair_role
            entry_out["pair_content"] = pair_content
        out.append(entry_out)
    return out


def pack_vector(values: Sequence[float]) -> bytes:
    """将浮点向量压成紧凑的 float32 字节串存入 SQLite BLOB。"""
    arr = array("f", (float(v) for v in values))
    return arr.tobytes()


def unpack_vector(blob: bytes) -> array:
    arr = array("f")
    arr.frombytes(blob)
    return arr


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """纯 Python 余弦相似度，零外部依赖，长度不匹配或零向量返回 0.0。"""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for x, y in zip(a, b):
        fx = float(x)
        fy = float(y)
        dot += fx * fy
        norm_a += fx * fx
        norm_b += fy * fy
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    return dot / math.sqrt(norm_a * norm_b)


def _resolve_existing(paths) -> tuple[list[tuple[int, Path]], dict[str, int]]:
    existing: list[tuple[int, Path]] = []
    order_by_path: dict[str, int] = {}
    for order, raw_path in enumerate(paths):
        path = Path(raw_path)
        if not path.is_file():
            continue
        resolved = path.resolve()
        key = resolved.as_posix()
        if key in order_by_path:
            continue
        order_by_path[key] = order
        existing.append((order, resolved))
    return existing, order_by_path


def _sync_dirty(con: sqlite3.Connection, existing: list[tuple[int, Path]], entries_fn, pair_fn) -> None:
    dirty = [path for _order, path in existing if not _file_is_fresh(con, path)]
    if not dirty:
        return
    con.execute("BEGIN IMMEDIATE")
    try:
        for path in dirty:
            _sync_file(con, path, entries_fn, pair_fn)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise


def unembedded_turns(
    paths,
    *,
    model: str,
    entries_fn,
    pair_fn,
    limit: int = 128,
) -> list[tuple[int, str]]:
    """找出指定归档文件中尚未为当前 embedding 模型建立向量的 turn (id, content)。"""
    existing, _ = _resolve_existing(paths)
    if not existing:
        return []
    db_path = index_path_for([p for _order, p in existing])
    con = sqlite3.connect(str(db_path), timeout=2.0, isolation_level=None)
    try:
        _ensure_schema(con)
        _sync_dirty(con, existing, entries_fn, pair_fn)
        path_keys = [p.as_posix() for _order, p in existing]
        placeholders = ",".join("?" for _ in path_keys)
        sql = f"""
            SELECT m.id, m.content
            FROM turns_meta m
            LEFT JOIN turns_vec v ON v.id = m.id AND v.model = ?
            WHERE m.path IN ({placeholders}) AND v.id IS NULL
            ORDER BY m.id DESC
            LIMIT ?
        """
        rows = con.execute(sql, [str(model or ""), *path_keys, max(1, int(limit))]).fetchall()
        return [(int(row[0]), str(row[1] or "")) for row in rows if str(row[1] or "").strip()]
    finally:
        con.close()


def store_vectors(
    paths,
    items: Sequence[tuple[int, Sequence[float]]],
    *,
    model: str,
) -> int:
    """批量写入 float32 向量到 turns_vec。"""
    existing, _ = _resolve_existing(paths)
    if not existing or not items:
        return 0
    rows: list[tuple[int, str, int, bytes]] = []
    model_name = str(model or "")
    for row_id, vec in items:
        if not vec:
            continue
        blob = pack_vector(vec)
        rows.append((int(row_id), model_name, len(vec), blob))
    if not rows:
        return 0
    db_path = index_path_for([p for _order, p in existing])
    con = sqlite3.connect(str(db_path), timeout=2.0, isolation_level=None)
    try:
        _ensure_schema(con)
        con.execute("BEGIN IMMEDIATE")
        try:
            con.executemany(
                """
                INSERT OR REPLACE INTO turns_vec (id, model, dim, vec)
                VALUES (?, ?, ?, ?)
                """,
                rows,
            )
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        return len(rows)
    finally:
        con.close()


def search_paths_hybrid(
    paths,
    query: str,
    *,
    query_vec: Sequence[float] | None = None,
    embed_model: str = "",
    limit: int = 6,
    top_k: int = 20,
    rrf_k: int = 60,
    min_cosine: float = 0.28,
    keywords_fn,
    entries_fn,
    pair_fn,
    recency_fn,
    length_fn,
) -> list[dict]:
    """FTS5 字面检索 + 向量余弦相似度检索 + RRF 倒数排名融合。"""
    if not query_vec:
        return search_paths_fts(
            paths,
            query,
            limit=limit,
            keywords_fn=keywords_fn,
            entries_fn=entries_fn,
            pair_fn=pair_fn,
            recency_fn=recency_fn,
            length_fn=length_fn,
        )

    existing, order_by_path = _resolve_existing(paths)
    if not existing:
        return []

    q_arr = array("f", (float(v) for v in query_vec))
    q_dim = len(q_arr)
    if q_dim <= 0:
        return []

    db_path = index_path_for([p for _order, p in existing])
    words = keywords_fn(query)
    qtoks = list(dict.fromkeys(tokenize_for_fts(query).split()))
    match_expr = " OR ".join(f'"{tok}"' for tok in qtoks[:16]) if qtoks else ""
    path_keys = [p.as_posix() for _order, p in existing]
    placeholders = ",".join("?" for _ in path_keys)

    meta_by_id: dict[int, tuple] = {}
    fts_ranks: dict[int, tuple[int, int]] = {}  # id -> (rank_fts, literal_count)
    vec_hits: list[tuple[float, int]] = []  # (cosine, id)

    con = sqlite3.connect(str(db_path), timeout=2.0, isolation_level=None)
    try:
        _ensure_schema(con)
        _sync_dirty(con, existing, entries_fn, pair_fn)

        if match_expr and words:
            sql_fts = f"""
                SELECT m.id, m.path, m.batch_index, m.stamp, m.role, m.content,
                       m.pair_role, m.pair_content, bm25(turns_fts)
                FROM turns_fts
                JOIN turns_meta m ON turns_fts.rowid = m.id
                WHERE turns_fts MATCH ? AND m.path IN ({placeholders})
                ORDER BY bm25(turns_fts) ASC
                LIMIT ?
            """
            fts_rows = con.execute(
                sql_fts, [match_expr, *path_keys, max(int(top_k) * 3, 40)]
            ).fetchall()
            fts_scored: list[tuple[float, int, int, tuple]] = []
            for row in fts_rows:
                row_id, path_key, batch_index, stamp, role, content, pair_role, pair_content, raw_bm25 = row
                count = sum(content.count(word) for word in words)
                if count <= 0:
                    continue
                bm25_bonus = min(2.0, max(0.0, -float(raw_bm25)) * 0.25)
                fts_scored.append((count * 2 + bm25_bonus, int(row_id), count, row[:8]))
            fts_scored.sort(key=lambda item: item[0], reverse=True)
            for rank, (_score, row_id, count, meta) in enumerate(fts_scored[:top_k], start=1):
                fts_ranks[row_id] = (rank, count)
                meta_by_id[row_id] = meta

        model_filter = str(embed_model or "")
        if model_filter:
            sql_vec = f"""
                SELECT m.id, m.path, m.batch_index, m.stamp, m.role, m.content,
                       m.pair_role, m.pair_content, v.vec
                FROM turns_vec v
                JOIN turns_meta m ON v.id = m.id
                WHERE m.path IN ({placeholders}) AND v.dim = ? AND v.model = ?
            """
            vec_params = [*path_keys, q_dim, model_filter]
        else:
            sql_vec = f"""
                SELECT m.id, m.path, m.batch_index, m.stamp, m.role, m.content,
                       m.pair_role, m.pair_content, v.vec
                FROM turns_vec v
                JOIN turns_meta m ON v.id = m.id
                WHERE m.path IN ({placeholders}) AND v.dim = ?
            """
            vec_params = [*path_keys, q_dim]

        for row in con.execute(sql_vec, vec_params).fetchall():
            row_id = int(row[0])
            sim = cosine_similarity(q_arr, unpack_vector(row[8]))
            if sim >= min_cosine:
                vec_hits.append((sim, row_id))
                if row_id not in meta_by_id:
                    meta_by_id[row_id] = row[:8]
    finally:
        con.close()

    vec_hits.sort(key=lambda item: item[0], reverse=True)
    vec_ranks: dict[int, tuple[int, float]] = {
        row_id: (rank, sim)
        for rank, (sim, row_id) in enumerate(vec_hits[:top_k], start=1)
    }

    cand_ids = set(fts_ranks.keys()) | set(vec_ranks.keys())
    if not cand_ids:
        return []

    fused: list[tuple[float, int, int, int, float, tuple]] = []
    for row_id in cand_ids:
        meta = meta_by_id[row_id]
        _id, path_key, batch_index, stamp, role, content, pair_role, pair_content = meta
        rank_fts, count = fts_ranks.get(row_id, (0, 0))
        rank_vec, sim = vec_ranks.get(row_id, (0, 0.0))
        rrf = (1.0 / (rrf_k + rank_fts) if rank_fts else 0.0) + (
            1.0 / (rrf_k + rank_vec) if rank_vec else 0.0
        )
        order = order_by_path.get(path_key, 0)
        score = max(
            0.0,
            rrf * 100.0 * recency_fn(stamp) * length_fn(content) - order * 0.25,
        )
        fused.append((score, -order, int(batch_index), count, sim, meta))

    fused.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    out: list[dict] = []
    for score, _neg_order, _batch, count, sim, meta in fused[:limit]:
        _id, path_key, _b, stamp, role, content, pair_role, pair_content = meta
        entry_out: dict = {
            "at": stamp,
            "role": role,
            "content": str(content or "")[:200],
            "score": score,
            "count": count,
            "source": Path(path_key).name,
        }
        if sim > 0.0:
            entry_out["semantic_sim"] = round(sim, 4)
        if pair_content:
            entry_out["pair_role"] = pair_role
            entry_out["pair_content"] = pair_content
        out.append(entry_out)
    return out
