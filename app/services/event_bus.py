"""SSE 事件广播总线：Bridge 只保留委托接口，通道管理收敛在此。"""

from __future__ import annotations

import queue
import threading


class EventBus:
    """线程安全的 SSE 订阅者管理与事件广播。"""

    def __init__(self) -> None:
        self._listeners: list[queue.Queue] = []
        self._lock = threading.Lock()

    def listen(self) -> queue.Queue:
        channel: queue.Queue = queue.Queue()
        with self._lock:
            self._listeners.append(channel)
        return channel

    def unlisten(self, channel: queue.Queue) -> None:
        with self._lock:
            if channel in self._listeners:
                self._listeners.remove(channel)

    def listener_count(self) -> int:
        """还挂着几个 SSE 长连接（= 还有几个页面活着）。"""
        with self._lock:
            return len(self._listeners)

    def emit(self, event: dict) -> None:
        with self._lock:
            channels = list(self._listeners)
        for channel in channels:
            channel.put(event)
