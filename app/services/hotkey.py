"""Windows 全局热键轮询与手势识别（标准库 ctypes，无钩子/无依赖）。"""

from __future__ import annotations

import ctypes
import logging
import re
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable

from services import ui_prefs

logger = logging.getLogger("hotkey")

POLL_INTERVAL = 0.05
DOUBLE_TAP_MAX_MS = 300
DOUBLE_TAP_GAP_MS = 400

_MODIFIER_CODES = {
    "CTRL": 0x11,
    "CONTROL": 0x11,
    "ALT": 0x12,
    "SHIFT": 0x10,
    "WIN": 0x5B,
    "WINDOWS": 0x5B,
}
_KEY_CODES = {
    "SPACE": 0x20,
    "TAB": 0x09,
    "ENTER": 0x0D,
    "RETURN": 0x0D,
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "BACKSPACE": 0x08,
    "DELETE": 0x2E,
    "HOME": 0x24,
    "END": 0x23,
    "PAGEUP": 0x21,
    "PAGEDOWN": 0x22,
    "LEFT": 0x25,
    "UP": 0x26,
    "RIGHT": 0x27,
    "DOWN": 0x28,
    "LEFTALT": 0xA4,
    "RIGHTALT": 0xA5,
    "LEFTCTRL": 0xA2,
    "RIGHTCTRL": 0xA3,
    "LEFTSHIFT": 0xA0,
    "RIGHTSHIFT": 0xA1,
    "LEFTWIN": 0x5B,
    "RIGHTWIN": 0x5C,
}


@dataclass(frozen=True)
class HotkeySpec:
    key: int
    modifiers: tuple[int, ...] = ()
    double_tap: bool = False


def _key_code(name: str) -> int:
    key = name.strip().upper()
    if key in _KEY_CODES:
        return _KEY_CODES[key]
    if len(key) == 1 and ("A" <= key <= "Z" or "0" <= key <= "9"):
        return ord(key)
    match = re.fullmatch(r"F([1-9]|1[0-9]|2[0-4])", key)
    if match:
        return 0x70 + int(match.group(1)) - 1
    raise ValueError(f"不支持的热键：{name}")


def parse_hotkey(value: str | None) -> HotkeySpec | None:
    """解析 F8、Ctrl+Space、LeftAlt*2 等设置；off/空值表示关闭。"""
    text = str(value or "").strip()
    if not text or text.casefold() in {"off", "none", "disabled"}:
        return None

    double_tap = False
    if "*" in text:
        parts = text.rsplit("*", 1)
        if len(parts) != 2 or parts[1].strip() != "2":
            raise ValueError("连按语法只支持 *2")
        text = parts[0].strip()
        double_tap = True

    pieces = [piece.strip() for piece in text.split("+")]
    if not pieces or any(not piece for piece in pieces):
        raise ValueError(f"热键格式不对：{value}")
    if double_tap and len(pieces) != 1:
        raise ValueError("*2 连按不能与组合键混用")

    modifiers: list[int] = []
    for piece in pieces[:-1]:
        code = _MODIFIER_CODES.get(piece.upper())
        if code is None:
            raise ValueError(f"不支持的修饰键：{piece}")
        if code in modifiers:
            raise ValueError(f"修饰键重复：{piece}")
        modifiers.append(code)
    key = _key_code(pieces[-1])
    if key in modifiers:
        raise ValueError("主键不能同时作为修饰键")
    return HotkeySpec(key=key, modifiers=tuple(modifiers), double_tap=double_tap)


class _Gesture:
    """把每 50ms 的按键状态变成按下/松开边沿；*2 需要短按 + 间隔 + 再按。"""

    def __init__(self, spec: HotkeySpec | None) -> None:
        self.spec = spec
        self.down = False
        self.first_down_at: float | None = None
        self.first_up_at: float | None = None
        self.second_active = False

    def step(self, is_down: bool, now: float) -> tuple[bool, bool]:
        if self.spec is None:
            self.down = False
            self.first_down_at = None
            self.first_up_at = None
            self.second_active = False
            return False, False

        if not self.spec.double_tap:
            pressed = is_down and not self.down
            released = not is_down and self.down
            self.down = is_down
            return pressed, released

        pressed = False
        released = False
        if self.first_up_at is not None and now - self.first_up_at > DOUBLE_TAP_GAP_MS / 1000:
            self.first_up_at = None

        if is_down and not self.down:
            if self.first_up_at is not None:
                pressed = True
                self.second_active = True
                self.first_up_at = None
            else:
                self.first_down_at = now
        elif not is_down and self.down:
            if self.second_active:
                released = True
                self.second_active = False
                self.first_down_at = None
                self.first_up_at = None
            else:
                duration = now - self.first_down_at if self.first_down_at is not None else float("inf")
                if duration <= DOUBLE_TAP_MAX_MS / 1000:
                    self.first_up_at = now
                else:
                    self.first_up_at = None
                self.first_down_at = None

        self.down = is_down
        return pressed, released


def _native_key_state() -> Callable[[int], bool]:
    """延迟加载 Win32 API，确保非 Windows 导入本模块也安全。"""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    get_async_key_state = user32.GetAsyncKeyState
    get_async_key_state.argtypes = (ctypes.c_int,)
    get_async_key_state.restype = ctypes.c_short

    def is_down(vk: int) -> bool:
        return bool(get_async_key_state(vk) & 0x8000)

    return is_down


