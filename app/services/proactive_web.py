r"""网页版「主动开口」：她自己挑时机说一句话（QQ 时代那套的桌面重写）。

为什么不直接用 `agent_core\proactive.py`：

- 那套 `from .onebot import BotApi`，投递走 QQ 接口，还带一条「发空间说说」的分支；
- 目标是 `private:<QQ号>`（一人一段对话），而现在是一主人 + 多段会话、每段自带人设；
- 一天 N 条是按「一个人」算的，多会话会乘起来。

所以这里只管「该不该开口、什么时候、说什么由谁生成」，投递在 `chat_web.py` 里。

**范围（v1，2026-11-22）**：只对**当前打开的那个会话**生效。
跨会话主动要先解决「未读提示」，暂时不做——但开关是**按会话存**的，
所以以后扩到多会话不用改存储格式。

状态：`data\config\proactive.json`（删掉就回到默认：全关）。
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime

from paths import CONFIG_DIR

FILE = CONFIG_DIR / "proactive.json"

# 默认值：全关、每天最多 1 条、闲置 4 小时才搭话、只在 08:00–23:30 内
DEFAULTS: dict = {
    "enabled": False,          # 总开关（会话开关是 AND 关系）
    "daily_max": 1,            # 每天最多主动几次
    "idle_hours": 4.0,         # 主人多久没说话才算「闲置」
    "morning": "08:30",        # 早安最早几点
    "night": "22:30",          # 晚安最早几点
    "window_start": "08:00",   # 这个时间段外绝不开口
    "window_end": "23:30",
}

# 会话开关：{key: True/False}；没写过的按 DEFAULTS["enabled"] 算
SESSIONS_KEY = "sessions"

# 账本：{"date": "2026-11-22", "count": 2, "last": {"web:main": {"kind": "idle", "ts": ...}}}
LEDGER_KEY = "ledger"

# —— 记忆打捞（2026-11-29）——
# 「约定 / 进行中」快到期时，自己提一句。配额和上面的早安/晚安/闲置**分开算**，
# 免得一天只有 1 条额度被日常问候吃掉。
FACT_LEDGER_KEY = "fact_ledger"
FACT_SLOTS = ("约定", "进行中")
# 还剩几天算「快到期」：约定 45 天 TTL → 最后 9 天；进行中 30 天 → 最后 7 天
FACT_REMAINING_DAYS = {"约定": 9.0, "进行中": 7.0}
FACT_WINDOW = ("09:00", "22:00")   # 太早/太晚都不提
FACT_DAILY_MAX = 1                 # 一天最多 1 条
FACT_WEEK_MAX = 3                  # 一周最多 3 条
FACT_COOLDOWN_DAYS = 14.0          # 同一条事实两周内不重复提


def _read() -> dict:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, FILE)


def load() -> dict:
    """默认值 + 存过的值（坏字段忽略，不让手改 json 把功能搞崩）。"""
    raw = _read()
    values = dict(DEFAULTS)
    for key, default in DEFAULTS.items():
        value = raw.get(key, default)
        if isinstance(default, bool):
            values[key] = bool(value)
        elif isinstance(default, float):
            try:
                values[key] = min(48.0, max(0.0, float(value)))
            except (TypeError, ValueError):
                values[key] = default
        elif isinstance(default, int):
            try:
                values[key] = min(20, max(0, int(value)))
            except (TypeError, ValueError):
                values[key] = default
        else:
            values[key] = str(value)
    sessions = raw.get(SESSIONS_KEY)
    values[SESSIONS_KEY] = (
        {str(k): bool(v) for k, v in sessions.items()} if isinstance(sessions, dict) else {}
    )
    return values


def session_enabled(key: str, values: dict | None = None) -> bool:
    """这个会话允不允许主动。

    **没单独设过的会话一律算关**（2026-11-22 改）：以前是"跟总开关"，结果打开一个会话
    等于全开，她把话发到了没打开的会话里。现在只有显式打开的那几段会开口。
    """
    values = values or load()
    if not values["enabled"]:
        return False
    return bool(values[SESSIONS_KEY].get(str(key), False))


def set_enabled(enabled: bool) -> dict:
    raw = _read()
    raw["enabled"] = bool(enabled)
    _write(raw)
    return load()


def set_session(key: str, enabled: bool) -> dict:
    raw = _read()
    sessions = raw.get(SESSIONS_KEY)
    if not isinstance(sessions, dict):
        sessions = {}
    sessions[str(key)] = bool(enabled)
    raw[SESSIONS_KEY] = sessions
    # 单独给某个会话开关时，总开关跟着打开：用户点这个就是想让它说话
    if enabled:
        raw["enabled"] = True
    _write(raw)
    return load()


def update(patch: dict) -> dict:
    """改数值型设置（每日上限 / 闲置小时 / 时间窗）。"""
    raw = _read()
    for key in ("daily_max", "idle_hours", "morning", "night", "window_start", "window_end"):
        if key in (patch or {}):
            raw[key] = patch[key]
    _write(raw)
    return load()


def _ledger(raw: dict, now: datetime) -> dict:
    """今天这笔账；跨天自动清零（只清计数，不清"每个会话最后一次什么时候说的"）。"""
    ledger = raw.get(LEDGER_KEY)
    today = now.strftime("%Y-%m-%d")
    if not isinstance(ledger, dict) or ledger.get("date") != today:
        ledger = {"date": today, "count": 0, "last": (ledger or {}).get("last") or {}}
    return ledger


def _parse(hhmm: str, now: datetime) -> datetime | None:
    try:
        hour, minute = str(hhmm).split(":", 1)
        return now.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
    except (ValueError, TypeError):
        return None


def compose_prompt(kind: str, idle_hours: float = 0.0, fact: dict | None = None) -> str:
    """给模型的触发语。

    这段话**不会留在会话历史里**（调用方跑完会把那条假用户轮删掉），
    所以写得直白一点没关系；但也别写成命令，她会当成任务去做。
    """
    if kind == "morning":
        return "（早上到了。主动说一句早安，用你自己的口吻，一两句话就够，别像客服。）"
    if kind == "night":
        return "（很晚了。主动说一句晚安，顺便提醒主人别熬太晚，一两句话。）"
    if kind == "fact" and fact:
        slot = str(fact.get("slot") or "约定")
        text = str(fact.get("text") or "").strip()
        return (
            f"（你翻记事时看到这么一条{slot}：「{text}」，过去挺久了。"
            "挑个自然的时机，用你自己的口吻提一句、问问还作不作数，"
            "一两句话就够；别像提醒机器人，也别一次翻出好几件旧事。）"
        )
    return (
        f"（主人已经 {idle_hours:.1f} 小时没说话了。主动开个话头，"
        "可以问一句他在忙什么，或者说说你自己那边的事，别客套。）"
    )


def tick(
    key: str,
    last_ts: float,
    now: datetime | None = None,
    quiet_left: float = 0.0,
) -> str | None:
    """该不该现在开口：返回 "morning" / "night" / "idle" / None（不改任何状态）。

    纯函数：同一个输入永远同一个答案，测试直接打这里。
    """
    now = now or datetime.now()
    values = load()
    if not session_enabled(key, values):
        return None
    if quiet_left > 0:
        return None  # 安静模式优先
    start = _parse(values["window_start"], now)
    end = _parse(values["window_end"], now)
    if start and end and not (start <= now <= end):
        return None

    raw = _read()
    ledger = _ledger(raw, now)
    if int(ledger.get("count") or 0) >= int(values["daily_max"]):
        return None
    last = (ledger.get("last") or {}).get(str(key)) or {}
    if str(last.get("date") or "") == now.strftime("%Y-%m-%d"):
        return None  # 这个会话今天已经主动过一次

    morning = _parse(values["morning"], now)
    night = _parse(values["night"], now)
    if last.get("kind") != "morning" and morning and now >= morning and now.hour < 12:
        return "morning"
    if last.get("kind") != "night" and night and now >= night:
        return "night"
    idle_seconds = max(0.0, time.time() - float(last_ts or 0))
    if idle_seconds >= float(values["idle_hours"]) * 3600:
        return "idle"
    return None


def mark(key: str, kind: str, now: datetime | None = None) -> dict:
    """记一笔：这个会话今天已经主动过一次。"""
    now = now or datetime.now()
    raw = _read()
    ledger = _ledger(raw, now)
    ledger["count"] = int(ledger.get("count") or 0) + 1
    last = ledger.get("last")
    if not isinstance(last, dict):
        last = {}
    last[str(key)] = {"kind": kind, "ts": time.time(), "date": now.strftime("%Y-%m-%d")}
    ledger["last"] = last
    raw[LEDGER_KEY] = ledger
    _write(raw)
    return raw


def _facts_for(key: str) -> list[dict]:
    """当前人格的长期档案。单独抽一个函数：测试里换掉它就不用碰磁盘。"""
    try:
        from services import memory_profile

        return list(memory_profile.items(str(key)) or [])
    except Exception:  # noqa: BLE001 - 档案读不出来就当没有，绝不打断主动开口
        return []


def _fact_ledger(raw: dict, now: datetime) -> dict:
    """打捞专用账本：跨天只清当日计数，跨周只清本周计数，`last` 一直留着做冷却。"""
    ledger = raw.get(FACT_LEDGER_KEY)
    if not isinstance(ledger, dict):
        ledger = {}
    today = now.strftime("%Y-%m-%d")
    iso = now.isocalendar()
    week = f"{iso[0]}-W{iso[1]:02d}"
    last = ledger.get("last")
    return {
        "date": today,
        "week": week,
        "today": int(ledger.get("today") or 0) if ledger.get("date") == today else 0,
        "week_count": int(ledger.get("week_count") or 0) if ledger.get("week") == week else 0,
        "last": last if isinstance(last, dict) else {},
    }


def _due_facts(key: str, now: datetime, task_store=None) -> list[dict]:
    """所有「快到期」的事实，越接近 TTL 越靠前。"""
    from services import memory_profile, task_followups

    ttl_map = getattr(memory_profile, "TTL_DAYS", {})
    now_ts = now.timestamp()
    out: list[dict] = []
    facts = _facts_for(key)
    covered = task_followups.fact_filter(task_store, key) if facts else None
    for item in facts:
        if not isinstance(item, dict):
            continue
        slot = str(item.get("slot") or "")
        if slot not in FACT_SLOTS:
            continue
        # 已过期的退休条目不提；钉住的是用户自己的备忘，不主动念叨
        if item.get("retired") or item.get("pinned"):
            continue
        ttl = float(ttl_map.get(slot) or 0)
        if ttl <= 0:
            continue
        seen = float(item.get("seen_at") or item.get("at") or 0)
        if seen <= 0:
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        left = ttl - (now_ts - seen) / 86400.0
        if left < 0 or left > FACT_REMAINING_DAYS.get(slot, 0.0):
            continue
        if covered and covered(item):
            continue
        out.append({"slot": slot, "text": text, "left_days": round(left, 1)})
    out.sort(key=lambda fact: fact["left_days"])
    return out


def fact_tick(key: str, now: datetime | None = None, quiet_left: float = 0.0, *, task_store=None) -> dict | None:
    """该不该为「快到期的事实」开口：返回 {slot,text,left_days} 或 None（不改状态）。

    纯函数：同一个输入永远同一个答案，测试直接打这里。
    """
    now = now or datetime.now()
    values = load()
    if not session_enabled(key, values):
        return None
    if quiet_left > 0:
        return None  # 安静模式优先
    start = _parse(FACT_WINDOW[0], now)
    end = _parse(FACT_WINDOW[1], now)
    if start and end and not (start <= now <= end):
        return None

    ledger = _fact_ledger(_read(), now)
    if int(ledger.get("today") or 0) >= FACT_DAILY_MAX:
        return None
    if int(ledger.get("week_count") or 0) >= FACT_WEEK_MAX:
        return None

    last = (ledger.get("last") or {}).get(str(key)) or {}
    cooling = (
        str(last.get("text") or ""),
        time.time() - float(last.get("ts") or 0) < FACT_COOLDOWN_DAYS * 86400,
    )
    for fact in _due_facts(key, now, task_store):
        if cooling[1] and fact["text"] == cooling[0]:
            continue  # 同一条两周内不重复提，换下一条
        return fact
    return None


def mark_fact(key: str, fact: dict, now: datetime | None = None) -> dict:
    """记一笔打捞：只动打捞账本，不占早安/晚安的每日额度。"""
    now = now or datetime.now()
    raw = _read()
    ledger = _fact_ledger(raw, now)
    ledger["today"] = int(ledger.get("today") or 0) + 1
    ledger["week_count"] = int(ledger.get("week_count") or 0) + 1
    last = ledger.get("last")
    if not isinstance(last, dict):
        last = {}
    last[str(key)] = {
        "text": str(fact.get("text") or ""),
        "ts": time.time(),
        "date": now.strftime("%Y-%m-%d"),
    }
    ledger["last"] = last
    raw[FACT_LEDGER_KEY] = ledger
    _write(raw)
    return raw


def describe(key: str = "") -> dict:
    """给页面：总开关 + 当前会话开关 + 今天已经说了几次。"""
    values = load()
    ledger = _ledger(_read(), datetime.now())
    fact_ledger = _fact_ledger(_read(), datetime.now())
    return {
        "enabled": values["enabled"],
        "session": str(key),
        "session_enabled": session_enabled(key, values) if key else False,
        "daily_max": values["daily_max"],
        "idle_hours": values["idle_hours"],
        "morning": values["morning"],
        "night": values["night"],
        "window": [values["window_start"], values["window_end"]],
        "today_count": int(ledger.get("count") or 0),
        # 记忆打捞：独立配额（每天 1、每周 3），时间窗 09:00–22:00
        "fact_today": int(fact_ledger.get("today") or 0),
        "fact_week": int(fact_ledger.get("week_count") or 0),
        "fact_daily_max": FACT_DAILY_MAX,
        "fact_week_max": FACT_WEEK_MAX,
        "fact_window": list(FACT_WINDOW),
        # 每个会话自己的开关（原始表；页面按 key 查，没查到的按"跟随总开关"）
        "sessions": dict(values[SESSIONS_KEY]),
        "path": str(FILE),
    }
