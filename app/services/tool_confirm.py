r"""高危工具人工确认闸门（HITL）。

Chat Bridge 的通用高危工具确认默认关闭。桌面操作另按「什么时候问我」决定，
两项都需要确认时共用一张卡。限定范围的桌面确认不接受会话级放行。

当模型尝试调用标记为 ``risk == "confirm"`` 的工具（写文件、关程序、桌面键鼠操作、
修改游戏配置或设备控制）时，先通过 SSE 推送 ``tool_confirm_request`` 给前端，
在 ``asyncio.Event`` 上挂起等待用户点击「允许 / 本会话放行 / 拒绝」。

特点：
- 线程安全：HTTP 线程通过 ``resolve()`` / ``cancel_all()`` 唤醒事件循环中的协程；
- 防泄漏：支持超时自动拒绝、SSE 断线即时释放、以及 ``/api/cancel`` 中途取消；
- 按会话记忆：支持「本会话同类工具自动放行」，重置会话时自动清空。
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import threading
import time
from typing import Any, Callable

logger = logging.getLogger("tool_confirm")

VALID_DECISIONS = frozenset({"allow", "deny", "allow_session"})
DEFAULT_TIMEOUT = 60.0
_MAX_ARGS_SUMMARY = 240
_MAX_VALUE_LEN = 80


def summarize_args(args: dict[str, Any] | None) -> str:
    """把工具参数压成可读、简短的一行摘要，避免确认卡片被长内容撑爆。"""
    if not isinstance(args, dict) or not args:
        return "（无参数）"
    parts: list[str] = []
    for key, value in args.items():
        if isinstance(value, (dict, list)):
            try:
                raw = json.dumps(value, ensure_ascii=False)
            except (TypeError, ValueError):
                raw = str(value)
        else:
            raw = str(value)
        compact = " ".join(raw.split())
        if len(compact) > _MAX_VALUE_LEN:
            compact = compact[: _MAX_VALUE_LEN - 1] + "…"
        parts.append(f"{key}={compact}")
    joined = ", ".join(parts)
    if len(joined) > _MAX_ARGS_SUMMARY:
        joined = joined[: _MAX_ARGS_SUMMARY - 1] + "…"
    return joined


def normalize_decision(
    decision: str = "",
    *,
    allow: bool | None = None,
    remember_session: bool = False,
) -> str:
    """把前端提交的确认结果归一化为 allow / allow_session / deny，非法返回空串。"""
    raw = str(decision or "").strip().lower()
    if raw in VALID_DECISIONS:
        return raw
    if allow is not None:
        if allow:
            return "allow_session" if remember_session else "allow"
        return "deny"
    return ""


class ToolConfirmGate:
    """管理所有待确认的高危工具调用以及按会话记住的放行规则。"""

    def __init__(
        self,
        *,
        emit: Callable[[dict[str, Any]], None],
        listener_count: Callable[[], int],
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self._emit = emit
        self._listener_count = listener_count
        self._timeout = max(1.0, float(timeout))
        self._lock = threading.Lock()
        self._pending: dict[str, dict[str, Any]] = {}
        self._session_allowed: dict[str, set[str]] = {}

    def is_session_allowed(self, session_key: str, tool: str) -> bool:
        with self._lock:
            return tool in self._session_allowed.get(session_key or "", ())

    def clear_session(self, session_key: str) -> None:
        with self._lock:
            self._session_allowed.pop(session_key or "", None)

    def pending_ids(self) -> list[str]:
        with self._lock:
            return list(self._pending.keys())

    async def request(
        self,
        tool: str,
        args: dict[str, Any] | None = None,
        session_key: str = "",
        *,
        timeout: float | None = None,
        desktop_notice: str = "",
    ) -> tuple[bool, str]:
        """挂起等待用户确认高危工具调用，返回 (是否放行, 拒绝原因)。"""
        if not desktop_notice and self.is_session_allowed(session_key, tool):
            logger.info("高危工具 %s 已在本会话放行列表中，直接执行", tool)
            return True, ""
        if self._listener_count() <= 0:
            logger.info("高危工具 %s 无可用前端连接，直接拒绝", tool)
            return False, f"当前没有可确认的页面连接，已拒绝执行高危工具 {tool}。"

        wait_seconds = self._timeout if timeout is None else max(0.05, float(timeout))
        confirm_id = secrets.token_hex(6)
        loop = asyncio.get_running_loop()
        event = asyncio.Event()
        entry: dict[str, Any] = {
            "event": event,
            "loop": loop,
            "decision": "",
            "tool": tool,
            "session_key": session_key,
            "desktop_notice": desktop_notice,
        }
        with self._lock:
            self._pending[confirm_id] = entry

        summary = summarize_args(args)
        self._emit(
            {
                "type": "tool_confirm_request",
                "id": confirm_id,
                "tool": tool,
                "args_summary": summary,
                **({"desktop_notice": desktop_notice} if desktop_notice else {}),
                "timeout": int(round(wait_seconds)),
            }
        )

        decision = ""
        try:
            deadline = time.monotonic() + wait_seconds
            while True:
                if event.is_set():
                    break
                left = deadline - time.monotonic()
                if left <= 0:
                    decision = "timeout"
                    break
                if self._listener_count() <= 0:
                    decision = "disconnected"
                    break
                try:
                    await asyncio.wait_for(event.wait(), timeout=min(0.5, left))
                except asyncio.TimeoutError:
                    continue
            with self._lock:
                resolved = str(entry.get("decision") or "")
            decision = resolved or decision or "timeout"
        except asyncio.CancelledError:
            decision = "cancelled"
            raise
        finally:
            with self._lock:
                self._pending.pop(confirm_id, None)
            self._emit(
                {
                    "type": "tool_confirm_resolved",
                    "id": confirm_id,
                    "tool": tool,
                    "decision": decision or "cancelled",
                }
            )

        if decision == "allow_session":
            with self._lock:
                self._session_allowed.setdefault(session_key or "", set()).add(tool)
            logger.info("高危工具 %s 已获允许（本会话自动放行）", tool)
            return True, ""
        if decision == "allow":
            logger.info("高危工具 %s 已获单次允许", tool)
            return True, ""
        if decision == "deny":
            logger.info("高危工具 %s 被用户拒绝", tool)
            return False, f"用户拒绝执行工具 {tool}，请尊重用户决定，不要继续尝试。"
        if decision == "disconnected":
            logger.info("高危工具 %s 等待期间连接断开，已拒绝", tool)
            return False, f"等待确认期间页面连接已断开，已取消执行工具 {tool}。"
        if decision == "cancelled":
            logger.info("高危工具 %s 等待期间被取消", tool)
            return False, f"当前操作已取消，未执行工具 {tool}。"
        logger.info("高危工具 %s 等待确认超时（%.1fs），已拒绝", tool, wait_seconds)
        return False, f"等待用户确认超时，已自动拒绝执行工具 {tool}。"

    def resolve(
        self,
        confirm_id: str,
        decision: str = "",
        *,
        allow: bool | None = None,
        remember_session: bool = False,
    ) -> dict[str, Any]:
        """由 HTTP 线程调用：写入用户选择并唤醒挂起协程。"""
        cid = str(confirm_id or "").strip()
        norm = normalize_decision(
            decision, allow=allow, remember_session=remember_session
        )
        if not cid:
            return {"ok": False, "error": "缺少 confirm id"}
        if not norm:
            return {
                "ok": False,
                "error": "decision 只能是 allow / deny / allow_session",
            }
        with self._lock:
            entry = self._pending.get(cid)
            if entry is None or entry["decision"]:
                return {"ok": False, "error": "该确认请求已过期或已处理"}
            if norm == "allow_session" and entry["desktop_notice"]:
                return {"ok": False, "error": "当前桌面权限不允许按会话放行"}
            entry["decision"] = norm
            loop = entry["loop"]
            event = entry["event"]
        try:
            loop.call_soon_threadsafe(event.set)
        except RuntimeError:
            pass
        return {"ok": True, "id": cid, "decision": norm}

    def cancel_all(self) -> None:
        """立即释放所有待确认请求（用于 /api/cancel 或 /api/reset）。"""
        with self._lock:
            entries = list(self._pending.values())
            for entry in entries:
                if not entry.get("decision"):
                    entry["decision"] = "cancelled"
        for entry in entries:
            try:
                entry["loop"].call_soon_threadsafe(entry["event"].set)
            except RuntimeError:
                pass
