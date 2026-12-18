r"""「她该想起来的时候，系统替她翻一次旧账」（2026-11-19 / 11-20）。

`agent\tools.py` 的 `search_memory` 是**她自己决定要不要用**的工具 —— 实测模型经常想不起来调，
提示词里写一条软约束也不管用（项目里已经反复踩过这个坑）。

这里在 app 侧补一层**确定性触发**：这一句里出现「上次 / 之前 / 还记得 / 我们说好…」这类线索，
而本会话**摘要里又没有**对应关键词时，服务端先跑一次检索，把结果挂进这一轮的内容里。
挂载点是现成的：`Conversation.recall_note()`（只在发给模型的内容里出现，
不写进聊天记录）。她只需要「读」，不需要「决定调不调工具」。

2026-11-20 参考 ST-BaiBai-Book 加了**查询改写**：字面命中搜不到「换个说法」的旧事
（说「那家店」搜不到「餐厅」）。改写只在**触发时**调一次小模型，产出 2~3 条检索词，
各搜一遍合并去重；失败就退回原来的单条关键词检索。

**按人格隔离**：只查 `conversation.key` 自己的归档与导入副本，`web:main` 绝不碰 `web:<人格名>`。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path

from agent_core import recall

logger = logging.getLogger("memory_recall")

# 什么话算「在问旧事」
CUES = (
    "上次", "上回", "之前", "以前", "那次", "那天", "还记得", "记不记得",
    "我们说好", "说好的", "答应过", "那个事", "后来呢",
)

# 这些词太泛，命中它们不算「聊到同一件事」
NOISE = {
    "今天", "明天", "昨天", "现在", "最近", "什么", "怎么", "多少", "一下",
    "这个", "那个", "然后", "我们", "你们", "他们", "时候",
    # 虚词片段：中文两字切词会把「老家在哪吗」切出「在哪」、「说的那家」切出「的那」，
    # 它们出现在几乎每句闲聊里，拿它们判断「摘要讲过这事」必然误判（2026-11-20 实测）
    "在哪", "的那", "说的", "说了", "跟你", "你说", "我要", "一个", "就是",
    "不是", "可以", "还有", "因为", "所以", "但是", "如果", "你还", "还记",
    "怎样", "怎么样", "的话",
}

# 问「具体细节」的句子：摘要只记得大意，细节（名字/数字/地点）几乎一定丢了 → 该去翻原文
DETAIL_WORDS = (
    "叫什么", "名字", "多少", "几号", "哪家", "哪里", "在哪", "是哪", "是谁",
    "什么人", "哪天", "几次", "多久", "第几", "地址",
)

# cue 词自己也不是话题词：「你还记得吗」里的"记得"只是提问用语，
# 不能拿它证明「摘要里已经讲过这件事」——2026-11-20 实测就是这样误跳过的
# （"我上次跟你说我去吃饭了你还记得吗" → 摘要命中"去吃/记得" 2 个 → 没检索）。
_CUE_GRAMS = {cue[i : i + 2] for cue in CUES for i in range(len(cue) - 1)}
NOISE |= _CUE_GRAMS

MAX_NOTE_ITEMS = 3
# 改写最多等这么久：够小模型回一句，又不至于把这一轮拖住
REWRITE_TIMEOUT = 8.0

# 这些词组成的检索词等于没检索（"上次聊天"会命中所有说过"上次"的楼层）
META_WORDS = ("聊天", "对话", "内容", "事情", "东西", "说说", "告诉", "那次", "那件事")

REWRITE_SYSTEM = """把用户这句话改写成 1~3 条**检索关键词**，用来在旧聊天记录里找相关往事。

