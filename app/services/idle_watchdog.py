r"""桌面窗口宿主保活、空闲自动退出看门狗与单实例焦点切换。"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from typing import TYPE_CHECKING

import host_webview
import window_host
from paths import DATA_DIR

if TYPE_CHECKING:
    from agent_core.config import Settings
    from services.chat_bridge import Bridge

logger = logging.getLogger("chat_web")


class Heartbeat:
    """页面心跳：窗口关掉后就没人再报到了，服务据此自己退出。

    只记录「最后一次报到时间」。**没收到过任何 ping 之前一律算活着**，
    所以 `--no-open` 调试、或者浏览器没起来的情况不会被误杀。
    """

    def __init__(self, idle_seconds: float = 0.0) -> None:
        self.idle_seconds = float(idle_seconds or 0.0)
        self._lock = threading.Lock()
        self._last_ping: float | None = None
        self._stopped = threading.Event()

    def touch(self) -> None:
        with self._lock:
            self._last_ping = time.monotonic()

    def seen(self) -> bool:
        with self._lock:
            return self._last_ping is not None

    def idle_for(self) -> float:
        with self._lock:
            last = self._last_ping
        return 0.0 if last is None else time.monotonic() - last

    def stop(self) -> None:
        self._stopped.set()

    @property
    def stopped(self) -> bool:
        return self._stopped.is_set()


def has_window(titles: list[str]) -> bool:
    """桌面上还有没有我们自己的窗口——两种宿主都算。"""
    if window_host._match_titles(titles):
        return True
    return bool(window_host._match_titles(titles, host_webview.WINDOW_CLASS))


def start_idle_watchdog(
    server: ThreadingHTTPServer,
    heartbeat: Heartbeat,
    bridge: Bridge,
    titles: list[str] | None = None,
    interval: float = 1.0,
) -> threading.Thread | None:
    """后台盯着心跳；窗口关掉后 shutdown 掉服务器，进程随即退出。

    页面还挂着 SSE 长连接时不算空闲——Chrome 会把后台页面的定时器节流到
    1 分钟一次，光看 ping 会把「窗口最小化」误判成「窗口关了」。

    `titles` 给了就再加一道保险：窗口**从没报到过**时（开得太快、页面还没加载就被关掉），
    只要确认桌面上已经没有我们的窗口，也退出。否则心跳永远不「上膛」，
    pythonw 会变成一个看不见的空转进程。（T2 实测：WebView2 初始化中途关窗 -> E_ABORT）
    """

    if heartbeat.idle_seconds <= 0:
        return None

    grace = max(20.0, heartbeat.idle_seconds * 2)
    started = time.monotonic()

    def _watch() -> None:
        while not heartbeat.stopped:
            time.sleep(min(interval, heartbeat.idle_seconds))
            if not heartbeat.seen():
                if titles is None or time.monotonic() - started < grace:
                    continue  # 还没有页面报到过，先别动它
                if has_window(titles):
                    continue
                logger.info(
                    "窗口没能打开（%.0f 秒内既没报到也没有窗口），服务退出", grace
                )
                heartbeat.stop()
                server.shutdown()
                return
            idle = heartbeat.idle_for()
            if idle > heartbeat.idle_seconds and bridge.listener_count() == 0:
                logger.info(
                    "窗口已关闭（%.0f 秒没报到），服务退出", idle
                )
                heartbeat.stop()
                server.shutdown()
                return

    thread = threading.Thread(target=_watch, name="idle-watchdog", daemon=True)
    thread.start()
    return thread


def already_running(url: str) -> bool:
    """这个端口上是不是已经有一个我们自己的实例？"""
    try:
        # 走本机回环时不要经过系统代理（本机 NO_PROXY 可能被人改坏）
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url + "api/health", timeout=1.5) as response:
            data = json.loads(response.read().decode("utf-8"))
        return bool(data.get("ok"))
    except Exception:  # noqa: BLE001 - 连不上就是没在跑
        return False


def focus_window(titles: str | list[str], attempts: int = 6) -> bool:
    """把已经开着的窗口叫到最前面；窗口刚起来时可能还查不到，所以重试几次。

    两种宿主都要试：上一轮开的可能是 Chrome 窗口，也可能是 WebView2 窗口，
    先找到哪个算哪个。

    **标题按顺序试**：`window_titles()` 第一个是完整的「人设 · 本地对话」，泛的 "MineAgent"
    排在后面。顺序不能反 —— 2026-10-28 实测：DSH 的窗口标题是会话名
    「你现在接手 MineAgent（桌面版叫「旧人设名」）…」，泛标题先匹配就会把它叫上来。
    """
    wanted = [titles] if isinstance(titles, str) else [item for item in titles if item]
    for _ in range(max(1, attempts)):
        for title in wanted:
            if window_host.focus_window(title):
                return True
            if host_webview.available() and host_webview.focus_window(title):
                return True
        time.sleep(0.35)
    return False


# 主窗口可能出现的全部标题（顺序保持「Veyra · 本地对话」在第一位，供首次开窗当默认标题）。
# 2026-12-08：随面板切换同步标题；仍用明确枚举而不放宽成「Veyra · 」，
# 避免把「Veyra · 桌宠」或普通浏览器标签页误认成主窗口。
MAIN_WINDOW_TITLES: tuple[str, ...] = (
    "Veyra · 本地对话",
    "Veyra · 开始",
    "Veyra · 习惯",
    "Veyra · 外观",
    "Veyra · 形象",
    "Veyra · 语音",
    "Veyra · 用量",
    "Veyra · 人格",
    "Veyra · 记忆",
    "Veyra · 扩展",
    "Veyra · 游戏",
    "Veyra · 任务",
    "Veyra · 设置",
    "Veyra · 会话",
    "Veyra · 剧场对话",
    "Veyra · 角色卡库",
    "Veyra · 剧场设置",
)


def window_titles(settings: Settings) -> list[str]:
    """找主窗口用的标题候选列表（与前端 app.js 的 PANEL_TITLES 对齐）。

    注意：绝不能用光秃秃的机器人名字或「Veyra · 」前缀——匹配是前缀匹配，
    「Veyra · 桌宠」或普通 Chrome 标签页可能会被误认成主窗口。
    """
    return list(MAIN_WINDOW_TITLES)


def open_app_window(
    url: str,
    titles: list[str] | None = None,
    host: str = "auto",
    *,
    tray: bool = False,
    launcher: str | None = None,
) -> str:
    """开窗：按 --window-host 选宿主，WebView2 那条起不来就退回 Chrome。

    Chrome 是兜底不是备选——它跑了很久，WebView2 只是更干净的那条路
    （没有 --no-sandbox 的安全债）。托盘只有 WebView2 宿主支持。
    """
    if host != "chrome":
        try:
            return host_webview.open_window(url, titles, tray=tray, launcher=launcher)
        except host_webview.HostUnavailable as exc:
            logger.warning("WebView2 宿主不可用：%s；回退 Chrome", exc)
        except Exception:  # noqa: BLE001 - 宿主出什么事都不能让窗口彻底没有
            logger.exception("WebView2 宿主开窗失败；回退 Chrome")
    if tray:
        logger.warning("托盘需要 WebView2 宿主，这次用 Chrome 窗口，关窗仍会退出")
    return window_host.open_window(url, DATA_DIR, titles)
