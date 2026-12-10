"""游戏无关的统一决策引擎：适配器注册、模式控制、防死循环与置信度兜底。"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Any, Callable

from .coach import GameCoach
from .protocol import ActionSpec, GameAdapter, GameObservation

logger = logging.getLogger("game_player.engine")

VALID_MODES = ("auto", "manual", "paused")
LOW_CONFIDENCE_THRESHOLD = 0.45
RECENT_WINDOW = 8
LOOP_REPEAT_LIMIT = 3


class GamePlayEngine:
    """多游戏游玩统一决策循环。"""

    def __init__(
        self,
        *,
        decision_client=None,
        system2_chooser: Callable[[GameObservation, dict[str, Any], dict[str, ActionSpec]], str | None] | None = None,
        coach: GameCoach | None = None,
        lock_module=None,
        confidence_threshold: float = LOW_CONFIDENCE_THRESHOLD,
    ) -> None:
        self._adapters: dict[str, GameAdapter] = {}
        self._modes: dict[str, str] = {}
        self._decision_client = decision_client
        self._system2_chooser = system2_chooser
        self.coach = coach or GameCoach()
        self._lock_module = lock_module
        self.confidence_threshold = float(confidence_threshold)
        self._recent: dict[str, deque[tuple[str, str, str]]] = {}
        self._last_state: dict[str, dict[str, Any]] = {}
        self._active_game: str = ""
        self._mu = threading.Lock()

    def set_decision_client(self, client) -> None:
        self._decision_client = client

    def register(self, adapter: GameAdapter) -> None:
        game_id = str(adapter.game_id or "").strip()
        if not game_id:
            raise ValueError("adapter.game_id 不能为空")
        with self._mu:
            self._adapters[game_id] = adapter
            self._modes.setdefault(game_id, "manual")
            self._recent.setdefault(game_id, deque(maxlen=RECENT_WINDOW))

    def adapters(self) -> list[str]:
        with self._mu:
            return sorted(self._adapters.keys())

    def get_adapter(self, game_id: str) -> GameAdapter | None:
        with self._mu:
            return self._adapters.get(game_id)

    def mode_of(self, game_id: str) -> str:
        with self._mu:
            return self._modes.get(game_id, "manual")

    def set_mode(self, game_id: str, mode: str) -> tuple[bool, str]:
        gid = str(game_id or "").strip()
        target = str(mode or "").strip().lower()
        if target not in VALID_MODES:
            return False, f"mode 只能是 {' / '.join(VALID_MODES)}"
        with self._mu:
            if gid not in self._adapters:
                return False, f"未注册的游戏适配器：{gid}"
            prev = self._modes.get(gid, "manual")
            if target == "auto" and prev != "auto":
                ok, why = self._claim_lock(gid)
                if not ok:
                    return False, why
            elif target != "auto" and prev == "auto":
                self._release_lock(gid)
            self._modes[gid] = target
            self._active_game = gid
            if target == "auto":
                self._recent.setdefault(gid, deque(maxlen=RECENT_WINDOW)).clear()
        return True, f"{gid} 已切换为 {target}"

    def _claim_lock(self, game_id: str) -> tuple[bool, str]:
        if self._lock_module is None:
            return True, ""
        try:
            return self._lock_module.claim(f"game_play:{game_id}", "game_play_control")
        except Exception as exc:  # noqa: BLE001
            logger.warning("申请 game_lock 失败：%s", exc)
            return True, ""

    def _release_lock(self, game_id: str) -> None:
        if self._lock_module is None:
            return
        try:
            self._lock_module.release(f"game_play:{game_id}")
        except Exception:  # noqa: BLE001
            logger.debug("释放 game_lock 失败", exc_info=True)

    def _blocked_commands(self, game_id: str, screen_type: str, state_digest: str) -> set[str]:
        history = self._recent.get(game_id)
        if not history:
            return set()
        counts: dict[str, int] = {}
        for sc, dig, cmd in history:
            if sc == screen_type and dig == state_digest and cmd:
                counts[cmd] = counts.get(cmd, 0) + 1
        return {cmd for cmd, n in counts.items() if n >= LOOP_REPEAT_LIMIT}

    def _record_step(self, game_id: str, screen_type: str, state_digest: str, command: str) -> None:
        buf = self._recent.setdefault(game_id, deque(maxlen=RECENT_WINDOW))
        buf.append((screen_type, state_digest, command))

    async def step(self, game_id: str, raw: dict[str, Any]) -> dict[str, Any]:
        """处理游戏侧上报的单帧状态，返回 {ok, game_id, mode, command, ...}。"""
        adapter = self.get_adapter(game_id)
        if adapter is None:
            return {"ok": False, "error": f"未知游戏：{game_id}", "command": ""}

        self._active_game = game_id
        mode = self.mode_of(game_id)
        obs = adapter.parse_state(raw if isinstance(raw, dict) else {})
        self.coach.note_screen(game_id, obs.screen_type)

        if mode != "auto":
            self._last_state[game_id] = {
                "screen_type": obs.screen_type,
                "mode": mode,
                "command": "",
                "source": "idle",
                "confidence": 0.0,
                "updated_at": time.time(),
            }
            return {
                "ok": True,
                "game_id": game_id,
                "mode": mode,
                "screen_type": obs.screen_type,
                "command": "",
                "source": "idle",
            }

        if not obs.legal_actions:
            self._last_state[game_id] = {
                "screen_type": obs.screen_type,
                "mode": mode,
                "command": "",
                "source": "no_actions",
                "confidence": 0.0,
                "facts": obs.facts,
                "updated_at": time.time(),
            }
            return {
                "ok": True,
                "game_id": game_id,
                "mode": mode,
                "screen_type": obs.screen_type,
                "command": "",
                "source": "no_actions",
            }

        # 防死循环：屏蔽在相同局面下已连发 3 次的指令
        blocked = self._blocked_commands(game_id, obs.screen_type, obs.state_digest)
        candidates = {
            aid: spec
            for aid, spec in obs.legal_actions.items()
            if adapter.format_command(spec) not in blocked
        }
        if not candidates:
            # 无备选动作：尝试安全兜底，若兜底也被屏蔽则自动切 paused 防止死循环
            fb = adapter.fallback_action(obs)
            fb_cmd = adapter.format_command(fb) if fb is not None else ""
            if fb is not None and fb_cmd and fb_cmd not in blocked:
                self._record_step(game_id, obs.screen_type, obs.state_digest, fb_cmd)
                self._last_state[game_id] = {
                    "screen_type": obs.screen_type,
                    "mode": mode,
                    "command": fb_cmd,
                    "action_id": fb.id,
                    "description": fb.description,
                    "source": "loop_fallback",
                    "confidence": 0.0,
                    "updated_at": time.time(),
                }
                return {
                    "ok": True,
                    "game_id": game_id,
                    "mode": mode,
                    "screen_type": obs.screen_type,
                    "command": fb_cmd,
                    "action_id": fb.id,
                    "source": "loop_fallback",
                    "confidence": 0.0,
                }
            self.set_mode(game_id, "paused")
            self._last_state[game_id] = {
                "screen_type": obs.screen_type,
                "mode": "paused",
                "command": "",
                "source": "loop_paused",
                "confidence": 0.0,
                "updated_at": time.time(),
            }
            return {
                "ok": True,
                "game_id": game_id,
                "mode": "paused",
                "screen_type": obs.screen_type,
                "command": "",
                "source": "loop_paused",
                "reason": "检测到重复动作死循环，已自动暂停等待接管",
            }

        state_payload = {
            "strategy_memo": self.coach.strategy_memo(game_id),
            "user_hint": self.coach.user_hint(game_id),
            "screen_type": obs.screen_type,
            "facts": obs.facts,
        }
        criteria = {aid: spec.description for aid, spec in candidates.items()}

        chosen_spec: ActionSpec | None = None
        jev_candidate: ActionSpec | None = None
        source = "fallback"
        confidence = 0.0
        probabilities: dict[str, float] = {}
        need_system2 = False

        if self._decision_client is not None:
            instructions = (
                f"You are playing {game_id}. Choose the single best legal action "
                f"for screen {obs.screen_type}. Follow user_hint first, then strategy_memo."
            )
            try:
                res = await self._decision_client.choice(state_payload, instructions, criteria)
                confidence = float(res.confidence)
                probabilities = dict(res.probabilities)
                if res.value in candidates:
                    jev_candidate = candidates[res.value]
                    if confidence >= self.confidence_threshold:
                        chosen_spec = jev_candidate
                        source = "jev"
                    else:
                        need_system2 = True
                else:
                    need_system2 = True
            except Exception as exc:  # noqa: BLE001 - Jev 异常时自动走兜底
                logger.info("game_player Jev 调用失败，触发兜底：%s", exc)
                need_system2 = True
        else:
            need_system2 = True

        if chosen_spec is None and need_system2 and self._system2_chooser is not None:
            try:
                s2_id = self._system2_chooser(obs, state_payload, candidates)
                if s2_id and s2_id in candidates:
                    chosen_spec = candidates[s2_id]
                    source = "system2"
            except Exception as exc:  # noqa: BLE001
                logger.warning("game_player System 2 兜底异常：%s", exc)

        # 未接 System 2 时，低置信度仍优先采用 Jev 排第一的合法动作，避免把高概率出牌误降级成空过
        if chosen_spec is None and jev_candidate is not None:
            chosen_spec = jev_candidate
            source = "jev_low_conf"

        if chosen_spec is None:
            fb = adapter.fallback_action(obs)
            if fb is not None and fb.id in candidates:
                chosen_spec = fb
            else:
                chosen_spec = next(iter(candidates.values()))
            source = "fallback"

        cmd = adapter.format_command(chosen_spec)
        self._record_step(game_id, obs.screen_type, obs.state_digest, cmd)
        self.coach.maybe_announce(obs, chosen_desc=chosen_spec.description)

        record = {
            "screen_type": obs.screen_type,
            "mode": mode,
            "command": cmd,
            "action_id": chosen_spec.id,
            "description": chosen_spec.description,
            "source": source,
            "confidence": round(confidence, 3),
            "probabilities": probabilities,
            "updated_at": time.time(),
        }
        self._last_state[game_id] = record
        return {
            "ok": True,
            "game_id": game_id,
            **record,
        }

    def status(self, game_id: str = "") -> dict[str, Any]:
        gid = str(game_id or self._active_game or "").strip()
        if not gid:
            registered = self.adapters()
            gid = registered[0] if registered else ""
        if not gid:
            return {"ok": True, "games": [], "active_game": ""}
        return {
            "ok": True,
            "active_game": gid,
            "games": self.adapters(),
            "mode": self.mode_of(gid),
            "coach": self.coach.snapshot(gid),
            "last": dict(self._last_state.get(gid) or {}),
            "decision_ready": self._decision_client is not None,
        }