要求：名词或短语（不要整句、不要标点、不要解释），覆盖这句话里最可能被记住的东西。
只输出 JSON 数组，例如：["餐厅","吃火锅"]"""


def wants_recall(text: str) -> bool:
    line = str(text or "")
    return any(cue in line for cue in CUES)


def _keywords(text: str) -> set[str]:
    """中文按两字切，英文/数字按整词，去掉泛词。"""
    clean = "".join(ch if (ch.isalnum()) else " " for ch in str(text or ""))
    words = {w.lower() for w in clean.split() if len(w) >= 3 and w.isascii()}
    chars = [ch for ch in clean if ch.strip() and not ch.isascii()]
    words |= {chars[i] + chars[i + 1] for i in range(len(chars) - 1)}
    return {w for w in words if w not in NOISE}


def _parse_queries(text: str) -> list[str]:
    raw = str(text or "").strip()
    if not raw:
        return []
    start, end = raw.find("["), raw.rfind("]")
    if start < 0 or end <= start:
        return []
    try:
        data = json.loads(raw[start : end + 1])
    except ValueError:
        return []
    if not isinstance(data, list):
        return []
    out = [str(item).strip() for item in data if isinstance(item, str)]
    return [item[:30] for item in out if len(item) >= 2][:3]


async def rewrite_queries(llm, text: str) -> list[str]:
    """把这句话改写成 2~3 条检索词。失败/没配模型 → 空列表（调用方退回原话）。"""
    if llm is None:
        return []
    try:
        raw = await asyncio.wait_for(
            llm.chat(
                [
                    {"role": "system", "content": REWRITE_SYSTEM},
                    {"role": "user", "content": str(text or "")[:500]},
                ],
                temperature=0.2,
                max_tokens=120,
            ),
            timeout=REWRITE_TIMEOUT,
        )
    except Exception as exc:  # noqa: BLE001 - 改写是增强项
        logger.info("查询改写失败（退回原话检索）：%s", exc)
        return []
    queries = _parse_queries(raw)
    if queries:
        logger.info("查询改写：%r → %s", str(text)[:24], queries)
    return queries


def _usable(query: str) -> bool:
    """这个检索词有没有实质内容（去掉 cue 词和"聊天/内容"这类空词后还剩东西）。"""
    rest = str(query or "")
    for word in CUES + META_WORDS:
        rest = rest.replace(word, "")
    return len(rest.strip()) >= 1


def _search(
    queries: list[str],
    *,
    key: str,
    session_dir: str | Path,
    imported_dir: str | Path,
    limit: int,
) -> list[dict]:
    """多条检索词各搜一遍，**轮转**取结果（每轮每个词一条），按内容去重。

    轮转而不是"先搜完第一条再搜第二条"：一个泛词（"上次聊天"）就能把 3 条名额
    全占满，真正具体的那个词反而排不进来（2026-11-20 实测）。
    """
    paths = recall.persona_paths(session_dir, key, imported_dir)
    buckets: list[list[dict]] = []
    for query in queries:
        if not _usable(query):
            continue
        # 整句话当检索词时（改写失败的回退路径）有一堆"跟你说/记得吗"这种泛片段，
        # 命中 1 个片段不算数，至少 2 个才收（2026-11-20 实测：那句话回了 3 条无关旧账）
        min_count = 2 if len(query) > 8 else 1
        try:
            hits = recall.search_paths(paths, query, limit=limit)
        except Exception:  # noqa: BLE001 - 翻旧账失败绝不能影响这一轮
            logger.debug("翻旧账失败", exc_info=True)
            continue
        buckets.append(
            [hit for hit in hits if int(hit.get("count") or hit.get("score") or 1) >= min_count]
        )

    seen: set[tuple[str, str]] = set()
    out: list[dict] = []
    for rank in range(limit):
        for hits in buckets:
            if rank >= len(hits):
                continue
            hit = hits[rank]
            sig = (str(hit.get("role") or ""), str(hit.get("content") or "")[:80])
            if sig in seen:
                continue
            seen.add(sig)
            out.append(hit)
            if len(out) >= limit:
                return out
    return out


def _format_item(item: dict) -> str:
    at = (item.get("at") or "")[:10]
    role = str(item.get("role") or "")
    content = str(item.get("content") or "")
    pair_content = str(item.get("pair_content") or "")
    if pair_content:
        if role == "user":
            return f"- {at} 对方：{content} → 你：{pair_content}"
        return f"- {at} 对方：{pair_content} → 你：{content}"
    who = "对方" if role == "user" else "你"
    return f"- {at} {who}：{content}"


def _format(
    results: list[dict],
    queries: list[str],
    digests: list[dict] | None = None,
    notes: list[dict] | None = None,
) -> str:
    blocks: list[str] = []
    if digests:
        lines = ["（那阵子的大意："]
        for item in digests:
            at = (item.get("at") or "")[:10]
            lines.append(f"- {at} {item.get('digest')}")
        lines.append("这是概括，细节可以照原文说；别把日期念出来）")
        blocks.append("\n".join(lines))
    if results:
        blocks.append(
            "\n".join(
                [f"（你想起过去提过这些（翻到 {len(results)} 条），可以自然地接："]
                + [_format_item(item) for item in results]
                + ["用你自己的语气说，别照念，别把日期念出来）"]
            )
        )
    if notes:
        lines = ["（你在记忆笔记里记过这些，可以自然地引用："]
        for item in notes:
            name = str(item.get("name") or "")
            section = str(item.get("section") or "")
            content = str(item.get("content") or "")
            label = f"{name} · {section}" if section and section != name else name
            lines.append(f"- [{label}] {content}")
        lines.append("用你自己的语气说，别照念原文格式）")
        blocks.append("\n".join(lines))
    return "\n".join(blocks)


def _search_notes(
    queries: list[str],
    *,
    notes_dir: Path,
    session_key: str,
    limit: int = 2,
    min_score: int = 2,
) -> list[dict]:
    try:
        from services import memory_notes

        return memory_notes.search_notes(
            queries,
            notes_dir=notes_dir,
            session_key=session_key,
            limit=limit,
            min_score=min_score,
        )
    except Exception:  # noqa: BLE001 - 笔记检索异常不能阻断对话
        logger.debug("记忆笔记检索失败", exc_info=True)
        return []


def prefetch(
    *,
    key: str,
    text: str,
    summary: str,
    session_dir: str | Path,
    imported_dir: str | Path,
    limit: int = MAX_NOTE_ITEMS,
) -> str:
    """同步版（纯关键词）：没有模型时的降级路径，也是老测试用的接口。"""
    if not wants_recall(text):
        return ""
    keywords = _keywords(text)
    if not keywords:
        return ""
    # 摘要里已经有两个以上关键词 → 她「记得大意」，不用翻原文。
    if summary and sum(1 for word in keywords if word in summary) >= 2:
        return ""
    results = _search(
        [text], key=key, session_dir=session_dir, imported_dir=imported_dir, limit=limit
    )
    if not results:
        return ""
    logger.info("翻旧账：%s 命中 %d 条（关键词 %s）", key, len(results), "、".join(sorted(keywords)[:4]))
    return _format(results, [text])


def _live_texts(conversation) -> set[str]:
    """当前活跃窗口里的内容；命中这些就不必再从归档里捞一遍（纯浪费）。"""
    try:
        return {str(turn.get("content") or "")[:80] for turn in conversation.live_turns}
    except Exception:  # noqa: BLE001
        return set()


def _entities(conversation) -> list[str]:
    """这个人格「认得」的专名：摘要锚点 + 关系槽位里的称呼（2026-11-27）。

    只用来判断「这句话是不是在说某件具体的旧事」，不做检索。
    """
    names: list[str] = []
    try:
        from agent_core.memory import extract_anchors

        names.extend(extract_anchors(getattr(conversation, "summary", "") or ""))
    except Exception:  # noqa: BLE001 - 观测用，出问题就当没有
        pass
    try:
        from services import memory_profile

        for item in memory_profile.items(conversation.key):
            if item["slot"] == "关系":
                names.extend(extract_anchors(item["text"]))
    except Exception:  # noqa: BLE001
        pass
    out: list[str] = []
    seen: set[str] = set()
    for name in names:
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(name)
    return out


def _match_entity(text: str, entities: list[str]) -> str:
    low = str(text or "").lower()
    for entity in entities:
        if entity.lower() in low:
            return entity
    return ""


_FILLER_FRAGMENTS = (
    "说的", "那家", "这家", "那个", "这个", "那回", "上次", "之前", "以前",
    "叫什么", "怎么样", "怎样", "到底", "请问", "跟你说", "你还", "的", "吗", "呢", "啊",
)


def _local_topic_queries(text: str) -> list[str]:
    """从原话剥掉暗号词和虚词后提炼可直接本地检索的话题词（避免错失直接关键词）。"""
    import re

    clean = str(text or "")
    for word in CUES + DETAIL_WORDS + META_WORDS + _FILLER_FRAGMENTS:
        clean = clean.replace(word, " ")
    chunks = [part.strip() for part in re.split(r"[\s，。！？、,.!?：:]+", clean) if part.strip()]
    out: list[str] = []
    for part in chunks:
        if len(part) >= 2 and _usable(part) and part not in out:
            out.append(part[:20])
    return out[:3]


def _build_recall_meta(
    results: list[dict], digests: list[dict], notes: list[dict]
) -> dict:
    return {
        "archive": len(results),
        "digests": len(digests),
        "notes": [str(item.get("name") or "") for item in notes if item.get("name")],
    }


def _structured_recall_items(results: list[dict]) -> list[dict]:
    """把本轮实际注入的往事结果收成过程栏可展示的紧凑清单。"""
    out: list[dict] = []
    for hit in (results or [])[:MAX_NOTE_ITEMS]:
        snippet = " ".join(str(hit.get("content") or "").split())
        if not snippet:
            continue
        out.append(
            {
                "source": "recall",
                "snippet": snippet[:160],
                "date": str(hit.get("at") or "")[:10],
                "origin": str(hit.get("role") or "archive"),
            }
        )
    return out


async def _kb_recall(
    conversation, text: str
) -> tuple[str, list[dict]]:
    """本轮自动命中当前人格已启用知识库时，返回注入片段 + 结构化清单。"""
    try:
        from services import kb_index

        scope = str(getattr(conversation, "key", "") or "")
        if not scope:
            return "", []
        queries = _local_topic_queries(text) or [str(text or "").strip()]
        query = " ".join(q for q in queries if q).strip()
        if not query:
            return "", []
        async_fn = getattr(kb_index, "search_kb_async", None)
        if callable(async_fn):
            hits = await async_fn(query, scope=scope, limit=2, settings=None)
        else:
            hits = kb_index.search_kb(query, scope=scope, limit=2)
    except Exception:  # noqa: BLE001 - 知识库异常绝不能影响对话
        logger.debug("知识库自动召回失败", exc_info=True)
        return "", []
    if not hits:
        return "", []
    items: list[dict] = []
    lines: list[str] = []
    for hit in hits[:2]:
        title = str(hit.get("rel_path") or hit.get("kb_name") or "知识库")
        snippet = " ".join(str(hit.get("content") or "").split())[:180]
        if not snippet:
            continue
        items.append(
            {
                "source": "kb",
                "title": title,
                "snippet": snippet,
                "kb": str(hit.get("kb_name") or hit.get("kb_id") or ""),
                "path": str(hit.get("rel_path") or ""),
            }
        )
        lines.append(f"- [{title}] {snippet}")
    if not items:
        return "", []
    note = "（你在本地知识库里翻到这些，可以自然引用并注明出处：\n" + "\n".join(lines) + "）"
    return note, items


async def prepare(
    conversation,
    text: str,
    *,
    session_dir: str | Path,
    imported_dir: str | Path,
    llm=None,
    notes_dir: str | Path | None = None,
    embedder=None,
) -> None:
    """准备本轮旧账/档案/知识库召回，并记录结构化命中清单（见 _recall_items）。"""
    conversation._recall_note = ""  # type: ignore[attr-defined]
    conversation._recall_meta = {}  # type: ignore[attr-defined]
    conversation._recall_items = []  # type: ignore[attr-defined]
    await _prepare_core(
        conversation,
        text,
        session_dir=session_dir,
        imported_dir=imported_dir,
        llm=llm,
        notes_dir=notes_dir,
        embedder=embedder,
    )
    kb_note, kb_items = await _kb_recall(conversation, text)
    if kb_items:
        existing = str(getattr(conversation, "_recall_note", "") or "")
        conversation._recall_note = "\n".join(  # type: ignore[attr-defined]
            part for part in (existing, kb_note) if part
        )
        current_items = list(getattr(conversation, "_recall_items", None) or [])
        conversation._recall_items = current_items + kb_items  # type: ignore[attr-defined]
        meta = getattr(conversation, "_recall_meta", None)
        if isinstance(meta, dict):
            meta["kb"] = len(kb_items)
        conversation._recall_meta = meta if isinstance(meta, dict) else {"kb": len(kb_items)}  # type: ignore[attr-defined]
    return [dict(item) for item in (getattr(conversation, "_recall_items", None) or []) if isinstance(item, dict)]


def recall_items(conversation) -> list[dict]:
    """读取本轮已采集的召回清单（只读副本）。"""
    return [dict(item) for item in (getattr(conversation, "_recall_items", None) or []) if isinstance(item, dict)]


async def _prepare_core(
    conversation,
    text: str,
    *,
    session_dir: str | Path,
    imported_dir: str | Path,
    llm=None,
    notes_dir: str | Path | None = None,
    embedder=None,
) -> None:
    """每轮开始前先把「要挂的旧账」算好，存到 `conversation._recall_note`。

    先走零延迟本地实体/直接关键词/记忆笔记快路径；命中即直接注入，未命中且带旧事暗号时
    才调小模型做同义查询改写。
    """
    conversation._recall_note = ""  # type: ignore[attr-defined]
    conversation._recall_meta = {}  # type: ignore[attr-defined]
    started = time.perf_counter()
    live = _live_texts(conversation)
    paths = recall.persona_paths(session_dir, conversation.key, imported_dir)
    resolved_notes = (
        Path(notes_dir)
        if notes_dir is not None
        else (Path(session_dir).parent / "notes")
    )

    if not wants_recall(text):
        entity = _match_entity(text, _entities(conversation))
        results: list[dict] = []
        digests: list[dict] = []
        if entity:
            results = _search(
                [entity],
                key=conversation.key,
                session_dir=session_dir,
                imported_dir=imported_dir,
                limit=2,
            )
            results = [item for item in results if str(item.get("content") or "")[:80] not in live]
            try:
                digests = recall.search_digests(paths, entity, limit=1)
            except Exception:  # noqa: BLE001
                logger.debug("实体批次摘要检索失败", exc_info=True)
        note_queries = ([entity] if entity else []) + (_local_topic_queries(text) or [text])
        note_hits = _search_notes(
            note_queries,
            notes_dir=resolved_notes,
            session_key=conversation.key,
            limit=2,
            min_score=2,
        )
        if not results and not digests and not note_hits:
            return
        conversation._recall_meta = _build_recall_meta(results, digests, note_hits)  # type: ignore[attr-defined]
        conversation._recall_items = _structured_recall_items(results)  # type: ignore[attr-defined]
        conversation._recall_note = _format(  # type: ignore[attr-defined]
            results, [entity] if entity else note_queries, digests, notes=note_hits
        )
        logger.info(
            "翻旧账(本地快路径)：%s 命中 %d 条原文 / %d 条摘要 / %d 条笔记（%.0fms）",
            conversation.key,
            len(results),
            len(digests),
            len(note_hits),
            (time.perf_counter() - started) * 1000,
        )
        return

    keywords = _keywords(text)
    if not keywords:
        logger.info("翻旧账：%s 跳过（这句话没有可用的关键词）", conversation.key)
        return
    known = sorted(word for word in keywords if word in conversation.summary)
    if (
        conversation.summary
        and len(known) >= 2
        and not any(word in text for word in DETAIL_WORDS)
    ):
        logger.info(
            "翻旧账：%s 跳过（摘要里已有：%s）", conversation.key, "、".join(known[:4])
        )
        return

    # 可选混合语义快路径（FTS5 + 云端 Embedding + RRF 融合；默认关闭，开启后优先处理跨词/抽象回忆）
    if embedder is not None:
        try:
            await recall.index_embeddings(paths, embedder, limit=64)
            query_vec = await embedder.embed_one(text)
        except Exception:  # noqa: BLE001 - 向量失败静默退回纯 FTS5
            query_vec = None
        if query_vec:
            hybrid_results = recall.search_paths(
                paths,
                text,
                limit=MAX_NOTE_ITEMS,
                query_vec=query_vec,
                embed_model=str(getattr(embedder, "model", "") or ""),
            )
            hybrid_results = [
                item
                for item in hybrid_results
                if str(item.get("content") or "")[:80] not in live
            ]
            local_queries = _local_topic_queries(text) or [text]
            hybrid_digests: list[dict] = []
            try:
                hybrid_digests = recall.search_digests(paths, " ".join(local_queries), limit=2)
            except Exception:  # noqa: BLE001
                logger.debug("混合批次摘要检索失败", exc_info=True)
            hybrid_notes = _search_notes(
                local_queries,
                notes_dir=resolved_notes,
                session_key=conversation.key,
                limit=2,
                min_score=2,
            )
            if hybrid_results or hybrid_digests or hybrid_notes:
                conversation._recall_meta = _build_recall_meta(  # type: ignore[attr-defined]
                    hybrid_results, hybrid_digests, hybrid_notes
                )
                conversation._recall_items = _structured_recall_items(hybrid_results)  # type: ignore[attr-defined]
                conversation._recall_note = _format(  # type: ignore[attr-defined]
                    hybrid_results, local_queries, hybrid_digests, notes=hybrid_notes
                )
                logger.info(
                    "翻旧账(混合语义 RRF)：%s 命中 %d 条原文 / %d 条摘要 / %d 条笔记（%.0fms）",
                    conversation.key,
                    len(hybrid_results),
                    len(hybrid_digests),
                    len(hybrid_notes),
                    (time.perf_counter() - started) * 1000,
                )
                return

    # 本地优先快路径：先用剥掉虚词的直接话题词检索，命中则免去一次小模型改写等待
    local_queries = _local_topic_queries(text)
    if local_queries:
        local_results = _search(
            local_queries,
            key=conversation.key,
            session_dir=session_dir,
            imported_dir=imported_dir,
            limit=MAX_NOTE_ITEMS,
        )
        local_results = [
            item for item in local_results if str(item.get("content") or "")[:80] not in live
        ]
        local_digests: list[dict] = []
        try:
            local_digests = recall.search_digests(paths, " ".join(local_queries), limit=2)
        except Exception:  # noqa: BLE001
            logger.debug("本地批次摘要检索失败", exc_info=True)
        local_notes = _search_notes(
            local_queries,
            notes_dir=resolved_notes,
            session_key=conversation.key,
            limit=2,
            min_score=2,
        )
        if local_results or local_digests or local_notes:
            conversation._recall_meta = _build_recall_meta(  # type: ignore[attr-defined]
                local_results, local_digests, local_notes
            )
            conversation._recall_items = _structured_recall_items(local_results)  # type: ignore[attr-defined]
            conversation._recall_note = _format(  # type: ignore[attr-defined]
                local_results, local_queries, local_digests, notes=local_notes
            )
            logger.info(
                "翻旧账(本地快路径)：%s 命中 %d 条原文 / %d 条摘要 / %d 条笔记（词 %s，%.0fms）",
                conversation.key,
                len(local_results),
                len(local_digests),
                len(local_notes),
                "、".join(local_queries[:3]),
                (time.perf_counter() - started) * 1000,
            )
            return

    queries = await rewrite_queries(llm, text)
    if not queries:
        if len(str(text)) > 12:
            logger.info(
                "翻旧账：%s 跳过（改写没成功，整句检索会带回无关旧账）", conversation.key
            )
            return
        queries = [text]
    results = _search(
        queries,
        key=conversation.key,
        session_dir=session_dir,
        imported_dir=imported_dir,
        limit=MAX_NOTE_ITEMS,
    )
    digests = []
    try:
        digests = recall.search_digests(paths, " ".join([text, *queries]), limit=2)
    except Exception:  # noqa: BLE001 - 批次摘要失败不影响原文检索
        logger.debug("批次摘要检索失败", exc_info=True)
    note_hits = _search_notes(
        queries,
        notes_dir=resolved_notes,
        session_key=conversation.key,
        limit=2,
        min_score=2,
    )

    results = [item for item in results if str(item.get("content") or "")[:80] not in live]
    if not results and not digests and not note_hits:
        logger.info(
            "翻旧账：%s 没找到（检索词 %s）",
            conversation.key,
            "、".join(q[:12] for q in queries[:3]),
        )
        return
    conversation._recall_meta = _build_recall_meta(results, digests, note_hits)  # type: ignore[attr-defined]
    conversation._recall_items = _structured_recall_items(results)  # type: ignore[attr-defined]
    conversation._recall_note = _format(  # type: ignore[attr-defined]
        results, queries, digests, notes=note_hits
    )
    logger.info(
        "翻旧账：%s 命中 %d 条原文 / %d 条批次摘要 / %d 条笔记（检索词 %s，%.0fms）",
        conversation.key,
        len(results),
        len(digests),
        len(note_hits),
        "、".join(q[:12] for q in queries[:3]),
        (time.perf_counter() - started) * 1000,
    )


def install(
    conversation,
    *,
    session_dir: str | Path,
    imported_dir: str | Path,
) -> None:
    """给这个会话装上「该翻就翻」的钩子（只装一次，实例属性遮蔽类方法）。

    挂 `recall_note` 是因为它正好在 `agent\agent.py` 拼 content 的那一段里被调用，
    而且它本来就只影响「这一轮发给模型的内容」，不写进聊天记录。
    （2026-12-01：原来的 `facts_note` 随资料本一起下线，钩子改名为 `recall_note`。）

    2026-11-20：长期档案也改从这里注入（按当前这句话挑几条，见
    `memory_profile.render_for`）——不再整份塞进系统提示，既省 token，也让系统提示
    保持稳定（前缀缓存才命中）。
    """
    if getattr(conversation, "_recall_patched", False):
        return
    original = conversation.recall_note

    def patched_recall_note(text: str) -> str:
        try:
            base = original(text)
        except Exception:  # noqa: BLE001
            base = ""
        extra = ""
        try:
            extra = str(getattr(conversation, "_recall_note", "") or "")
        except Exception:  # noqa: BLE001
            extra = ""
        profile = ""
        profile_items: list[dict] = []
        try:
            from services import memory_profile

            profile, profile_items = memory_profile.render_for_with_items(conversation.key, text)
        except Exception:  # noqa: BLE001 - 档案出问题绝不能影响对话
            profile = ""
        existing_items = [
            it
            for it in list(getattr(conversation, "_recall_items", None) or [])
            if isinstance(it, dict) and it.get("source") != "profile"
        ]
        conversation._recall_items = existing_items + profile_items  # type: ignore[attr-defined]
        meta = getattr(conversation, "_recall_meta", None)
        if isinstance(meta, dict):
            meta["profile"] = len(profile_items)
            conversation._recall_meta = meta  # type: ignore[attr-defined]
        parts = [part for part in (base, extra, profile) if part]
        return "\n".join(parts)

    conversation.recall_note = patched_recall_note  # type: ignore[method-assign]
    conversation._recall_patched = True  # type: ignore[attr-defined]
