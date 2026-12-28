r"""事实档案：按**人格**存的稳定事实（关系 / 偏好 / 约定 / 进行中）。

和「摘要」的分工：

- 摘要（≤1200 字，每 20 条融合重写一次）负责时间线与氛围，会被后来的琐事挤掉；
- 档案负责**不该变的东西**：怎么称呼、喜欢/讨厌什么、约定了什么、正在做什么。
  它不参与压缩、不会被重写覆盖，每轮拼进系统提示时出现（有字数上限）。

存储：`data\memory\profiles\<safe key>.json`，**一个人格一份**（`web:main` 与 `web:<人格名>`
互不可见，2026-11-19 用户确认这两个是不同人格）。

写入时机：`TurnSummaryMemory` 每压一次摘要，顺手从这批对话里抽 3~6 条（同一个副 API 客户端，
多一次很小的调用）。抽取失败绝不影响摘要与聊天。
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from paths import MEMORY_DIR

logger = logging.getLogger("memory_profile")

PROFILE_DIR = MEMORY_DIR / "profiles"

# 仅自动消息这一轮的提示词去重。普通对话、档案面板以及其他人格仍能读到原文。
_covered_promises = ContextVar("covered_promises", default=None)


# 槽位固定，渲染顺序也按这个来
SLOTS = ("关系", "偏好", "约定", "进行中")
# 事实的操作（2026-11-27）：add 新增 / update 覆盖某条 / delete 删掉某条
OPS = ("add", "update", "delete")

# 「进行中 / 约定」是会过期的东西（2026-11-27）：
# 太久没被再提到的自动标 `retired` —— 不再注入提示词，但保留在档案和面板里，
# 用户能看见、能手动取消。用「天」不用「批次」：批次跟时间不成比例
# （闲三个月可能一批没增，狂聊一周能攒十几批）。
TTL_DAYS = {"进行中": 30.0, "约定": 45.0}
PER_SLOT_MAX = 4
TOTAL_MAX = 14
RENDER_MAX_CHARS = 550
ITEM_TEXT_MAX = 60

# 短期临时事实（不改数据结构，只在渲染/过期时按文本线索取更短 TTL）
EPHEMERAL_DAILY_CUES = (
    "今天", "今晚", "刚才", "刚刚", "马上", "待会", "明天", "明早", "后天",
)
EPHEMERAL_WEEKLY_CUES = (
    "这周", "本周", "这两天", "这几天", "本周末", "周末",
)


def _ephemeral_ttl_days(slot: str, text: str) -> float | None:
    """识别临时近况的短期 TTL：当日线索 3 天 / 本周线索 7 天。

    只作用于「进行中 / 约定」，不改关系 / 偏好等长期稳定事实。
    """
    if str(slot or "") not in TTL_DAYS:
        return None
    body = str(text or "")
    if any(cue in body for cue in EPHEMERAL_DAILY_CUES):
        return 3.0
    if any(cue in body for cue in EPHEMERAL_WEEKLY_CUES):
        return 7.0
    return None


def recency_weight(slot: str, text: str, age_days: float) -> float:
    """未退休前的连续时间衰减权重（关系 / 偏好稳定不衰减）。"""
    if str(slot or "") in ("关系", "偏好"):
        return 1.0
    ttl = _ephemeral_ttl_days(slot, text) or TTL_DAYS.get(str(slot or ""))
    if not ttl or ttl <= 0:
        return 1.0
    try:
        age = max(0.0, float(age_days))
    except (TypeError, ValueError):
        age = 0.0
    half_life = ttl * 0.4  # 半衰参考点：保留给调用方/日志阅读
    _ = half_life
    return max(0.35, 1.0 - 0.65 * (age / float(ttl)))

# 领域同义词簇：弥补纯二字切片召回盲区（如「今晚吃什么」命中「对海鲜过敏」）
TOPIC_CLUSTERS: tuple[tuple[str, ...], ...] = (
    ("吃", "喝", "餐", "饭", "菜", "火锅", "烤肉", "自助", "拉面", "海鲜", "辣", "甜", "咖啡", "奶茶", "过敏", "忌口", "胃", "饿"),
    ("睡", "熬夜", "失眠", "早起", "晚安", "午休", "作息", "困"),
    ("生病", "感冒", "发烧", "头疼", "胃痛", "泡脚", "怕冷", "怕热", "身体", "医院", "吃药"),
    ("论文", "考试", "作业", "复习", "上课", "毕业", "实验", "答辩", "学校"),
    ("加班", "工作", "项目", "需求", "上线", "部署", "开会", "老板", "代码", "重构"),
    ("旅游", "旅行", "电影", "出门", "机票", "酒店", "周末", "门票", "演唱会"),
)


def _topic_overlap(ctx: str, fact_text: str) -> int:
    low_ctx = str(ctx or "").lower()
    low_fact = str(fact_text or "").lower()
    if not low_ctx or not low_fact:
        return 0
    hits = 0
    for cluster in TOPIC_CLUSTERS:
        if any(kw in low_ctx for kw in cluster) and any(kw in low_fact for kw in cluster):
            hits += 1
    return hits


QUICK_EXTRACT_CUES: tuple[str, ...] = (
    "记住", "记一下", "别忘了", "别忘", "不要忘", "帮我记",
    "以后叫我", "别叫我", "叫我", "我叫", "我的名字",
    "我喜欢", "我爱吃", "我最喜欢", "我不吃", "我讨厌", "我不喝",
    "过敏", "忌口", "不吃辣", "怕冷", "怕热",
    "下周要", "下个月要", "明天要", "这周要",
    "我生日", "我的生日", "我在准备", "我在做",
)
_PROMISE_QUICK_CUES: tuple[str, ...] = ("说好了", "约好了")
_CROSS_DAY_CUES: tuple[str, ...] = (
    "周末", "周六", "周日", "周一", "周二", "周三", "周四", "周五", "星期",
    "下周", "下个月", "明天", "后天", "以后", "下次", "生日", "出分",
    "毕业", "过年", "明年", "寒假", "暑假", "月底", "月初",
)
_RECALL_QUESTION_CUES: tuple[str, ...] = (
    "还记得", "记不记得", "记得吗", "忘了吗", "忘了没",
)


def wants_quick_extract(text: str) -> bool:
    """判断用户这句话是否带着需要立刻写进长期档案的明确线索。"""
    line = str(text or "").strip()
    if len(line) < 4 or line.startswith("（事件·"):
        return False
    if any(cue in line for cue in _RECALL_QUESTION_CUES):
        return False
    if any(cue in line for cue in QUICK_EXTRACT_CUES):
        return True
    return any(cue in line for cue in _PROMISE_QUICK_CUES) and any(
        cue in line for cue in _CROSS_DAY_CUES
    )

# 当前人格：chat_web 切会话时更新，`build_agent` 里的 ProfilePersona 每轮读它
_ACTIVE_KEY = "web:main"


def set_active_key(key: str) -> None:
    global _ACTIVE_KEY
    _ACTIVE_KEY = str(key or "") or "web:main"


def active_key() -> str:
    return _ACTIVE_KEY


def _safe(key: str) -> str:
    return str(key or "").replace(":", "_").replace("/", "_").replace("\\", "_")


def _path(key: str) -> Path:
    return PROFILE_DIR / f"{_safe(key)}.json"


def _read(key: str) -> dict:
    path = _path(key)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"key": key, "updated_at": 0.0, "items": []}
    if not isinstance(data, dict):
        return {"key": key, "updated_at": 0.0, "items": []}
    items = [item for item in (data.get("items") or []) if _valid(item)]
    return {"key": key, "updated_at": float(data.get("updated_at") or 0), "items": items}


def _valid(item) -> bool:
    return (
        isinstance(item, dict)
        and str(item.get("slot") or "") in SLOTS
        and isinstance(item.get("text"), str)
        and bool(item["text"].strip())
    )


def _norm(text: str) -> str:
    return "".join(ch for ch in str(text or "").lower() if ch.isalnum())


def _grams(text: str) -> set[str]:
    clean = _norm(text)
    return {clean[i : i + 2] for i in range(max(0, len(clean) - 1))}


def _similar(a: str, b: str) -> bool:
    """同一件事换个说法算重复。

    用**包含系数**而不是 Jaccard：中文事实往往是一句短句 + 若干补充
    （"怕冷" ⊂ "怕冷，喜欢用热水泡脚"），Jaccard 会把它们判成两件事，
    于是越攒越多，最后把档案挤满。
    """
    ga, gb = _grams(a), _grams(b)
    if not ga or not gb:
        return _norm(a) == _norm(b)
    return len(ga & gb) / min(len(ga), len(gb)) >= 0.75


def items(key: str) -> list[dict]:
    return _read(key)["items"]


def _cap(items_list: list[dict]) -> list[dict]:
    """每槽最多 PER_SLOT_MAX 条、总数最多 TOTAL_MAX 条；`pinned` 优先保留。"""
    kept: list[dict] = []
    for slot in SLOTS:
        group = [it for it in items_list if it["slot"] == slot]
        pinned = [it for it in group if it.get("pinned")]
        rest = sorted(
            [it for it in group if not it.get("pinned")],
            key=lambda it: float(it.get("at") or 0),
            reverse=True,
        )
        kept.extend(pinned + rest[: max(0, PER_SLOT_MAX - len(pinned))])
    return sorted(kept, key=lambda it: float(it.get("at") or 0), reverse=True)[:TOTAL_MAX]


def save(key: str, items_list: list[dict]) -> dict:
    """整份写回（原子替换）。`pinned` 的条目永远不会被自动替换掉。

    面板保存也走这里，所以**上限在这里统一执行**：调用方给多少条都不会撑爆档案。
    `seen_at` / `retired`（TTL 状态）不在面板表单里，所以按「同槽位 + 同文本」
    从旧档案继承——否则用户在面板里点一次保存，所有过期标记就全没了。
    """
    previous = {(it["slot"], _norm(it["text"])): it for it in _read(key)["items"]}
    now = time.time()
    rows: list[dict] = []
    for item in items_list:
        if not _valid(item):
            continue
        text = str(item["text"]).strip()[:ITEM_TEXT_MAX]
        prev = previous.get((str(item["slot"]), _norm(text)))
        seen_at = item.get("seen_at")
        retired = item.get("retired")
        if prev is not None:
            if seen_at is None:
                seen_at = prev.get("seen_at")
            if retired is None:
                retired = prev.get("retired")
        rows.append(
            {
                "slot": str(item["slot"]),
                "text": text,
                "at": float(item.get("at") or now),
                "pinned": bool(item.get("pinned")),
                "seen_at": float(seen_at or 0),
                "retired": bool(retired),
            }
        )
    payload = {"key": key, "updated_at": now, "items": _cap(rows)}
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    path = _path(key)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return payload


def remove_item(key: str, text: str, slot: str = "") -> bool:
    """按正文移除一条未钉住的长期事实（给前端「已记住 · 撤销」使用）。"""
    want = _norm(text)
    if not want:
        return False
    rows = _read(key)["items"]
    want_slot = str(slot or "").strip()
    for idx, item in enumerate(rows):
        if item.get("pinned"):
            continue
        if want_slot and item.get("slot") != want_slot:
            continue
        if _norm(item.get("text")) == want:
            removed = rows.pop(idx)
            save(key, rows)
            logger.info("事实档案撤销：%s｜%s", removed.get("text"), key)
            return True
    return False


def _find_exact_item(items: list[dict], text: str, slot: str = "") -> tuple[int, dict] | tuple[None, None]:
    """按规范化正文精确匹配（可选限定槽位），给「忘掉」端点使用。"""
    want = _norm(text)
    if not want:
        return None, None
    want_slot = str(slot or "").strip()
    for idx, item in enumerate(items):
        if want_slot and item.get("slot") != want_slot:
            continue
        if _norm(item.get("text") or "") == want:
            return idx, item
    return None, None


# 刚删除/归档的条目快照：供前端即时「撤销」恢复（按人格隔离，不跨会话）。
_TOMBSTONES: dict[tuple[str, str, str], dict] = {}


def forget_item(
    key: str,
    text: str,
    slot: str = "",
    *,
    action: str = "delete",
    undo: bool = False,
) -> dict:
    """忘掉档案里一条精确匹配的事实，或撤销刚忘掉的那一条。

    action="delete"（默认）移除条目；action="retire" 仅标 retired 归档。
    返回 {"removed": bool}；undo 时返回 {"restored": bool}。
    """
    target = str(key or "")
    act = str(action or "delete").strip().lower()
    if act not in ("delete", "retire"):
        act = "delete"
    want = _norm(text)
    if not want:
        return {"removed": False, "restored": False}
    rows = _read(target)["items"]
    if undo:
        tomb = _TOMBSTONES.pop((target, str(slot or "").strip(), want), None)
        if tomb is None:
            for k in list(_TOMBSTONES):
                if k[0] == target and k[2] == want:
                    tomb = _TOMBSTONES.pop(k)
                    break
        if tomb is None:
            return {"removed": False, "restored": False}
        if not any(
            _norm(it.get("text") or "") == want and it.get("slot") == tomb.get("slot")
            for it in rows
        ):
            restored = dict(tomb)
            restored["retired"] = False
            rows.append(restored)
            save(target, rows)
        logger.info("事实档案恢复：%s｜%s", tomb.get("text"), target)
        return {"removed": False, "restored": True}

    idx, hit = _find_exact_item(rows, text, slot)
    if hit is None or idx is None:
        return {"removed": False, "restored": False}
    snapshot = dict(hit)
    tomb_slot = str(snapshot.get("slot") or slot or "")
    if act == "retire":
        if hit.get("retired"):
            return {"removed": False, "restored": False}
        hit["retired"] = True
        save(target, rows)
    else:
        rows.pop(idx)
        save(target, rows)
    _TOMBSTONES[(target, tomb_slot, want)] = snapshot
    logger.info(
        "事实档案忘掉（%s）：%s｜%s",
        act,
        snapshot.get("text"),
        target,
    )
    return {"removed": True, "restored": False}


def restore_item(key: str, text: str, slot: str = "") -> bool:
    """恢复刚忘掉（删除/归档）的条目；没有快照时返回 False。"""
    return bool(forget_item(key, text, slot, undo=True).get("restored"))


def retire_item(key: str, text: str, slot: str = "") -> bool:
    """把精确匹配的条目归档为已过期（不物理删除）。"""
    return bool(forget_item(key, text, slot, action="retire").get("removed"))


def _find_target(items: list[dict], slot: str, target: str) -> dict | None:
    """在档案里找模型说的「那一条」：完全同 > 互相包含 > 二字片包含系数 ≥0.6。"""
    want = _norm(target)
    if not want:
        return None
    best: dict | None = None
    best_score = 0.0
    for item in items:
        if item.get("slot") != slot:
            continue
        text = str(item.get("text") or "")
        have = _norm(text)
        if not have:
            continue
        if have == want:
            return item
        ga, gb = _grams(text), _grams(target)
        score = len(ga & gb) / max(1, min(len(ga), len(gb)))
        if want in have or have in want:
            score = max(score, 0.9)
        if score > best_score:
            best, best_score = item, score
    return best if best_score >= 0.6 else None


def merge(key: str, new_items: list[dict]) -> list[str]:
    """把抽出来的事实并进档案：同槽位相似就覆盖，超量按时间淘汰。

    2026-11-27 起认 `op`：
    - `add`（默认）：和以前一样，相似（包含系数 ≥0.75）就覆盖，否则新增；
    - `update`：先按 `target` 找到那条再替换；找不到就当新增（模型常把 update 当 add 用）；
    - `delete`：按 `target` 找到就删；找不到、或已 `pinned` 就跳过（**钉住的不许删**）。
    返回真正发生变化的文本（删除写成「删除：原文」）。
    """
    current = _read(key)["items"]
    touched: list[str] = []
    now = time.time()
    for raw in new_items:
        if not isinstance(raw, dict):
            continue
        slot = str(raw.get("slot") or "")
        if slot not in SLOTS:
            continue
        op = str(raw.get("op") or "add").strip().lower()
        if op not in OPS:
            op = "add"
        text = " ".join(str(raw.get("text") or "").split())[:ITEM_TEXT_MAX]
        target = " ".join(str(raw.get("target") or "").split())[:ITEM_TEXT_MAX]

        if op == "delete":
            hit = _find_target(current, slot, target or text)
            if hit is None or hit.get("pinned"):
                logger.info("事实删除跳过（找不到目标或已钉住）：%s", target or text)
                continue
            current.remove(hit)
            touched.append(f"删除：{hit['text']}")
            continue

        if len(text) < 2:
            continue
        if op == "update":
            hit = _find_target(current, slot, target)
            if hit is not None and not hit.get("pinned"):
                hit["text"], hit["at"] = text, now
                touched.append(text)
                continue
            # 找不到目标 / 已钉住：落到下面的新增逻辑

        same_slot = [it for it in current if it["slot"] == slot]
        hit = next((it for it in same_slot if _similar(it["text"], text)), None)
        if hit is not None:
            if hit.get("pinned") or _norm(hit["text"]) == _norm(text):
                continue  # 已钉住 / 一字不差：不动
            hit["text"], hit["at"] = text, now
            touched.append(text)
            continue
        current.append({"slot": slot, "text": text, "at": now, "pinned": False})
        touched.append(text)

    # 每个槽位只留最近的 PER_SLOT_MAX 条（pinned 优先保留），总量再截一次
    kept: list[dict] = []
    for slot in SLOTS:
        group = [it for it in current if it["slot"] == slot]
        pinned = [it for it in group if it.get("pinned")]
        rest = sorted(
            [it for it in group if not it.get("pinned")],
            key=lambda it: float(it.get("at") or 0),
            reverse=True,
        )
        kept.extend(pinned + rest[: max(0, PER_SLOT_MAX - len(pinned))])
    kept = sorted(kept, key=lambda it: float(it.get("at") or 0), reverse=True)[:TOTAL_MAX]
    if touched:
        save(key, kept)
    return touched


def refresh_seen(key: str, text: str, *, now: float | None = None) -> list[str]:
    """这批对话里**又提到**的「进行中 / 约定」→ 刷新 seen_at（说明这事还没过去）。

    判据和检索一致：二字片交集 ≥2 就算提到（一条太容易撞，比如「前端」）。
    """
    blob = str(text or "")
    if not blob:
        return []
    rows = _read(key)["items"]
    if not rows:
        return []
    grams = _grams(blob)
    current = time.time() if now is None else float(now)
    touched: list[str] = []
    for item in rows:
        if item["slot"] not in TTL_DAYS or item.get("retired"):
            continue
        if len(_grams(item["text"]) & grams) >= 2:
            item["seen_at"] = current
            touched.append(item["text"])
    if touched:
        save(key, rows)
    return touched


def retire_stale(key: str, *, now: float | None = None) -> list[str]:
    """太久没再提到的「进行中 / 约定」→ 标 `retired`（不删，只是不再注入）。

    `pinned` 永不淘汰；已经 retired 的跳过（不会重复打日志）。
    """
    rows = _read(key)["items"]
    current = time.time() if now is None else float(now)
    retired: list[str] = []
    for item in rows:
        if item.get("pinned") or item.get("retired"):
            continue
        ttl = _ephemeral_ttl_days(item["slot"], item.get("text") or "") or TTL_DAYS.get(item["slot"])
        if ttl is None:
            continue
        last = float(item.get("seen_at") or item.get("at") or 0)
        if last <= 0:
            continue
        if current - last > ttl * 86400:
            item["retired"] = True
            retired.append(item["text"])
    if retired:
        save(key, rows)
        logger.info(
            "事实过期（短期/长期 TTL）：%s",
            "、".join(retired[:3]),
        )
    return retired


def _render_items(rows: list[dict], limit: int, now: float | None = None) -> str:
    if not rows:
        return ""
    current = time.time() if now is None else float(now)
    lines: list[str] = []
    for slot in SLOTS:
        group = sorted(
            [it for it in rows if it["slot"] == slot],
            key=lambda it: (
                bool(it.get("pinned")),
                recency_weight(
                    slot,
                    it.get("text") or "",
                    max(0.0, (current - float(it.get("at") or current)) / 86400.0),
                ),
                float(it.get("at") or 0),
            ),
            reverse=True,
        )
        if not group:
            continue
        lines.append(
            f"· {slot}："
            + "；".join(
                it["text"] + ("（已过期）" if it.get("retired") else "") for it in group
            )
        )
    if not lines:
        return ""
    body = "\n".join(lines)
    if len(body) > limit:
        body = body[: limit - 1] + "…"
    return (
        "【关于对方，你记得的（长期档案）】\n"
        f"{body}\n"
        "（这是长期印象，不用刻意提起；和对方刚说的情况冲突时，以刚说的为准）"
    )


def render(key: str, limit: int = RENDER_MAX_CHARS) -> str:
    """整份渲染（面板、调试用）。"""
    return _render_items(_read(key)["items"], limit)


@contextmanager
def exclude_promises(key, covered):
    token = _covered_promises.set((key, covered) if covered else None)
    try:
        yield
    finally:
        _covered_promises.reset(token)


def render_for_with_items(
    key: str,
    ctx: str = "",
    limit: int = RENDER_MAX_CHARS,
    max_items: int = TOTAL_MAX,
    *,
    now: float | None = None,
) -> tuple[str, list[dict]]:
    """小而精注入，同时返回本轮实际选中的档案条目（供过程栏透明展示）。"""
    context = ctx
    rows = [it for it in _read(key)["items"] if not it.get("retired")]
    excluded = _covered_promises.get()
    if excluded and excluded[0] == key:
        rows = [it for it in rows if it["slot"] not in ("约定", "进行中") or not excluded[1](it)]
    if not rows:
        return "", []
    current = time.time() if now is None else float(now)
    cap = max(1, int(max_items or TOTAL_MAX))

    def _age(item: dict) -> float:
        at = float(item.get("at") or 0.0)
        return max(0.0, (current - at) / 86400.0) if at > 0 else 0.0

    def _weight(item: dict) -> float:
        return recency_weight(item.get("slot") or "", item.get("text") or "", _age(item))

    pinned = [it for it in rows if it.get("pinned")]
    rest = [it for it in rows if not it.get("pinned")]

    ctx = str(context or "")
    scored: list[tuple[float, float, dict]] = []
    relevant_ids: set[int] = set()
    if ctx and rest:
        wanted = _grams(ctx)
        for item in rest:
            bi = len(wanted & _grams(item["text"]))
            topic = _topic_overlap(ctx, item["text"])
            base_score = bi * 2 + topic
            if base_score >= 1:
                score = base_score * _weight(item)
                scored.append((score, _weight(item), item))
        scored.sort(key=lambda triple: (triple[0], triple[1], float(triple[2].get("at") or 0)), reverse=True)
        relevant_ids = {id(item) for _s, _w, item in scored}

    relevant = [item for _score, _weight_v, item in scored]
    identity = sorted(
        [it for it in rest if it["slot"] == "关系" and id(it) not in relevant_ids],
        key=lambda it: float(it.get("at") or 0),
        reverse=True,
    )
    others = sorted(
        [it for it in rest if it["slot"] != "关系" and id(it) not in relevant_ids],
        key=lambda it: (_weight(it), float(it.get("at") or 0)),
        reverse=True,
    )

    if len(rows) <= cap:
        picked = pinned + relevant + identity + others
    elif len(pinned) < cap:
        picked = (pinned + relevant + identity + others)[:cap]
    else:
        context_quota = min(2, len(relevant), max(1, cap // 3))
        picked = pinned[:cap] + relevant[:context_quota]
    text = _render_items(picked, limit, now=current)
    items: list[dict] = []
    for item in picked:
        slot = str(item.get("slot") or "")
        text_value = str(item.get("text") or "")
        ttl = _ephemeral_ttl_days(slot, text_value)
        items.append(
            {
                "source": "profile",
                "key": str(key),
                "slot": slot,
                "text": text_value,
                "age_days": round(_age(item), 1),
                "ephemeral": bool(ttl),
            }
        )
    return text, items


def render_for(
    key: str,
    context: str = "",
    *,
    limit: int = RENDER_MAX_CHARS,
    max_items: int = TOTAL_MAX,
) -> str:
    """小巧注入文本（兼容旧调用；拆分见 render_for_with_items）。"""
    return render_for_with_items(key, context, limit, max_items)[0]


# —— 从对话里抽取 ——

EXTRACT_SYSTEM = """你负责从一段对话里抽出**跨周仍成立的慢变量事实**，供角色长期记住。

