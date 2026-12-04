r"""扩展的事件调度：`on_start` 与 `every N 秒`。

跑在服务自己的 asyncio 循环里（和 Agent 同一个循环），由 `chat_web.Bridge` 在启动和
每次扩展开关变化后调用 `sync()`。事件处理函数抛错只记日志，不影响聊天。
"""

from __future__ import annotations

import asyncio
import inspect
import logging

logger = logging.getLogger("ext_runtime")


class ExtScheduler:
    def __init__(self, bridge) -> None:
        self._bridge = bridge
        self._tasks: dict[str, asyncio.Task] = {}
        self._started: set[str] = set()

    # 只在事件循环线程里调用
    def sync(self, runtimes) -> None:
        wanted: dict[str, tuple[object, object]] = {}
        for runtime in runtimes:
            for index, event in enumerate(runtime.events):
                if event.type == "every":
                    wanted[f"{runtime.name}#{index}"] = (runtime, event)

        for key in list(self._tasks):
            if key not in wanted:
                self._tasks.pop(key).cancel()
                logger.info("停止扩展定时任务：%s", key)

        for key, (runtime, event) in wanted.items():
            if key in self._tasks:
                continue
            self._tasks[key] = asyncio.ensure_future(self._loop(runtime, event))
            logger.info("启动扩展定时任务：%s（每 %.0f 秒）", key, event.interval)

        present = {runtime.name for runtime in runtimes}
        self._started &= present
        for runtime in runtimes:
            if runtime.name in self._started:
                continue
            self._started.add(runtime.name)
            for event in runtime.events:
                if event.type == "on_start":
                    asyncio.ensure_future(self._fire(runtime, event))

    def shutdown(self) -> None:
        """取消所有定时任务（不等待）；要等它们真的结束用 shutdown_async。"""
        for task in self._tasks.values():
            task.cancel()
        self._tasks.clear()

    async def shutdown_async(self) -> None:
        """取消所有定时任务并等它们真的结束。

        退出时只 cancel 不 await 的话，事件循环一停，asyncio 就会喊
        "Task was destroyed but it is pending!"——每次正常关窗都留一条像崩溃的 ERROR。
        """
        tasks = list(self._tasks.values())
        self._tasks.clear()
        for task in tasks:
            task.cancel()
        if not tasks:
            return
        try:
            await asyncio.gather(*tasks, return_exceptions=True)
        except asyncio.CancelledError:  # 收尾时自己也被取消，不算错
            pass

    async def _loop(self, runtime, event) -> None:
        ctx = runtime.ctx(self._bridge)
        interval = max(1.0, float(event.interval or 0))
        while True:
            await asyncio.sleep(interval)
            await self._fire(runtime, event, ctx)

    async def _fire(self, runtime, event, ctx=None) -> None:
        ctx = ctx or runtime.ctx(self._bridge)
        try:
            try:
                accepts_ctx = "ctx" in inspect.signature(event.handler).parameters
            except (TypeError, ValueError):
                accepts_ctx = False
            result = event.handler(ctx=ctx) if accepts_ctx else event.handler()
            if inspect.isawaitable(result):
                await result
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 扩展事件出错不能拖垮服务
            logger.warning("扩展 %s 的事件 %s 执行失败", runtime.name, event.type, exc_info=True)
