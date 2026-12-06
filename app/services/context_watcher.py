r"""桌宠轻量情境感知引擎（Windows 专属，默认关闭 Opt-in，零截图、零第三方依赖）。

隐私与克制铁律：
1. 每 15 秒仅读取前台进程名并本地映射为粗粒度分类（coding / writing / gaming / video / browsing / idle / private）；
2. 原始窗口标题仅在内存中用于敏感关键词拦截，绝不落盘、绝不写日志、绝不发给大模型；
3. 命中密码管理器 / 网银 / 无痕模式 / 私聊软件时直接记为 private 并保持静默；
4. 命中全屏（游戏/电影/PPT）、勿扰模式或桌宠未运行时保持静默；
5. 全局至少冷却 45 分钟、每日最多 4 条气泡，仅走桌宠气泡通道，绝不污染主聊天记录。
"""

from __future__ import annotations

import ctypes
import logging
import os
import random
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable

from services import ui_prefs

logger = logging.getLogger("context_watcher")

POLL_SECONDS = 15.0
GLOBAL_COOLDOWN_SECONDS = 45 * 60.0   # 任意两次情境气泡至少间隔 45 分钟
FOCUS_COOLDOWN_SECONDS = 60 * 60.0    # 久坐专注提醒冷却 >= 60 分钟
APP_COOLDOWN_SECONDS = 4 * 3600.0     # 同应用彩蛋冷却 >= 4 小时
DAILY_MAX_BUBBLES = 4

_PRIVATE_PROCESSES = frozenset(
    {
        "keepass",
        "keepassxc",
        "1password",
        "bitwarden",
        "lastpass",
        "enpass",
        "dashlane",
        "wechat",
        "qq",
        "tim",
        "telegram",
        "signal",
    }
)

_PRIVATE_TITLE_HINTS = (
    "inprivate",
    "incognito",
    "private browsing",
    "无痕",
    "隐私窗口",
    "网银",
    "支付宝",
    "收银台",
    "银行",
    "付款",
    "password",
    "vault",
    "密码",
)

_CODING_PROCESSES = frozenset(
    {
        "code",
        "cursor",
        "pycharm",
        "pycharm64",
        "idea",
        "idea64",
        "webstorm",
        "webstorm64",
        "clion",
        "clion64",
        "goland",
        "goland64",
        "rider",
        "rider64",
        "devenv",
        "sublime_text",
        "nvim",
        "vim",
        "wt",
        "windowsterminal",
        "powershell",
        "pwsh",
        "cmd",
        "antigravity",
        "windsurf",
        "zed",
    }
)

_WRITING_PROCESSES = frozenset(
    {
        "obsidian",
        "typora",
        "notion",
        "winword",
        "wps",
        "logseq",
        "onenote",
        "scrivener",
        "marktext",
    }
)

_GAMING_PROCESSES = frozenset(
    {
        "genshinimpact",
        "yuanshen",
        "starrail",
        "zenlesszonezero",
        "arknights",
        "steam",
        "epicgameslauncher",
        "valorant",
        "cs2",
        "dota2",
        "eldenring",
        "minecraft",
        "blackmyth",
    }
)

_VIDEO_PROCESSES = frozenset({"potplayer", "potplayermini64", "vlc", "mpv", "bilibili", "iqiyi", "youku"})
_BROWSING_PROCESSES = frozenset({"chrome", "msedge", "firefox", "brave", "arc", "opera", "vivaldi"})

_FOCUS_LINES = (
    "{who}已经专注好久啦，起来喝口水活动下肩膀吧。",
    "{who}连续盯屏幕挺久了，歇两分钟看看远处哦。",
    "辛苦啦{who}，喝口水伸个懒腰再继续吧。",
)

_NIGHT_LINES = (
    "已经很晚啦，{who}早点收尾去休息吧。",
    "夜深了哦，{who}别熬太晚，注意早点睡。",
    "{who}还在忙呀？差不多就早点休息吧。",
)

_APP_LINES = (
    "准备开始玩啦？祝{who}开心！",
    "切过来了呀，好好享受一下吧～",
    "劳逸结合挺好的，玩得开心哦！",
)

_HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


