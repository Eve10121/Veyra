"""伙伴工作会话的桌面操作。授权只保存在当前进程，接管后本轮不再派发。"""

from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlsplit

from services import cua_win32, extensions, session_mode, ui_prefs
from services.desktop_observation import Observation, ObservationError


class Receipt(str):
    """保留原有的文本工具接口，同时将桌面状态传给过程卡和执行闸门。"""

    def __new__(cls, status: str, message: str, *, reply: str = "", followup_reply: str = ""):
        label = {
            "denied": "拒绝",
            "invalid": "未执行",
            "pending": "已发出，待核实",
            "error": "失败",
            "unknown": "结果不明，请先核对，勿重复操作",
            "paused": "已暂停",
        }[status]
        note = super().__new__(cls, f"{label}。{message}"[:4000])
        note.status = status
        # 只把宿主生成的说明作为最终答复。异常原文可能含有路径、输入内容等。
        note.terminal_reply = reply or {
            "paused": message,
            "denied": "这次电脑操作没有获得许可，已停下。具体原因可以在「过程」里查看。",
            "unknown": "我无法确认这次电脑操作是否生效，已经停下。请先核对目标窗口。",
        }.get(status, "")
        note.followup_reply = followup_reply
        return note


@dataclass
class _Turn:
    bridge: object
    stim: object
    owner: str
    stopped: bool = False
    verify: Callable[[], bool] | None = None
    confirmed_at: float | None = None
    observation: Observation | None = None
    generation: object | None = None


_current = ContextVar("desktop_turn", default=None)
_generation = object()


def revoke() -> None:
    """关掉再打开、切换伙伴再返回时也不能复用旧授权。"""
    global _generation
    _generation = object()


@contextmanager
def user_turn(bridge, stim):
    turn = _Turn(bridge, stim, stim.session_key)
    token = _current.set(turn)
    try:
        yield
    finally:
        turn.stopped = True
        turn.verify = None
        turn.observation = None
        _current.reset(token)


def set_observation(frame: Observation | None):
    turn = _current.get()
    if turn:
        turn.observation = frame
        turn.generation = _generation


def observation(identifier: str) -> Observation:
    turn = _current.get()
    if (not turn or turn.stopped or turn.generation is not _generation or not turn.observation
            or not identifier or turn.observation.id != identifier):
        raise ObservationError("观察编号已失效或不属于本轮。")
    return turn.observation


def can_dispatch() -> bool:
    """启动 MCP 服务可能需要数秒，在真正发送请求之前再检查。"""
    turn = _current.get()
    return bool(turn and not turn.stopped and turn.verify and turn.verify())


def confirmation_age() -> float | None:
    turn = _current.get()
    if turn and turn.confirmed_at is not None:
        return time.monotonic() - turn.confirmed_at
    return None


def finish_dispatch() -> None:
    turn = _current.get()
    if turn:
        turn.verify = None
        turn.confirmed_at = None


def available(stim) -> bool:
    turn = _current.get()
    if not turn or turn.stopped or turn.stim is not stim or session_mode.is_chat():
        return False
    host = turn.bridge
    return (
        stim.channel == "web"
        and turn.owner == host.active_key == stim.session_key
        and host.mode_of(turn.owner) == session_mode.WORK
        and extensions.is_enabled("windows_mcp")
        and cua_win32.ENGINE.enabled()
    )


_READ_ONLY = {"win_look", "win_shot", "win_displays", "win_status", "win_wait", "win_waitfor"}


def _target(name, args):
    """桌面坐标和元素编号不能证明实际命中哪个应用，授权至多复用于相同前台窗口。"""
    if name in _READ_ONLY:
        return ()
    if name == "win_open_url":
        raw = str(args.get("url") or "").strip()
        return (urlsplit(raw).netloc.lower() or raw,)
    if name == "win_app":
        return tuple(str(args.get(k) or "") for k in ("mode", "name", "executable"))
    if name == "win_clipboard":
        return (args.get("mode") or "get",)
    return cua_win32.foreground_identity()


def _policy(turn, name, args):
    if not available(turn.stim):
        return None
    prefs = ui_prefs.load()
    mode = prefs.get("cua_permission")
    if mode not in ("ask-once", "ask-each-turn", "never-ask"):
        return None
    target = _target(name, args)
    if target is None:
        return None
    # 输入清空、按回车、拖拽和组合键分别授权，授权记录不保留输入的正文。
    options = tuple(str(args.get(k, "")) for k in (
        "clear", "press_enter", "drag", "shortcut", "button", "clicks", "loc", "from_loc", "label",
        "observation_id", "coordinate_space",
    ))
    if _picture(name, args):
        options += (prefs.get("cua_images", True),)
    return (_generation, turn.owner, mode, bool(prefs.get("tool_confirm_prompt")), name, target, options)


def _picture(name, args):
    return name == "win_shot" or (
        name == "win_look" and str(args.get("image", "")).strip().lower() in ("true", "yes", "1", "on")
    )


def vision_model(settings):
    from agent_core.engine.agent import desktop_vision_model

    turn = _current.get()
    agent = getattr(turn.bridge, "agent", None) if turn else None
    return desktop_vision_model(settings, getattr(agent, "vision_llm", None))


class DesktopPolicy:
    def __init__(self):
        self._grants = {}

    def stop(self):
        self._grants.clear()
        set_observation(None)
        turn = _current.get()
        if turn:
            turn.stopped = True

    async def authorize(self, stim, name, args, *, high_risk):
        turn = _current.get()
        if not turn or turn.stim is not stim or turn.stopped:
            return Receipt("denied", "桌面操作只可由当前伙伴的工作会话发起。请等待用户重新发起。")
        policy = _policy(turn, name, args)
        if not policy:
            return Receipt("denied", "请检查电脑操作权限、扩展、当前工作会话和前台窗口。")
        _, _, mode, prompt, _, target, options = policy
        destination = ""
        if _picture(name, args):
            if not options[-1]:
                return Receipt("denied", "已设置仅使用控件文本，未截图。")
            if name == "win_shot":
                destination = "截图将发送到聊天并保留在历史记录中。"
            else:
                model = vision_model(turn.bridge.settings)
                if not model:
                    return Receipt("invalid", "视觉模型不可用，未截图。可改用控件文本，请保持原观察范围。")
                destination = f"截图仅交给视觉模型 {model}，不会发到聊天。"
        now = time.monotonic()
        self._grants = {key: end for key, end in self._grants.items() if end > now and key[0] is _generation}
        once = mode == "ask-once" and name not in _READ_ONLY
        ask = mode == "ask-each-turn" or (once and policy not in self._grants)
        if ask or (prompt and high_risk):
            notice = ""
            if ask:
                notice = "仅允许本次操作。"
                if once:
                    notice = "同一伙伴对同一目标的同类操作可复用本次许可 30 分钟。"
                if target and isinstance(target[0], int):
                    notice += f" 当前前台窗口进程号 {target[0]}。确认时请保持目标窗口在前台。"
            allowed, reason = await turn.bridge._tool_confirm.request(
                name, args, turn.owner, desktop_notice=notice + destination
            )
            if not allowed:
                return Receipt("denied", reason or "未获用户授权。")
            turn.confirmed_at = time.monotonic()
            if _policy(turn, name, args) != policy:
                return Receipt("denied", "等待期间权限、会话或前台窗口已变化。请重新发起。")
            if ask and once:
                self._grants[policy] = time.monotonic() + 1800
        turn.verify = lambda: (
            (not once or self._grants.get(policy, 0) > time.monotonic())
            and _policy(turn, name, args) == policy
        )
        return None
