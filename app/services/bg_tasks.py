r"""统一后台长任务注册表：游戏日常等重型工具不再锁死对话。

一条任务对应一个 daemon 线程里执行的长耗时工作：
- `start()` 立即返回任务快照，通过 `bridge.emit({"type": "bg_task", ...})` 推给页面；
- 执行中的阶段变化用 `update(task_id, stage)` 推送；
- `stop()` 调取消回调并推送 stopped；
- 线程收尾无论成功、失败还是异常，都会推送 finished 并主动把结果（含截图）发回聊天流。

已有执行线程和播报逻辑的任务用 register_external / finish_external，只同步状态和事件。
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
from uuid import uuid4
from typing import Any, Callable

from services import chat_media
from services import game_lock

logger = logging.getLogger("bg_tasks")

_lock = threading.RLock()
_tasks: dict[str, dict[str, Any]] = {}
_order: list[str] = []
_seq = itertools.count(1)
_MAX_KEEP = 80
# proactive 返回 False 且对话忙时的重试节奏（后台线程里等待用户当前轮次结束）
PROACTIVE_RETRY_INTERVAL = 1.5
PROACTIVE_RETRY_TIMEOUT = 60.0
# 当前后台 worker 线程绑定的任务 id / 任务对象（供工具侧检测「已被手动停止」）
_worker_state = threading.local()


def _public(task: dict[str, Any], *, now: float | None = None) -> dict[str, Any]:
    """可直接 JSON 序列化给前端/接口的任务快照（绝不带回调函数）。"""
    tick = time.time() if now is None else float(now)
    started = float(task.get("started_at") or tick)
    finished = task.get("finished_at")
    elapsed = float(task.get("elapsed_s") or 0.0)
    if finished:
        elapsed = max(elapsed, float(finished) - started)
    else:
        elapsed = max(elapsed, tick - started)
    return {
        "task_id": str(task.get("task_id") or ""),
        "run_id": task.get("run_id", ""),
        "stopping": bool(task.get("stopping")),
        "kind": str(task.get("kind") or ""),
        "game": str(task.get("game") or ""),
        "title": str(task.get("title") or "后台任务"),
        "status": str(task.get("status") or "running"),
        "started_at": started,
        "stage": str(task.get("stage") or ""),
        "elapsed_s": round(max(0.0, elapsed), 1),
        "ok": task.get("ok"),
        "summary": str(task.get("summary") or ""),
        "finished_at": finished,
    }


def _emit(bridge: Any, action: str, task: dict[str, Any], **extra: Any) -> None:
    if bridge is None:
        return
    if task.get("owner") and task["owner"] != getattr(bridge, "active_key", ""):
        return
    emit = getattr(bridge, "emit", None)
    if not callable(emit):
        return
    payload: dict[str, Any] = {
        "type": "bg_task",
        "action": action,
        "task": _public(task),
    }
    payload.update(extra)
    if task.get("owner"):
        payload["owner"] = task["owner"]
    try:
        emit(payload)
    except Exception:  # noqa: BLE001 - 推送失败绝不能影响任务
        logger.debug("推送 bg_task 事件失败：%s", action, exc_info=True)


def _prune_locked() -> None:
    if len(_order) <= _MAX_KEEP:
        return
    for task_id in list(_order):
        if len(_order) <= _MAX_KEEP:
            break
        task = _tasks.get(task_id)
        if task is not None and task.get("status") == "running":
            continue
        _tasks.pop(task_id, None)
        try:
            _order.remove(task_id)
        except ValueError:
            pass


def _normalize_result(result: Any) -> tuple[str, list[bytes], bool]:
    """worker 返回值归一化为 (文本, 截图列表, 是否成功)。

    支持 str / (str, images) / dict{"text", "images", "ok"} / None。
    """
    text = ""
    images: list[bytes] = []
    ok = True
    if isinstance(result, dict):
        text = str(result.get("text") or result.get("summary") or result.get("result") or "").strip()
        raw_images = result.get("images") or []
        if isinstance(raw_images, (bytes, bytearray)):
            raw_images = [raw_images]
        if isinstance(raw_images, (list, tuple)):
            images = [bytes(item) for item in raw_images if isinstance(item, (bytes, bytearray)) and item]
        if "ok" in result:
            ok = bool(result.get("ok"))
    elif isinstance(result, tuple):
        if result:
            text = str(result[0] or "").strip()
        if len(result) > 1:
            raw_images = result[1]
            if isinstance(raw_images, (list, tuple)):
                images = [bytes(item) for item in raw_images if isinstance(item, (bytes, bytearray)) and item]
    elif result is not None:
        text = str(result).strip()
    return text, images, ok


def _emit_images(bridge: Any, images: list[bytes]) -> None:
    if bridge is None or not images:
        return
    emit = getattr(bridge, "emit", None)
    if not callable(emit):
        return
    for png in images:
        try:
            mime = "image/jpeg" if png[:2] == b"\xff\xd8" else "image/png"
            ref = chat_media.save(png, mime)
            emit({"type": "image", "url": chat_media.url(ref)})
        except Exception:  # noqa: BLE001 - 图片发不出去也不能丢文字结果
            logger.debug("后台任务截图发送失败", exc_info=True)


def _persist_fallback(bridge: Any, title: str, text: str, images: list[bytes]) -> bool:
    """proactive 超时/安静时段仍不可用时，只发事件提示条 + 截图。

    绝不从后台线程直接改 conversation（会与正在写的对话轮次抢数据），
    也不发 type="reply"（会把页面上正在进行的流式回复截断）。
    """
    if bridge is None or not text:
        return False
    emit = getattr(bridge, "emit", None)
    if not callable(emit):
        return False
    try:
        line = " ".join(str(text).split())[:500]
        emit({"type": "event", "source": title, "text": line})
        _emit_images(bridge, images)
        return True
    except Exception:  # noqa: BLE001
        logger.debug("后台任务兜底事件推送失败", exc_info=True)
        return False


def _bridge_busy(bridge: Any) -> bool:
    """当前宿主对话是否正忙（Bridge._busy 是 threading.Lock）。"""
    if bridge is None:
        return False
    busy = getattr(bridge, "_busy", None)
    if busy is not None:
        locked = getattr(busy, "locked", None)
        if callable(locked):
            try:
                return bool(locked())
            except Exception:  # noqa: BLE001
                pass
        is_set = getattr(busy, "is_set", None)
        if callable(is_set):
            try:
                return bool(is_set())
            except Exception:  # noqa: BLE001
                pass
        elif isinstance(busy, bool):
            return busy
    for attr in ("is_busy", "busy"):
        value = getattr(bridge, attr, None)
        if callable(value):
            try:
                return bool(value())
            except Exception:  # noqa: BLE001
                continue
        if isinstance(value, bool):
            return value
    return False


def _call_proactive(
    proactive: Any,
    text: str,
    title: str,
    images: list[bytes],
) -> tuple[bool, bool]:
    """调一次 proactive，返回 (是否已接收, 截图是否已由它自己附带)。"""
    try:
        if images:
            try:
                result = proactive(text, source=title, post_images=images)
                return result is not False, True
            except TypeError:
                result = proactive(text, source=title)
                return result is not False, False
        result = proactive(text, source=title)
        return result is not False, True
    except Exception:  # noqa: BLE001 - 主动播报失败必须走兜底
        logger.debug("后台任务 proactive 播报失败", exc_info=True)
        return False, False


def _deliver(
    bridge: Any,
    task: dict[str, Any],
    text: str,
    images: list[bytes],
) -> None:
    """把最终摘要、步骤结果和截图主动发回聊天流，绝不静默吞掉。"""
    if not text:
        return
    title = str(task.get("title") or "后台任务")
    proactive = getattr(bridge, "proactive", None) if bridge is not None else None
    if callable(proactive):
        sent, handled_images = _call_proactive(proactive, text, title, images)
        if sent:
            if images and not handled_images:
                _emit_images(bridge, images)
            return
        if _bridge_busy(bridge):
            # 对话正忙：后台线程按固定间隔等当前轮次结束再走正常 proactive 播报
            deadline = time.monotonic() + PROACTIVE_RETRY_TIMEOUT
            interval = max(0.001, float(PROACTIVE_RETRY_INTERVAL))
            max_attempts = max(1, int(round(float(PROACTIVE_RETRY_TIMEOUT) / interval)))
            attempts = 0
            while attempts < max_attempts:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                attempts += 1
                time.sleep(min(interval, remaining))
                sent, handled_images = _call_proactive(proactive, text, title, images)
                if sent:
                    if images and not handled_images:
                        _emit_images(bridge, images)
                    return
                if not _bridge_busy(bridge):
                    break
    _persist_fallback(bridge, title, text, images)


def _register(
    kind: str,
    title: str,
    *,
    game: str,
    cancel_fn: Callable[[], Any] | None,
    bridge: Any,
    external: bool,
    owner: str = "",
    run_id: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    task_id = uuid4().hex if run_id else str(next(_seq))
    now = time.time()
    task: dict[str, Any] = {
        "task_id": task_id,
        "kind": str(kind or "bg"),
        "game": str(game or ""),
        "title": str(title or "后台任务")[:80],
        "status": "running",
        "started_at": now,
        "stage": "准备中",
        "cancel_fn": cancel_fn,
        "bridge": bridge,
        "external": external,
        "owner": owner,
        "run_id": run_id,
        "ok": None,
        "summary": "",
        "finished_at": None,
        "elapsed_s": 0.0,
        "_thread": None,
    }
    with _lock:
        _tasks[task_id] = task
        _order.append(task_id)
        _prune_locked()
        snapshot = _public(task, now=now)
    logger.info(
        "后台任务 #%s 启动：%s（kind=%s game=%s）",
        task_id,
        task["title"],
        task["kind"],
        task["game"],
    )
    _emit(bridge, "start" if external else "started", task)
    return task, snapshot


def register_external(
    kind: str,
    title: str,
    *,
    game: str = "",
    cancel_fn: Callable[[], Any] | None = None,
    bridge: Any = None,
    owner: str = "",
    run_id: str = "",
) -> str:
    """登记由调用方执行和播报的任务，供页面展示进度和请求停止。"""
    task, _ = _register(kind, title, game=game, cancel_fn=cancel_fn, bridge=bridge, external=True,
                        owner=owner, run_id=run_id)
    return task["task_id"]


def _finish(task: dict[str, Any], status: str, text: str, image_count: int = 0) -> bool:
    with _lock:
        if task["status"] != "running":
            return False
        end = time.time()
        task["status"] = status
        task["ok"] = status == "done"
        task["summary"] = str(text or "")[:1200]
        task["finished_at"] = end
        task["elapsed_s"] = round(max(0.0, end - task["started_at"]), 1)
        task["stage"] = {"done": "已完成", "failed": "失败", "stopped": "已停止"}[status]
    logger.info(
        "后台任务 #%s 结束：%s → %s（%.1fs）",
        task["task_id"], task["title"], status, task["elapsed_s"],
    )
    _emit(
        task["bridge"], "stopped" if status == "stopped" else "finished", task,
        ok=task["ok"], summary=task["summary"], images=image_count,
    )
    return True


def finish_external(
    task_id: str, *, ok: bool = True, summary: str = "", status: str = "finished"
) -> bool:
    """同步外部任务终态。页面已停止的任务不再推送，也不再次调用取消回调。"""
    with _lock:
        task = _tasks.get(str(task_id))
        if task is None or not task["external"]:
            return False
    if status == "finished":
        status = "done" if ok else "failed"
    if status not in ("done", "failed", "stopped"):
        raise ValueError(f"无效的后台任务终态：{status}")
    return _finish(task, status, summary)


def start(
    kind: str,
    title: str,
    worker_fn: Callable[[Callable[[str], None]], Any],
    *,
    game: str = "",
    cancel_fn: Callable[[], Any] | None = None,
    bridge: Any = None,
) -> dict[str, Any]:
    """创建任务并立即返回快照；实际工作在 daemon 线程里执行。"""
    task, snapshot = _register(kind, title, game=game, cancel_fn=cancel_fn, bridge=bridge, external=False)
    task_id = task["task_id"]
    turn_id = game_lock.current_turn_id()

    def _run() -> None:
        token = game_lock.set_turn_id(turn_id) if turn_id else None
        _worker_state.task_id = task_id
        _worker_state.task = task
        try:
            def update_stage(stage: str) -> None:
                update(task_id, stage)

            result = worker_fn(update_stage)
            text, images, ok = _normalize_result(result)
            if not text:
                text = f"{task['title']}已完成" if ok else f"{task['title']}执行失败"
            if _finish(task, "done" if ok else "failed", text, len(images)):
                _deliver(bridge, task, text, images)
        except Exception as exc:  # noqa: BLE001 - 异常也要主动播报，不能吞
            logger.warning("后台任务 %s(%s) 异常：%s", task_id, task["title"], exc, exc_info=True)
            err_text = f"{task['title']}后台执行出错：{exc}"
            if _finish(task, "failed", err_text):
                _deliver(bridge, task, err_text, [])
        finally:
            _worker_state.task = None
            _worker_state.task_id = ""
            if token is not None:
                game_lock.reset_turn_id(token)

    thread = threading.Thread(target=_run, name=f"bg-task-{task_id}", daemon=True)
    with _lock:
        task["_thread"] = thread
    thread.start()
    return snapshot


def update(task_id: str, stage: str, *, stopping: bool = False) -> bool:
    """更新阶段并推送进度事件，任务不存在或已结束时返回 False。"""
    tid = str(task_id or "").strip()
    text = " ".join(str(stage or "").split())[:120]
    if not tid:
        return False
    with _lock:
        task = _tasks.get(tid)
        if task is None or task.get("status") != "running":
            return False
        task["stage"] = text or task.get("stage") or ""
        if stopping:
            task["stopping"] = True
        bridge = task.get("bridge")
    _emit(bridge, "update" if task["external"] else "progress", task)
    return True


def stop(task_id: str, *, owner: str | None = None) -> tuple[bool, str]:
    """请求取消。持久队列由执行线程在实际退出后推送 stopped。"""
    tid = str(task_id or "").strip()
    if not tid:
        return False, "缺少后台任务编号"
    with _lock:
        task = _tasks.get(tid)
        if task is None or (owner is not None and task.get("owner") and task["owner"] != owner):
            return False, "没有这个后台任务"
        if task.get("status") != "running":
            return False, "后台任务已经结束了"
        deferred = bool(task.get("run_id"))
        if task.get("stopping"):
            return True, "已请求停止，等待队列收尾"
        if not deferred:
            task["status"] = "stopped"
            task["stage"] = "已停止"
            task["finished_at"] = time.time()
            task["elapsed_s"] = round(max(0.0, task["finished_at"] - task["started_at"]), 1)
        cancel_fn = task.get("cancel_fn")
        bridge = task.get("bridge")
        title = str(task.get("title") or "后台任务")
    detail = ""
    if callable(cancel_fn):
        try:
            result = cancel_fn()
            if isinstance(result, tuple) and result:
                detail = str(result[1] if len(result) > 1 else result[0] or "")
                if deferred:
                    return bool(result[0]), detail
            elif result:
                detail = str(result)
        except Exception as exc:  # noqa: BLE001 - 取消失败也要告诉调用方
            logger.warning("后台任务 %s 取消失败：%s", tid, exc, exc_info=True)
            detail = f"停止时出错：{exc}"
            if deferred:
                return False, detail
    logger.info("后台任务 #%s 手动停止：%s", tid, title)
    _emit(bridge, "stopped", task, message=detail)
    message = detail or f"已停止 {title}。"
    return True, message


def list_active(*, owner: str | None = None) -> list[dict[str, Any]]:
    """所有运行中的任务（供页面刷新/手机重连恢复顶部运行条）。"""
    now = time.time()
    with _lock:
        rows = [
            _public(task, now=now)
            for task in _tasks.values()
            if task.get("status") == "running"
            and (owner is None or not task.get("owner") or task["owner"] == owner)
        ]
    rows.sort(key=lambda item: float(item.get("started_at") or 0.0))
    return rows


class _CaptureContext:
    """后台线程用的轻量 ctx 代理：把截图收进列表，其余属性转发给原 ctx。"""

    def __init__(self, base: Any, images: list[bytes]) -> None:
        self._base = base
        self._images = images

    def __getattr__(self, name: str) -> Any:
        if name == "_bg_capture":
            return self._images
        return getattr(self._base, name)


def background_ctx(ctx: Any, images: list[bytes]) -> Any:
    """给后台 worker 包一层 ctx：截图由完成后主动播报统一发送。"""
    return _CaptureContext(ctx, images)


def should_defer(ctx: Any, sync: bool = False) -> bool:
    """只有交互聊天场景（有宿主 bridge）且未显式 sync=True 才转入后台。"""
    if sync:
        return False
    if ctx is None:
        return False
    try:
        return getattr(ctx, "bridge", None) is not None
    except Exception:  # noqa: BLE001
        return False


def current_task_id() -> str:
    """当前后台 worker 线程对应的任务 id（非后台线程为空串）。"""
    return str(getattr(_worker_state, "task_id", "") or "")


def is_stopped(task_id: str = "") -> bool:
    """指定任务（缺省为当前 worker 线程的任务）是否已被手动停止。"""
    tid = str(task_id or current_task_id()).strip()
    if not tid:
        return False
    if tid == current_task_id():
        task = getattr(_worker_state, "task", None)
        if task is not None:
            return str(task.get("status") or "") == "stopped"
    with _lock:
        task = _tasks.get(tid)
        return bool(task is not None and str(task.get("status") or "") == "stopped")


def current_stopped() -> bool:
    """当前 worker 线程的任务是否已经被用户手动停止。"""
    return is_stopped("")


def get(task_id: str) -> dict[str, Any] | None:
    """查单个任务快照（已不存在返回 None）。"""
    tid = str(task_id or "").strip()
    with _lock:
        task = _tasks.get(tid)
        return _public(task) if task is not None else None


def reset() -> None:
    """测试/诊断用：清空任务表（不停止正在运行的线程）。"""
    with _lock:
        _tasks.clear()
        _order.clear()


clear = reset
