"""SSE 事件广播总线：单调序号、400 条环形缓冲与断线续传查询。"""

from __future__ import annotations

from collections import deque
import queue
import threading


class EventBus:
    """线程安全的 SSE 订阅者管理、事件编号与环形历史缓存。"""

    def __init__(self, history_limit: int = 400) -> None:
        self._listeners: list[queue.Queue] = []
        self._lock = threading.RLock()
        self._seq = 0
        self._history: deque[tuple[int, dict]] = deque(maxlen=max(1, int(history_limit or 400)))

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

    def latest_seq(self) -> int:
        with self._lock:
            return int(self._seq)

    @property
    def current_seq(self) -> int:
        with self._lock:
            return int(self._seq)

    def emit(self, event: dict) -> None:
        payload = dict(event) if isinstance(event, dict) else {"type": "message", "data": event}
        with self._lock:
            self._seq += 1
            seq = self._seq
            payload["_seq"] = seq
            self._history.append((seq, payload))
            channels = list(self._listeners)
        for channel in channels:
            channel.put(dict(payload))

    def replay_since(self, last_seq: int) -> tuple[list[dict], bool]:
        """返回 (last_seq 之后的有序事件副本, 是否已溢出需要 resync)。"""
        try:
            last = int(last_seq)
        except (TypeError, ValueError):
            last = 0
        if last < 0:
            last = 0
        with self._lock:
            cur = int(self._seq)
            if last > cur:
                return [], True
            if last < cur and not self._history:
                return [], True
            oldest = int(self._history[0][0]) if self._history else cur + 1
            if last < oldest - 1:
                return [], True
            events = [dict(ev) for seq, ev in self._history if seq > last]
            return events, False
