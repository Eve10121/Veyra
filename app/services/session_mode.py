r"""会话模式：对话（chat）/ 工作任务（work）。

学豆包的分法：一个会话要么只是聊天，要么允许她动手干活。

- **对话**：只给"不动手"的工具（查资料、看时间、记笔记、提醒、待办、天气），
  预动作和「嘴上答应没动手就推她一把」的兜底全关，闲聊不会被关键词带去开程序；
- **工作任务**：维持原来的全套能力（电脑操作、游戏脚本、桌宠、终端授权）。

模式挂在 `Conversation.mode` 上，跟着会话落盘（见 `agent_core/session.py`）；
每轮开跑前由 `chat_web.Bridge._turn` 放进下面的 ContextVar，工具下发
（`ext_tools.ExtToolRegistry.schemas`）、预动作（`agent.pre_actions`）、
nudge 兜底（`agent_setup`）都读它。

为什么用 ContextVar 而不是全局变量：一轮对话跑在 asyncio 任务里，
`run_coroutine_threadsafe` 会复制一份上下文，扩展事件/主动消息同时跑也不会串味。
默认 **work**：没显式设置过的路径（终端 `chat_local`、测试、旧的调用方）
保持原来的"全能"行为，不会因为这次改动突然少工具。
"""

from __future__ import annotations

from contextvars import ContextVar, Token

CHAT = "chat"
WORK = "work"
MODES = (CHAT, WORK)
LABELS = {CHAT: "对话", WORK: "工作任务"}
# 新会话默认对话；老会话文件里没有 mode 字段的按 work 处理（见 agent_core/session.py）
DEFAULT = CHAT

_current: ContextVar[str] = ContextVar("veyra_session_mode", default=WORK)


def normalize(mode) -> str:
    """把任意输入收成 chat / work；认不出来按 work（保守：别因为写错而少给工具）。"""
    value = str(mode or "").strip().lower()
    return CHAT if value == CHAT else WORK


def current() -> str:
    return _current.get()


def is_chat() -> bool:
    return _current.get() == CHAT


def set_current(mode) -> Token:
    return _current.set(normalize(mode))


def reset(token: Token) -> None:
    try:
        _current.reset(token)
    except ValueError:  # 跨上下文 reset（理论上不会发生），退回默认值
        _current.set(WORK)
