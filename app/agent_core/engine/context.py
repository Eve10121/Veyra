"""数据契约：一条进来的输入、一条出去的回复、以及拼 user content 的小工具。

这里只做纯数据与纯函数：
- ``Stimulus``：渠道把消息清洗成与平台无关的形状；
- ``Reply``：内核产出的回复草稿（文本还没分段，分段是渠道的事）；
- ``TurnContext``：一轮对话里的临时状态，**每轮新建**，不放实例属性，
  免得两个会话并发时互相串味；
- ``Channel``：内核唯一需要的渠道能力（发图），由 dispatcher 实现。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol


@dataclass
class Stimulus:
    """一条进来的输入，与渠道无关。"""

    session_key: str  # 会话标识（渠道负责生成）
    text: str  # 已去掉 CQ 码的纯文本
    images: list[dict] = field(default_factory=list)  # OpenAI image block 列表，可为空
    is_group: bool = False
    is_owner: bool = False
    user_name: str = ""  # 大喵 / 群友·昵称
    reply_id: str | None = None
    channel: str = "qq"  # 阶段 A 只有 qq
    # 渠道层根据「/think on」算出来的：这一轮要不要常开思考
    think: bool = False
    raw: Any = None  # 渠道原始事件，给工具用


@dataclass
class Reply:
    """一条要发回去的回复。

    文本保持整段（分段、间隔、长度上限是渠道的事）；表情标签已经抠出来，
    渠道只负责把标签换成图发出去。
    """

    text: str = ""
    images: list[bytes] = field(default_factory=list)
    actions: list[tuple[str, str]] = field(default_factory=list)
    elapsed: float = 0.0  # 这一轮模型耗时（秒），只用于日志


@dataclass
class TurnContext:
    """一轮对话的临时状态。每轮新建，绝不挂在 Agent 上。"""

    stim: Stimulus
    conversation: Any = None
    text: str = ""
    image_blocks: list[dict] = field(default_factory=list)
    image_note: str | None = None
    content: str = ""
    auto_note: str = ""
    auto_png: bytes | None = None
    effort: str | None = None
    # 这一轮调用过的工具（名字，结果摘要），结束后写进会话的「最近做过」
    actions: list[tuple[str, str]] = field(default_factory=list)


class Channel(Protocol):
    """内核需要的渠道能力。阶段 A 只有「把一张图发出去」。"""

    async def send_image(self, png: bytes, *, max_width: int = 800) -> bool: ...


# —— 输入词表 ——

# 对方喊「认真想想」时，这一条开思考模式
THINK_WORDS = ("认真想想", "好好想想", "仔细想想", "想清楚", "认真想", "深思")

POWER_WORDS = (
    "开机",
    "关机",
    "打开手机",
    "关掉手机",
    "关掉模拟器",
    "关了",
    "关掉",
    "关闭",
    "手机打开",
    "手机开",
    "手机没开",
)

# 对方明确要求搜索时用这些词
SEARCH_HINTS = ("搜一下", "搜下", "搜一搜", "查一下", "查下", "搜索", "上网查", "帮我查", "联网搜")

# 让对方"动手操作手机"的说法
ACTION_HINTS = (
    "打开",
    "点开",
    "点击",
    "点一下",
    "点点",
    "滑",
    "按一下",
    "返回",
    "回桌面",
    "截图",
    "看看屏幕",
    "看一下屏幕",
    "进到",
    "进入",
)


# —— 拼 user content 的纯函数 ——


def time_text(now: datetime | None = None) -> str:
    """「2026年10月22日 星期三 15:55，下午」这种口头时间。"""
    now = now or datetime.now()
    hour = now.hour
    if hour < 6:
        period = "凌晨"
    elif hour < 9:
        period = "早上"
    elif hour < 12:
        period = "上午"
    elif hour < 14:
        period = "中午"
    elif hour < 18:
        period = "下午"
    elif hour < 23:
        period = "晚上"
    else:
        period = "深夜"
    weekday = "一二三四五六日"[now.weekday()]
    return (
        f"{now.year}年{now.month}月{now.day}日 星期{weekday} "
        f"{now:%H:%M}，{period}"
    )


def with_time(text: str, settings: Any) -> str:
    """按需把当前时间附在消息末尾（只在聊到时间相关话题时）。"""
    if not settings.time_aware:
        return text
    keywords = settings.time_keywords
    if keywords and not any(word in text for word in keywords):
        return text
    return f"{text}\n（现在是 {time_text()}）"


def annotate(text: str, stim: Stimulus, settings: Any) -> str:
    """标出是谁在说话。主人打【饲养员】，群里其他人打【群友·昵称】。"""
    if settings.owner_qqs and stim.is_owner:
        return f"【{settings.owner_name}】{text}"
    if stim.is_group:
        return f"【群友·{stim.user_name}】{text}"
    return text


def reply_context(bili_browser: Any, reply_id: str) -> str:
    """对方引用回复了她之前发的东西时，把那条是什么告诉她。"""
    if bili_browser is None or not reply_id:
        return ""
    try:
        return bili_browser.describe_reply(reply_id)
    except Exception:  # noqa: BLE001 - 查不到就当没引用
        return ""


async def device_note(emulator: Any, text: str, power_words: tuple[str, ...]) -> str:
    """消息里提到开关机时，先查一次真实状态附在后面。"""
    if emulator is None:
        return ""
    if not any(word in text for word in power_words):
        return ""
    check = getattr(emulator, "device_online", None)
    if check is None:
        return ""
    try:
        online = await check()
    except Exception:  # noqa: BLE001 - 查状态失败不影响聊天
        return ""
    if online:
        return "（手机当前：已开机，adb 通着。不需要再调开机工具）"
    return (
        "（手机当前：没开机，adb 连不上。"
        "要开就现在调用 power_on_emulator，别只回一句话）"
    )
