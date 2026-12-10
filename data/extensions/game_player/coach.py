"""System 2 策略教练：维护策略备忘、用户插嘴与桌宠限频播报。"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable

from .protocol import GameObservation

logger = logging.getLogger("game_player.coach")

MAX_MEMO_CHARS = 200
DEFAULT_BUBBLE_COOLDOWN = 15.0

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
        cooldown_seconds: float = DEFAULT_BUBBLE_COOLDOWN,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._bubble_sink = bubble_sink
        self._cooldown = max(0.0, float(cooldown_seconds))
        self._clock = clock or time.monotonic
        self._memos: dict[str, str] = {}
        self._hints: dict[str, str] = {}
        self._pending_hint_games: set[str] = set()
        self._last_bubble_ts: float = -1e9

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
            self._emit_bubble(f"收到：{cleaned[:28]}")
        else:
            self._pending_hint_games.discard(game_id)
        return cleaned

    def clear_hint(self, game_id: str) -> None:
        self._hints.pop(game_id, None)
        self._pending_hint_games.discard(game_id)

    def maybe_announce(self, obs: GameObservation, *, chosen_desc: str = "") -> str | None:
        """仅在 milestone 非空或刚收到新插嘴时，按最小冷却推送一条桌宠气泡。"""
        milestone = (obs.milestone or "").strip()
        if not milestone and obs.game_id in self._pending_hint_games:
            milestone = "user_hint"
        if not milestone:
            return None
        self._pending_hint_games.discard(obs.game_id)

        line = MILESTONE_LINES.get(milestone)
        if not line:
            line = f"{milestone}：{chosen_desc[:24]}" if chosen_desc else milestone
        return self._emit_bubble(line)

    def _emit_bubble(self, text: str) -> str | None:
        cleaned = str(text or "").strip()
        if not cleaned:
            return None
        now = self._clock()
        if (now - self._last_bubble_ts) < self._cooldown:
            return None
        self._last_bubble_ts = now
        if self._bubble_sink is not None:
            try:
                self._bubble_sink(cleaned)
            except Exception:  # noqa: BLE001 - 气泡推送失败不影响打牌
                logger.debug("桌宠气泡播报失败", exc_info=True)
        return cleaned

    def snapshot(self, game_id: str) -> dict[str, Any]:
        return {
            "strategy_memo": self.strategy_memo(game_id),
            "user_hint": self.user_hint(game_id),
        }
