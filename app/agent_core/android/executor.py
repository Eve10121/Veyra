"""把 Action 变成真实的 adb 调用。

聊天里的工具调用和 /op 的自动循环共用这一份，避免两套实现走偏。
"""

from __future__ import annotations

import asyncio
from typing import Awaitable, Callable

from .actions import Action, ActionError
from .adb import AdbClient


async def execute(
    adb: AdbClient,
    action: Action,
    *,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    if action.type == "tap":
        await adb.tap(action.x or 0, action.y or 0)
    elif action.type == "swipe":
        await adb.swipe(
            action.x or 0, action.y or 0, action.x2 or 0, action.y2 or 0, action.duration
        )
    elif action.type == "text":
        await adb.text(action.text)
    elif action.type == "key":
        await adb.key(action.key)
    elif action.type == "launch":
        await adb.launch(action.package)
    elif action.type == "home":
        await adb.key("home")
    elif action.type == "back":
        await adb.key("back")
    elif action.type == "wait":
        await sleep(action.seconds)
    else:
        raise ActionError(f"不会执行 {action.type}")
