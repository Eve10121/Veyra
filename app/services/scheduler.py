r"""核心定时任务与每日简报引擎（纯标准库 datetime，零新增依赖）。

与 `reminder` 扩展的分工：
- `reminder`：轻量口头单句提醒；
- `scheduler`：会「干活」的定时任务，支持结构化多源简报（天气 / 待办 / 长期档案约定 /
  本地知识库 / 网页搜索）与受控智能体指令，默认以只读对话模式执行，统一通过
  `ProactiveRunner` 推送到网页聊天窗、桌宠气泡、系统托盘与手机原生通知。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from paths import CONFIG_DIR, DATA_DIR
from services import extensions, kb_index, memory_profile, task_followups, todo_store

logger = logging.getLogger("scheduler")

CONFIG_FILE = CONFIG_DIR / "schedules.json"
RUNS_FILE = CONFIG_DIR / "schedule_runs.json"

MAX_RUN_HISTORY = 20
MIN_INTERVAL_MINUTES = 15
MISFIRE_WINDOW_SECONDS = 7200.0  # 2 小时内补跑 1 次
TICK_SECONDS = 30.0

SCHEDULE_KINDS = ("once", "daily", "weekdays", "weekends", "weekly", "interval")
ACTION_TYPES = ("briefing", "agent_prompt")
MISFIRE_POLICIES = ("run_once_within_2h", "skip")
BRIEFING_SOURCES = ("weather", "todo", "profile_promises", "kb_recent")

_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,48}$")
_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")

_lock = threading.RLock()
_loop_started = False
_loop_thread: threading.Thread | None = None
_running_ids: set[str] = set()


@contextmanager
def idle_for_restore():
    with _lock:
        if _running_ids:
            raise RuntimeError("有定时任务正在执行，请等待结束再恢复")
        yield


@dataclass
class ScheduledCall:
    """随 asyncio 上下文进入工具调用，队列线程显式持有同一个关联对象。"""
    rule_id: str
    owner: str
    scheduled_at: float | None
    allow_work_tools: bool
    run_id: str = ""
    result: str = ""
    summary: str = ""
    followups: task_followups.Batch | None = None
    covered: Callable[[dict], bool] | None = None


current_call: ContextVar[ScheduledCall | None] = ContextVar("scheduled_call", default=None)

PRESETS: list[dict[str, Any]] = [
    {
        "id": "morning-briefing",
        "name": "每日早安简报",
        "schedule": {"kind": "daily", "at": "08:30", "days": [], "interval_minutes": 0, "run_at": ""},
        "action": {
            "type": "briefing",
            "sources": ["weather", "todo", "profile_promises"],
            "web_queries": [],
            "prompt": "用自然简短的口吻整理成一份早安简报，重点提醒今天要做的事、天气注意项和快到期的约定。",
        },
        "allow_work_tools": False,
        "respect_quiet": True,
        "misfire": "run_once_within_2h",
    },
    {
        "id": "evening-review",
        "name": "晚间复盘",
        "schedule": {"kind": "daily", "at": "22:00", "days": [], "interval_minutes": 0, "run_at": ""},
        "action": {
            "type": "briefing",
            "sources": ["todo", "profile_promises"],
            "web_queries": [],
            "prompt": "温和地帮我复盘今天还没勾掉的待办与进行中的事项，顺便提醒明天的重点安排。",
        },
        "allow_work_tools": False,
        "respect_quiet": True,
        "misfire": "skip",
    },
    {
        "id": "weekly-digest",
        "name": "每周信息追踪",
        "schedule": {"kind": "weekly", "at": "09:00", "days": [1], "interval_minutes": 0, "run_at": ""},
        "action": {
            "type": "briefing",
            "sources": ["profile_promises", "kb_recent"],
            "web_queries": ["AI Agent 本周重要更新"],
            "prompt": "把搜到的本周动态与近期笔记变化整理成一份精炼周报，标出值得关注的新变化。",
        },
        "allow_work_tools": False,
        "respect_quiet": True,
        "misfire": "run_once_within_2h",
    },
    {
        "id": "daily-game-queue",
        "name": "每日自动清游戏日常队列",
        "schedule": {"kind": "daily", "at": "05:30", "days": [], "interval_minutes": 0, "run_at": ""},
        "action": {
            "type": "agent_prompt",
            "sources": [],
            "web_queries": [],
            "prompt": "调用 game_queue_run 启动今天尚未完成的游戏日常队列，并简短告诉我已开始执行哪些游戏。",
        },
        "allow_work_tools": True,
        "respect_quiet": False,
        "misfire": "skip",
    },
]


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# ── 调度时间计算（纯标准库 datetime）──────────────────────────────────────


def _parse_hhmm(raw: str) -> tuple[int, int] | None:
    m = _TIME_RE.fullmatch(str(raw or "").strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def _parse_run_at(raw: str) -> datetime | None:
    text = str(raw or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def compute_next_run(schedule: dict[str, Any], *, after: datetime | None = None) -> float:
    """计算严格晚于 `after`（默认当前本地时间）的下一次触发时间戳；不可调度返回 0.0。"""
    now = after if after is not None else datetime.now()
    kind = str((schedule or {}).get("kind") or "daily").strip().lower()

    if kind == "once":
        dt = _parse_run_at(str(schedule.get("run_at") or ""))
        if dt is None:
            return 0.0
        return dt.timestamp()

    if kind == "interval":
        try:
            mins = int(schedule.get("interval_minutes") or MIN_INTERVAL_MINUTES)
        except (TypeError, ValueError):
            mins = MIN_INTERVAL_MINUTES
        mins = max(MIN_INTERVAL_MINUTES, min(10080, mins))
        return (now + timedelta(minutes=mins)).timestamp()

    hhmm = _parse_hhmm(str(schedule.get("at") or "08:30"))
    if hhmm is None:
        return 0.0
    hour, minute = hhmm

    if kind == "daily":
        allowed_days = {1, 2, 3, 4, 5, 6, 7}
    elif kind == "weekdays":
        allowed_days = {1, 2, 3, 4, 5}
    elif kind == "weekends":
        allowed_days = {6, 7}
    elif kind == "weekly":
        raw_days = schedule.get("days") or []
        allowed_days = {int(d) for d in raw_days if isinstance(d, int) or str(d).isdigit()}
        allowed_days = {d for d in allowed_days if 1 <= d <= 7}
        if not allowed_days:
            allowed_days = {1}
    else:
        return 0.0

    # 往后找最多 8 天（覆盖完整一周 + 当天已过的情况）
    base_date = now.date()
    for offset in range(0, 8):
        cand_date = base_date + timedelta(days=offset)
        if cand_date.isoweekday() not in allowed_days:
            continue
        cand = datetime(cand_date.year, cand_date.month, cand_date.day, hour, minute, 0)
        if cand > now:
            return cand.timestamp()
    return 0.0


def describe_schedule(schedule: dict[str, Any]) -> str:
    kind = str((schedule or {}).get("kind") or "daily")
    at = str(schedule.get("at") or "08:30")
    if kind == "once":
        return f"单次 {schedule.get('run_at') or ''}".strip()
    if kind == "daily":
        return f"每天 {at}"
    if kind == "weekdays":
        return f"工作日 {at}"
    if kind == "weekends":
        return f"周末 {at}"
    if kind == "weekly":
        day_names = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六", 7: "日"}
        days = sorted({int(d) for d in (schedule.get("days") or [1]) if 1 <= int(d) <= 7})
        labels = "、".join(f"周{day_names[d]}" for d in days)
        return f"每{labels} {at}"
    if kind == "interval":
        mins = max(MIN_INTERVAL_MINUTES, int(schedule.get("interval_minutes") or MIN_INTERVAL_MINUTES))
        return f"每 {mins} 分钟"
    return kind


# ── 配置与运行历史读写 ─────────────────────────────────────────────────────


def _normalize_task(raw: dict[str, Any], *, now: datetime | None = None) -> tuple[dict[str, Any] | None, str]:
    if not isinstance(raw, dict):
        return None, "任务配置必须是对象"

    name = str(raw.get("name") or "").strip()[:80]
    if not name:
        return None, "任务名称不能为空"

    raw_id = str(raw.get("id") or "").strip()
    if raw_id and not _ID_RE.fullmatch(raw_id):
        return None, "任务 ID 只能包含字母、数字、下划线和短横线（最长 48 字）"

    session_key = str(raw.get("session_key") or memory_profile.active_key() or "web:main").strip() or "web:main"

    sched_raw = raw.get("schedule") if isinstance(raw.get("schedule"), dict) else {}
    kind = str(sched_raw.get("kind") or raw.get("kind") or "daily").strip().lower()
    if kind not in SCHEDULE_KINDS:
        return None, f"不支持的周期类型：{kind}"

    at = str(sched_raw.get("at") or raw.get("at") or "").strip()
    run_at = str(sched_raw.get("run_at") or raw.get("run_at") or "").strip()
    days_raw = sched_raw.get("days") if "days" in sched_raw else raw.get("days", [])
    days: list[int] = []
    if isinstance(days_raw, str):
        for piece in re.split(r"[,，\s]+", days_raw.strip()):
            if piece.isdigit() and 1 <= int(piece) <= 7:
                days.append(int(piece))
    elif isinstance(days_raw, list):
        for item in days_raw:
            try:
                val = int(item)
                if 1 <= val <= 7:
                    days.append(val)
            except (TypeError, ValueError):
                continue
    days = sorted(set(days))

    try:
        interval_minutes = int(
            sched_raw.get("interval_minutes")
            if "interval_minutes" in sched_raw
            else raw.get("interval_minutes", 0)
        )
    except (TypeError, ValueError):
        interval_minutes = 0

    if kind == "once":
        if _parse_run_at(run_at) is None:
            return None, "单次定时必须提供有效时间，格式：YYYY-MM-DD HH:MM"
    elif kind == "interval":
        if interval_minutes < MIN_INTERVAL_MINUTES:
            return None, f"间隔重复下限为 {MIN_INTERVAL_MINUTES} 分钟"
    else:
        if not at:
            at = "08:30"
        if _parse_hhmm(at) is None:
            return None, "时间格式必须为 HH:MM（24 小时制）"
        if kind == "weekly" and not days:
            return None, "每周任务至少选择一天（1=周一 … 7=周日）"

    schedule = {
        "kind": kind,
        "at": at,
        "days": days,
        "interval_minutes": interval_minutes if kind == "interval" else 0,
        "run_at": run_at if kind == "once" else "",
    }

    act_raw = raw.get("action") if isinstance(raw.get("action"), dict) else {}
    act_type = str(act_raw.get("type") or raw.get("action_type") or "briefing").strip().lower()
    if act_type not in ACTION_TYPES:
        act_type = "briefing"

    sources_raw = act_raw.get("sources") if "sources" in act_raw else raw.get("sources", [])
    if isinstance(sources_raw, str):
        sources = [s.strip() for s in re.split(r"[,，\s]+", sources_raw) if s.strip() in BRIEFING_SOURCES]
    elif isinstance(sources_raw, list):
        sources = [str(s).strip() for s in sources_raw if str(s).strip() in BRIEFING_SOURCES]
    else:
        sources = []
    sources = list(dict.fromkeys(sources))

    wq_raw = act_raw.get("web_queries") if "web_queries" in act_raw else raw.get("web_queries", [])
    if isinstance(wq_raw, str):
        web_queries = [q.strip() for q in wq_raw.splitlines() if q.strip()][:2]
    elif isinstance(wq_raw, list):
        web_queries = [str(q).strip() for q in wq_raw if str(q).strip()][:2]
    else:
        web_queries = []

    prompt = str(act_raw.get("prompt") if "prompt" in act_raw else raw.get("prompt") or "").strip()[:1200]
    if act_type == "agent_prompt" and not prompt:
        return None, "智能体任务必须填写执行指令（prompt）"
    if act_type == "briefing" and not prompt:
        prompt = "用自然简短的口吻把下面的素材整理成一份简报，重点提醒今天要关注的事。"

    misfire = str(raw.get("misfire") or "run_once_within_2h").strip()
    if misfire not in MISFIRE_POLICIES:
        misfire = "run_once_within_2h"

    enabled = bool(raw.get("enabled", True))
    next_run_at = float(raw.get("next_run_at") or 0.0)
    if next_run_at <= 0.0 and enabled:
        next_run_at = compute_next_run(schedule, after=now)

    task = {
        "id": raw_id,
        "name": name,
        "enabled": enabled,
        "session_key": session_key,
        "schedule": schedule,
        "action": {
            "type": act_type,
            "sources": sources,
            "web_queries": web_queries,
            "prompt": prompt,
        },
        "allow_work_tools": bool(raw.get("allow_work_tools", False)),
        "respect_quiet": bool(raw.get("respect_quiet", True)),
        "misfire": misfire,
        "next_run_at": next_run_at,
        "last_run_at": float(raw.get("last_run_at") or 0.0),
        "last_status": str(raw.get("last_status") or ""),
        "last_run_id": str(raw.get("last_run_id") or ""),
        "last_result_status": str(raw.get("last_result_status") or ""),
        "last_summary": str(raw.get("last_summary") or "")[:200],
    }
    return task, ""


def _make_task_id(name: str, existing_ids: set[str]) -> str:
    slug = _SLUG_RE.sub("-", str(name or "").strip().lower()).strip("-")[:32]
    base = slug if slug and _ID_RE.fullmatch(slug) else "task"
    if base not in existing_ids:
        return base
    idx = 2
    while f"{base}-{idx}" in existing_ids:
        idx += 1
    return f"{base}-{idx}"


def load_tasks() -> list[dict[str, Any]]:
    with _lock:
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        raw_list = data.get("tasks") if isinstance(data, dict) else None
        if not isinstance(raw_list, list):
            return []
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in raw_list:
            norm, err = _normalize_task(item)
            if norm is None or err or not norm["id"] or norm["id"] in seen:
                continue
            seen.add(norm["id"])
            out.append(norm)
        return out


def save_tasks(tasks: list[dict[str, Any]]) -> None:
    with _lock:
        _atomic_write(CONFIG_FILE, json.dumps({"tasks": tasks}, ensure_ascii=False, indent=2) + "\n")


def load_runs() -> list[dict[str, Any]]:
    with _lock:
        try:
            data = json.loads(RUNS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        runs = data.get("runs") if isinstance(data, dict) else None
        return [r for r in runs if isinstance(r, dict)] if isinstance(runs, list) else []


def _record_run(entry: dict[str, Any]) -> None:
    with _lock:
        runs = load_runs()
        runs.insert(0, entry)
        runs = runs[:MAX_RUN_HISTORY]
        _atomic_write(RUNS_FILE, json.dumps({"runs": runs}, ensure_ascii=False, indent=2) + "\n")


def queue_result(run_id: str, result: str, summary: str, call: ScheduledCall | None = None) -> None:
    """按持久执行编号回填。队列也可能先于智能体回复结束，此时结果随 call 一起写入。"""
    with _lock:
        if call is not None:
            call.result, call.summary = result, summary[:200]
        runs = load_runs()
        linked = [r for r in runs if r.get("run_id") == run_id]
        if linked:
            for entry in linked:
                entry.update(result_status=result, summary=summary[:200])
            _atomic_write(RUNS_FILE, json.dumps({"runs": runs}, ensure_ascii=False, indent=2) + "\n")
        tasks = load_tasks()
        for task in tasks:
            if task["last_run_id"] == run_id:
                task.update(last_result_status=result, last_summary=summary[:200])
                save_tasks(tasks)
                break


def get_task(id_or_name: str) -> dict[str, Any] | None:
    needle = str(id_or_name or "").strip().lower()
    if not needle:
        return None
    for task in load_tasks():
        if task["id"].lower() == needle or task["name"].lower() == needle:
            return task
    return None


def upsert_task(payload: dict[str, Any], *, now: datetime | None = None) -> tuple[bool, str, dict[str, Any] | None]:
    """新增或编辑定时任务，自动重算 next_run_at。"""
    with _lock:
        tasks = load_tasks()
        existing_ids = {t["id"] for t in tasks}
        old_by_id = {t["id"]: t for t in tasks}

        raw = dict(payload or {})
        raw_id = str(raw.get("id") or "").strip()
        old = old_by_id.get(raw_id) if raw_id else None

        # 历史由调度器维护，编辑表单里的旧快照不能覆盖刚写入的执行结果。
        for key in ("last_run_at", "last_status", "last_run_id", "last_result_status", "last_summary"):
            raw[key] = old.get(key) if old else None

        # 编辑或新建都强制按最新 schedule 重算 next_run_at
        raw["next_run_at"] = 0.0
        task, err = _normalize_task(raw, now=now)
        if task is None:
            return False, err, None
        if old and old["last_run_id"] and old["session_key"] != task["session_key"]:
            task.update(last_run_at=0.0, last_status="", last_run_id="", last_result_status="", last_summary="")
        if not task["id"]:
            task["id"] = _make_task_id(task["name"], existing_ids)
        if task["enabled"]:
            task["next_run_at"] = compute_next_run(task["schedule"], after=now)

        replaced = False
        for idx, item in enumerate(tasks):
            if item["id"] == task["id"]:
                tasks[idx] = task
                replaced = True
                break
        if not replaced:
            tasks.append(task)
        save_tasks(tasks)
    return True, "", task


def toggle_task(id_or_name: str, enabled: bool, *, now: datetime | None = None) -> tuple[bool, str, dict[str, Any] | None]:
    needle = str(id_or_name or "").strip().lower()
    with _lock:
        tasks = load_tasks()
        for task in tasks:
            if task["id"].lower() == needle or task["name"].lower() == needle:
                task["enabled"] = bool(enabled)
                if task["enabled"]:
                    task["next_run_at"] = compute_next_run(task["schedule"], after=now)
                save_tasks(tasks)
                return True, "", task
    return False, f"找不到定时任务：{id_or_name}", None


def delete_task(id_or_name: str) -> tuple[bool, str]:
    needle = str(id_or_name or "").strip().lower()
    with _lock:
        tasks = load_tasks()
        kept = [t for t in tasks if t["id"].lower() != needle and t["name"].lower() != needle]
        if len(kept) == len(tasks):
            return False, f"找不到定时任务：{id_or_name}"
        save_tasks(kept)
    return True, ""


# ── 结构化简报多源素材聚合（容错隔离）──────────────────────────────────────


def _source_weather() -> str:
    """读取天气扩展默认城市并获取今日天气预报；失败时抛出由外层捕获。"""
    ext_cfg_file = CONFIG_DIR / "extensions.json"
    city = ""
    try:
        ext_state = json.loads(ext_cfg_file.read_text(encoding="utf-8"))
        w_cfg = (ext_state.get("weather") or {}).get("config") or {}
        city = str(w_cfg.get("default_city") or "").strip()
    except (OSError, ValueError, AttributeError):
        city = ""
    if not city:
        return ""

    weather_py = DATA_DIR / "extensions" / "weather" / "weather.py"
    if not weather_py.is_file():
        return ""

    import importlib.util

    spec = importlib.util.spec_from_file_location("_sched_weather_ext", weather_py)
    if spec is None or spec.loader is None:
        return ""
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class _MiniCtx:
        config = {"default_city": city}

    return str(mod.get_weather(_MiniCtx(), city=city) or "").strip()


def _source_todo(covered=None) -> str:
    """遵守扩展开关，读取真实清单，不创建目录或改写待办。"""
    if not extensions.is_enabled("todo"):
        return ""
    try:
        items = todo_store.read_items(extensions.extension_data_dir("todo"))
    except (OSError, ValueError):
        return "待办来源暂时不可用，无法确认是否有未完成事项。"
    if items is None:
        return "尚未创建待办清单。"
    if not items:
        return "当前没有未完成待办。"
    if covered:
        items = [item for item in items if not covered(item)]
    return "\n".join(f"{idx}. {item['text']}" for idx, item in enumerate(items[:30], start=1))


def _source_profile_promises(session_key: str, covered=None) -> str:
    """读取指定人格长期档案中未过期的「约定」与「进行中」。"""
    items = memory_profile.items(session_key)
    picked = [
        f"[{item.get('slot')}] {item.get('text')}"
        for item in items
        if isinstance(item, dict)
        and not item.get("retired")
        and item.get("slot") in ("约定", "进行中")
        and str(item.get("text") or "").strip()
        and not (covered and covered(item))
    ]
    return "\n".join(picked[:12]) if picked else ""


def _source_kb_recent(session_key: str) -> str:
    """读取当前人格可见的本地知识库概况与近期文档摘要。"""
    view = kb_index.public_view()
    bases = [
        b
        for b in (view.get("bases") or [])
        if b.get("enabled") and (b.get("scope") in ("global", session_key))
    ]
    if not bases:
        return ""
    lines = [
        f"- {b['name']}：{b.get('file_count', 0)} 个文件、{b.get('chunk_count', 0)} 个切片"
        for b in bases
    ]
    return "\n".join(lines)


def _source_web_queries(queries: list[str], settings=None) -> str:
    """走现有搜索链抓取最多 2 条关键词摘要；无可用搜索配置时跳过。"""
    cleaned = [str(q).strip() for q in (queries or []) if str(q).strip()][:2]
    if not cleaned or settings is None:
        return ""
    from services.search_client import PetSearchClient

    client = PetSearchClient(settings)

    async def _run_all() -> list[str]:
        parts: list[str] = []
        for q in cleaned:
            try:
                res = await client.search(q, max_results=3)
                if res:
                    parts.append(f"【搜索：{q}】\n{str(res)[:600]}")
            except Exception as exc:  # noqa: BLE001
                logger.info("定时简报搜索「%s」失败（已跳过）：%s", q, exc)
        return parts

    parts = asyncio.run(_run_all())
    return "\n\n".join(parts)


def collect_briefing_sources(
    task: dict[str, Any],
    *,
    settings=None,
    covered=None,
    source_overrides: dict[str, Any] | None = None,
) -> dict[str, str]:
    """并发收集简报所需多源素材；单个源失败绝不影响其余源。"""
    action = task.get("action") or {}
    sources = list(action.get("sources") or [])
    web_queries = list(action.get("web_queries") or [])
    session_key = str(task.get("session_key") or "web:main")
    overrides = source_overrides or {}

    fetchers: dict[str, Any] = {}
    for src in sources:
        if src in overrides:
            fetchers[src] = overrides[src]
        elif src == "weather":
            fetchers[src] = _source_weather
        elif src == "todo":
            fetchers[src] = lambda: _source_todo(covered)
        elif src == "profile_promises":
            fetchers[src] = lambda sk=session_key: _source_profile_promises(sk, covered)
        elif src == "kb_recent":
            fetchers[src] = lambda sk=session_key: _source_kb_recent(sk)

    if web_queries:
        if "web_queries" in overrides:
            fetchers["web_queries"] = overrides["web_queries"]
        else:
            fetchers["web_queries"] = lambda q=web_queries, s=settings: _source_web_queries(q, settings=s)

    if not fetchers:
        return {}

    results: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=min(4, len(fetchers))) as pool:
        future_map = {pool.submit(fn): name for name, fn in fetchers.items()}
        for fut in as_completed(future_map):
            name = future_map[fut]
            try:
                text = str(fut.result() or "").strip()
                if text:
                    results[name] = text
            except Exception as exc:  # noqa: BLE001 - 单源容错
                logger.warning("简报数据源 %s 采集失败（已跳过）：%s", name, exc)
    return results


def compose_briefing_prompt(task: dict[str, Any], collected: dict[str, str]) -> str:
    """把聚合好的纯文本素材与任务指令拼成一次 LLM 触发语。"""
    labels = {
        "weather": "今日天气",
        "todo": "未完成待办",
        "profile_promises": "长期档案中的约定与进行中",
        "kb_recent": "本地知识库概况",
        "web_queries": "最新搜索摘要",
    }
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    sections: list[str] = [f"（事件·定时简报「{task.get('name', '')}」 {now_str}）"]
    for key in ("weather", "todo", "profile_promises", "kb_recent", "web_queries"):
        val = collected.get(key)
        if val:
            sections.append(f"【{labels[key]}】\n{val}")
    if len(sections) == 1:
        sections.append("（本次未采集到额外外部素材，请直接按下面要求简洁问候或提醒。）")
    instruction = str((task.get("action") or {}).get("prompt") or "").strip()
    sections.append(f"【整理要求】\n{instruction}\n请直接基于以上素材回复，不要重复调用耗时工具。")
    return "\n\n".join(sections)


# ── 任务执行、misfire 策略与后台循环 ──────────────────────────────────────


def _execute_task(
    task: dict[str, Any],
    runner,
    *,
    is_manual: bool = False,
    now_ts: float | None = None,
    followups: task_followups.Batch | None = None,
    source_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """执行单个任务，返回执行记录；手动试跑不修改 next_run_at。"""
    tid = task["id"]
    t0 = time.time()
    ts = t0 if now_ts is None else float(now_ts)
    session_key = str(task.get("session_key") or "web:main")
    allow_work_tools = bool(task.get("allow_work_tools", False))
    action = task.get("action") or {}
    act_type = str(action.get("type") or "briefing")

    # status 记录调度轮次，result_status 记录能核实的结果。智能体回复可能早于实际执行结束。
    result_status = "failed" if act_type == "briefing" else "unverified"
    summary = ""
    call = ScheduledCall(tid, session_key, None if is_manual else float(task.get("next_run_at") or ts), allow_work_tools)
    token = current_call.set(call)
    try:
        settings = runner._get_settings() if hasattr(runner, "_get_settings") else None
        if act_type == "briefing":
            if not is_manual and "profile_promises" in action.get("sources", []):
                call.followups = followups
            store = getattr(runner, "_get_task_store", lambda: None)()
            call.covered = task_followups.fact_filter(store, session_key)
            collected = collect_briefing_sources(task, settings=settings, covered=call.covered,
                                                source_overrides=source_overrides)
            prompt = compose_briefing_prompt(task, collected)
            if call.covered:
                prompt += "委托进度由系统按约定单独处理，请勿从聊天记录追加跟进。"
        else:
            raw_prompt = str(action.get("prompt") or "").strip()
            prompt = f"（事件·定时任务「{task.get('name', '')}」）\n{raw_prompt}"

        reply_text = runner.run_scheduled(
            session_key,
            prompt,
            allow_work_tools=allow_work_tools,
            source=f"定时·{task.get('name', tid)}",
        )
        summary = " ".join(str(reply_text or "").split())[:120]
        if not summary:
            status = "empty"
            summary = "模型未返回正文"
        elif act_type == "briefing":
            status = "ok"
            result_status = "generated"
        else:
            status = "replied"
    except Exception as exc:  # noqa: BLE001
        status = "error"
        summary = f"调度出错：{exc}"[:120]
        logger.warning("定时任务 %s 执行失败：%s", tid, exc, exc_info=True)
    finally:
        current_call.reset(token)

    elapsed = round(time.time() - t0, 2)
    run_entry = {
        "task_id": tid,
        "task_name": task.get("name", tid),
        "at": ts,
        "elapsed": elapsed,
        "status": status,
        "result_status": result_status,
        "summary": summary,
        "manual": bool(is_manual),
    }
    # 回写任务状态
    with _lock:
        if call.run_id:
            result_status = call.result or "running"
            summary = call.summary or "日常队列执行中"
            run_entry.update(run_id=call.run_id, owner=session_key, result_status=result_status, summary=summary)
        _record_run(run_entry)
        tasks = load_tasks()
        for item in tasks:
            if item["id"] == tid:
                if call.run_id and item["session_key"] != session_key:
                    break
                item["last_run_at"] = ts
                item["last_status"] = status
                item["last_run_id"] = call.run_id
                item["last_result_status"] = result_status
                item["last_summary"] = summary
                if not is_manual:
                    if item["schedule"]["kind"] == "once":
                        item["enabled"] = False
                        item["next_run_at"] = 0.0
                    else:
                        item["next_run_at"] = compute_next_run(
                            item["schedule"],
                            after=datetime.fromtimestamp(ts),
                        )
                break
        save_tasks(tasks)
    return run_entry


def tick(
    runner,
    *,
    now: datetime | None = None,
    source_overrides: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """扫描到期任务并执行（一次 tick 遵循 busy 礼让、勿扰跳过与 misfire 策略）。"""
    if runner is None:
        return []
    now_dt = now if now is not None else datetime.now()
    now_ts = now_dt.timestamp()

    batch = None
    store = getattr(runner, "_get_task_store", lambda: None)()
    if store is not None:
        try:
            # 忙碌、勿扰和非当前人格也要清理过期时刻，投递另行检查。
            batch = task_followups.scan(store, MISFIRE_WINDOW_SECONDS, (lambda: now_ts) if now else time.time)
        except Exception:
            logger.warning("检查委托跟进失败", exc_info=True)

    busy_lock = getattr(runner, "_busy", None)
    if busy_lock is not None and busy_lock.locked():
        return []

    quiet_fn = getattr(runner, "_quiet_left", None)
    quiet_left = float(quiet_fn()) if callable(quiet_fn) else 0.0

    executed: list[dict[str, Any]] = []
    due_tasks: list[dict[str, Any]] = []
    updated_any = False

    with _lock:
        tasks = load_tasks()
        for task in tasks:
            if not task.get("enabled"):
                continue
            tid = task["id"]
            if tid in _running_ids:
                continue
            nxt = float(task.get("next_run_at") or 0.0)
            if nxt <= 0.0:
                task["next_run_at"] = compute_next_run(task["schedule"], after=now_dt)
                updated_any = True
                continue
            if now_ts < nxt:
                continue

            # 勿扰检查：处于勿扰时段且任务开启 respect_quiet -> 延后到下一周期（不打扰）
            if task.get("respect_quiet", True) and quiet_left > 0.0:
                if task["schedule"]["kind"] == "once":
                    task["next_run_at"] = now_ts + min(quiet_left, 300.0)
                else:
                    task["next_run_at"] = compute_next_run(task["schedule"], after=now_dt)
                task["last_status"] = "skipped_quiet"
                task["last_run_id"] = ""
                task["last_summary"] = ""
                task["last_result_status"] = "not_run"
                updated_any = True
                continue

            # Misfire 策略检查
            overdue = now_ts - nxt
            misfire = str(task.get("misfire") or "run_once_within_2h")
            if overdue > 60.0:
                if misfire == "skip" or overdue > MISFIRE_WINDOW_SECONDS:
                    if task["schedule"]["kind"] == "once":
                        task["enabled"] = False
                        task["next_run_at"] = 0.0
                    else:
                        task["next_run_at"] = compute_next_run(task["schedule"], after=now_dt)
                    task["last_status"] = "skipped_misfire"
                    task["last_run_id"] = ""
                    task["last_summary"] = ""
                    task["last_result_status"] = "not_run"
                    updated_any = True
                    continue

            due_tasks.append(dict(task))

        if updated_any:
            save_tasks(tasks)

    # 和当轮同人格的约定简报合并。没有简报时优先跟进，简报失败时再单独投递。
    active = runner._get_active_key() if batch and batch.slots and quiet_left <= 0 else None
    pending = active and any(slot.owner == active for slot in batch.slots)
    merge = pending and any(t["session_key"] == active and t["action"]["type"] == "briefing"
                            and "profile_promises" in t["action"]["sources"] for t in due_tasks)
    if pending and not merge:
        runner.run_followups(batch)
    for task in due_tasks:
        tid = task["id"]
        if busy_lock is not None and not busy_lock.acquire(blocking=False):
            break
        claimed = False
        try:
            with _lock:
                # 扫描后可能已有另一轮处理、用户撤权或恢复了备份。旧候选不能继续派发。
                if tid in _running_ids or get_task(tid) != task:
                    continue
                _running_ids.add(tid)
                claimed = True
            res = _execute_task(
                task,
                runner,
                is_manual=False,
                now_ts=now_ts,
                followups=batch if merge else None,
                source_overrides=source_overrides,
            )
            executed.append(res)
        finally:
            if claimed:
                with _lock:
                    _running_ids.discard(tid)
            if busy_lock is not None:
                busy_lock.release()
    if merge:
        runner.run_followups(batch)
    return executed


def run_now_async(task_id: str, runner) -> tuple[bool, str]:
    """手动立即试跑一次（后台线程执行，不改变原定 next_run_at）。"""
    if runner is None:
        return False, "当前没有可用的运行器"
    with _lock:
        task = get_task(task_id)
        if task is None:
            return False, f"找不到定时任务：{task_id}"
        tid = task["id"]
        if tid in _running_ids:
            return False, "该任务正在运行中，请稍候"
        _running_ids.add(tid)

    def _worker() -> None:
        busy_lock = getattr(runner, "_busy", None)
        acquired = False
        try:
            if busy_lock is not None:
                acquired = busy_lock.acquire(timeout=15.0)
                if not acquired:
                    _record_run(
                        {
                            "task_id": tid,
                            "task_name": task.get("name", tid),
                            "at": time.time(),
                            "elapsed": 0.0,
                            "status": "busy",
                            "result_status": "not_run",
                            "summary": "当前正在对话，试跑已跳过，请稍后再试",
                            "manual": True,
                        }
                    )
                    return
            _execute_task(task, runner, is_manual=True)
        finally:
            if acquired and busy_lock is not None:
                busy_lock.release()
            with _lock:
                _running_ids.discard(tid)

    threading.Thread(target=_worker, name=f"sched-run-{tid}", daemon=True).start()
    return True, ""


def start_loop(runner) -> None:
    """启动单后台守护线程（每 30 秒 tick 一次）。"""
    global _loop_started, _loop_thread
    with _lock:
        if _loop_started:
            return
        _loop_started = True

    def _watch() -> None:
        while True:
            time.sleep(TICK_SECONDS)
            try:
                tick(runner)
            except Exception:  # noqa: BLE001 - 定时任务异常不能拖垮服务
                logger.warning("定时调度 tick 出错", exc_info=True)

    _loop_thread = threading.Thread(target=_watch, name="scheduler-watch", daemon=True)
    _loop_thread.start()


def public_view(*, now_ts: float | None = None, owner: str | None = None) -> dict[str, Any]:
    now = time.time() if now_ts is None else float(now_ts)
    active = memory_profile.active_key() if owner is None else owner
    tasks = load_tasks()
    enriched: list[dict[str, Any]] = []
    for task in tasks:
        if task.get("last_run_id") and task["session_key"] != active:
            task = dict(task, last_run_at=0.0, last_run_id="", last_summary="", last_status="", last_result_status="")
        nxt = float(task.get("next_run_at") or 0.0)
        countdown = max(0, int(nxt - now)) if (task.get("enabled") and nxt > now) else 0
        enriched.append(
            {
                **task,
                "schedule_label": describe_schedule(task["schedule"]),
                "countdown_seconds": countdown,
                "running": task["id"] in _running_ids,
            }
        )
    return {
        "tasks": enriched,
        "runs": [run for run in load_runs() if not run.get("owner") or run["owner"] == active],
        "presets": PRESETS,
        "active_session": active,
    }


__all__ = [
    "ACTION_TYPES",
    "BRIEFING_SOURCES",
    "CONFIG_FILE",
    "MIN_INTERVAL_MINUTES",
    "MISFIRE_POLICIES",
    "MISFIRE_WINDOW_SECONDS",
    "PRESETS",
    "RUNS_FILE",
    "SCHEDULE_KINDS",
    "collect_briefing_sources",
    "compose_briefing_prompt",
    "compute_next_run",
    "delete_task",
    "describe_schedule",
    "get_task",
    "load_runs",
    "load_tasks",
    "public_view",
    "run_now_async",
    "save_tasks",
    "start_loop",
    "tick",
    "toggle_task",
    "upsert_task",
]