以下结尾的 JSON 只是格式，禁止把占位内容当作事实；只写本轮对话里真的出现的。

只抽这四类，slot 只能是这四个词之一：
- 关系：对方是谁（身份/家人/朋友/宠物）、对方怎么称呼她、她怎么称呼对方。
  称呼**只在对话里真的出现过、且双方叫法不同时**才写；拿不准就不写这条。
  反面例子（绝对不要写）："对方称呼她 master，她叫对方 master" —— 把双方写成同一个称呼是错的，
  而且"master"是对方自称，不是她的名字。
- 偏好：对方长期稳定的口味、习惯、作息、雷点。
  绝不把角色自己的害羞、脸红、嘴硬、嗔怪等性格反应写进偏好。
  单次对某一杯饮品或某一顿饭的偶发评价（如"刚才那杯好苦"）不算长期偏好。
- 约定：双方明确答应的跨天或未来节点长期安排。
  今晚、晚市、等会儿、待会、马上、这次住哪等当场或下一个场景要做的事一律留给摘要，绝不进约定。
- 进行中：跨多天的长期计划或未完大事。
  此刻正在去哪、在吃什么、住几间房、今天一整天干嘛等瞬时画面全部交给摘要，绝不进档案。

判断标准：**一周之后仍然成立**才写进来；没有明确变化就返回 []。
必须是对方本轮新透露的事实才写进来，不要重复抽取她自己回忆或复述出来的旧事。
每条一句话、不超过 30 字、第三人称、**必须写清主语**（对方/两人），不要写无主语的句子。
每次最多抽 1~3 条最稳定的；实在没有可记的就返回 []。