@dataclass(frozen=True)
class ForegroundSample:
    process_name: str
    category: str
    is_fullscreen: bool = False
    is_private: bool = False


def normalize_process_name(raw: str) -> str:
    name = os.path.basename(str(raw or "").strip()).lower()
    if name.endswith(".exe"):
        name = name[:-4]
    return name


def classify_process(process_name: str, title_hint: str = "") -> tuple[str, bool]:
    """本地映射为粗粒度分类；原始标题仅在此函数内存中做隐私黑名单判断，绝不留存。"""
    proc = normalize_process_name(process_name)
    if not proc:
        return "idle", False
    if proc in _PRIVATE_PROCESSES:
        return "private", True
    low_title = str(title_hint or "").lower()
    if low_title and any(hint in low_title for hint in _PRIVATE_TITLE_HINTS):
        return "private", True
    if proc in _CODING_PROCESSES:
        return "coding", False
    if proc in _WRITING_PROCESSES:
        return "writing", False
    if proc in _GAMING_PROCESSES:
        return "gaming", False
    if proc in _VIDEO_PROCESSES:
        return "video", False
    if proc in _BROWSING_PROCESSES:
        return "browsing", False
    return "idle", False


def probe_foreground_win32() -> ForegroundSample:
    """Windows Win32 轻量前台窗口探测（只读进程名与全屏状态，绝不截图）。"""
    if os.name != "nt":
        return ForegroundSample("", "idle", False, False)
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ForegroundSample("", "idle", False, False)

        # 进程名（QueryFullProcessImageNameW）
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        if pid.value:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if hproc:
                try:
                    buf = ctypes.create_unicode_buffer(512)
                    size = ctypes.c_ulong(512)
                    if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
                        proc_name = normalize_process_name(buf.value)
                finally:
                    kernel32.CloseHandle(hproc)

        # 窗口标题仅在内存中做敏感黑名单检测，函数返回后立即丢弃
        title_buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title_buf, 256)
        category, is_private = classify_process(proc_name, title_buf.value)

        # 全屏检测：窗口矩形覆盖整个所属显示器工作区
        is_fullscreen = False

        class _RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", _RECT), ("rcWork", _RECT), ("dwFlags", ctypes.c_ulong)]

        wrect = _RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(wrect)):
            mon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
            if mon:
                mi = _MONITORINFO()
                mi.cbSize = ctypes.sizeof(_MONITORINFO)
                if user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
                    mr = mi.rcMonitor
                    if (
                        wrect.left <= mr.left
                        and wrect.top <= mr.top
                        and wrect.right >= mr.right
                        and wrect.bottom >= mr.bottom
                    ):
                        # 排除桌面壳程序自身（explorer）
                        if proc_name not in ("explorer", "shellexperiencehost"):
                            is_fullscreen = True

        return ForegroundSample(proc_name, category, is_fullscreen=is_fullscreen, is_private=is_private)
    except Exception:  # noqa: BLE001 - Win32 异常绝不能影响主服务
        return ForegroundSample("", "idle", False, False)


def _parse_night_hour(raw: str) -> tuple[int, int]:
    m = _HHMM_RE.fullmatch(str(raw or "").strip())
    if not m:
        return 23, 30
    return int(m.group(1)), int(m.group(2))


def _is_late_night(now: datetime, night_hhmm: str) -> tuple[bool, str]:
    """判断当前是否处于设定深夜时段（night_hour ~ 次日 04:00），并返回逻辑夜晚日期键。"""
    nh, nm = _parse_night_hour(night_hhmm)
    cur_min = now.hour * 60 + now.minute
    night_min = nh * 60 + nm
    if now.hour < 4:
        # 凌晨 00:00~03:59 归属前一晚，防止 23:45 和 00:10 各触发一次
        night_key = (now.date() - timedelta(days=1)).isoformat()
        return True, night_key
    if cur_min >= night_min:
        return True, now.date().isoformat()
    return False, now.date().isoformat()


def _parse_app_whitelist(raw: str) -> set[str]:
    out: set[str] = set()
    for part in re.split(r"[,，;\s]+", str(raw or "").strip()):
        norm = normalize_process_name(part)
        if norm:
            out.add(norm)
    return out


