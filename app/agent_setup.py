"""把 Settings 装配成一个渠道无关的 Agent。

`chat_local.py`（终端）和 `chat_web.py`（网页窗口）共用这一份装配逻辑：
人设、记忆、表情库、skills/ 目录里的工具，都走和 dispatcher 一样的构造方式，
区别只在"渠道"（怎么收、怎么发）。
"""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path

from agent_core import skill
from agent_core.android.emulator import EmulatorController
from agent_core.decision import decision_client
from agent_core.llm import DeepSeekClient
from agent_core.memory import Summarizer

from agent_core.engine.agent import Agent
from agent_core.engine.memory import Memory

from ext_tools import ExtToolRegistry
from services import extensions as ext_assets
from services import kb_tools
from services import mcp_hub
from services import game_tools, schedule_tools, task_tools
from services import memory_profile
from services import narration
from services import turn_guards as _turn_guards
from services.prompt_rules import (  # noqa: F401 - 向下兼容重导出
    EMOTION_RULES,
    MAIN_SESSION_KEY,
    TURN_RULES,
    bot_display_name,
    clean_search_query,
    compose_system_prompt,
    emotion_rules,
    turn_rules_for,
    wrap_system_prompt,
)
from services.search_client import (  # noqa: F401 - 向下兼容重导出
    PetSearchClient,
    probe_search,
)
from services.turn_guards import (  # noqa: F401 - 向下兼容重导出
    BODY_ACT_HINTS,
    BODY_MOVE_HINTS,
    CUA_ACTION_HINTS,
    CUA_HINTS,
    CUA_VIEW_HINTS,
    DESKTOP_NOUNS,
    EXTRA_SEARCH_HINTS,
    _cua_actually_enabled,
    _cua_nudge_plan,
    body_action_for,
    body_wants,
    cua_talks_desktop,
    cua_view_only,
    cua_wants,
    daily_tool_name,
    disable_auto_search,
    enable_body_nudge,
    enable_game_daily_direct,
    enable_power_nudge,
    enable_tool_markup_guard,
    game_daily_tools,
    gate_pre_actions,
    looks_like_game_daily,
    widen_search_hints,
)
from services.turn_memory import (  # noqa: F401 - 向下兼容重导出
    LocalHost,
    TurnSummaryMemory,
    summary_client,
)

APP_DIR = Path(__file__).resolve().parent

logger = logging.getLogger("agent_setup")

_CUA_NUDGE_PATCHED = False


def enable_cua_nudge() -> None:
    """保持与测试替身及重入守卫兼容的本地包装入口。"""
    global _CUA_NUDGE_PATCHED
    if _CUA_NUDGE_PATCHED:
        return
    if _turn_guards.enable_cua_nudge(force=True):
        _CUA_NUDGE_PATCHED = True


def build_agent(settings, *, host=None) -> Agent:
    # 本地扩展（data\extensions）：启用的才加载；环境说明注入提示词，工具接在内核工具之后
    widen_search_hints()
    disable_auto_search()
    enable_tool_markup_guard()
    enable_cua_nudge()
    enable_body_nudge()
    enable_power_nudge()
    enable_game_daily_direct()
    gate_pre_actions()
    runtimes = ext_assets.load_runtimes()
    runtimes = [*runtimes, *task_tools.active_runtimes()]
    try:
        runtimes = [*runtimes, *kb_tools.active_runtimes(settings)]
    except Exception:  # noqa: BLE001 - 知识库工具装配失败不能拖垮整个 Agent
        logger.warning("装配本地知识库工具失败（其余扩展不受影响）", exc_info=True)
    try:
        runtimes = [*runtimes, *schedule_tools.active_runtimes()]
    except Exception:  # noqa: BLE001 - 定时任务工具装配失败不能拖垮整个 Agent
        logger.warning("装配定时任务工具失败（其余扩展不受影响）", exc_info=True)
    try:
        runtimes = [*runtimes, *game_tools.active_runtimes()]
    except Exception:  # noqa: BLE001 - 游戏队列工具装配失败不能拖垮整个 Agent
        logger.warning("装配游戏队列工具失败（其余扩展不受影响）", exc_info=True)
    try:
        runtimes = [*runtimes, *mcp_hub.active_runtimes()]
    except Exception:  # noqa: BLE001 - MCP 坏了不能拖垮整个 Agent
        logger.warning("装配 MCP 工具失败（其余扩展不受影响）", exc_info=True)
    prompt = ext_assets.env_prompt(runtimes)
    settings = replace(
        settings, system_prompt=compose_system_prompt(settings.system_prompt, prompt)
    )
    if _cua_actually_enabled(runtimes):
        settings = replace(settings, tool_rounds=max(24, int(settings.tool_rounds or 6)))
        logger.info("电脑操作已开：工具轮数 %s", settings.tool_rounds)
    llm = narration.wrap(DeepSeekClient(settings))
    skill.load(APP_DIR / "skills")
    phone = None
    emulator = None
    if settings.android_enabled:
        emulator = EmulatorController(settings)

    tools = ExtToolRegistry(
        settings,
        host=host or LocalHost(),
        runtimes=runtimes,
        phone=phone,
        emulator=emulator,
        search=PetSearchClient(settings, name=bot_display_name(settings)),
    )
    every = int(getattr(settings, "memory_summary_every", 0) or 0)
    memory = TurnSummaryMemory(settings, llm) if every > 0 else Memory(settings, llm)
    summary_llm = summary_client(settings)
    if summary_llm is not None and memory.summarizer is not None:
        memory.summarizer = Summarizer(summary_llm, settings)
        logger.info("摘要走副 API：%s / %s", settings.summary_base_url, summary_llm.model)
    if getattr(memory, "facts_llm", None) is None:
        memory.facts_llm = summary_llm or llm
    logger.info(
        "记忆压缩：%s（摘要上限 %s 字）",
        f"每 {every} 条压一次" if every > 0 else f"按 token 占窗口 {settings.memory_archive_ratio:.0%}",
        settings.summary_max_chars,
    )
    logger.info(
        "事实档案：%s",
        "开（每 20 条摘要后抽一次）" if getattr(memory, "facts_llm", None) else "关",
    )
    decision_llm = decision_client(settings)
    if decision_llm is not None:
        logger.info(
            "决策小模型（Jev）：开（%s / %s，阈值 %.2f）",
            decision_llm.endpoint,
            decision_llm.model,
            decision_llm.threshold,
        )
    agent = Agent(
        settings,
        llm,
        decision_llm=decision_llm,
        tools=tools,
        memory=memory,
    )
    logger.info(
        "长期档案：按当前这句话挑几条注入（%s 在册 %s 条）",
        memory_profile.active_key(),
        len(memory_profile.items(memory_profile.active_key())),
    )
    probe_search(settings)
    return agent
