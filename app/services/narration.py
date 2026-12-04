r"""边做边说：把她在工具循环里写下的那句"我打算怎么做"捞出来给主人看。

内核 `agent\agent.py:311-318` 每一轮都是先要一段 assistant 文本、再要工具调用：

    message = await client.chat_raw(convo, ...)
    last_text = str(message.get("content") or "").strip()
    calls = all_calls(message)

这段文本进了上下文、也决定了下一步，但**主人只看得到最后一轮**
（`agent\agent.py:375` 的 `return last_text`，或轮数用满后 418 行那次纯文本收尾）。
`agent\` 只读 => 只能在 app 侧包一层。

做法：`wrap(llm)` 返回透明代理，`chat_raw` 拿到结果先抄一份给 sink 再原样返回。
**这一层永远不许抛** —— 抄不到就不抄，绝不能因为它把对话搞挂。
"""
from __future__ import annotations

import logging
import re
from contextvars import ContextVar

logger = logging.getLogger("narration")

MAX_STEP = 80      # 一行太长会把页面撑爆
MAX_STEPS = 12     # 一轮最多留这么多（电脑操作开着时工具轮数就是 12）
_SPACE = re.compile(r"\s+")
_CJK = re.compile(r"[\u4e00-\u9fff]")
_LETTER = re.compile(r"[A-Za-z]")

# 用 ContextVar 而不是模块级变量：两个会话同时跑时不会串台（每次 turn 在自己的任务里）
_sink: ContextVar = ContextVar("narration_sink", default=None)


def set_sink(fn):
    """给**当前任务**挂 sink，返回 reset token（不 reset 会漏到下一个任务）。"""
    return _sink.set(fn)


def reset_sink(token) -> None:
    try:
        _sink.reset(token)
    except (ValueError, LookupError):
        pass


def clean(text: str) -> str:
    """清洗成一行能给她主人看的"过程"。不合格返回空串 —— 宁可不显示，也别把标记漏到屏幕上。"""
    line = _SPACE.sub(" ", str(text or "")).strip()
    if not line:
        return ""
    from services import session_repair

    # 工具标记（<｜…｜ calls>）在中间轮里也会出现；漏到界面比不显示糟得多（§27.10/§27.16）
    if session_repair.looks_like_tool_markup(line):
        return ""
    # 太短的不当"一步"（"好。" / "好的。" 这种抄出来全是噪音）
    if not session_repair.looks_like_sentence(line):
        return ""
    # looks_like_sentence 对"句末标点 + 2 个汉字"也放行（那是给最终回话用的）；
    # "过程"要的是判断，不是客套 —— 至少 4 个汉字，纯英文至少 12 个字母。
    if len(_CJK.findall(line)) < 4 and len(_LETTER.findall(line)) < 12:
        return ""
    return line[:MAX_STEP]


def note(text: str) -> str:
    """抄一句给 sink。返回真正发出去的那句（空串 = 没发）。**永不抛。**"""
    try:
        line = clean(text)
        if not line:
            return ""
        sink = _sink.get()
        if sink is None:
            return ""
        sink(line)
        return line
    except Exception:  # noqa: BLE001 - 边做边说坏了也不能影响这一轮
        logger.debug("边做边说抄送失败（忽略）", exc_info=True)
        return ""


class NarratingLLM:
    """透明代理：属性全部转发，只在 `chat_raw` 上抄一份 assistant 文本。"""

    def __init__(self, inner):
        self._inner = inner

    async def chat_raw(self, *args, **kwargs):
        message = await self._inner.chat_raw(*args, **kwargs)
        try:
            note((message or {}).get("content") or "")
        except Exception:  # noqa: BLE001
            logger.debug("读 chat_raw 结果失败（忽略）", exc_info=True)
        return message

    async def chat(self, *args, **kwargs):
        return await self._inner.chat(*args, **kwargs)

    def __getattr__(self, name):
        # last_usage / model / 任何别的属性都照旧（chat_web.py:476 就在读 last_usage）
        return getattr(self._inner, name)


def wrap(llm):
    """包一层（幂等）。传 None 还是 None。"""
    if llm is None or isinstance(llm, NarratingLLM):
        return llm
    return NarratingLLM(llm)


__all__ = ["MAX_STEP", "MAX_STEPS", "NarratingLLM", "clean", "note", "reset_sink", "set_sink", "wrap"]
