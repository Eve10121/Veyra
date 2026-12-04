r"""desktop_pet 的工具实现：让她真正控制自己的桌面身体。

这一层刻意很薄 —— 命令通道、等主人点选项、安静计时全在 `chat_web.Bridge` 里，
因为整个进程只有一个 Bridge，扩展再存一份状态只会两边不同步。
扩展这边只做两件事：把模型给的中文/字符串参数洗干净，把结果翻译成一句人话给模型看。
"""

from __future__ import annotations

import asyncio

_PLACE = {
    "left": "屏幕左边",
    "center": "屏幕中间",
    "right": "屏幕右边",
    "cursor": "鼠标旁边",
}


def _bridge(ctx):
    """宿主 Bridge；没有宿主（比如离线跑工具表）就是 None。"""
    return getattr(ctx, "bridge", None) if ctx is not None else None


def _no_host() -> str:
    return "桌宠这会儿没开着：「习惯」里勾上「显示桌宠」之后我才有身体可动。"


def _number(raw, default: float = 0.0) -> float:
    """参数在 schema 里是字符串（扩展协议只有 string），转不了就用默认值。"""
    try:
        return float(str(raw).strip())
    except (TypeError, ValueError):
        return default


def pet_act(action: str, seconds: str = "", ctx=None) -> str:
    bridge = _bridge(ctx)
    if bridge is None:
        return _no_host()
    result = bridge.pet_act(action, _number(seconds))
    if not result.get("ok"):
        return str(result.get("error") or "这个动作没做成")
    name = str(result.get("action") or "")
    held = float(result.get("seconds") or 0)
    if name == "stand":
        return "站好了。"
    if held > 0:
        return f"做了个「{name}」，{held:g} 秒后自己恢复。"
    return f"现在是「{name}」的姿势，会一直保持到你换下一个姿势。"


def pet_move_to(target: str, ctx=None) -> str:
    bridge = _bridge(ctx)
    if bridge is None:
        return _no_host()
    result = bridge.pet_move_to(target)
    if not result.get("ok"):
        return str(result.get("error") or "没走成")
    where = str(result.get("target") or "")
    if where not in _PLACE:
        # 绝对坐标（只有手动 /api/pet/cmd 会走这条，工具本身只给四个方向）
        return "走过去了。"
    return f"走到{_PLACE[where]}了。"


async def pet_ask(
    question: str, option1: str, option2: str = "", option3: str = "", ctx=None
) -> str:
    """弹选项气泡并等主人点。

    **必须 await**：等答案的那几十秒是阻塞的，放进线程池才不会冻住整轮对话
    （事件循环里还有心跳和 SSE）。
    """
    bridge = _bridge(ctx)
    if bridge is None:
        return _no_host()
    options = [option1, option2, option3]
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(None, lambda: bridge.pet_ask(question, options))
    if not result.get("ok"):
        return str(result.get("error") or "他没回答")
    return f"主人选了「{result.get('label')}」。"


def pet_quiet(minutes: str = "", ctx=None) -> str:
    bridge = _bridge(ctx)
    if bridge is None:
        return _no_host()
    raw = str(minutes).strip()
    # 不写分钟数 = 默认半小时；写 0 = 取消
    result = bridge.pet_quiet(_number(raw, 30.0) if raw else 30.0)
    if not result.get("ok"):
        return str(result.get("error") or "没改成")
    if result.get("minutes"):
        return (
            f"安静 {result['minutes']:g} 分钟：这期间我不主动开口、"
            "也不回应戳和摸头，到点自己恢复。"
        )
    return "不安静了，恢复正常。"
