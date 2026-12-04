"""Agent 内核（阶段 A）。

这一层不认识 QQ：只认 Stimulus（一条进来的输入）和 Reply（一条要发回去的回复）。
渠道相关的收发、撤回、分段、表情发送仍留在 ``app/agent_core/dispatcher.py``。
"""

from __future__ import annotations

from .context import Channel, Reply, Stimulus, TurnContext

__all__ = ["Channel", "Reply", "Stimulus", "TurnContext"]
