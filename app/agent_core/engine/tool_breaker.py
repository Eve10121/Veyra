"""单次对话回合内的通用工具防循环熔断器。

与 services.game_lock 的分工：
- 游戏日常由游戏锁做到「同回合 1 次即硬拦」（无论成功失败）；
- 其余普通/扩展/MCP/桌面工具由这里兜底：同工具同参数连续失败 2 次后拦截，
  同工具单回合累计失败 4 次（即使改了参数）也拦截。
"""

from __future__ import annotations

import json
from typing import Any, Callable

SAME_ARGS_MAX_FAILS = 2
TOOL_TOTAL_MAX_FAILS = 4

SAME_ARGS_MESSAGE = (
    "该工具已以相同参数连续失败 2 次，已触发防循环熔断；"
    "请勿再次重复调用，直接向用户说明失败原因或换一种排查思路。"
)
TOOL_TOTAL_MESSAGE = (
    "该工具在本回合已累计失败 4 次，已触发防循环熔断；"
    "请勿再次重复调用，直接向用户说明失败原因或换一种排查思路。"
)


def _default_failed(note: Any) -> bool:
    text = str(note or "").strip()
    if not text:
        return False
    return text.startswith(
        (
            "出错",
            "失败",
            "错误",
            "拒绝",
            "找不到",
            "没跑成",
            "没跑起来",
            "跑了一半",
            "超时",
            "Unknown tool",
            "Error",
        )
    )


def canonical_args(raw: Any) -> str:
    """把工具参数收敛成稳定字符串，键顺序/空白不同也算同一组参数。"""
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return "{}"
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            return text
    elif raw is None:
        data = {}
    else:
        data = raw
    try:
        return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return str(data)


def call_identity(call: Any) -> tuple[str, str]:
    function = call.get("function") if isinstance(call, dict) else {}
    info = function if isinstance(function, dict) else {}
    name = str(info.get("name") or "").strip()
    if not name:
        return "", ""
    return name, canonical_args(info.get("arguments"))


class ToolCircuitBreaker:
    """一个实例只活一轮对话，天然随新回合重置。"""

    def __init__(self, is_failure: Callable[[Any], bool] | None = None) -> None:
        self._is_failure = is_failure or _default_failed
        self._same_args_fails: dict[tuple[str, str], int] = {}
        self._tool_fails: dict[str, int] = {}

    def check(self, call: Any) -> str:
        """返回空串=放行；否则是要直接交给模型的熔断提示。"""
        name, args = call_identity(call)
        if not name:
            return ""
        if self._same_args_fails.get((name, args), 0) >= SAME_ARGS_MAX_FAILS:
            return SAME_ARGS_MESSAGE
        if self._tool_fails.get(name, 0) >= TOOL_TOTAL_MAX_FAILS:
            return TOOL_TOTAL_MESSAGE
        return ""

    def record(self, call: Any, note: Any) -> None:
        name, args = call_identity(call)
        if not name:
            return
        if self._is_failure(note):
            self._same_args_fails[(name, args)] = self._same_args_fails.get((name, args), 0) + 1
            self._tool_fails[name] = self._tool_fails.get(name, 0) + 1
        else:
            self._same_args_fails[(name, args)] = 0