class ContextWatcher:
    """桌宠轻量情境状态机（可完全通过传入 sample 与 now 做纯单元测试）。"""

    def __init__(
        self,
        *,
        on_bubble: Callable[[str, str | None], None] | None = None,
        llm_polish: Callable[[str], str] | None = None,
        owner_title_fn: Callable[[], str] | None = None,
    ) -> None:
        self._on_bubble = on_bubble
        self._llm_polish = llm_polish
        self._owner_title_fn = owner_title_fn

        self._focus_start_ts: float | None = None
        self._last_focus_alert_ts: float = 0.0
        self._last_global_bubble_ts: float = 0.0
        self._last_night_key: str = ""
        self._last_proc: str = ""
        self._app_cooldowns: dict[str, float] = {}
        self._daily_date: str = ""
        self._daily_count: int = 0

    def _who(self) -> str:
        if callable(self._owner_title_fn):
            val = str(self._owner_title_fn() or "").strip()
            if val:
                return val
        return "你"

    def _can_emit(self, now: datetime, ts: float) -> bool:
        today = now.date().isoformat()
        if self._daily_date != today:
            self._daily_date = today
            self._daily_count = 0
        if self._daily_count >= DAILY_MAX_BUBBLES:
            return False
        if self._last_global_bubble_ts > 0.0 and (ts - self._last_global_bubble_ts) < GLOBAL_COOLDOWN_SECONDS:
            return False
        return True

    def _emit(self, text: str, *, now: datetime, ts: float, emotion: str | None = None, use_llm: bool = False, scene_hint: str = "") -> dict[str, Any]:
        bubble = text
        if use_llm and callable(self._llm_polish) and scene_hint:
            try:
                polished = str(self._llm_polish(scene_hint) or "").strip()
                if polished:
                    bubble = polished[:40]
            except Exception:  # noqa: BLE001 - 润色失败退回零 Token 文案
                pass
        self._last_global_bubble_ts = ts
        today = now.date().isoformat()
        if self._daily_date != today:
            self._daily_date = today
            self._daily_count = 0
        self._daily_count += 1
        if callable(self._on_bubble):
            self._on_bubble(bubble, emotion)
        return {"text": bubble, "emotion": emotion}

    def step(
        self,
        sample: ForegroundSample,
        *,
        now: datetime | None = None,
        prefs: dict[str, Any] | None = None,
        pet_alive: bool = True,
        quiet_left: float = 0.0,
    ) -> dict[str, Any] | None:
        """推进一次状态机；返回触发的气泡字典，或 None（静默）。"""
        cfg = prefs if prefs is not None else ui_prefs.load()
        if not cfg.get("context_watch_enabled", False):
            self._focus_start_ts = None
            return None

        now_dt = now if now is not None else datetime.now()
        ts = now_dt.timestamp()
        prev_proc = self._last_proc
        self._last_proc = sample.process_name

        # 1. 敏感黑名单 / 全屏 / 勿扰 / 桌宠未存活 -> 保持静默
        if sample.is_private or sample.category == "private":
            return None
        if sample.is_fullscreen or quiet_left > 0.0 or not pet_alive:
            # 久坐计时只在离开编码/写作时清零；全屏时不打扰
            if sample.category not in ("coding", "writing"):
                self._focus_start_ts = None
            return None

        # 2. 更新连续专注计时
        if sample.category in ("coding", "writing"):
            if self._focus_start_ts is None:
                self._focus_start_ts = ts
        else:
            self._focus_start_ts = None

        if not self._can_emit(now_dt, ts):
            return None

        use_llm = bool(cfg.get("context_use_llm", False))
        who = self._who()

        # 3. 深夜熬夜关心（每晚最多 1 次，优先于久坐）
        if sample.category != "idle":
            night_hhmm = str(cfg.get("context_night_hour") or "23:30")
            is_night, night_key = _is_late_night(now_dt, night_hhmm)
            if is_night and self._last_night_key != night_key:
                self._last_night_key = night_key
                line = random.choice(_NIGHT_LINES).format(who=who)
                return {
                    "kind": "night",
                    **self._emit(
                        line,
                        now=now_dt,
                        ts=ts,
                        emotion="shy",
                        use_llm=use_llm,
                        scene_hint=f"已经过了 {night_hhmm}，对方还在用电脑，请用不超过 20 字温柔提醒早点休息。",
                    ),
                }

        # 4. 久坐专注提醒（连续 coding/writing >= 阈值，冷却 >= 60 分钟）
        focus_mins = float(cfg.get("context_focus_minutes") or 90.0)
        focus_secs = max(45.0, min(180.0, focus_mins)) * 60.0
        if (
            self._focus_start_ts is not None
            and (ts - self._focus_start_ts) >= focus_secs
            and (self._last_focus_alert_ts <= 0.0 or (ts - self._last_focus_alert_ts) >= FOCUS_COOLDOWN_SECONDS)
        ):
            self._last_focus_alert_ts = ts
            self._focus_start_ts = ts  # 重置下一段计时
            line = random.choice(_FOCUS_LINES).format(who=who)
            return {
                "kind": "focus",
                **self._emit(
                    line,
                    now=now_dt,
                    ts=ts,
                    emotion=None,
                    use_llm=use_llm,
                    scene_hint=f"对方已连续专注 {int(focus_mins)} 分钟，请用不超过 20 字温柔提醒喝水活动一下。",
                ),
            }

        # 5. 切入兴趣应用彩蛋（刚切换进入白名单应用，同应用冷却 >= 4 小时）
        whitelist = _parse_app_whitelist(str(cfg.get("context_apps") or ""))
        proc = sample.process_name
        if proc and proc != prev_proc and proc in whitelist:
            last_app_ts = self._app_cooldowns.get(proc, 0.0)
            if last_app_ts <= 0.0 or (ts - last_app_ts) >= APP_COOLDOWN_SECONDS:
                self._app_cooldowns[proc] = ts
                line = random.choice(_APP_LINES).format(who=who)[:15]
                return {
                    "kind": "app",
                    "app": proc,
                    **self._emit(
                        line,
                        now=now_dt,
                        ts=ts,
                        emotion="happy",
                        use_llm=use_llm,
                        scene_hint="对方刚打开了自己喜欢的兴趣应用，请用不超过 15 字轻快地打个招呼。",
                    ),
                }

        return None