class HotkeyMonitor:
    """后台轮询全局按键；默认不启动，Bridge 只在 Windows 显式 start。"""

    def __init__(
        self,
        emit: Callable[[dict], None],
        *,
        focus_type: Callable[[str], object] | None = None,
        preferences: dict | None = None,
        key_state: Callable[[int], bool] | None = None,
        interval: float = POLL_INTERVAL,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._emit = emit
        # 带一个参数：type_open 时桌宠可能在（那样弹头顶输入条，不叫主窗），
        # talk_down 仍然要主窗。见 chat_web.Bridge._focus_for_hotkey。
        self._focus_type = focus_type or (lambda action: None)
        self._key_state = key_state
        self._interval = max(0.01, float(interval))
        self._clock = clock
        self._prefs_lock = threading.Lock()
        self._prefs = dict(ui_prefs.load() if preferences is None else preferences)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._signature: tuple | None = None
        self._talk_gesture = _Gesture(None)
        self._type_gesture = _Gesture(None)
        self._talk_active = False

    def update_preferences(self, values: dict) -> None:
        """热更新 ui.json 偏好；下一次轮询会重置旧手势并结束残留收音。"""
        cleaned, errors = ui_prefs.clean(values or {})
        if errors:
            logger.warning("忽略无效热键偏好：%s", "；".join(errors))
        with self._prefs_lock:
            self._prefs.update(cleaned)

    def _preferences(self) -> dict:
        with self._prefs_lock:
            return dict(self._prefs)

    def start(self) -> bool:
        if sys.platform != "win32":
            logger.debug("全局热键仅在 Windows 启用")
            return False
        if self._thread is not None and self._thread.is_alive():
            return True
        try:
            if self._key_state is None:
                self._key_state = _native_key_state()
        except Exception:  # noqa: BLE001 - 热键不可用不能阻止聊天服务启动
            logger.exception("初始化 GetAsyncKeyState 失败；全局热键未启用")
            return False
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="global-hotkeys", daemon=True
        )
        self._thread.start()
        logger.info("全局热键监视已启动（%.0fms 轮询）", self._interval * 1000)
        return True

    def stop(self, timeout: float = 2.5) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(max(0.0, timeout))
            if thread.is_alive():
                logger.warning("全局热键线程未在 %.1f 秒内退出", timeout)
            else:
                self._thread = None
        if self._talk_active:
            self._talk_active = False
            self._emit_action("talk_up", [])

    def _run(self) -> None:
        while not self._stop.is_set():
            started = self._clock()
            try:
                self.poll_once(started)
            except Exception:  # noqa: BLE001 - 坏的键盘状态不能打死主服务
                logger.exception("全局热键轮询失败，停止监视")
                break
            self._stop.wait(max(0.0, self._interval - (self._clock() - started)))

    def _is_down(self, spec: HotkeySpec | None) -> bool:
        if spec is None or self._key_state is None:
            return False
        return bool(self._key_state(spec.key)) and all(
            self._key_state(modifier) for modifier in spec.modifiers
        )

    def _emit_action(self, action: str, emitted: list[str]) -> None:
        # 说话与打字都要把窗口置前：状态条和输入框都在窗口里，光有 DOM 焦点
        # 用户在别的窗口时什么也看不到（2026-10-25 实测踩到）。
        if action in {"type_open", "talk_down"}:
            try:
                focused = self._focus_type(action)
                if focused is False:
                    logger.warning("全局热键未能将桌面窗口置前：%s", action)
            except Exception:  # noqa: BLE001 - 聚焦失败不影响事件广播
                logger.exception("全局热键聚焦窗口失败：%s", action)
        logger.info("热键事件：%s", action)
        try:
            self._emit({"type": "hotkey", "action": action})
            emitted.append(action)
        except Exception:  # noqa: BLE001 - SSE 页面断开不影响热键线程
            logger.exception("广播全局热键事件失败：%s", action)

    def _set_talk(self, active: bool, emitted: list[str]) -> None:
        if self._talk_active == active:
            return
        self._talk_active = active
        self._emit_action("talk_down" if active else "talk_up", emitted)

    def _ensure_gestures(self, prefs: dict, emitted: list[str]) -> str:
        mode = prefs.get("voice_mode", "hold")
        talk_value = prefs.get("talk_hotkey", "LeftAlt*2")
        type_value = prefs.get("type_hotkey", "LeftCtrl*2")
        signature = (mode, talk_value, type_value)
        if signature == self._signature:
            return mode

        if self._talk_active:
            self._set_talk(False, emitted)
        try:
            talk_spec = parse_hotkey(talk_value)
        except ValueError as exc:
            logger.warning("说话热键无效，已关闭：%s", exc)
            talk_spec = None
        try:
            type_spec = parse_hotkey(type_value)
        except ValueError as exc:
            logger.warning("打字热键无效，已关闭：%s", exc)
            type_spec = None
        self._talk_gesture = _Gesture(talk_spec)
        self._type_gesture = _Gesture(type_spec)
        self._signature = signature
        return mode if mode in {"hold", "toggle"} else "hold"

    def poll_once(self, now: float | None = None) -> list[str]:
        """执行一轮采样，供 Windows 线程与无副作用自测共用。"""
        emitted: list[str] = []
        if self._key_state is None:
            return emitted
        moment = self._clock() if now is None else float(now)
        prefs = self._preferences()
        mode = self._ensure_gestures(prefs, emitted)

        talk_pressed, talk_released = self._talk_gesture.step(
            self._is_down(self._talk_gesture.spec), moment
        )
        if mode == "toggle":
            if talk_pressed:
                self._set_talk(not self._talk_active, emitted)
        else:
            if talk_pressed:
                self._set_talk(True, emitted)
            if talk_released:
                self._set_talk(False, emitted)

        type_pressed, _ = self._type_gesture.step(
            self._is_down(self._type_gesture.spec), moment
        )
        if type_pressed:
            self._emit_action("type_open", emitted)
        return emitted


__all__ = ["HotkeyMonitor", "HotkeySpec", "parse_hotkey"]
