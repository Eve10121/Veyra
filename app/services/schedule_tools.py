r"""定时任务对话工具：`schedule_list` / `schedule_create` / `schedule_toggle` / `schedule_delete`。

全部为 `chat_safe=True`、`risk="safe"`，纯聊天与工作模式均可用。
通过对话创建的定时任务强制默认 `allow_work_tools=False`（只读安全边界），
如需开启电脑操作/游戏脚本等工作工具，请用户在「习惯 → 定时任务」面板中手动勾选。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from services import memory_profile, scheduler
from services.extensions import ExtensionRuntime, ExtensionTool

ENV_PROMPT = (
    "你可以使用 `schedule_list`、`schedule_create`、`schedule_toggle`、`schedule_delete` "
    "帮用户管理每日简报与定时任务（例如每天早上八点半发带天气和待办的早安简报、每周一追踪资讯等）。"
    "如果是单句短时口头提醒（如 10 分钟后提醒喝水），优先继续用轻量的 reminder 扩展。"
)


def _fmt_ts(ts: float) -> str:
    if not ts or ts <= 0:
        return "无"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def active_runtimes() -> list[ExtensionRuntime]:
    def _list() -> str:
        tasks = scheduler.load_tasks()
        if not tasks:
            return "当前还没有配置任何定时任务。"
        lines = [f"共有 {len(tasks)} 个定时任务："]
        for idx, t in enumerate(tasks, start=1):
            state = "启用" if t.get("enabled") else "已暂停"
            sched = scheduler.describe_schedule(t["schedule"])
            nxt = _fmt_ts(float(t.get("next_run_at") or 0.0)) if t.get("enabled") else "—"
            mode = "简报" if (t.get("action") or {}).get("type") == "briefing" else "智能体指令"
            lines.append(
                f"{idx}. [{t['id']}] {t['name']}（{state}｜{sched}｜{mode}｜下次：{nxt}）"
            )
        return "\n".join(lines)

    def _create(
        name: str = "",
        kind: str = "daily",
        at: str = "08:30",
        prompt: str = "",
        action_type: str = "briefing",
        sources: str = "weather,todo,profile_promises",
        days: str = "",
        interval_minutes: Any = 0,
        run_at: str = "",
        web_queries: str = "",
    ) -> str:
        payload = {
            "name": str(name or "").strip(),
            "enabled": True,
            "session_key": memory_profile.active_key(),
            "schedule": {
                "kind": str(kind or "daily").strip().lower(),
                "at": str(at or "").strip(),
                "days": days,
                "interval_minutes": interval_minutes,
                "run_at": str(run_at or "").strip(),
            },
            "action": {
                "type": str(action_type or "briefing").strip().lower(),
                "sources": sources,
                "web_queries": web_queries,
                "prompt": str(prompt or "").strip(),
            },
            # 安全边界：对话创建强制默认只读模式
            "allow_work_tools": False,
            "respect_quiet": True,
            "misfire": "run_once_within_2h",
        }
        ok, err, task = scheduler.upsert_task(payload)
        if not ok or task is None:
            return f"创建定时任务失败：{err}"
        sched = scheduler.describe_schedule(task["schedule"])
        nxt = _fmt_ts(float(task.get("next_run_at") or 0.0))
        return (
            f"已创建定时任务「{task['name']}」（ID: {task['id']}），"
            f"周期：{sched}，下次执行：{nxt}（默认只读模式）。"
        )

    def _toggle(id_or_name: str = "", enabled: Any = True) -> str:
        raw_en = str(enabled).strip().lower()
        flag = raw_en not in ("0", "false", "no", "off", "停用", "暂停", "关")
        ok, err, task = scheduler.toggle_task(id_or_name, flag)
        if not ok or task is None:
            return f"操作失败：{err}"
        nxt = _fmt_ts(float(task.get("next_run_at") or 0.0))
        if task["enabled"]:
            return f"已启用定时任务「{task['name']}」，下次执行：{nxt}。"
        return f"已暂停定时任务「{task['name']}」。"

    def _delete(id_or_name: str = "") -> str:
        ok, err = scheduler.delete_task(id_or_name)
        if not ok:
            return f"删除失败：{err}"
        return f"已删除定时任务「{id_or_name}」。"

    tools = [
        ExtensionTool(
            ext="scheduler",
            name="schedule_list",
            description="列出全部定时任务与每日简报的状态、周期和下次执行时间。",
            parameters={},
            required=[],
            handler=_list,
            risk="safe",
        ),
        ExtensionTool(
            ext="scheduler",
            name="schedule_create",
            description="创建一个新的定时任务或每日简报（默认只读安全模式）。",
            parameters={
                "name": "任务名称，例如「每日早安简报」",
                "kind": "周期类型：once / daily / weekdays / weekends / weekly / interval",
                "at": "24小时制时间 HH:MM（daily/weekdays/weekends/weekly 用，如 08:30）",
                "prompt": "到点后的整理口吻或执行指令",
                "action_type": "可选：briefing（结构化简报，默认）或 agent_prompt（自由智能体任务）",
                "sources": "可选：简报数据源，逗号分隔，可选 weather,todo,profile_promises,kb_recent",
                "days": "可选：weekly 时的星期几，逗号分隔（1=周一 … 7=周日，如 1,3,5）",
                "interval_minutes": "可选：interval 时的间隔分钟数（至少 15）",
                "run_at": "可选：once 时的定点时间 YYYY-MM-DD HH:MM",
                "web_queries": "可选：简报附带的搜索关键词（最多 2 条，换行分隔）",
            },
            required=["name", "kind"],
            handler=_create,
            risk="safe",
        ),
        ExtensionTool(
            ext="scheduler",
            name="schedule_toggle",
            description="启用或暂停指定的定时任务。",
            parameters={
                "id_or_name": "定时任务的 ID 或名称",
                "enabled": "true 启用 / false 暂停",
            },
            required=["id_or_name", "enabled"],
            handler=_toggle,
            risk="safe",
        ),
        ExtensionTool(
            ext="scheduler",
            name="schedule_delete",
            description="删除指定的定时任务。",
            parameters={
                "id_or_name": "定时任务的 ID 或名称",
            },
            required=["id_or_name"],
            handler=_delete,
            risk="safe",
        ),
    ]

    return [
        ExtensionRuntime(
            name="scheduler",
            version="builtin",
            description="核心定时任务与每日简报（schedule_*）",
            env_prompt=ENV_PROMPT,
            chat_safe=True,
            hide_tools=[],
            tools=tools,
        )
    ]


__all__ = ["ENV_PROMPT", "active_runtimes"]
