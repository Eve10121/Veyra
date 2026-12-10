"""System 2 策略教练：维护策略备忘、用户插嘴与异步人设桌宠播报。"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from .protocol import GameObservation

logger = logging.getLogger("game_player.coach")

MAX_MEMO_CHARS = 200
MAX_BUBBLE_CHARS = 30
DEFAULT_BUBBLE_COOLDOWN = 15.0
FORCE_MILESTONES = frozenset({"user_hint", "game_over"})

MILESTONE_LINES: dict[str, str] = {
    "boss_encounter": "遇到 Boss 了，这把认真打。",
    "boss_relic": "Boss 遗物三选一，挑个最契合流派的。",
    "low_hp": "血量有点危险，先稳住防线。",
    "combat_start": "开战了，先看对面意图。",
    "user_hint": "收到指导，下一手照办。",
    "game_over": "这局结束了，复盘一下下把再来。",
}


class GameCoach:
    """维护单局策略备忘与用户实时指导，并在关键节点限频推送桌宠气泡。"""

    def __init__(
        self,
        *,
        bubble_sink: Callable[[str], None] | None = None,
        narrator: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
        cooldown_seconds: float = DEFAULT_BUBBLE_COOLDOWN,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._bubble_sink = bubble_sink
        self._narrator = narrator
        self._cooldown = max(0.0, float(cooldown_seconds))
        self._clock = clock or time.monotonic
        self._memos: dict[str, str] = {}
        self._hints: dict[str, str] = {}
        self._pending_hint_games: set[str] = set()
        self._last_bubble_ts: float = -1e9
        self._lock = threading.Lock()
        self._in_flight = False
        self._current_screen: dict[str, str] = {}

    def note_screen(self, game_id: str, screen_type: str) -> None:
        """记录当前最新画面类型，用于丢弃已过时的延迟气泡。"""
        with self._lock:
            self._current_screen[game_id] = str(screen_type or "")

    def set_narrator(
        self, narrator: Callable[[dict[str, Any]], dict[str, Any] | None] | None
    ) -> None:
        self._narrator = narrator

    def strategy_memo(self, game_id: str) -> str:
        return self._memos.get(game_id, "")

    def set_strategy_memo(self, game_id: str, memo: str) -> str:
        cleaned = " ".join(str(memo or "").split())[:MAX_MEMO_CHARS]
        self._memos[game_id] = cleaned
        return cleaned

    def user_hint(self, game_id: str) -> str:
        return self._hints.get(game_id, "")

    def set_user_hint(self, game_id: str, hint: str) -> str:
        cleaned = " ".join(str(hint or "").split())[:MAX_MEMO_CHARS]
        self._hints[game_id] = cleaned
        if cleaned:
            self._pending_hint_games.add(game_id)
            self._emit_bubble(f"收到：{cleaned[:26]}", force=True)
        else:
            self._pending_hint_games.discard(game_id)
        return cleaned

    def clear_hint(self, game_id: str) -> None:
        self._hints.pop(game_id, None)
        self._pending_hint_games.discard(game_id)

    def maybe_announce(self, obs: GameObservation, *, chosen_desc: str = "") -> str | None:
        """在 milestone 非空或刚收到新插嘴时播报桌宠气泡，绝不阻塞出牌循环。

        - 未注入 narrator：同步推送 MILESTONE_LINES 静态文案；
        - 已注入 narrator：单飞后台线程异步生成人设气泡并刷新 strategy_memo，
          异常或超时时静默回退静态文案；
        - user_hint 与 game_over 允许跳过冷却立即回应。
        """
        milestone = (obs.milestone or "").strip()
        if not milestone and obs.game_id in self._pending_hint_games:
            milestone = "user_hint"
        if not milestone:
            return None
        self._pending_hint_games.discard(obs.game_id)

        fallback_line = MILESTONE_LINES.get(milestone)
        if not fallback_line:
            fallback_line = f"{milestone}：{chosen_desc[:24]}" if chosen_desc else milestone
        force = milestone in FORCE_MILESTONES

        narrator = self._narrator
        if narrator is None:
            return self._emit_bubble(fallback_line, force=force)

        now = self._clock()
        with self._lock:
            if not force and (now - self._last_bubble_ts) < self._cooldown:
                return None
            if self._in_flight:
                return None
            self._in_flight = True
            self._last_bubble_ts = now

        payload = {
            "game_id": obs.game_id,
            "milestone": milestone,
            "screen_type": obs.screen_type,
            "facts": obs.facts,
            "chosen_desc": chosen_desc,
            "user_hint": self.user_hint(obs.game_id),
            "strategy_memo": self.strategy_memo(obs.game_id),
        }

        origin_screen = str(obs.screen_type or "")
        with self._lock:
            self._current_screen[obs.game_id] = origin_screen

        def _worker() -> None:
            bubble_text = ""
            try:
                res = narrator(payload)
                if isinstance(res, dict):
                    memo = str(res.get("strategy_memo") or "").strip()
                    if memo:
                        self.set_strategy_memo(obs.game_id, memo)
                    bubble_text = " ".join(str(res.get("bubble") or "").split())[:MAX_BUBBLE_CHARS]
            except Exception:  # noqa: BLE001 - 解说失败静默回退静态文案
                logger.debug("异步人设解说失败，回退静态文案", exc_info=True)
            finally:
                with self._lock:
                    self._in_flight = False
                    latest_screen = self._current_screen.get(obs.game_id, origin_screen)
            # 画面已经切走且不是强提醒节点时，静默丢弃过期气泡，避免地图页弹出旧战斗吐槽
            if not force and origin_screen and latest_screen and latest_screen != origin_screen:
                return
            self._push_sink(bubble_text or fallback_line)

        t = threading.Thread(target=_worker, name="game-coach-narrator", daemon=True)
        t.start()
        return fallback_line

    def _emit_bubble(self, text: str, *, force: bool = False) -> str | None:
        cleaned = " ".join(str(text or "").split())[:MAX_BUBBLE_CHARS]
        if not cleaned:
            return None
        now = self._clock()
        with self._lock:
            if not force and (now - self._last_bubble_ts) < self._cooldown:
                return None
            self._last_bubble_ts = now
        self._push_sink(cleaned)
        return cleaned

    def _push_sink(self, text: str) -> None:
        cleaned = str(text or "").strip()
        if not cleaned or self._bubble_sink is None:
            return
        try:
            self._bubble_sink(cleaned)
        except Exception:  # noqa: BLE001 - 气泡推送失败不影响打牌
            logger.debug("桌宠气泡播报失败", exc_info=True)

    def snapshot(self, game_id: str) -> dict[str, Any]:
        return {
            "strategy_memo": self.strategy_memo(game_id),
            "user_hint": self.user_hint(game_id),
        }
