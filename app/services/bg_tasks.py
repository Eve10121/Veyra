r"""统一后台长任务注册表：游戏日常等重型工具不再锁死对话。

一条任务对应一个 daemon 线程里执行的长耗时工作：
- `start()` 立即返回任务快照，通过 `bridge.emit({"type": "bg_task", ...})` 推给页面；
- 执行中的阶段变化用 `update(task_id, stage)` 推送；
- `stop()` 调取消回调并推送 stopped；
- 线程收尾无论成功、失败还是异常，都会推送 finished 并主动把结果（含截图）发回聊天流。
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
from typing import Any, Callable

from services import chat_media
from services import game_lock

logger = logging.getLogger("bg_tasks")

_lock = threading.RLock()
_tasks: dict[str, dict[str, Any]] = {}
_order: list[str] = []
_seq = itertools.count(1)
_MAX_KEEP = 80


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
    emit = getattr(bridge, "emit", None)
    if not callable(emit):
        return
    payload: dict[str, Any] = {
        "type": "bg_task",
        "action": action,
        "task": _public(task),
    }
    payload.update(extra)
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
    """没有 proactive 通道或它正忙时的兜底：直接写入当前会话并推 reply。"""
    if bridge is None or not text:
        return False
    refs: list[dict[str, Any]] = []
    for png in images:
        try:
            mime = "image/jpeg" if png[:2] == b"\xff\xd8" else "image/png"
            refs.append(chat_media.save(png, mime))
        except Exception:  # noqa: BLE001
            continue
    sessions = getattr(bridge, "sessions", None)
    getter = getattr(sessions, "get", None) if sessions is not None else None
    conversation = None
    if callable(getter):
        try:
            conversation = getter(str(getattr(bridge, "active_key", "") or "web:main"))
        except Exception:  # noqa: BLE001
            conversation = None
    wrote = False
    if conversation is not None:
        try:
            add = getattr(conversation, "add_assistant", None) or getattr(conversation, "add_display", None)
            if callable(add):
                if add is getattr(conversation, "add_display", None):
                    add("assistant", text, refs or None)
                else:
                    add(text)
                    if refs and getattr(conversation, "turns", None):
                        conversation.turns[-1]["images"] = list(refs)
                save = getattr(conversation, "save", None)
                if callable(save):
                    save()
                wrote = True
        except Exception:  # noqa: BLE001
            wrote = False
    emit = getattr(bridge, "emit", None)
    if callable(emit):
        try:
            emit(
                {
                    "type": "reply",
                    "text": text,
                    "actions": [],
                    "elapsed": 0.0,
                    "steps": [],
                    "proactive": title,
                }
            )
            if refs:
                for ref in refs:
                    try:
                        emit({"type": "image", "url": chat_media.url(ref)})
                    except Exception:  # noqa: BLE001
                        pass
            return True
        except Exception:  # noqa: BLE001
            logger.debug("后台任务兜底推送失败", exc_info=True)
    return wrote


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
        sent: Any = False
        try:
            if images:
                try:
                    sent = proactive(text, source=title, post_images=images)
                    if sent is False:
                        raise RuntimeError("proactive_busy")
                except TypeError:
                    # 兼容只接受 (text, source) 的测试/旧桥接
                    sent = proactive(text, source=title)
                    if sent is not False and images:
                        _emit_images(bridge, images)
            else:
                sent = proactive(text, source=title)
            if sent is not False:
                return
        except Exception:  # noqa: BLE001 - 主动播报失败必须走兜底
            logger.debug("后台任务 proactive 播报失败：%s", exc_info=True)
    if not _persist_fallback(bridge, title, text, images):
        # 连会话都拿不到时，至少把结果插进当前事件流
        emit = getattr(bridge, "emit", None) if bridge is not None else None
        if callable(emit):
            try:
                line = " ".join(str(text).split())[:500]
                emit({"type": "event", "source": title, "text": line})
                _emit_images(bridge, images)
            except Exception:  # noqa: BLE001
                logger.debug("后台任务事件兜底失败（%s）", title, exc_info=True)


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
    task_id = str(next(_seq))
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
    _emit(bridge, "started", task)
    turn_id = game_lock.current_turn_id()

    def _finish(status: str, text: str, images: list[bytes], ok: bool) -> None:
        end = time.time()
        with _lock:
            if task.get("status") == "stopped":
                return
            task["status"] = status
            task["ok"] = bool(ok)
            task["summary"] = str(text or "")[:1200]
            task["finished_at"] = end
            task["elapsed_s"] = round(max(0.0, end - float(task.get("started_at") or end)), 1)
            task["stage"] = "已完成" if status == "done" else "失败"
        logger.info(
            "后台任务 #%s 结束：%s → %s（%.1fs）",
            task.get("task_id"),
            task.get("title"),
            status,
            float(task.get("elapsed_s") or 0.0),
        )
        _emit(
            bridge,
            "finished",
            task,
            ok=bool(ok),
            summary=str(text or "")[:1200],
            images=len(images),
        )
        _deliver(bridge, task, text, images)

    def _run() -> None:
        token = game_lock.set_turn_id(turn_id) if turn_id else None
        try:
            def update_stage(stage: str) -> None:
                update(task_id, stage)

            result = worker_fn(update_stage)
            text, images, ok = _normalize_result(result)
            if not text:
                text = f"{task['title']}已完成" if ok else f"{task['title']}执行失败"
            _finish("done" if ok else "failed", text, images, ok)
        except Exception as exc:  # noqa: BLE001 - 异常也要主动播报，不能吞
            logger.warning("后台任务 %s(%s) 异常：%s", task_id, task["title"], exc, exc_info=True)
            err_text = f"{task['title']}后台执行出错：{exc}"
            _finish("failed", err_text, [], False)
        finally:
            if token is not None:
                game_lock.reset_turn_id(token)

    thread = threading.Thread(target=_run, name=f"bg-task-{task_id}", daemon=True)
    with _lock:
        task["_thread"] = thread
    thread.start()
    return snapshot


def update(task_id: str, stage: str) -> bool:
    """更新任务阶段文案并推送 progress；任务不存在/已结束返回 False。"""
    tid = str(task_id or "").strip()
    text = " ".join(str(stage or "").split())[:120]
    if not tid:
        return False
    with _lock:
        task = _tasks.get(tid)
        if task is None or task.get("status") != "running":
            return False
        task["stage"] = text or task.get("stage") or ""
        bridge = task.get("bridge")
    _emit(bridge, "progress", task)
    return True


def stop(task_id: str) -> tuple[bool, str]:
    """手动停止后台任务：调用 cancel_fn 并推送 stopped。"""
    tid = str(task_id or "").strip()
    if not tid:
        return False, "缺少后台任务编号"
    with _lock:
        task = _tasks.get(tid)
        if task is None:
            return False, "没有这个后台任务"
        if task.get("status") != "running":
            return False, "后台任务已经结束了"
        task["status"] = "stopped"
        task["stage"] = "已停止"
        task["finished_at"] = time.time()
        task["elapsed_s"] = round(
            max(0.0, float(task["finished_at"]) - float(task.get("started_at") or 0.0)), 1
        )
        cancel_fn = task.get("cancel_fn")
        bridge = task.get("bridge")
        title = str(task.get("title") or "后台任务")
    detail = ""
    if callable(cancel_fn):
        try:
            result = cancel_fn()
            if isinstance(result, tuple) and result:
                detail = str(result[1] if len(result) > 1 else result[0] or "")
            elif result:
                detail = str(result)
        except Exception as exc:  # noqa: BLE001 - 取消失败也要告诉调用方
            logger.warning("后台任务 %s 取消失败：%s", tid, exc, exc_info=True)
            detail = f"停止时出错：{exc}"
    logger.info("后台任务 #%s 手动停止：%s", tid, title)
    _emit(bridge, "stopped", task, message=detail)
    message = detail or f"已停止 {title}。"
    return True, message


def list_active() -> list[dict[str, Any]]:
    """所有运行中的任务（供页面刷新/手机重连恢复顶部运行条）。"""
    now = time.time()
    with _lock:
        rows = [
            _public(task, now=now)
            for task in _tasks.values()
            if task.get("status") == "running"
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
