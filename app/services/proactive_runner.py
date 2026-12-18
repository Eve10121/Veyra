"""主动开口运行器：网页端定时检查、候选排序、独立轮次执行、未读计数与托盘气泡。"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from pathlib import Path
from typing import Callable

from agent_core.engine.context import Stimulus
from services import game_lock
from services import memory_recall
from services import proactive_web
from services import push_relay
from services import session_mode
from services import session_repair
from services import usage as usage_service

logger = logging.getLogger("chat_web")


class ProactiveRunner:
    """负责网页版主动开口与扩展主动事件投递，以及托盘气泡/未读提醒。"""

    def __init__(
        self,
        *,
        sessions,
        loop: asyncio.AbstractEventLoop,
        busy: threading.Lock,
        get_active_key: Callable[[], str],
        get_settings: Callable,
        get_agent: Callable,
        get_mode: Callable[[str], str],
        apply_persona: Callable[[str, str], None],
        make_channel: Callable,
        emit: Callable[[dict], None],
        publish_pet_bubble: Callable[[str], None],
        quiet_left: Callable[[], float],
        run_extension_turn: Callable[[str, str], object],
        desktop_key: str = "desk:scratch",
    ) -> None:
        self._sessions = sessions
        self._loop = loop
        self._busy = busy
        self._get_active_key = get_active_key
        self._get_settings = get_settings
        self._get_agent = get_agent
        self._get_mode = get_mode
        self._apply_persona = apply_persona
        self._make_channel = make_channel
        self._emit = emit
        self._publish_pet_bubble = publish_pet_bubble
        self._quiet_left = quiet_left
        self._run_extension_turn = run_extension_turn
        self._desktop_key = desktop_key

        # 主动开口：主人最后一次真的说话是几点（闲置判断用；启动时当"刚说过"）
        self._last_owner_ts = time.time()
        # 托盘气泡：网页版主动开口时留给宿主轮询（见 /api/host/notice）
        self._tray_lock = threading.Lock()
        self._tray_seq = 0
        self._tray_notice: dict = {}
        # 她在某个非当前会话里主动说过话：{key: 条数}，切过去就清掉
        self._unread: dict[str, int] = {}

    def note_owner_activity(self, ts: float | None = None) -> None:
        self._last_owner_ts = time.time() if ts is None else float(ts)

    def view(self) -> dict:
        return proactive_web.describe(self._get_active_key())

    def configure(self, payload: dict) -> dict:
        """页面改设置：{"key": "web:xxx", "session": bool} 开关某个会话（缺省=当前会话）/
        {"enabled": bool} 总开关 / {"daily_max": n, "idle_hours": h} 数值。"""
        payload = payload or {}
        active_key = self._get_active_key()
        key = str(payload.get("key") or active_key)
        if "session" in payload:
            proactive_web.set_session(key, bool(payload.get("session")))
        if "enabled" in payload:
            proactive_web.set_enabled(bool(payload.get("enabled")))
        numeric = {
            k: v
            for k, v in payload.items()
            if k in ("daily_max", "idle_hours", "morning", "night")
        }
        if numeric:
            proactive_web.update(numeric)
        return proactive_web.describe(str(payload.get("view") or active_key))

    def tick(self) -> None:
        """每分钟问一次「某个会话该不该由她先开口」；一次 tick 最多发一条。"""
        if self._busy.locked():
            return  # 正在聊/正在跑任务，别插话
        quiet_left = self._quiet_left()
        for key, last_ts in self.candidates():
            kind = proactive_web.tick(key, last_ts, quiet_left=quiet_left)
            fact = None
            if not kind:
                fact = proactive_web.fact_tick(key, quiet_left=quiet_left)
                if fact:
                    kind = "fact"
            if not kind:
                continue
            if not self._busy.acquire(blocking=False):
                return
            try:
                asyncio.run_coroutine_threadsafe(
                    self.say(kind, key, fact=fact), self._loop
                ).result(120)
                if kind == "fact":
                    proactive_web.mark_fact(key, fact)
                else:
                    proactive_web.mark(key, kind)
            except Exception:  # noqa: BLE001 - 主动开口失败绝不能影响聊天
                logger.warning("主动开口失败（%s @ %s）", kind, key, exc_info=True)
            finally:
                self._busy.release()
            return

    def candidates(self) -> list[tuple[str, float]]:
        """哪些会话可能开口：先从"她说过话"的时间算，由新到旧。"""
        from services import memory as memory_service

        try:
            rows = memory_service.overview().get("sessions", [])
        except Exception:  # noqa: BLE001 - 读不到就当没有候选
            return []
        active_key = self._get_active_key()
        out: list[tuple[str, float]] = []
        for row in rows:
            key = str(row.get("key") or "")
            if not key or key == self._desktop_key:
                continue
            updated = float(row.get("updated_at") or 0)
            if key == active_key:
                updated = max(updated, self._last_owner_ts)
            out.append((key, updated))
        out.sort(key=lambda item: item[1], reverse=True)
        return out

    async def say(self, kind: str, key: str, fact: dict | None = None) -> None:
        """跑一轮"她自己开口"：触发语只给模型看，不留在历史里。"""
        conversation = self._sessions.get(key)
        if conversation is None:
            return
        settings = self._get_settings()
        agent = self._get_agent()
        mode = self._get_mode(key)
        idle_hours = max(0.0, (time.time() - self._last_owner_ts) / 3600.0)
        trigger = proactive_web.compose_prompt(kind, idle_hours, fact)
        logger.info("主动开口（%s @ %s）：%s", kind, key, trigger[:40])
        token = session_mode.set_current(mode)
        game_turn_token = game_lock.begin_turn(prefix="proactive")
        reply = None
        try:
            async with conversation.lock:
                self._apply_persona(mode, key)
                memory_recall.install(
                    conversation,
                    session_dir=settings.session_dir,
                    imported_dir=Path(settings.session_dir).parent / "imported",
                )
                start = len(conversation.turns)
                conversation.add_user(trigger)
                conversation.echo_pending = True
                try:
                    stim = Stimulus(
                        session_key=key,
                        text=trigger,
                        images=[],
                        channel="web",
                    )
                    reply = await agent.turn(stim, self._make_channel(), conversation)
                finally:
                    conversation.echo_pending = False
                try:
                    del conversation.turns[start]
                except (IndexError, TypeError):
                    pass
                conversation.save()
        finally:
            session_mode.reset(token)
            game_lock.end_turn(game_turn_token)

        text = (getattr(reply, "text", "") or "").strip() if reply else ""
        if not text:
            return
        emotion, text = session_repair.split_emotion(text)
        if not text:
            return
        try:
            for turn in reversed(conversation.turns):
                if turn.get("role") == "assistant" and isinstance(turn.get("content"), str):
                    cleaned_turn = session_repair.strip_emotion(turn["content"])
                    if cleaned_turn != turn["content"]:
                        turn["content"] = cleaned_turn
                        conversation.save()
                    if emotion:
                        turn["emotion"] = emotion
                    break
        except Exception:  # noqa: BLE001 - 清历史失败不能影响主动开口
            logger.debug("清理主动消息里的情绪标记失败", exc_info=True)
        usage = getattr(agent.llm, "last_usage", {}) or {}
        if usage.get("prompt_tokens"):
            agent.memory.prompt_tokens[key] = int(usage["prompt_tokens"])
        usage_service.record(
            getattr(settings, "model", "") or "?",
            usage,
            provider=usage_service.provider_of(getattr(settings, "base_url", "")),
        )
        logger.info("她（主动·%s @ %s）：%s", kind, key, text[:60])
        if key == self._get_active_key():
            self._emit(
                {
                    "type": "reply",
                    "text": text,
                    "actions": [],
                    "elapsed": round(getattr(reply, "elapsed", 0.0), 1),
                    "steps": [],
                    "proactive": kind,
                    "emotion": emotion,
                }
            )
            self._publish_pet_bubble(text)
        else:
            with self._tray_lock:
                self._unread[key] = self._unread.get(key, 0) + 1
            try:
                title = str(getattr(conversation, "title", "") or "")
            except Exception:  # noqa: BLE001
                title = ""
            self.set_tray_notice(f"「{title or key}」{text}", source=f"主动·{kind}")
            return
        self.set_tray_notice(text, source=f"主动·{kind}")

    def run_scheduled(
        self,
        key: str,
        prompt: str,
        *,
        allow_work_tools: bool = False,
        source: str = "定时任务",
    ) -> str:
        """供核心调度引擎同步调用（在独立事件循环中执行一轮定时任务并多端推送）。"""
        fut = asyncio.run_coroutine_threadsafe(
            self._run_scheduled_async(
                key,
                prompt,
                allow_work_tools=allow_work_tools,
                source=source,
            ),
            self._loop,
        )
        return str(fut.result(180) or "")

    async def _run_scheduled_async(
        self,
        key: str,
        prompt: str,
        *,
        allow_work_tools: bool = False,
        source: str = "定时任务",
    ) -> str:
        """执行一轮定时任务：默认强制 chat 只读模式，完成后统一推送网页/桌宠/托盘/手机。"""
        conversation = self._sessions.get(key)
        if conversation is None:
            return ""
        settings = self._get_settings()
        agent = self._get_agent()
        mode = session_mode.WORK if allow_work_tools else session_mode.CHAT
        token = session_mode.set_current(mode)
        game_turn_token = game_lock.begin_turn(prefix="scheduled")
        reply = None
        try:
            async with conversation.lock:
                self._apply_persona(mode, key)
                memory_recall.install(
                    conversation,
                    session_dir=settings.session_dir,
                    imported_dir=Path(settings.session_dir).parent / "imported",
                )
                start = len(conversation.turns)
                conversation.add_user(prompt)
                conversation.echo_pending = True
                try:
                    stim = Stimulus(
                        session_key=key,
                        text=prompt,
                        images=[],
                        channel="web",
                    )
                    reply = await agent.turn(stim, self._make_channel(), conversation)
                finally:
                    conversation.echo_pending = False
                try:
                    del conversation.turns[start]
                except (IndexError, TypeError):
                    pass
                conversation.save()
        finally:
            session_mode.reset(token)
            game_lock.end_turn(game_turn_token)

        text = (getattr(reply, "text", "") or "").strip() if reply else ""
        if not text:
            return ""
        emotion, text = session_repair.split_emotion(text)
        if not text:
            return ""
        try:
            for turn in reversed(conversation.turns):
                if turn.get("role") == "assistant" and isinstance(turn.get("content"), str):
                    cleaned_turn = session_repair.strip_emotion(turn["content"])
                    if cleaned_turn != turn["content"]:
                        turn["content"] = cleaned_turn
                        conversation.save()
                    if emotion:
                        turn["emotion"] = emotion
                    break
        except Exception:  # noqa: BLE001
            logger.debug("清理定时消息里的情绪标记失败", exc_info=True)
        usage = getattr(agent.llm, "last_usage", {}) or {}
        if usage.get("prompt_tokens"):
            agent.memory.prompt_tokens[key] = int(usage["prompt_tokens"])
        usage_service.record(
            getattr(settings, "model", "") or "?",
            usage,
            provider=usage_service.provider_of(getattr(settings, "base_url", "")),
        )
        logger.info("定时任务完成（%s @ %s）：%s", source, key, text[:60])
        if key == self._get_active_key():
            self._emit(
                {
                    "type": "reply",
                    "text": text,
                    "actions": [],
                    "elapsed": round(getattr(reply, "elapsed", 0.0), 1),
                    "steps": [],
                    "proactive": source,
                    "emotion": emotion,
                }
            )
            self._publish_pet_bubble(text)
            self.set_tray_notice(text, source=source)
        else:
            with self._tray_lock:
                self._unread[key] = self._unread.get(key, 0) + 1
            try:
                title = str(getattr(conversation, "title", "") or "")
            except Exception:  # noqa: BLE001
                title = ""
            self.set_tray_notice(f"「{title or key}」{text}", source=source)
        return text

    def trigger(
        self,
        text: str,
        source: str = "扩展",
        *,
        post_images: list[bytes] | None = None,
    ) -> bool:
        """扩展说「该提醒了」：以她的人设起一轮对话，页面收到 event + reply（可附带结果图）。"""
        if self._quiet_left() > 0:
            logger.info("安静中，跳过主动开口（%s）：%s", source, str(text)[:40])
            return False
        if self._busy.locked():
            return False
        self._busy.acquire()
        try:
            if post_images:
                coro = self._run_extension_turn(text, source, post_images=list(post_images))
            else:
                coro = self._run_extension_turn(text, source)
            future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        except Exception:  # noqa: BLE001 - 排不进循环就别把锁留在手里
            self._busy.release()
            logger.exception("主动对话排队失败")
            return False
        future.add_done_callback(lambda _f: self._busy.release())
        return True

    def emit_event(self, text: str, source: str = "扩展") -> None:
        """往聊天流插一条轻提示事件条（不触发模型回复，如「开始跑 XX」）。"""
        line = " ".join(str(text or "").split())
        if not line:
            return
        try:
            self._emit({"type": "event", "source": source, "text": line[:200]})
        except Exception:  # noqa: BLE001
            logger.debug("推送事件条失败", exc_info=True)

    def emit_image(self, png: bytes) -> bool:
        """往聊天流直接推一张图片（触发对话被静音/占忙时的截图兜底）。"""
        if not png:
            return False
        try:
            from services import chat_media

            mime = "image/jpeg" if png[:2] == b"\xff\xd8" else "image/png"
            ref = chat_media.save(png, mime)
            url = chat_media.url(ref)
            self._emit({"type": "image", "url": url})
            return True
        except Exception:  # noqa: BLE001
            logger.debug("推送图片事件失败", exc_info=True)
            return False

    def unread_for(self, key: str) -> int:
        with self._tray_lock:
            return int(self._unread.get(str(key), 0))

    def clear_unread(self, key: str) -> None:
        with self._tray_lock:
            self._unread.pop(str(key), None)

    def set_tray_notice(self, text: str, source: str = "") -> None:
        line = " ".join(str(text or "").split())
        if not line:
            return
        with self._tray_lock:
            self._tray_seq += 1
            self._tray_notice = {"id": self._tray_seq, "text": line[:120], "source": source}
        push_relay.notify_async(line, source=source)

    def tray_notice(self, since: int = 0) -> dict:
        """宿主每 3 秒问一次：id 比它手里的大，就是一条新通知。"""
        with self._tray_lock:
            notice = dict(self._tray_notice)
        since = int(since or 0)
        if not notice or int(notice.get("id") or 0) <= since:
            return {"id": max(0, since), "text": ""}
        return notice