只输出 JSON 数组，不要解释、不要代码块：
[{"slot": "偏好", "text": "……"}]

如果新对话**推翻了**已有档案里的某条（例如"现在不爱喝可乐了"），写成更新，
`target` 抄已有条目里那一句原话：
[{"op": "update", "slot": "偏好", "target": "爱喝可乐", "text": "对方不爱喝可乐了"}]
如果某条**明确不再成立**（做完了、取消了），写成删除：
[{"op": "delete", "slot": "进行中", "target": "周末重构前端"}]

合并规则：
- 同一件事换个说法**不算新事实**：先在「已有档案」里找意思相同的条目，
  能合并就用 update（target 抄旧条目原话），不要并排再记一条。
- 新对话表明某条**已经完成、或已经被更近的安排取代**时，对旧条目输出 delete，
  再按需要写新的一条；不要留下互相矛盾或明显过时的旧条目。"""


CONSOLIDATE_SYSTEM = """你在整表维护一份小而精的长期记忆档案（四类：关系 / 偏好 / 约定 / 进行中）。

输入是一批非钉住条目，里面可能有同义重复、互相矛盾的旧新约定、瞬时场景画面或角色自身反应。
请把它整理成干净精简的列表：
- 同一件事的不同说法合成一条（保留信息最全的那句，不超过 30 字，第三人称，写清主语）；
- 互相矛盾的条目（例如住单人房与同住一间房）只保留最新的一条，删掉被推翻的旧条；
- 已经完成、过时的约定，以及此刻正在去哪/吃什么/今天一整天干嘛等瞬时动作，直接删掉；
- 描写角色自己脸红/嘴硬/害羞等性格反应的条目，直接删掉（只留关于对方或两人的事实）；
- 「关系 / 偏好」里真正稳定的长期事实保留；
- 不要发明新事实，条数不要比输入多。