_started = False
_start_lock = threading.Lock()


def start_watcher(bridge) -> None:
    """在 Windows 下启动每 15 秒轮询一次的后台守护线程（非 Windows 静默跳过）。"""
    global _started
    if os.name != "nt" or bridge is None:
        return
    with _start_lock:
        if _started:
            return
        _started = True

    def _emit_bubble(text: str, emotion: str | None) -> None:
        pet = getattr(bridge, "_pet", None)
        if pet is None:
            return
        if emotion:
            try:
                pet.publish_cmd("act", name=emotion, seconds=6)
            except Exception:  # noqa: BLE001
                pass
        pet.publish_bubble(text)

    def _owner_title() -> str:
        settings = getattr(bridge, "settings", None)
        return str(getattr(settings, "owner_title", "") or "").strip()

    watcher = ContextWatcher(on_bubble=_emit_bubble, owner_title_fn=_owner_title)

    def _loop() -> None:
        while True:
            time.sleep(POLL_SECONDS)
            try:
                prefs = ui_prefs.load()
                if not prefs.get("context_watch_enabled", False):
                    continue
                pet = getattr(bridge, "_pet", None)
                pet_alive = bool(pet.running()) if pet is not None else False
                quiet = float(pet.quiet_left()) if pet is not None else 0.0
                sample = probe_foreground_win32()
                watcher.step(sample, prefs=prefs, pet_alive=pet_alive, quiet_left=quiet)
            except Exception:  # noqa: BLE001
                logger.debug("情境感知轮询异常（已忽略）", exc_info=True)

    threading.Thread(target=_loop, name="context-watcher", daemon=True).start()


__all__ = [
    "APP_COOLDOWN_SECONDS",
    "ContextWatcher",
    "DAILY_MAX_BUBBLES",
    "FOCUS_COOLDOWN_SECONDS",
    "ForegroundSample",
    "GLOBAL_COOLDOWN_SECONDS",
    "POLL_SECONDS",
    "classify_process",
    "normalize_process_name",
    "probe_foreground_win32",
    "start_watcher",
]
