"""只有伙伴本人发起的对话可以提出委托。写操作由页面提交版本化确认。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta

from services import scheduler, task_plans
from services.extensions import ExtensionRuntime, ExtensionTool

_turn = ContextVar("personal_task_turn", default=None)


@contextmanager
def user_turn(bridge, owner):
    token = _turn.set((bridge, owner))
    try:
        yield
    finally:
        _turn.reset(token)


def _host():
    bound = _turn.get()
    if not bound or scheduler.current_call.get() or bound[0].active_key != bound[1]:
        raise PermissionError("仅在当前伙伴的本人对话中使用委托")
    bridge = bound[0]
    if not available():
        raise PermissionError("伙伴委托已关闭，可在任务中心重新开启")
    return bridge, bridge.personal_tasks()


def available():
    bound = _turn.get()
    if not bound or bound[0].active_key != bound[1] or scheduler.current_call.get():
        return False
    store = bound[0].task_store
    try:
        return store is not None and store.settings()["enabled"]
    except sqlite3.Error:
        # 工具列表也用于普通聊天。临时读不到任务库时只隐藏委托工具。
        return False


def _create(goal="", criteria="", steps="", due_at="", follow_up_at="", cadence="none",
            reminder_until="", utc_offset=""):
    bridge, service = _host()
    if not goal or not criteria:
        return "请先明确委托目标与完成条件。"
    if isinstance(steps, str):
        try:
            steps = json.loads(steps)
        except ValueError:
            return "请给出步骤 JSON 数组。"
    did = service.draft(dict(goal=goal, criteria=criteria, steps=steps, due_at=due_at, follow_up_at=follow_up_at,
                             cadence=cadence, reminder_until=reminder_until, utc_offset=utc_offset))
    task_plans.notify(bridge, service.owner, did, action="draft")
    missing = [s["title"] for s in steps if s.get("tool") and not s.get("target")]
    return ("已提供待确认草稿，请主人检查日期、步骤和资料。尚未建单、读取或设置主动提醒。"
            + ("待选择资料或游戏：" + "、".join(missing) if missing else ""))


def _describe(t):
    date = task_plans.wall_time(t["follow_up_at"], t["utc_offset"]) or "无"
    if t["follow_up_at"] and not t["followup_enabled"]:
        date += "（未启用，请本人重新确认）"
    return (f"{t['goal']}（ID {t['id']}，{t['status']}，{t['done']}/{t['total']}，"
            f"下一步 {t['next_title'] or '无'}，下次跟进 {date} UTC{t['utc_offset']}）")


def _query(query="", action="show", when=""):
    bridge, service = _host()
    key = str(query or "").strip()
    tasks = service.plans()
    by_id = [t for t in tasks if t["id"] == key]
    matches = by_id or [t for t in tasks if key.casefold() in t["goal"].casefold()]
    if not key and action != "show":
        matches = [t for t in matches if t["status"] not in task_plans.TERMINAL]
    if not matches:
        return "没有找到对应的已确认委托。可在任务中心检查待确认草稿。"
    if len(matches) != 1:
        return ("有多项匹配，请先让主人选定，不要自行决定或执行。\n"
                + "\n".join(_describe(t) for t in matches[:20]))
    task = matches[0]
    tid = task["id"]
    if action not in ("show", "edit", "reschedule", "mute_today", "silence", "pause", "resume",
                      "continue", "complete", "cancel"):
        return "不支持此委托操作"
    if action in ("mute_today", "silence") and not task["followup_enabled"]:
        return "当前没有启用跟进。"
    if action == "mute_today" and (task["muted_until"] or 0) > service._clock():
        return "这项委托今天已静默。"
    if action == "reschedule" and when in ("明晚", "改明晚", "明晚再说"):
        offset = task["utc_offset"]
        tomorrow = datetime.fromtimestamp(service._clock(), task_plans._zone(offset)) + timedelta(days=1)
        hour = task["reminder_time"] or task_plans.wall_time(task["follow_up_at"], offset)[11:]
        if not hour or hour < "17:00":
            return "请确认明晚几点跟进。"
        when = tomorrow.strftime("%Y-%m-%dT") + hour
    if action == "reschedule" and not when:
        return "请确认新的跟进日期和时间。"
    if action == "continue":
        action = "resume" if task["status"] == "paused" else "advance" if task["next_tool"] else "show"
    task_plans.notify(bridge, service.owner, tid, version=task["version"], action=action, when=when)
    if action != "show":
        return _describe(task) + "\n已展示操作卡，等待本人确认。此时不能宣称已经修改、完成或执行。"
    detail = service.detail(tid)
    last = detail["runs"][0] if detail["runs"] else {}
    return (_describe(task) + "\n" + service.context(tid, task["version"])
            + "\n最近结果：" + (last.get("error") or last.get("summary") or "暂无"))


def active_runtimes():
    prompt = (
        "仅当本轮有 task_create 和 task_query 工具时使用伙伴委托。未启用时可在任务中心开启。"
        "只在主人明确委托持续推进、分步执行的事项时调用 task_create 提出草稿。普通闲聊、记忆和单次提醒不建委托。"
        "日期按当前本地时间换成具体年月日，提醒截止与事项时间分开，时间有歧义先问。"
        "例如面试准备先用 kb_read 整理岗位要求，再用 kb_read 根据前步成果对照简历提出建议，再由本人参与模拟面试。"
        "每步一个文件，不知道准确文件就把 target 留空让本人选，不要提前读取资料。"
        "查询进度或换话题后继续用 task_query，按实际成果回答。同名先让本人选择。改明晚只改这次跟进。"
        "用户说继续模拟面试，取得已有成果后直接提出第一个问题，每轮等本人回答，不替本人完成。"
        "委托跟进用 task_query 提议修改，今天别再提醒用 mute_today，明晚再说用 reschedule 并填明晚，"
        "停止跟进用 silence，取消这件事用 cancel。所有修改等主人在卡片上确认，不另建提醒或定时任务。"
    )
    return [ExtensionRuntime(name="personal_tasks", description="伙伴委托", chat_safe=True, env_prompt=prompt, tools=[
        ExtensionTool(ext="personal_tasks", name="task_create", description="提出可编辑委托草稿，等待本人选择文件并确认。",
                      parameters={
                          "goal": "目标", "criteria": "完成条件",
                          "steps": 'JSON 数组，每步 { "title":"名称", "criteria":"判据", "tool":"", "target":"" }。'
                                   "本人参与时 tool 为空，kb_read 对应 库ID:相对路径，game_queue_run 对应单个游戏 ID。",
                          "due_at": "事项时间 YYYY-MM-DDTHH:MM", "utc_offset": "如 +08:00，默认本地",
                          "follow_up_at": "下次跟进 YYYY-MM-DDTHH:MM", "cadence": "none / once / daily",
                          "reminder_until": "停止跟进 YYYY-MM-DDTHH:MM",
                      }, required=["goal", "criteria", "steps"], handler=_create),
        ExtensionTool(ext="personal_tasks", name="task_query",
                      description="查询已确认委托和成果，继续对话或向本人提出修改卡。仅用户可以确认。",
                      parameters={"query": "委托 ID 或目标关键词。留空列出全部",
                                  "action": "show 查询 / continue 继续 / edit 编辑 / reschedule 改期 / mute_today 今天静默 / "
                                            "silence 停止跟进 / pause 暂停 / resume 恢复 / complete 确认本人步骤 / cancel 取消",
                                  "when": "改期时填 YYYY-MM-DDTHH:MM 或 明晚"},
                      required=[], handler=_query),
    ])]
