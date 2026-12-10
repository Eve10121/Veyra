"""多游戏游玩扩展对外暴露的对话工具。"""

from __future__ import annotations

import logging

logger = logging.getLogger("game_player.tools")


def _service():
    from services import game_play

    return game_play


def game_play_control(ctx, game_id: str = "slay_the_spire", mode: str = "auto") -> str:
    gid = str(game_id or "slay_the_spire").strip()
    target = str(mode or "").strip().lower()
    ok, msg = _service().set_mode(gid, target)
    return msg if ok else f"切换失败：{msg}"


def game_play_hint(ctx, hint: str = "", game_id: str = "") -> str:
    ok, msg = _service().set_hint(str(hint or ""), game_id=str(game_id or ""))
    return msg if ok else f"注入指导失败：{msg}"


def game_play_status(ctx, game_id: str = "") -> str:
    st = _service().status(str(game_id or ""))
    gid = st.get("active_game") or "无"
    mode = st.get("mode") or "manual"
    coach = st.get("coach") or {}
    last = st.get("last") or {}
    parts = [f"游戏：{gid}", f"模式：{mode}"]
    if coach.get("user_hint"):
        parts.append(f"当前指导：{coach['user_hint']}")
    if last.get("command"):
        parts.append(
            f"最近决策：{last['command']}（来源 {last.get('source', '?')}，置信度 {last.get('confidence', 0)}）"
        )
    elif last.get("screen_type"):
        parts.append(f"当前界面：{last['screen_type']}")
    return "；".join(parts)
