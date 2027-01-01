r"""网页对话桥接层：HTTP 线程 ↔ asyncio 事件循环之间的唯一通道。"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import queue
import secrets
import threading
import time
from pathlib import Path

from agent_core.config import Settings
from agent_core.embeddings import embedding_client
from agent_core.engine.context import Stimulus
from agent_core.llm import LLMError, reset_stream_sink, set_stream_sink
from agent_core.session import SessionStore

import config_overlay
from ext_runtime import ExtScheduler
from paths import DATA_DIR
from services import cache_service
from services import chat_media
from services import desktop_policy
from services import extensions as ext_assets
from services import game_lock
from services import game_tasks
from services import memory_profile
from services import memory_recall
from services import model_catalog
from services import narration
from services import onboarding
from services import scheduler
from services import session_mode
from services import session_repair
from services import task_plans, task_tools
from services import tool_confirm as tool_confirm_service
from services import usage as usage_service
from services import versions as versions_service
from services.agent_service import AgentService
from services.event_bus import EventBus
from services.task_store import TaskStore
from services.hotkey import HotkeyMonitor
from services.idle_watchdog import focus_window, window_titles
from services.pet_controller import (
    PET_ACTIONS,
    PET_ASK_TIMEOUT,
    PET_CMD_TTL,
    PetController,
)
from services.proactive_runner import ProactiveRunner
from services.session_service import (
    DESKTOP_KEY,
    SESSION_KEY,
    SessionService,
    format_history,
)

logger = logging.getLogger("chat_web")

# —— 任务过程步骤（给页面画「思考 / 命令 / 工具 / 文件…」用）——

STEP_LABELS = {
    "think": "思考",
    "shell": "运行命令",
    "file": "文件操作",
    "web": "网页",
    "desktop": "桌面操作",
    "game": "游戏任务",
    "memory": "记忆",
    "tool": "工具调用",
}

_STEP_SHELL = {"powershell", "process"}
_STEP_FILE = {"filesystem"}
_STEP_WEB = {"web_search", "fetch_page", "scrape"}
_STEP_MEMORY = {
    "remember", "search_notes", "list_todos", "add_reminder", "add_alarm",
    "get_weather", "get_time",
}
_STEP_DESKTOP = {
    "snapshot", "screenshot", "click", "type", "scroll", "move", "shortcut",
    "app", "wait", "waitfor", "clipboard", "displayinventory", "controlstatus",
    "multiselect", "multiedit", "registry", "notification",
}


def step_kind(name: str) -> str:
    """把工具名归成页面能画图标的几类。"""
    low = str(name or "").strip().lower()
    if low.startswith(("m7a_", "maa_")):
        return "game"
    if low in _STEP_SHELL:
        return "shell"
    if low in _STEP_FILE:
        return "file"
    if low in _STEP_WEB:
        return "web"
    if low in _STEP_MEMORY:
        return "memory"
    if low.startswith("win_") or low in _STEP_DESKTOP:
        return "desktop"
    return "tool"


def step_args(call: dict) -> tuple[str, str]:
    """把工具参数压成一行（列表用）+ 展开版（详情用）；密钥只留 ***。"""
    function = call.get("function") if isinstance(call, dict) else {}
    raw = (function or {}).get("arguments") or "{}"
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return "", str(raw)[:300]
    if not isinstance(data, dict):
        return str(data)[:160], str(data)[:600]
    brief: list[str] = []
    full: list[str] = []
    for key, value in data.items():
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        text = str(text)
        if any(word in str(key).lower() for word in ("key", "token", "secret", "password", "cookie", "auth")):
            text = "***"
        brief.append(f"{key}={text}")
        full.append(f"{key}: {text}")
    line = ", ".join(brief)
    return line[:180], ("\n".join(full))[:800]


def step_failed(note: object) -> bool:
    if isinstance(note, desktop_policy.Receipt):
        return note.status != "pending"
    text = str(note or "").strip()
    if text.startswith("【查询于 ") and "】" in text:
        text = text.partition("】")[2].lstrip()
    return text.startswith(
        (
            "Windows-MCP 报错",
            "Windows-MCP 用不了",
            "未执行。",
            "已暂停。",
            "已暂停，等你接手。",
            "结果不明，请先核对",
            "出错",
            "失败",
            "错误",
            "拒绝",
            "找不到",
            "没跑成",
            "没跑起来",
            "跑了一半",
            "超时",
            "Unknown tool",
            "Error",
        )
    )


def step_summary(note: object) -> str:
    return " ".join(str(note or "").split())[:200]


def post_images_note(count: int) -> str:
    """随主动播报附带截图时，给模型的当轮系统提示（不进历史）。"""
    try:
        n = int(count or 0)
    except (TypeError, ValueError):
        n = 0
    if n <= 0:
        return ""
    return (
        f"（系统提示：这条消息已经自动附带 {n} 张任务截图，会随你的回复一起发给主人。"
        "你不需要调用截图工具，直接告诉主人结果并说明截图已附上即可，"
        "不要说自己没有截图工具或无法截屏。）"
    )


class WebChannel:
    """Agent 需要的渠道能力：生成的图直接推给页面。"""

    def __init__(self, bridge: "Bridge") -> None:
        self.bridge = bridge

    async def send_image(self, png: bytes, *, max_width: int = 800) -> bool:
        mime = "image/jpeg" if png[:2] == b"\xff\xd8" else "image/png"
        data = f"data:{mime};base64," + base64.b64encode(png).decode("ascii")
        try:
            ref = chat_media.save(png, mime)
            self.bridge._turn_media.append(ref)
            url = chat_media.url(ref)
        except OSError:
            logger.warning("她生成的图落盘失败（这一张不进历史）", exc_info=True)
            url = ""
        self.bridge.emit({"type": "image", "data": data, "url": url})
        return True


class Bridge:
    """HTTP 线程 ↔ asyncio 循环 之间唯一的通道。"""

    def __init__(
        self,
        settings: Settings,
        agent,
        sessions: SessionStore,
        *,
        base_settings: Settings | None = None,
    ) -> None:
        self.sessions = sessions
        self.task_store: TaskStore | None = None
        # settings / agent 的唯一持有者，热重载也在它里面（services/agent_service.py）
        self.agent_service = AgentService(base_settings or settings, settings, agent)
        self.loop = asyncio.new_event_loop()
        self.ext_scheduler = ExtScheduler(self)
        # main() 起来后塞进来：退出请求要知道朝谁喊停
        self.server = None
        self.heartbeat = None
        # 手机/平板访问：额外的 0.0.0.0 监听（默认不开）
        self.remote = None
        # 当前这一轮她生成的图片引用：WebChannel.send_image 往里塞，
        # _turn 结束后挂到对应的 assistant 轮，历史里才能重看。
        self._turn_media: list[dict] = []
        # PC 电脑操作「请主人点头」：页面弹窗那条路的 id → {"event": Event, "allow": bool}
        self._cua_confirms: dict[str, dict] = {}
        self._cua_lock = threading.Lock()
        self._tool_confirm = tool_confirm_service.ToolConfirmGate(
            emit=self.emit,
            listener_count=self.listener_count,
        )
        self._attach_tool_hooks(agent)
        self._turn_lock = threading.Lock()
        self._current_future = None
        self._current_task: asyncio.Task | None = None
        self._stream_buf: list[str] | None = None
        self._turn_snapshot: dict | None = None
        self._busy = threading.Lock()
        self._events = EventBus()
        self._pet = PetController(
            emit=self.emit,
            submit=self.submit,
            focus_main=lambda: focus_window(window_titles(self.settings)),
            request_shutdown=self.request_shutdown,
        )
        self._proactive = ProactiveRunner(
            sessions=sessions,
            loop=self.loop,
            busy=self._busy,
            get_active_key=lambda: self.active_key,
            get_settings=lambda: self.settings,
            get_agent=lambda: self.agent,
            get_mode=self.mode_of,
            apply_persona=self._apply_persona,
            make_channel=lambda: WebChannel(self),
            emit=self.emit,
            publish_pet_bubble=self.publish_pet_bubble,
            quiet_left=self.pet_quiet_left,
            get_task_store=lambda: self.task_store,
            run_extension_turn=lambda text, source, post_images=None: self._turn(
                text, source=source, post_images=post_images
            ),
            desktop_key=DESKTOP_KEY,
        )
        self._session_svc = SessionService(
            sessions=sessions,
            busy=self._busy,
            get_settings=lambda: self.settings,
            get_agent=lambda: self.agent,
            emit=self.emit,
            unread_for=self._proactive.unread_for,
            clear_unread=self._proactive.clear_unread,
            active_key=SESSION_KEY,
        )
        self._ready = threading.Event()
        self._loop_thread = threading.Thread(
            target=self._loop_forever, name="agent-loop", daemon=True
        )
        self._loop_thread.start()
        self.hotkey_monitor = HotkeyMonitor(
            self.emit,
            focus_type=self._focus_for_hotkey,
        )
        self.hotkey_monitor.start()

    @property
    def active_key(self) -> str:
        return self._session_svc.active_key

    @active_key.setter
    def active_key(self, value: str) -> None:
        self._session_svc.active_key = value

    @property
    def pet_url(self) -> str:
        return self._pet.pet_url

    @pet_url.setter
    def pet_url(self, value: str) -> None:
        self._pet.pet_url = value

    def _focus_for_hotkey(self, action: str) -> bool:
        return self._pet.focus_for_hotkey(action)

    def _pet_can_take_text(self) -> bool:
        return self._pet.can_take_text()

    @property
    def settings(self) -> Settings:
        return self.agent_service.settings

    @property
    def agent(self):
        return self.agent_service.agent

    def _loop_forever(self) -> None:
        asyncio.set_event_loop(self.loop)
        self._ready.set()
        self.loop.call_soon_threadsafe(self._sync_extensions)
        self.loop.run_forever()

    def shutdown(self, timeout: float = 3.0) -> None:
        """收尾：先停全局热键与扩展定时任务，再停事件循环并等待线程退出。"""
        self.hotkey_monitor.stop()

        async def _stop() -> None:
            try:
                await self.ext_scheduler.shutdown_async()
            finally:
                self.loop.stop()

        try:
            self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(_stop()))
        except RuntimeError:  # 循环已经停了，没什么可收的
            return
        self._loop_thread.join(timeout)

    def request_shutdown(self) -> None:
        """外部要求退出（托盘右键、POST /api/quit）：停心跳、停服务。

        真正的收尾在 main 的 finally 里，这里只负责让 serve_forever 返回。
        """
        logger.info("收到退出请求")
        heartbeat = getattr(self, "heartbeat", None)
        if heartbeat is not None:
            heartbeat.stop()
        server = getattr(self, "server", None)
        if server is not None:
            server.shutdown()

    # —— 扩展（工具 + 事件）——
    def _sync_extensions(self) -> None:
        """把当前 Agent 加载的扩展交给调度器；只在事件循环线程里跑。"""
        runtimes = list(getattr(self.agent.tools, "runtimes", []))
        ext_assets.bind_bridge(runtimes, self)
        self.ext_scheduler.sync(runtimes)

    # —— 事件广播（实现见 services/event_bus.py）——
    def listen(self) -> queue.Queue:
        return self._events.listen()

    def unlisten(self, channel: queue.Queue) -> None:
        self._events.unlisten(channel)

    def listener_count(self) -> int:
        return self._events.listener_count()

    def emit(self, event: dict) -> None:
        # 断线重放也要显示原来的时间，不能让前端按重连时间打标。
        if event.get("type") in {"reply", "event", "image", "cancelled"} and "at" not in event:
            event = {**event, "at": int(time.time())}
        owner = game_tasks.notification_owner.get()
        scheduled = scheduler.current_call.get()
        if owner or scheduled:
            event = {**event, "owner": owner or scheduled.owner}
        self._events.emit(event)

    def replay_since(self, last_seq: int) -> tuple[list[dict], bool]:
        return self._events.replay_since(last_seq)

    def latest_seq(self) -> int:
        return self._events.latest_seq()

    def turn_state(self) -> dict:
        """进行中轮次的轻量只读快照（给断线重连/锁屏恢复补全）。"""
        with self._turn_lock:
            snap = dict(self._turn_snapshot) if self._turn_snapshot is not None else None
        busy = self._busy.locked()
        latest = self._events.latest_seq()
        if snap is not None:
            snap["busy"] = True
            snap["latest_seq"] = latest
            return snap
        return {
            "turn_id": "",
            "active_key": self.active_key,
            "busy": bool(busy),
            "stream_text": "",
            "steps": [],
            "latest_seq": latest,
        }

    # —— 一轮对话 ——
    def submit(
        self,
        text: str,
        images: list[dict] | None = None,
        image_refs: list[dict] | None = None,
        display: str | None = None,
        task_context: tuple[str, str, int] | None = None,
        call_id: str = "",
    ) -> tuple[bool, str]:
        if self._busy.locked():
            return False, "上一条还没说完，等我一会儿"
        self._busy.acquire()
        self._ready.wait(5)
        try:
            future = asyncio.run_coroutine_threadsafe(
                self._turn(
                    text, images=images, image_refs=image_refs, display=display,
                    task_context=task_context, call_id=call_id,
                ),
                self.loop,
            )
        except Exception:  # noqa: BLE001 - 排不进事件循环时别把锁留在手里
            self._busy.release()
            logger.exception("提交对话失败")
            return False, "内部忙不过来，稍后再试"
        with self._turn_lock:
            self._current_future = future

        def _done(done_fut) -> None:
            with self._turn_lock:
                if self._current_future is done_fut:
                    self._current_future = None
            self._busy.release()

        future.add_done_callback(_done)
        return True, ""

    def cancel(self) -> dict:
        """中途停止当前正在生成的回复（幂等）。"""
        with self._turn_lock:
            fut = self._current_future
            task = self._current_task
        if (fut is None or fut.done()) and (task is None or task.done()):
            return {"ok": False, "cancelled": False, "error": "当前没有正在生成的回复"}
        cancelled_before_start = False
        if fut is not None and not fut.done() and task is None:
            cancelled_before_start = bool(fut.cancel())
        if task is not None and not task.done():
            try:
                self.loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass
        logger.info("收到停止生成请求")
        self._tool_confirm.cancel_all()
        if cancelled_before_start:
            self.emit({"type": "cancelled", "text": ""})
            self.emit({"type": "status", "state": "idle"})
            self.note_pet_status("")
        return {"ok": True, "cancelled": True}

    def regenerate(self, text: str | None = None) -> tuple[bool, str, dict, int]:
        """重新生成最后一轮回复（可选用编辑后的用户输入替代原提问）。"""
        ok, error, info, status = self._session_svc.pop_last_exchange(edited_text=text)
        if not ok:
            return False, error, {}, status
        submitted, err = self.submit(info["text"], display=info["display"])
        if not submitted:
            return False, err, {}, 409
        return (
            True,
            "",
            {
                "ok": True,
                "text": info["display"],
                "history": info["history"],
                "removed": info["removed"],
            },
            200,
        )

    def _retire_agent(self, agent) -> None:
        """换下来的旧 Agent：把它的 httpx 客户端关掉，避免每改一次配置漏一个连接池。

        延迟 10 秒再关：一轮说完后可能还有一次「记忆摘要」在用旧客户端跑，
        立刻关会把它掐断；延迟窗口足够它跑完，而连接池最终还是会回收。
        """
        llm = getattr(agent, "llm", None)
        aclose = getattr(llm, "aclose", None)
        if aclose is None:
            return

        def _close() -> None:
            try:
                asyncio.run_coroutine_threadsafe(aclose(), self.loop)
            except Exception:  # noqa: BLE001 - 关不掉也不该影响已换上的新配置
                logger.debug("关闭旧 LLM 客户端失败（忽略）", exc_info=True)

        timer = threading.Timer(10.0, _close)
        timer.daemon = True  # 别让这个延迟回收拖住进程退出
        timer.start()

    async def _turn(
        self,
        text: str,
        source: str | None = None,
        images: list[dict] | None = None,
        image_refs: list[dict] | None = None,
        display: str | None = None,
        post_images: list[bytes] | None = None,
        task_context: tuple[str, str, int] | None = None,
        call_id: str = "",
    ) -> None:
        owner = game_tasks.notification_owner.get()
        if owner and owner != self.active_key:
            return
        conversation = self.sessions.get(owner or self.active_key)
        # 只给通话发起页关联本轮字幕与朗读。普通消息和主动提醒保持原样。
        call = {"call_id": call_id} if call_id else {}
        sent_at = int(time.time())  # 查询记忆、执行桌面任务前就记下收到消息的时间
        stream_buf: list[str] = []
        mode_token = None
        narration_token = None
        stream_token = None
        tools = None
        original_run = None
        # 这一轮对话的回合 ID：游戏日常护栏据此判定「同回合防重入」。
        game_turn_token = game_lock.begin_turn(prefix="chat")
        turn_id = game_lock.current_turn_id()
        with self._turn_lock:
            self._current_task = asyncio.current_task()
            self._stream_buf = stream_buf
            self._turn_snapshot = {
                "turn_id": turn_id,
                "active_key": self.active_key,
                "busy": True,
                "stream_text": "",
                "steps": [],
                "latest_seq": self._events.latest_seq(),
            }
        try:
            note = ""
            if task_context:
                expected, tid, version = task_context
                if expected != self.active_key:
                    raise PermissionError("当前伙伴已切换")
                manager = self.personal_tasks()
                manager.next_step(tid, version, "")
                note = manager.context(tid, version)
            # 「她该想起来时就替她翻旧账」：按人格隔离，挂在本会话上（只装一次）
            memory_recall.install(
                conversation,
                session_dir=self.settings.session_dir,
                imported_dir=Path(self.settings.session_dir).parent / "imported",
            )
            # 查询改写要调一次小模型（async），必须在调 agent 之前算好——注入点
            # `recall_note()` 是同步的，那边只负责拼字符串（2026-11-20 / 12-01 改名）。
            try:
                await memory_recall.prepare(
                    conversation,
                    text,
                    session_dir=self.settings.session_dir,
                    imported_dir=Path(self.settings.session_dir).parent / "imported",
                    llm=getattr(getattr(self.agent.memory, "summarizer", None), "llm", None),
                    embedder=embedding_client(self.settings),
                )
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - 翻旧账失败绝不影响这一轮
                logger.debug("翻旧账准备失败", exc_info=True)
            # 这一轮按会话模式跑（§75）：对话 = 只聊天，工作任务 = 允许动手。
            self._attach_tool_hooks(self.agent)
            # 桌面操控是一次性上下文，永远按工作任务算——它本身就是"去动手"。
            mode = (
                session_mode.WORK
                if conversation.key == DESKTOP_KEY
                else session_mode.normalize(
                    getattr(conversation, "mode", session_mode.DEFAULT)
                )
            )
            mode_token = session_mode.set_current(mode)
            # 历史里如果躺过「把工具调用写成正文」的坏轮，先剔掉再喂给模型（§27.10）
            session_repair.scrub_conversation(conversation)
            # 记下这一轮开始的位置：agent.turn 里会 append user + assistant，
            # 结束后把图片引用挂到对应的轮上（agent\ 是只读的，只能在外层补）。
            start = len(conversation.turns)
            self._turn_media = []
            if source:
                # 扩展事件：不是主人说的话，页面单独渲染一行，再让她用自己的口吻回应
                text = f"（事件·{source}）{text}"
                logger.info("事件[%s]：%s", source, text[:60])
                self.emit({"type": "event", "source": source, "text": text, "at": sent_at})
            else:
                extra = f"（附图 {len(images)} 张）" if images else ""
                logger.info("用户：%s%s", text[:60], extra)
                # 主动开口靠这个算「主人多久没说话」：她自己说话不算
                self._proactive.note_owner_activity()
                # 别的窗口/手机也要看到主人这句（2026-11-21：一个窗口里少了用户气泡——
                # SSE 以前只推她的回复，而用户气泡只有"本页发送"时才画；历史又没赶上）。
                self.emit(
                    {
                        "type": "user",
                        **call,
                        "at": sent_at,
                        # 气泡显示短版（用户的话 + 附件摘要）；模型收到的是带正文的 text
                        "text": display or text,
                        "images": [
                            chat_media.url(ref)
                            for ref in (image_refs or [])
                            if isinstance(ref, dict) and ref.get("id")
                        ],
                    }
                )
            post_shots = [img for img in (post_images or []) if img]
            if call_id:
                note = "正在语音通话，请用自然、简短的口语回答，避免表格和长列表。"
            stim = Stimulus(
                session_key=self.active_key,
                text=text,
                images=list(images or []),
                channel="web",
                extra_note=note or post_images_note(len(post_shots)),
            )
            self.emit({"type": "status", "state": "thinking"})
            self.note_pet_status("think")
            # —— 任务过程：边做边说的判断 + 每一步工具调用 ——
            step_records: list[dict] = []
            step_seq = 0
            tools = None
            original_run = None

            def _sync_turn_snapshot() -> None:
                with self._turn_lock:
                    snap = self._turn_snapshot
                    if snap is not None:
                        snap["stream_text"] = "".join(stream_buf)
                        snap["steps"] = [dict(item) for item in step_records]
                        snap["latest_seq"] = self._events.latest_seq()

            def _emit_step(record: dict) -> None:
                try:
                    self.emit(
                        {
                            "type": "step",
                            "step": dict(record),
                            "text": record.get("text") or "",
                        }
                    )
                except Exception:  # noqa: BLE001 - 过程推送失败不能影响任务
                    logger.debug("过程推送失败", exc_info=True)
                _sync_turn_snapshot()

            def _new_step(kind: str, *, name: str = "", detail: str = "",
                          detail_full: str = "", status: str = "running",
                          text: str = "") -> dict:
                nonlocal step_seq
                step_seq += 1
                record = {
                    "id": step_seq,
                    "kind": kind,
                    "label": STEP_LABELS.get(kind, "工具调用"),
                    "name": str(name or "")[:80],
                    "detail": str(detail or "")[:180],
                    "detail_full": str(detail_full or detail or "")[:800],
                    "status": status,
                    "at": round(time.time(), 3),
                }
                if text:
                    record["text"] = str(text)[:300]
                step_records.append(record)
                _emit_step(record)
                return record

            def _finish_step(record: dict, status: str, summary: str = "") -> None:
                record["status"] = status
                record["summary"] = str(summary or "")[:300]
                record["elapsed"] = round(time.time() - float(record.get("at") or time.time()), 2)
                _emit_step(record)

            def _step(line: str) -> None:
                text = str(line or "").strip()
                if not text:
                    return
                if any(item.get("kind") == "think" and item.get("detail") == text
                       for item in step_records):
                    return
                _new_step("think", detail=text, status="done", text=text)
                logger.info("过程：%s", text)

            tools = self.agent.tools
            original_run = getattr(tools, "run", None)

            if callable(original_run):
                async def _narrated_run(call, stim, conversation=None):
                    function = call.get("function") if isinstance(call, dict) else {}
                    name = str((function or {}).get("name") or "工具")
                    brief, full = step_args(call if isinstance(call, dict) else {})
                    record = _new_step(
                        step_kind(name), name=name,
                        detail=brief or name, detail_full=full or brief,
                    )
                    try:
                        result = await original_run(call, stim, conversation)
                    except Exception as exc:  # noqa: BLE001 - 记一笔再原样抛给内核
                        _finish_step(record, "error", f"{type(exc).__name__}: {exc}")
                        raise
                    if isinstance(result, tuple) and result:
                        note = result[0]
                    elif isinstance(result, str):
                        note = result
                    else:
                        note = ""
                    status = "error" if step_failed(note) else "done"
                    if isinstance(note, desktop_policy.Receipt) and note.status in ("paused", "unknown", "pending"):
                        status = note.status
                    _finish_step(record, status, step_summary(note))
                    return result

                tools.run = _narrated_run

            def _on_delta(piece: str) -> None:
                if not piece:
                    return
                stream_buf.append(piece)
                self.emit({"type": "delta", "text": piece, **call})
                _sync_turn_snapshot()

            narration_token = narration.set_sink(_step)
            stream_token = set_stream_sink(_on_delta)
            async with conversation.lock:
                # 每个会话一份人设：每轮开头把当前会话那份挂上去（§46）
                self._apply_persona(mode)
                # 收到就先把主人这句落盘，避免长任务中途断掉丢用户消息。
                conversation.add_user(text, at=sent_at)
                conversation.echo_pending = True
                channel = WebChannel(self)
                try:
                    if source or conversation.key == DESKTOP_KEY:
                        reply = await self.agent.turn(stim, channel, conversation)
                    else:
                        with task_tools.user_turn(self, conversation.key), desktop_policy.user_turn(self, stim):
                            reply = await self.agent.turn(stim, channel, conversation)
                finally:
                    conversation.echo_pending = False
                last = conversation.turns[-1] if conversation.turns else {}
                reply_at = last.get("at") if last.get("role") == "assistant" else None
                reply_at = reply_at or int(time.time())
                for raw_img in post_images or ():
                    if raw_img:
                        try:
                            await channel.send_image(raw_img)
                        except Exception:  # noqa: BLE001 - 附图失败不能影响本轮回复
                            logger.debug("推送事件附图失败", exc_info=True)
                recalled_items = memory_recall.recall_items(conversation)
                if recalled_items:
                    step_seq += 1
                    recall_step = {
                        "id": step_seq,
                        "kind": "memory",
                        "label": "记忆与知识召回",
                        "name": "",
                        "detail": f"命中 {len(recalled_items)} 条",
                        "detail_full": "",
                        "status": "done",
                        "at": round(time.time(), 3),
                        "elapsed": 0.0,
                        "summary": f"命中 {len(recalled_items)} 条记忆与知识库片段",
                        "recalled": recalled_items,
                    }
                    step_records.append(recall_step)
                    _emit_step(recall_step)
                if step_records and conversation.turns:
                    # 把过程挂到这一轮的 assistant 上，刷新/换设备后历史里也能翻到
                    for item in reversed(conversation.turns):
                        if item.get("role") == "assistant":
                            item["steps"] = [dict(step) for step in step_records]
                            try:
                                item["elapsed"] = round(float(reply.elapsed), 1)
                            except (TypeError, ValueError):
                                item["elapsed"] = 0.0
                            break
                    notify = getattr(conversation, "_notify", None)
                    if callable(notify):
                        notify()
        except asyncio.CancelledError:
            partial = session_repair.strip_stream_tail("".join(stream_buf))
            if partial:
                try:
                    conversation.add_assistant(partial)
                except Exception:  # noqa: BLE001 - 落盘失败不能阻塞停止通知
                    logger.debug("取消后保存部分回复失败", exc_info=True)
            logger.info("本轮对话已停止（已保留 %d 字）", len(partial))
            self.emit({"type": "cancelled", "text": partial, **call})
            return
        except LLMError as exc:
            logger.warning("模型调用失败：%s", exc)
            self.emit({"type": "error", "text": str(exc), **call})
            return
        except Exception as exc:  # noqa: BLE001 - 页面永远要有个交代
            logger.exception("处理消息失败")
            self.emit({"type": "error", "text": f"出了点问题：{exc}", **call})
            return
        finally:
            if tools is not None and callable(original_run):
                tools.run = original_run
            if stream_token is not None:
                reset_stream_sink(stream_token)
            if narration_token is not None:
                narration.reset_sink(narration_token)
            if mode_token is not None:
                session_mode.reset(mode_token)
            game_lock.end_turn(game_turn_token)
            with self._turn_lock:
                self._stream_buf = None
                self._turn_snapshot = None
                if self._current_task is asyncio.current_task():
                    self._current_task = None
            self.emit({"type": "status", "state": "idle"})
            self.note_pet_status("")

        # 图片缓存：用户发的图挂到 user 轮，她生成的图挂到 assistant 轮。
        # 只加一个 images 字段，不动 content，所以模型上下文不受影响
        # （build_messages 会把 images 剥掉）。
        if image_refs:
            for turn in list(conversation.turns)[start:]:
                if turn.get("role") == "user":
                    turn["images"] = list(image_refs)
                    break
        if self._turn_media:
            for turn in reversed(list(conversation.turns)[start:]):
                if turn.get("role") == "assistant":
                    turn["images"] = list(self._turn_media)
                    break
        if image_refs or self._turn_media:
            conversation.save()

        if source is None:
            # 最后一道兜底：她嘴上说「趴下了」但这一轮一个 pet_ 工具都没调
            # （2026-10-27 19:05 实测：「睡会」连补一句都没用，两轮都是纯文字）
            self.apply_body_fallback(text, getattr(reply, "actions", []) or [])

        # 回复里混进「<｜…｜> calls>」这种工具标记就剥掉：那是模型漏出来的内部格式，
        # 既不执行也不该给主人看（§27.10）
        if session_repair.looks_like_tool_markup(getattr(reply, "text", "")):
            cleaned = session_repair.strip_tool_markup(reply.text)
            # 剥完没有"字"（只剩数字/标点）不能当回话；能交代动作就交代，别给一串坐标
            if session_repair.looks_like_sentence(cleaned):
                reply.text = cleaned
            else:
                done = session_repair.action_summary(getattr(reply, "actions", []) or [])
                reply.text = (
                    f"（这轮做了：{done}。最后一句我没组织好，你看一眼屏幕确认结果。）"
                    if done
                    else session_repair.fallback_text()
                )
            logger.warning("回复里混进了工具调用标记，已剥掉再显示")

        # 情绪标记（B 方案）：她按提示词在回话末尾带 [[emotion:happy|shy|angry]]，
        # 这里剥掉（界面/历史/TTS 都不该看到），并驱动桌宠做对应表情。
        emotion, cleaned_reply = session_repair.split_emotion(reply.text or "")
        if cleaned_reply != (reply.text or ""):
            reply.text = cleaned_reply
        source = "标记" if emotion else ""
        if not emotion:
            # 模型没按格式带标记时的兜底：按关键词猜一个，保证桌宠有表情
            emotion = session_repair.guess_emotion(reply.text or "")
            source = "关键词" if emotion else ""
        if emotion:
            # 带上会话 key：多段会话混着聊时，日志里也能按人格分开统计标记率
            logger.info("表情：%s（来自%s @ %s）", emotion, source, conversation.key)
            # 桌宠动作里没有 sad（动作表见 PET_ACTIONS），映射不到就只记录、不硬塞
            if self.pet_running() and emotion in PET_ACTIONS:
                try:
                    self.pet_act(emotion)
                except Exception:  # noqa: BLE001 - 表情失败不能影响这轮回话
                    logger.debug("按情绪触发桌宠表情失败", exc_info=True)

        # 音色路由只认模型明确带的标签：关键词猜出来的情绪不参与
        # （猜错的代价是「语气和音色对不上」，比不换还怪，见 tts.voice_for）
        voice_emotion = emotion if source == "标记" else ""

        # 历史里也要干净：`add_assistant()` 存的是模型原文（带 `[[emotion:…]]`），
        # 页面刷新时 `history()` 会原样吐出来 —— 2026-11-29 用户就在气泡里看到了标记。
        # 这里把刚落库的那条 assistant 轮洗干净（摘要池也因此不再带标记），
        # 顺手把情绪记在轮次上：刷新后点着朗读还能用对音色。
        try:
            for turn in reversed(conversation.turns):
                if turn.get("role") == "assistant" and isinstance(turn.get("content"), str):
                    cleaned_turn = session_repair.strip_emotion(turn["content"])
                    if cleaned_turn != turn["content"]:
                        turn["content"] = cleaned_turn
                    if voice_emotion:
                        turn["emotion"] = voice_emotion
                    break
        except Exception:  # noqa: BLE001 - 清历史失败绝不能影响这轮回话
            logger.debug("清理历史里的情绪标记失败", exc_info=True)

        # 桌面任务：模型那边是一次性上下文（看不见，免得上一单拖着下一单），
        # 但主人要能在对话里翻到「我说了什么、她做了什么」——
        # 往主会话补两条只显示的轮次，`build_messages()` 会把它们整条跳过（§77）。
        if conversation.key == DESKTOP_KEY:
            try:
                main = self.sessions.get(self.active_key)
                main.add_display("user", display or text, at=sent_at)
                main.add_display(
                    "assistant", reply.text or "", images=list(self._turn_media), at=reply_at
                )
            except Exception:  # noqa: BLE001 - 记录失败不能影响这一轮
                logger.debug("补桌面任务记录失败", exc_info=True)

        usage = getattr(self.agent.llm, "last_usage", {}) or {}
        if usage.get("prompt_tokens"):
            self.agent.memory.prompt_tokens[self.active_key] = int(usage["prompt_tokens"])
        # 记账：面板看的是历史累计，这里漏一笔面板就少一笔
        usage_service.record(
            getattr(self.settings, "model", "") or "?",
            usage,
            provider=usage_service.provider_of(getattr(self.settings, "base_url", "")),
        )
        # 会话变了，留一份；太勤没意义，5 分钟一次足够
        versions_service.snapshot("chat", min_interval=versions_service.CHAT_MIN_INTERVAL)

        logger.info(
            "她：%s（%.1fs）",
            (reply.text or "（这条没说话）")[:60],
            reply.elapsed,
        )
        recall_meta = getattr(conversation, "_recall_meta", None) or {}
        reply_payload: dict = {
            "type": "reply",
            **call,
            "at": reply_at,
            "text": reply.text,
            "actions": [[name, summary] for name, summary in reply.actions],
            "elapsed": round(reply.elapsed, 1),
            # 她这一轮每步的判断（页面折叠显示；实时那几行已经推过 step 了）
            "steps": [dict(step) for step in step_records],
            # 情绪（只来自模型标签）：页面点朗读时带给 /api/tts 选音色
            "emotion": voice_emotion,
        }
        if (
            recall_meta.get("archive")
            or recall_meta.get("digests")
            or recall_meta.get("notes")
            or recall_meta.get("kb")
            or recall_meta.get("profile")
        ):
            reply_payload["recalled"] = recall_meta
        self.emit(reply_payload)
        # 桌宠不是网页，收不到 SSE；把要显示的话存下来等它轮询
        self.publish_pet_bubble(reply.text or "")
        elapsed_sec = float(getattr(reply, "elapsed", 0.0) or 0.0)
        if (source or elapsed_sec >= 30.0) and (reply.text or "").strip():
            self.set_tray_notice(reply.text or "", source=source or "任务完成")
        self.agent.memory.schedule_summary(conversation)
        if not source and conversation.key != DESKTOP_KEY:
            quick_fn = getattr(self.agent.memory, "schedule_quick_facts", None)
            if quick_fn is not None:
                quick_fn(conversation, text, reply.text or "")

    # —— 主动开口（实现见 services/proactive_runner.py）——
    def proactive_view(self) -> dict:
        return self._proactive.view()

    def set_proactive(self, payload: dict) -> dict:
        return self._proactive.configure(payload)

    def _proactive_tick(self) -> None:
        self._proactive.tick()

    def _proactive_candidates(self) -> list[tuple[str, float]]:
        return self._proactive.candidates()

    async def _proactive_say(self, kind: str, key: str, fact: dict | None = None) -> None:
        await self._proactive.say(kind, key, fact=fact)

    def unread_for(self, key: str) -> int:
        return self._proactive.unread_for(key)

    def set_tray_notice(self, text: str, source: str = "") -> None:
        self._proactive.set_tray_notice(text, source=source)

    def tray_notice(self, since: int = 0) -> dict:
        return self._proactive.tray_notice(since)

    # —— 桌宠控制与具身通道（实现见 services/pet_controller.py）——
    def publish_pet_bubble(self, text: str) -> None:
        self._pet.publish_bubble(text)

    def pet_state_view(self) -> tuple[int, str, str]:
        return self._pet.state_view()

    def note_pet_status(self, status: str) -> None:
        self._pet.note_status(status)

    def note_tool(self, name: str) -> None:
        buf = getattr(self, "_stream_buf", None)
        if buf is not None:
            buf.clear()
            self.emit({"type": "stream_reset"})
        self._pet.note_tool(name)

    def note_tool_blocked(self, name: str, message: str) -> None:
        """工具被同回合熔断拦截时，推一条可见的错误过程步骤。"""
        text = " ".join(str(message or "").split())[:300]
        if not text:
            return
        record = {
            "id": f"breaker-{time.time_ns()}",
            "kind": "tool",
            "label": "防循环熔断",
            "name": str(name or "工具")[:80],
            "detail": text[:180],
            "detail_full": text[:800],
            "status": "error",
            "summary": text[:300],
            "at": round(time.time(), 3),
            "elapsed": 0,
        }
        try:
            self.emit({"type": "step", "step": record, "text": ""})
        except Exception:  # noqa: BLE001 - 过程步骤推送失败不能影响主对话
            logger.debug("熔断步骤推送失败", exc_info=True)

    def set_pet_enabled(self, on: bool) -> bool:
        return self._pet.set_enabled(on)

    def apply_pet_style(self) -> bool:
        return self._pet.apply_style()

    def note_pet_event(self, kind: str, zone: str = "") -> dict:
        return self._pet.note_event(kind, zone=zone)

    def pet_action(self, action: str) -> dict:
        return self._pet.action(action)

    def publish_pet_cmd(self, cmd: str, ttl: float = PET_CMD_TTL, **args) -> int:
        return self._pet.publish_cmd(cmd, ttl=ttl, **args)

    def clear_pet_cmd(self) -> None:
        self._pet.clear_cmd()

    def pet_cmd_view(self) -> tuple[str, int, str]:
        return self._pet.cmd_view()

    def stop_pet(self) -> None:
        self._pet.stop()

    def pet_running(self) -> bool:
        return self._pet.running()

    def apply_body_fallback(self, text: str, actions) -> str:
        return self._pet.apply_body_fallback(text, actions)

    def pet_act(self, action: str, seconds: float = 0.0) -> dict:
        return self._pet.act(action, seconds=seconds)

    def pet_mouth(self, ms: float, source: str = "") -> dict:
        return self._pet.mouth(ms, source=source)

    def pet_mouth_for_text(self, text: str, source: str = "") -> dict:
        return self._pet.mouth_for_text(text, source=source)

    def pet_move_to(
        self, target: str, x: float | None = None, y: float | None = None
    ) -> dict:
        return self._pet.move_to(target, x=x, y=y)

    def pet_ask(
        self, question: str, options: list[str], timeout: float = PET_ASK_TIMEOUT
    ) -> dict:
        return self._pet.ask(question, options, timeout=timeout)

    def note_pet_answer(self, ask_id: str, index: int) -> dict:
        return self._pet.note_answer(ask_id, index)

    def pet_quiet(self, minutes: float) -> dict:
        return self._pet.quiet(minutes)

    def pet_quiet_left(self) -> float:
        return self._pet.quiet_left()

    # —— PC 电脑操作：请主人点头（Phase 4）——
    def confirm_cua(self, question: str, timeout: float = 45.0) -> bool:
        """问主人一次「允许我操作你的……吗」。**阻塞**，调用方必须放线程池。

        两条路：
        - 桌宠开着 → 用她的提问卡（现成的可点 UI，还能顺便撒娇）；
        - 否则 → 页面弹窗：发 SSE `cua_confirm`，等页面 POST `/api/cua/confirm`。
        页面也没开着就直接拒绝 —— 没人能点头的事不傻等。
        """
        text = " ".join(str(question or "").split())[:60] or "允许我操作你的电脑吗？"
        if self.pet_running():
            result = self.pet_ask(text, ["允许", "先不要"], timeout=timeout)
            allowed = bool(result.get("ok") and int(result.get("index") or 0) == 1)
            logger.info("电脑操作确认（桌宠卡）→ %s", "允许" if allowed else "没同意")
            return allowed
        if self.listener_count() <= 0:
            logger.info("电脑操作确认：页面没开着，直接拒绝")
            return False
        token = secrets.token_hex(4)
        entry = {"event": threading.Event(), "allow": False}
        with self._cua_lock:
            self._cua_confirms[token] = entry
        self.emit({"type": "cua_confirm", "id": token, "question": text})
        deadline = time.monotonic() + max(5.0, float(timeout))
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            if entry["event"].wait(min(1.0, left)):
                break
            if self.listener_count() <= 0:
                break
        with self._cua_lock:
            self._cua_confirms.pop(token, None)
        allowed = bool(entry["event"].is_set() and entry.get("allow"))
        logger.info("电脑操作确认（页面弹窗）→ %s", "允许" if allowed else "没同意")
        return allowed

    def note_cua_confirm(self, token: str, allow: bool) -> dict:
        """页面弹窗点了「允许/不允许」。"""
        name = str(token or "").strip()
        with self._cua_lock:
            entry = self._cua_confirms.get(name)
            if entry is None:
                return {"ok": False, "error": "这个确认已经过期"}
            entry["allow"] = bool(allow)
        entry["event"].set()
        return {"ok": True, "allow": bool(allow)}

    def personal_tasks(self, *, manual_game: bool = False) -> task_plans.PersonalTasks:
        """每次请求从宿主绑定人格，不接受页面或模型传入的 owner。"""
        if self.task_store is None:
            raise RuntimeError("伙伴任务存储尚未就绪")
        call = scheduler.current_call.get()
        owner = call.owner if call else self.active_key

        def allowed(tool: str, target: str, rule_id: str | None) -> bool:
            if self.active_key != owner and not call:
                return False
            if rule_id:
                rule = scheduler.get_task(rule_id)
                if not rule or rule["id"] != rule_id or rule["session_key"] != owner or not rule["enabled"]:
                    return False
                if tool == "game_queue_run" and not rule["allow_work_tools"]:
                    return False
            if tool == "game_queue_run":
                # 游戏管家按钮与任务中心的明确点击沿用手动操作权限。对话与定时仍检查工作模式。
                direct = manual_game and not call
                if session_mode.is_chat() or (not direct and self.mode_of(owner) != session_mode.WORK):
                    return False
            if tool == "kb_read":
                from services import kb_index

                base = kb_index.get_base(target.partition(":")[0])
                if not base or not base["enabled"] or base["scope"] not in ("global", owner):
                    return False
            tools = self.agent.tools
            stim = Stimulus(session_key=owner, text="")
            return tools.risk_of(tool) == "safe" and any(
                schema["function"]["name"] == tool for schema in tools.schemas(stim)
            )

        return task_plans.PersonalTasks(self.task_store, owner, tool_allowed=allowed)

    # —— 高危工具人工确认闸门（HITL）——
    def _attach_tool_hooks(self, agent) -> None:
        tools = getattr(agent, "tools", None)
        if tools is None:
            return
        if hasattr(tools, "on_tool") and getattr(tools, "on_tool", None) is None:
            tools.on_tool = self.note_tool
        if hasattr(tools, "confirm_tool"):
            tools.confirm_tool = self.confirm_tool
        # 通用工具熔断（agent.py 那份唯一实例）拦截时回调这里记录错误步骤
        try:
            setattr(agent, "on_tool_blocked", self.note_tool_blocked)
        except Exception:  # noqa: BLE001 - 钩子挂不上不能影响加载
            logger.debug("挂载熔断过程钩子失败", exc_info=True)

    async def confirm_tool(
        self, tool: str, args: dict, session_key: str
    ) -> tuple[bool, str]:
        # 默认免确认（2026-12-06 主人要求）；「习惯 → 电脑操作」打开后恢复允许/拒绝卡片。
        try:
            from services import ui_prefs

            prompt = bool(ui_prefs.load().get("tool_confirm_prompt"))
        except Exception:  # noqa: BLE001 - 读偏好失败按免确认处理，别把工具卡死
            prompt = False
        if not prompt:
            return True, ""
        return await self._tool_confirm.request(tool, args, session_key)

    def note_tool_confirm(
        self,
        confirm_id: str,
        decision: str = "",
        *,
        allow: bool | None = None,
        remember_session: bool = False,
    ) -> dict:
        return self._tool_confirm.resolve(
            confirm_id,
            decision,
            allow=allow,
            remember_session=remember_session,
        )

    # —— 会话语义（实现见 services/session_service.py）——
    def history(self) -> list[dict]:
        return format_history(self.sessions.get(self.active_key))

    def delete_messages(self, ids) -> dict:
        return self._session_svc.delete_messages(ids)

    def set_summary(self, key: str = "", text: str = "") -> dict:
        return self._session_svc.set_summary(key=key, text=text)

    # —— 设置页：缓存统计 / 清理 ——
    def cache_stats(self) -> dict:
        return {
            "images": cache_service.image_stats(),
            "text": cache_service.text_stats(),
            "tts": cache_service.tts_stats(),
        }

    def clear_tts_cache(self) -> dict:
        """删掉合成过的语音缓存：不伤数据，下次念同一句会重新合成。"""
        if self._busy.locked():
            return {"ok": False, "error": "正在回复，等这一轮说完再清"}
        before = cache_service.tts_stats()
        removed = cache_service.clear_tts()
        logger.info("语音缓存已清理：%s 个文件", removed.get("count"))
        return {"ok": True, "removed": removed, "before": before}

    def clear_image_cache(self) -> dict:
        if self._busy.locked():
            return {"ok": False, "error": "正在回复，等这一轮说完再清"}
        before = cache_service.image_stats()
        removed = chat_media.clear()
        keys = {item["key"] for item in self.sessions_view().get("items", [])}
        keys.update(getattr(self.sessions, "_items", {}).keys())
        refs_removed = 0
        for key in keys:
            conv = self.sessions.get(key)
            changed = False
            for turn in conv.turns:
                if turn.pop("images", None) is not None:
                    changed = True
                    refs_removed += 1
            if changed:
                conv.save()
        self.emit({"type": "session"})
        return {
            "ok": True,
            "removed": removed,
            "refs_removed": refs_removed,
            "before": before,
        }

    def clear_text_cache(self) -> dict:
        if self._busy.locked():
            return {"ok": False, "error": "正在回复，等这一轮说完再清"}
        before = cache_service.text_stats()
        session_files = self.sessions.clear_all()
        archive = cache_service.clear_archive()
        # 通知所有页面：当前对话清空了（设置页自己再刷新统计）
        self.emit({"type": "reset"})
        return {
            "ok": True,
            "sessions_removed": session_files,
            "archive": archive,
            "before": before,
        }

    def meta(self) -> dict:
        return self._session_svc.meta()

    def _avatar_stamp(self) -> int:
        return self._session_svc._avatar_stamp()

    def _user_avatar_stamp(self) -> int:
        return self._session_svc._user_avatar_stamp()

    # —— 多个会话（实现见 services/session_service.py）——
    def sessions_view(self) -> dict:
        return self._session_svc.sessions_view()

    def _switch_to(self, key: str) -> None:
        self._session_svc.switch_to(key)

    def switch_session(self, payload: dict) -> tuple[bool, str, dict, int]:
        return self._session_svc.switch_session(payload)

    def rename_session(self, payload: dict) -> tuple[bool, str, dict, int]:
        return self._session_svc.rename_session(payload)

    def delete_session(self, payload: dict) -> tuple[bool, str, dict, int]:
        return self._session_svc.delete_session(payload)

    def new_session(self, payload: dict | None = None) -> tuple[bool, str, dict, int]:
        return self._session_svc.new_session(payload)

    def reset(self) -> None:
        desktop_policy.revoke()
        self._tool_confirm.cancel_all()
        self._tool_confirm.clear_session(self.active_key)
        self._session_svc.reset()

    # —— 设置（实现见 services/agent_service.py）——
    def config_view(self) -> dict:
        view = self.agent_service.config_view()
        view["busy"] = self._busy.locked()
        return view

    def update_config(self, updates: dict) -> tuple[bool, str, dict, int]:
        before_turns = self.settings.max_history_turns
        before_agent = self.agent
        result = self.agent_service.update_config(updates, busy=self._busy.locked())
        if result[0]:
            # 上下文轮数改了就同步给会话存储，不用重启
            if self.settings.max_history_turns != before_turns:
                self.sessions.set_max_turns(self.settings.max_history_turns)
            if self.agent is not before_agent:
                self._retire_agent(before_agent)
        return result

    # —— 工具表（只读，给 Personal 面板看模型实际拿到的定义）——
    def tools_view(self) -> dict:
        stim = Stimulus(session_key=self.active_key, text="", channel="web")
        try:
            with desktop_policy.user_turn(self, stim):
                schemas = self.agent.tools.schemas(stim)
        except Exception as exc:  # noqa: BLE001 - 工具表读不出来不该让页面挂掉
            logger.exception("读取工具表失败")
            return {"count": 0, "tools": [], "error": str(exc)}
        tools = []
        for item in schemas:
            fn = item.get("function") or {}
            params = (fn.get("parameters") or {}).get("properties") or {}
            tools.append(
                {
                    "name": str(fn.get("name") or ""),
                    "description": str(fn.get("description") or ""),
                    "parameters": {
                        str(name): str((spec or {}).get("description") or "")
                        for name, spec in params.items()
                    },
                }
            )
        return {"count": len(tools), "tools": tools}

    # —— 扩展（data\extensions，实现见 services/extensions.py）——
    def extensions_view(self) -> dict:
        payload = ext_assets.overview()
        payload["busy"] = self._busy.locked()
        return payload

    def toggle_extension(self, payload: dict) -> tuple[bool, str, dict, int]:
        if self._busy.locked():
            return False, "正在回复，等这一轮说完再改", {}, 409
        name = str(payload.get("name") or "")
        enabled = bool(payload.get("enabled"))
        known = {item.name for item in ext_assets.discover()}
        if name not in known:
            return False, f"没有这个扩展：{name}", {}, 404
        try:
            ext_assets.set_enabled(name, enabled)
        except OSError as exc:
            return False, f"开关没写进 data\\config：{exc}", {}, 500
        before = self.agent
        ok, error = self.agent_service.rebuild()
        if not ok:
            # 启用失败就回滚开关，别留下「显示已启用但工具没加载」
            try:
                ext_assets.set_enabled(name, not enabled)
            except OSError:
                pass
            return False, f"没生效：{error}", {}, 500
        self._retire_agent(before)
        self.loop.call_soon_threadsafe(self._sync_extensions)
        return True, "", self.extensions_view(), 200

    def update_extension_config(self, payload: dict) -> tuple[bool, str, dict, int]:
        if self._busy.locked():
            return False, "正在回复，等这一轮说完再改", {}, 409
        name = str(payload.get("name") or "")
        found = next((item for item in ext_assets.discover() if item.name == name), None)
        if found is None:
            return False, f"没有这个扩展：{name}", {}, 404
        if found.error:
            return False, found.error, {}, 400
        try:
            _, errors = ext_assets.set_config(name, payload.get("values") or {}, found.config_spec)
        except OSError as exc:
            return False, f"配置没写进 data\\config：{exc}", {}, 500
        if errors:
            return False, "；".join(errors), {}, 400
        before = self.agent
        ok, error = self.agent_service.rebuild()
        if not ok:
            return False, f"没生效：{error}", {}, 500
        self._retire_agent(before)
        self.loop.call_soon_threadsafe(self._sync_extensions)
        return True, "", self.extensions_view(), 200

    def rebuild_mcp(self) -> tuple[bool, str, dict, int]:
        """MCP 配置/测试结果变了：重建 Agent，让新工具表生效。"""
        if self._busy.locked():
            return False, "正在回复，等这一轮说完再改", {}, 409
        before = self.agent
        ok, error = self.agent_service.rebuild()
        if not ok:
            return False, f"没生效：{error}", {}, 500
        self._retire_agent(before)
        self.loop.call_soon_threadsafe(self._sync_extensions)
        try:
            from services import mcp_hub

            view = mcp_hub.public_view()
        except Exception:  # noqa: BLE001
            view = {}
        return True, "", view, 200

    # —— 主动开口（扩展事件用）——
    def proactive(self, text: str, source: str = "扩展", post_images: list[bytes] | None = None) -> bool:
        if post_images:
            return self._proactive.trigger(text, source=source, post_images=list(post_images))
        return self._proactive.trigger(text, source=source)

    # —— 首次引导（实现见 services/onboarding.py）——
    def onboarding_view(self) -> dict:
        payload = onboarding.status(self.settings)
        payload["busy"] = self._busy.locked()
        return payload

    def test_connection(self, payload: dict | None = None) -> dict:
        return onboarding.test_payload(self.settings, payload, data_dir=DATA_DIR)

    def test_decision(self, payload: dict | None = None) -> dict:
        from agent_core import decision as decision_mod

        return decision_mod.test_payload(self.settings, payload)

    def memory_preview(self, text: str, key: str = "") -> dict:
        """「这句话会注入什么」——给页面/调试用，**不改任何真实状态**。

        用一个替身对象跑 `memory_recall.prepare`（它只读 key/summary/live_turns，
        写也只写替身的 `_recall_note`），所以不会污染真实会话的下一轮。
        """
        target = str(key or "").strip() or self.active_key
        known = {item["key"] for item in self.sessions_view()["items"]}
        if target not in known:
            return {"ok": False, "error": f"没有这个会话：{target}"}
        conversation = self.sessions.get(target)

        class _Probe:
            pass

        probe = _Probe()
        probe.key = conversation.key
        probe.summary = conversation.summary
        probe.live_turns = conversation.live_turns

        llm = getattr(getattr(self.agent.memory, "summarizer", None), "llm", None)
        error = ""
        try:
            future = asyncio.run_coroutine_threadsafe(
                memory_recall.prepare(
                    probe,
                    str(text or ""),
                    session_dir=self.settings.session_dir,
                    imported_dir=Path(self.settings.session_dir).parent / "imported",
                    llm=llm,
                ),
                self.loop,
            )
            future.result(timeout=25)
        except Exception as exc:  # noqa: BLE001 - 预览失败要说清楚原因
            error = f"{type(exc).__name__}: {exc}"

        profile = ""
        try:
            profile = memory_profile.render_for(target, str(text or ""))
        except Exception:  # noqa: BLE001
            profile = ""
        recall_note = str(getattr(probe, "_recall_note", "") or "")
        return {
            "ok": not error,
            "error": error,
            "key": target,
            "text": str(text or ""),
            "profile": profile,
            "recall": recall_note,
            "chars": len(profile) + len(recall_note),
        }

    def summary_test(self) -> dict:
        """拿当前配置的摘要接口（可能是副 API）真跑一次压缩。"""
        summarizer = getattr(getattr(self.agent, "memory", None), "summarizer", None)
        if summarizer is None:
            return {"ok": False, "error": "摘要没开（MEMORY_SUMMARY=false）"}
        turns = [
            {"role": "user", "content": "我叫小明，你叫我明明就行；我养了一只橘猫叫麋鹿"},
            {"role": "assistant", "content": "好呀明明，麋鹿这名字真好听"},
        ]
        try:
            future = asyncio.run_coroutine_threadsafe(summarizer.compress("", turns), self.loop)
            text = future.result(timeout=60)
        except Exception as exc:  # noqa: BLE001 - 失败原因要原样回给页面
            logger.warning("摘要接口测试失败：%s", exc)
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        settings = self.settings
        return {
            "ok": True,
            "via": "副 API" if settings.summary_base_url else "聊天那套",
            "base_url": settings.summary_base_url or settings.base_url,
            "model": settings.summary_model or settings.model,
            "chars": len(text),
            "preview": text[:160],
        }

    def fetch_models(self, payload: dict) -> dict:
        """现场拉某家的模型列表（见 services/model_catalog.py）。

        key 优先用页面传来的；页面没传时，**只有地址和当前配置是同一家**才复用已保存的
        key —— 否则等于把 DeepSeek 的 key 送给一个页面随口写的主机。
        """
        payload = payload or {}
        base = str(payload.get("base_url") or "").strip()
        key = str(payload.get("api_key") or "").strip()
        if not key:
            if model_catalog.same_base(base, self.settings.base_url):
                key = self.settings.api_key or ""
            else:
                key = config_overlay.profile_key_for(DATA_DIR, base)
        proxy_mode = str(payload.get("proxy_mode") or "").strip() or getattr(
            self.settings, "proxy_mode", "system"
        )
        proxy_url = (
            str(payload.get("proxy_url") or "").strip()
            if "proxy_url" in payload and payload.get("proxy_url") is not None
            else getattr(self.settings, "proxy_url", "")
        )
        return model_catalog.fetch(base, key, proxy_mode=proxy_mode, proxy_url=proxy_url)

    # —— 人格与模式（实现见 services/session_service.py）——
    def _apply_persona(self, mode: str | None = None, key: str | None = None) -> None:
        self._session_svc.apply_persona(mode=mode, key=key)

    def mode_of(self, key: str | None = None) -> str:
        return self._session_svc.mode_of(key=key)

    def set_session_mode(self, payload: dict) -> tuple[bool, str, dict, int]:
        return self._session_svc.set_session_mode(payload)

    def persona_view(self) -> dict:
        return self._session_svc.persona_view()

    def update_persona(self, payload: dict) -> tuple[bool, str, dict, int]:
        return self._session_svc.update_persona(payload)