只输出 JSON 数组，元素形如 {"slot": "约定", "text": "…"}；全部可以删就输出 []。"""


# 每个会话最近一次「档案整理」的时间（内存里就够：重启后最多多整理一次）
_LAST_CONSOLIDATE: dict[str, float] = {}


def _bad_relationship(item: dict, *, bot_name: str = "", owner_name: str = "") -> bool:
    """「关系」里最常见的两种错，都要在写进档案之前拦住：

    1. 把双方写成同一个称呼：「对方称呼她 master，她叫对方 master」——
       **同一段 ASCII 词出现两次**就是信号（2026-11-19 实测踩过）。
    2. 把**对方的自称**当成她的名字：「对方称呼她为 master」——
       master 是对方自称，她叫 <她的名字> / veyra。这里认「称呼她 <ASCII 名>」，
       只要这个名字不是她自己的名字（或正好是对方的名字），就是错的。

    错的关系比没有关系更糟：她会照着错的称呼讲话。
    """
    if str(item.get("slot") or "") != "关系":
        return False
    text = str(item.get("text") or "")
    words = [w.lower() for w in re.findall(r"[A-Za-z]{3,}", text)]
    if len(words) != len(set(words)):
        return True

    zh_sym = re.search(
        r"对方(?:称呼|叫|喊)她(?:为|是|作)?([^\s，,。]{1,8}).*?她(?:称呼|叫|喊)对方(?:为|是|作)?([^\s，,。]{1,8})",
        text,
    )
    if zh_sym and zh_sym.group(1).strip() == zh_sym.group(2).strip():
        return True

    called = re.search(
        r"(?:称呼|叫|喊)她(?:为|是|作)?\s*([A-Za-z][A-Za-z0-9_\-]{2,})", text
    )
    if called:
        name = called.group(1).lower()
        if owner_name and name == str(owner_name).strip().lower():
            return True
        if bot_name and name != str(bot_name).strip().lower():
            return True
    return False


def _parse_json_array(text: str) -> list[dict]:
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
    out: list[dict] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        slot = str(item.get("slot") or "").strip()
        if slot not in SLOTS:
            continue
        op = str(item.get("op") or "add").strip().lower()
        if op not in OPS:
            op = "add"
        text = " ".join(str(item.get("text") or "").split())
        target = " ".join(str(item.get("target") or "").split())
        if op == "delete":
            if len(target) < 2:
                continue
            out.append({"op": "delete", "slot": slot, "target": target[:ITEM_TEXT_MAX]})
            continue
        if len(text) < 2:
            continue
        entry = {"slot": slot, "text": text[:ITEM_TEXT_MAX]}
        if op == "update" and len(target) >= 2:
            entry["op"] = "update"
            entry["target"] = target[:ITEM_TEXT_MAX]
        out.append(entry)
    return out[:6]


_TRANSIENT_ONGOING_CUES: tuple[str, ...] = (
    "正在去", "正去", "正回", "正在回", "今天一整天", "刚才", "此刻",
    "正在吃", "牵着她", "牵着他", "歇脚", "等剧团", "露天剧台",
)
_TRANSIENT_PROMISE_CUES: tuple[str, ...] = (
    "今晚去", "今晚吃", "今晚逛", "今晚看", "今夜去", "晚市", "待会",
    "等会", "等会儿", "马上", "一会儿", "一会", "这次住", "这次同住",
    "现在去", "这就去",
)
_TRANSIENT_PREF_CUES: tuple[str, ...] = ("刚才", "刚刚", "差点没", "这杯", "这一顿")
_ROLE_SELF_REACTION_PREFIXES: tuple[str, ...] = (
    "被盯着", "被坦白", "被拿", "被夸", "被逗",
)
_ROLE_SELF_REACTION_WORDS: tuple[str, ...] = ("嘴硬", "嗔怪", "害羞")

# 提示词里出现过的具体示例事实（2026-12-04 已全部改成占位符）。
# 模型有照抄示例的毛病：实战中「对方怕冷」「两人说好周末一起看电影」被反复写进档案，
# 用户删掉后下一次压缩又抄回来。占位符治根，这份黑名单兜底。
_PROMPT_EXAMPLE_ECHOES: tuple[str, ...] = (
    "对方怕冷",
    "对方怕冷，爱喝冰美式",
    "对方怕冷，喜欢热水泡脚",
    "两人说好周末一起看电影",
    "周末一起看电影",
    "出分那天对方来告诉她",
    "对方在赶论文，周五交",
    "爱喝可乐",
    "对方不爱喝可乐了",
    "周末重构前端",
    "他周六去吃了外食，回来说吃撑了",
)
_ECHO_PUNCT = re.compile(r"[\s，,。.!！?？、；;：:\"'“”‘’()（）\[\]【】<>《》~～\-—]+")


def _is_prompt_example_echo(text: str) -> bool:
    """逐字（忽略空白与标点）等于提示词示例的，判为照抄。"""
    norm = _ECHO_PUNCT.sub("", str(text or ""))
    if not norm:
        return False
    return any(norm == _ECHO_PUNCT.sub("", example) for example in _PROMPT_EXAMPLE_ECHOES)


def _bad_slow_fact(item: dict) -> bool:
    """拦截明显不属于长期用户档案的条目：瞬时场景动作、当场短期约定、偶发抱怨、角色自身反应与提示词示例复读。"""
    slot = str(item.get("slot") or "")
    text = str(item.get("text") or "").strip()
    if not text:
        return False
    if _is_prompt_example_echo(text):
        logger.info("丢弃提示词示例复读：%s", text)
        return True
    if slot == "进行中" and any(cue in text for cue in _TRANSIENT_ONGOING_CUES):
        return True
    if slot == "约定" and any(cue in text for cue in _TRANSIENT_PROMISE_CUES):
        return True
    if slot == "偏好":
        if any(cue in text for cue in _TRANSIENT_PREF_CUES):
            return True
        if text.startswith(_ROLE_SELF_REACTION_PREFIXES):
            return True
        if "脸红" in text and any(word in text for word in _ROLE_SELF_REACTION_WORDS):
            return True
    return False


def accept(items, *, bot_name: str = "", owner_name: str = "") -> list[dict]:
    """过滤掉不该进档案的条目（非法槽位、空文本、错的关系、瞬时场景或角色自身反应）。

    抽取路径和"摘要+事实合并"路径都走这里，保证护栏只有一份。
    2026-11-27 起认 `op`：`add`（默认）/`update`（要 `target`）/`delete`（只要 `target`）。
    """
    out: list[dict] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        slot = str(item.get("slot") or "").strip()
        if slot not in SLOTS:
            continue
        op = str(item.get("op") or "add").strip().lower()
        if op not in OPS:
            op = "add"
        text = " ".join(str(item.get("text") or "").split())[:ITEM_TEXT_MAX]
        target = " ".join(str(item.get("target") or "").split())[:ITEM_TEXT_MAX]
        if op == "delete":
            if len(target) < 2:
                continue
            out.append({"op": "delete", "slot": slot, "target": target})
            continue
        if len(text) < 2:
            continue
        entry = {"slot": slot, "text": text}
        if op == "update" and len(target) >= 2:
            entry["op"] = "update"
            entry["target"] = target
        if _bad_relationship(entry, bot_name=bot_name, owner_name=owner_name):
            continue
        if _bad_slow_fact(entry):
            continue
        out.append(entry)
    return out


async def extract(llm, existing, turns, *, bot_name: str = "", owner_name: str = "") -> list[dict]:
    """让模型从这段对话里抽事实。任何异常都返回 []（绝不影响摘要与聊天）。

    `existing` 传**当前档案条目**（list[dict]）或旧的摘要字符串都行。
    注意：把"已经有印象了"写得太重，模型会过度保守、一条都不抽（2026-11-19 实测
    原版提示词对同一段对话返回 `[]`），所以这里只列已有条目、并要求"补充没写到的"。

    `bot_name`：她自己的名字（"她的名字"）。不给的话模型不知道她叫啥，就会把对话里
    出现最多的称呼（比如 master）当成她的名字 —— 2026-11-19 就这么错过一次。
    """
    if llm is None or not turns:
        return []
    lines = []
    for turn in turns:
        role = "对方" if turn.get("role") == "user" else "她"
        content = str(turn.get("content") or "").strip()
        if content:
            lines.append(f"{role}：{content[:300]}")
    if not lines:
        return []

    if isinstance(existing, str):
        known_lines = [existing.strip()] if existing.strip() else []
    else:
        known_lines = [
            f"{item.get('slot')}：{item.get('text')}"
            for item in (existing or [])
            if isinstance(item, dict) and item.get("text")
        ]
    known = ""
    if known_lines:
        known = (
            "已有档案（这些已经知道了，别重复，只补充/修正没写到的）：\n"
            + "\n".join(f"- {line}" for line in known_lines[:12])
            + "\n\n"
        )
    who = f"她的名字：{bot_name}。\n" if str(bot_name or "").strip() else ""
    prompt = (
        who
        + known
        + "需要抽取的新对话：\n"
        + "\n".join(lines)
        + "\n\n只输出 JSON 数组。"
    )
    messages = [
        {"role": "system", "content": EXTRACT_SYSTEM},
        {"role": "user", "content": prompt},
    ]
    try:
        text = await llm.chat(messages, temperature=0.2, max_tokens=400)
    except Exception as exc:  # noqa: BLE001 - 抽取是锦上添花
        logger.info("事实抽取失败（忽略）：%s", exc)
        return []
    return accept(
        _parse_json_array(text), bot_name=bot_name, owner_name=owner_name
    )


def should_consolidate(key: str, *, min_items: int = 5, hours: float = 2.0) -> bool:
    """要不要整表维护档案：非钉住条目攒够且距上次整理超过 `hours` 小时。"""
    try:
        loose = [it for it in _read(key)["items"] if not it.get("pinned")]
    except Exception:  # noqa: BLE001 - 读不到就当不用整理
        return False
    if len(loose) < min_items:
        return False
    return time.time() - float(_LAST_CONSOLIDATE.get(str(key), 0.0)) >= hours * 3600


async def consolidate(llm, key: str, *, min_items: int = 5) -> list[str]:
    """把档案里重复 / 矛盾 / 瞬时画面条目整表收口一次（只动非 pinned 的）。"""
    rows = _read(key)["items"]
    pinned = [it for it in rows if it.get("pinned")]
    loose = [it for it in rows if not it.get("pinned")]
    if len(loose) < min_items or llm is None:
        return []
    lines = [f"- {it['slot']}：{it['text']}" for it in loose][:TOTAL_MAX]
    messages = [
        {"role": "system", "content": CONSOLIDATE_SYSTEM},
        {"role": "user", "content": "条目（按从新到旧排序）：\n" + "\n".join(lines) + "\n\n只输出 JSON 数组。"},
    ]
    try:
        text = await llm.chat(messages, temperature=0.1, max_tokens=400)
    except Exception as exc:  # noqa: BLE001 - 整理失败就保持原样
        logger.info("档案整理失败（忽略）：%s", exc)
        return []
    cleaned = accept(_parse_json_array(text))
    now = time.time()
    previous = {(it["slot"], _norm(it["text"])): it for it in loose}
    keep: list[dict] = []
    for raw in cleaned:
        if not isinstance(raw, dict):
            continue
        slot = str(raw.get("slot") or "").strip()
        body = " ".join(str(raw.get("text") or "").split())[:ITEM_TEXT_MAX]
        if slot not in SLOTS or len(body) < 2:
            continue
        entry = {"slot": slot, "text": body, "at": now, "pinned": False}
        old = previous.get((slot, _norm(body)))
        if old is not None:
            # 原样保留的那条：沿用它的时间与 TTL 状态，别让整理把「还没过期」洗掉
            entry["at"] = float(old.get("at") or now)
            entry["seen_at"] = float(old.get("seen_at") or old.get("at") or now)
            if old.get("retired"):
                entry["retired"] = True
        else:
            entry["seen_at"] = now
        keep.append(entry)
    if not keep:
        # 模型给空数组：宁可不动，也不能把档案清空
        logger.info("档案整理返回空列表，保持原样")
        return []
    before = len(rows)
    save(key, pinned + keep)
    _LAST_CONSOLIDATE[str(key)] = now
    after = len(pinned) + len(keep)
    return [f"档案整理：{before} → {after} 条"]
