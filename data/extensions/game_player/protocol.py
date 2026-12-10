"""多游戏游玩统一协议：观测状态、合法动作与适配器基类。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ActionSpec:
    """单个合法候选动作。"""

    id: str
    description: str
    command: str
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GameObservation:
    """适配器解析后的高信噪比局面与合法动作集合。"""

    game_id: str
    screen_type: str
    facts: dict[str, Any]
    legal_actions: dict[str, ActionSpec]
    state_digest: str
    milestone: str = ""


class GameAdapter(ABC):
    """可插拔游戏适配器抽象基类。"""

    game_id: str = ""

    @abstractmethod
    def parse_state(self, raw: dict[str, Any]) -> GameObservation:
        """把游戏原始状态转换为统一观测与合法候选动作表。"""

    def format_command(self, action: ActionSpec) -> str:
        """把选中的 ActionSpec 格式化为发送给游戏侧的指令文本。"""
        return str(action.command or "").strip()

    def fallback_action(self, obs: GameObservation) -> ActionSpec | None:
        """当 System 1 与 System 2 均不可用时的安全兜底动作。"""
        if not obs.legal_actions:
            return None
        return next(iter(obs.legal_actions.values()))
