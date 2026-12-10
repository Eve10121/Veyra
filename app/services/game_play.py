"""L1 多游戏游玩服务：持有 GamePlayEngine 单例并对接 DecisionClient、game_lock 与桌宠气泡。"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
from typing import Any, Callable

from agent_core.decision import (
    DEFAULT_DECISION_BASE_URL,
    DEFAULT_DECISION_MODEL,
    DecisionClient,
)
from paths import DATA_DIR
from services import game_lock

logger = logging.getLogger("services.game_play")

_LOCK = threading.Lock()
_ENGINE = None
_LAST_CLIENT_KEY: tuple[str, str, str, str, str, float] | None = None


def _ensure_ext_path() -> None:
    ext_root = str(DATA_DIR / "extensions")
    if ext_root not in sys.path:
        sys.path.insert(0, ext_root)


def _build_decision_client(settings) -> DecisionClient | None:
    if settings is None:
        return None
    base = (
        str(getattr(settings, "decision_base_url", "") or "").strip()
        or DEFAULT_DECISION_BASE_URL
    ).rstrip("/")
    key = str(getattr(settings, "decision_api_key", "") or "").strip()
    if not key and base == str(getattr(settings, "base_url", "") or "").strip().rstrip("/"):
        key = str(getattr(settings, "api_key", "") or "").strip()
    if not key and base == str(getattr(settings, "summary_base_url", "") or "").strip().rstrip("/"):
        key = str(getattr(settings, "summary_api_key", "") or "").strip()
    if not key:
        return None
    model = (
        str(getattr(settings, "decision_model", "") or "").strip()
        or DEFAULT_DECISION_MODEL
    )
    timeout = max(
        10.0,
        float(getattr(settings, "decision_timeout", 10.0) or 10.0),
    )
    proxy_mode = str(getattr(settings, "proxy_mode", "system") or "system")
    proxy_url = str(getattr(settings, "proxy_url", "") or "")
    return DecisionClient(
        base_url=base,
        api_key=key,
        model=model,
        timeout=timeout,
        proxy_mode=proxy_mode,
        proxy_url=proxy_url,
    )


def get_engine(
    *,
    settings=None,
    bubble_sink: Callable[[str], None] | None = None,
):
    """返回全局 GamePlayEngine 单例；按最新 settings 同步 DecisionClient。"""
    global _ENGINE, _LAST_CLIENT_KEY
    with _LOCK:
        if _ENGINE is None:
            _ensure_ext_path()
            from game_player.adapters.slay_the_spire import SlayTheSpireAdapter
            from game_player.coach import GameCoach
            from game_player.engine import GamePlayEngine

            coach = GameCoach(bubble_sink=bubble_sink)
            eng = GamePlayEngine(coach=coach, lock_module=game_lock)
            eng.register(SlayTheSpireAdapter())
            _ENGINE = eng
        elif bubble_sink is not None and _ENGINE.coach._bubble_sink is None:
            _ENGINE.coach._bubble_sink = bubble_sink

        if settings is not None:
            client_key = (
                str(getattr(settings, "decision_base_url", "") or ""),
                str(getattr(settings, "decision_api_key", "") or ""),
                str(getattr(settings, "decision_model", "") or ""),
                str(getattr(settings, "proxy_mode", "system") or "system"),
                str(getattr(settings, "proxy_url", "") or ""),
                float(getattr(settings, "decision_timeout", 10.0) or 10.0),
            )
            if client_key != _LAST_CLIENT_KEY:
                _ENGINE.set_decision_client(_build_decision_client(settings))
                _LAST_CLIENT_KEY = client_key
        return _ENGINE


def reset_engine() -> None:
    """仅用于单元测试重置单例。"""
    global _ENGINE, _LAST_CLIENT_KEY
    with _LOCK:
        _ENGINE = None
        _LAST_CLIENT_KEY = None


def step(
    game_id: str,
    raw: dict[str, Any],
    *,
    settings=None,
    bubble_sink: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    eng = get_engine(settings=settings, bubble_sink=bubble_sink)
    return asyncio.run(eng.step(game_id, raw))


def set_mode(game_id: str, mode: str) -> tuple[bool, str]:
    eng = get_engine()
    return eng.set_mode(game_id, mode)


def set_hint(hint: str, game_id: str = "") -> tuple[bool, str]:
    eng = get_engine()
    gid = str(game_id or "").strip()
    if not gid:
        st = eng.status()
        gid = str(st.get("active_game") or "slay_the_spire")
    if eng.get_adapter(gid) is None:
        return False, f"未注册的游戏适配器：{gid}"
    cleaned = eng.coach.set_user_hint(gid, hint)
    if not cleaned:
        return True, f"已清空 {gid} 的实时策略指导"
    return True, f"已注入 {gid} 策略指导：{cleaned}"


def status(game_id: str = "") -> dict[str, Any]:
    eng = get_engine()
    return eng.status(game_id)
