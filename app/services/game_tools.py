r"""多游戏日常队列对话工具：`game_queue_run` / `game_queue_status` / `game_queue_stop`。

权限拆分：
- `game_queue_status` 为只读查询（`chat_safe=True`），纯聊天与工作模式均可用；
- `game_queue_run` / `game_queue_stop` 属于动手类工具（`chat_safe=False`），
  仅工作任务模式或显式勾选「允许工作工具」的定时任务可调用。
"""

from __future__ import annotations

from services import game_queue, game_reports
from services.extensions import ExtensionRuntime, ExtensionTool

ENV_PROMPT_READ = (
    "你可以使用 `game_queue_status` 查询今日游戏日常队列的进度、已完成/待执行列表和最近战报。"
    "汇报今日队列进度时，只统计「队列内游戏」；「已关闭队列开关（未入队）」的游戏是主人主动排除的，"
    "不要说它们「还差」「没跑」或「没落地」，也不要把它们算进今日待完成任务。"
)

ENV_PROMPT_WORK = (
    "当主人要一次性清多个游戏的日常（如「把今天日常队列跑一遍」「帮我清方舟和鸣潮日常」），"
    "使用 `game_queue_run` 启动多游戏队列；要停止当前队列时使用 `game_queue_stop`。"
    "跑整条日常队列时默认 `force=false` 跳过今日已完成；当主人明确点名跑某款已完成游戏或要求重跑时传 `force=true`。"
    "同一对话回合内某款游戏已经实际跑过日常（无论成功或失败），不要再重复调用该游戏的日常工具，"
    "也不要用 `game_queue_run` 绕道重跑；失败时直接把上一步的结果和失败步骤告诉主人，由他决定是否重跑。"
    "如果主人明确只提单个已装扩展的高阶能力（如查星铁面板、改 M7A 配置），继续用对应扩展工具。"
)


def active_runtimes() -> list[ExtensionRuntime]:
    def _status() -> str:
        st = game_queue.QUEUE.status()
        items = game_queue.QUEUE.manager_items()
        lines = [
            f"业务日期：{st['business_date']}（每日 {st['reset_hour']:02d}:00 刷新）",
            f"今日进度：{st['done_today']}/{st['total_in_queue']}",
            f"队列状态：{'运行中（当前：' + (st['current_name'] or st['current_id']) + '）' if st['running'] else '空闲'}",
        ]
        if items:
            status_map = {
                "running": "运行中",
                "done": "今日已完成",
                "pending": "待执行",
                "failed": "上次失败",
                "needs_setup": "待初始化",
                "not_installed": "未安装",
            }
            queued_items = [it for it in items if it.get("in_queue")]
            paused_items = [it for it in items if not it.get("in_queue")]
            if queued_items:
                lines.append(f"队列内游戏（主人已开启，共 {len(queued_items)} 款）：")
                for it in queued_items:
                    tag = status_map.get(it["status"], it["status"])
                    lines.append(f"- {it['name']}（{it['id']}）：{tag}")
            else:
                lines.append("队列内游戏：无（当前没有勾选加入队列的游戏）")
            if paused_items:
                lines.append("已关闭队列开关（主人未勾选，不参与今日队列，勿当作未完成项催促）：")
                for it in paused_items:
                    lines.append(f"- {it['name']}（{it['id']}）：未加入队列（已关开关）")
        else:
            lines.append("当前还没有添加任何游戏。")

        recent = game_reports.list_reports(limit=5)
        if recent:
            in_queue_ids = {it["id"] for it in items if it.get("in_queue")}
            today_reports = [
                rep
                for rep in recent
                if rep.get("business_date") == st["business_date"]
                and (not in_queue_ids or rep.get("game_id") in in_queue_ids)
            ]
            if today_reports:
                lines.append("今日队列战报：")
                for rep in today_reports:
                    flag = "成功" if rep.get("ok") else "失败"
                    lines.append(
                        f"- [{rep.get('started_at', '')}] {rep.get('name', rep.get('game_id'))}：{flag}"
                        f"（{rep.get('duration_s', 0)}s）{str(rep.get('summary') or '')[:80]}"
                    )
        return "\n".join(lines)

    def _run(games: str = "", force: bool | str = False) -> str:
        raw = str(games or "").strip()
        wanted = [seg.strip() for seg in raw.replace("，", ",").split(",") if seg.strip()] if raw else None
        if isinstance(force, bool):
            force_flag = force
        else:
            force_flag = str(force or "").strip().lower() in ("true", "1", "yes")
        ok, message = game_queue.QUEUE.start(wanted, force=force_flag)
        if ok:
            return message
        if "已阻止重复启动" in message:
            # 同回合防重入拦截：原样把明确文案交给模型，别再说成普通启动失败
            return message
        reply = f"未能启动队列：{message}"
        if not force_flag and "已完成" in message:
            reply += "（如需强制重跑，请传 force=true 再调用 game_queue_run）"
        return reply

    def _stop() -> str:
        ok, message = game_queue.QUEUE.stop()
        return message if ok else f"停止失败：{message}"

    read_rt = ExtensionRuntime(
        name="game_queue_read",
        version="1",
        description="多游戏日常队列只读查询",
        chat_safe=True,
        env_prompt=ENV_PROMPT_READ,
        tools=[
            ExtensionTool(
                ext="game_queue",
                name="game_queue_status",
                description="查询多游戏日常队列的当前进度、今日已完成/待跑列表以及最近战报。",
                parameters={},
                required=[],
                handler=_status,
                risk="safe",
            )
        ],
    )

    work_rt = ExtensionRuntime(
        name="game_queue_work",
        version="1",
        description="多游戏日常队列执行控制",
        chat_safe=False,
        env_prompt=ENV_PROMPT_WORK,
        tools=[
            ExtensionTool(
                ext="game_queue",
                name="game_queue_run",
                description=(
                    "启动全部或指定几款游戏日常队列。games 留空表示按队列顺序跑全部未完成游戏，"
                    "也可传逗号分隔的游戏名或 ID（如 maa,okww）。跑整条日常队列默认 force=false 跳过今日已完成；"
                    "当主人明确点名跑某款已完成游戏或要求重跑时传 force=true。"
                ),
                parameters={
                    "games": "可选：逗号分隔的游戏 ID 或名称（留空则运行队列中全部今日未完成的游戏）",
                    "force": "可选：是否强制重跑今日已完成的游戏（true/false，默认 false；点名重跑某款已完成游戏时传 true）",
                },
                required=[],
                handler=_run,
                risk="safe",
            ),
            ExtensionTool(
                ext="game_queue",
                name="game_queue_stop",
                description="停止当前正在运行的游戏日常队列及当前脚本进程。",
                parameters={},
                required=[],
                handler=_stop,
                risk="safe",
            ),
        ],
    )
    return [read_rt, work_rt]
