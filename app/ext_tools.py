r"""把扩展工具接进内核的工具表，而不改 `agent\tools.py`。

子类只做两件事：
- `schemas()`：在内核给的工具后面追加扩展工具（同名以内核为准）；
- `run()`：扩展工具自己处理，其余原样交给内核。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime

from agent_core.engine.tools import ToolRegistry

from services import desktop_policy, session_mode

logger = logging.getLogger("ext_tools")

# 「对话」模式（纯聊天）下还留给模型的内核工具：只查东西，不动手。
# 扩展工具不在这里判断，看各自 manifest 的 `chat_safe`。
CHAT_CORE_TOOLS = frozenset({"search_memory", "web_search", "fetch_page", "get_time"})

# 这些工具是"去外面取东西"，结果前面要标取数时刻；
# 动作类（加待办、定提醒、发消息…）不标，标了只是噪音。
_STAMP_NEEDLES = (
    "search",
    "fetch",
    "web",
    "weather",
    "forecast",
    "video",
    "bili",
    "memory",
    "recall",
    "remember",
    "fact",
    "screen",
    "image",
    "vision",
    "see",
    "look",
    "zoom",
)


def _looks_like_lookup(name: str) -> bool:
    raw = (name or "").lower()
    return any(needle in raw for needle in _STAMP_NEEDLES)


DESKTOP_TOOL_PREFIXES = ("win_",)  # 电脑操作工具（pc_cua 已下线，只剩 windows_mcp 这一套）

# 内置高危工具（不走扩展 manifest.json，但涉及设备开关机、点按输入、启动应用）：
# 接上人工确认闸门后，同样需要主人确认才能执行。
BUILTIN_CONFIRM_TOOLS = frozenset(
    {
        "power_on_emulator",
        "power_off_emulator",
        "tap",
        "swipe",
        "type_text",
        "press_key",
        "open_app",
    }
)


def stamp_result(name: str, result):
    """给「查外部信息」类工具的结果加一行取数时刻，其它原样返回。

    为什么必须打这个标：工具结果会一直留在对话上下文里（这个会话跨好几天），模型分不清
    "刚查的"和"二十分钟前/昨天那一轮查的"。2026-10-27 实测她就把 14:42 查到的天气
    在 14:53 当实时复述了。带**日期**是因为上下文里可能躺着前几天的结果。
    """
    if not isinstance(result, tuple) or not result or isinstance(result[0], desktop_policy.Receipt):
        return result
    text = str(result[0] or "")
    if not text or not _looks_like_lookup(name):
        return result
    stamped = f"【查询于 {datetime.now():%m-%d %H:%M:%S}】{text}"
    return (stamped,) + tuple(result[1:])


class ExtToolRegistry(ToolRegistry):
    # 可选回调：app 侧用它把「正在调用什么工具」推给页面/桌宠（收一个工具名）。
    # 放在这里而不是 agent\tools.py，是因为 agent\ 只读，而 run() 是所有工具的唯一入口。
    on_tool = None
    # 可选异步回调：高危工具执行前的人工确认闸门
    # async def confirm_tool(name: str, args: dict, session_key: str) -> tuple[bool, str]
    confirm_tool = None

    def __init__(self, settings, *, runtimes=None, **kwargs) -> None:
        super().__init__(settings, **kwargs)
        self.runtimes = list(runtimes or [])
        self.extensions = [tool for runtime in self.runtimes for tool in runtime.tools]
        self.desktop = desktop_policy.DesktopPolicy()
        self._by_name = {tool.name: tool for tool in self.extensions}
        self._runtime_of = {
            tool.name: runtime for runtime in self.runtimes for tool in runtime.tools
        }

    def _visible(self, name: str) -> bool:
        """这个扩展工具现在该不该摆给模型看。

        两种按需隐藏（都在扩展自己的 manifest 里声明）：
        - `"requires_ui": "pet_enabled"`：对应的界面开关没开就不给（比如桌宠关着时的 pet_*）；
        - `"hide_tools": ["win_search"]`：跟别的工具语义打架、或者只是语法糖的，直接不暴露。
        """
        runtime = self._runtime_of.get(name)
        if runtime is None:
            return True
        if name in (getattr(runtime, "hide_tools", None) or ()):
            logger.debug("扩展工具 %s 被 manifest 的 hide_tools 隐藏", name)
            return False
        if name in ("task_create", "task_query"):
            from services import task_tools

            return task_tools.available()
        if name in ("kb_search", "kb_read"):
            try:
                from services import kb_index, memory_profile

                if not kb_index.has_enabled_kb(scope=memory_profile.active_key()):
                    logger.debug("当前人格下没有已启用的知识库，不暴露 %s", name)
                    return False
            except Exception:  # noqa: BLE001
                return False
        gate = str(getattr(runtime, "requires_ui", "") or "")
        if gate:
            try:
                from services import ui_prefs

                if not ui_prefs.load().get(gate):
                    logger.debug("「%s」没开，不暴露 %s", gate, name)
                    return False
            except Exception:  # noqa: BLE001 - 读不到就照常给，别因为判断失败少工具
                logger.debug("读界面开关失败，%s 照常暴露", name, exc_info=True)
        return True

    def desktop_available(self, stim) -> bool:
        try:
            return any(rt.name == "windows_mcp" for rt in self.runtimes) and desktop_policy.available(stim)
        except Exception:  # noqa: BLE001
            logger.warning("无法核验电脑操作权限", exc_info=True)
            return False

    def schemas(self, stim) -> list[dict]:
        base = super().schemas(stim)
        chat = session_mode.is_chat()
        if chat:
            # 对话模式：内核工具只留"查东西"的，电脑/设备/视频这些一律不下发
            base = [
                item
                for item in base
                if str((item.get("function") or {}).get("name") or "") in CHAT_CORE_TOOLS
            ]
        taken = {item.get("function", {}).get("name") for item in base}
        extra = []
        desktop = self.desktop_available(stim)
        images = vision = False
        if desktop:
            from services import ui_prefs

            images = ui_prefs.load().get("cua_images", True)
            vision = images and desktop_policy.vision_model(self.settings)
        for tool in self.extensions:
            if tool.name in taken:
                logger.warning("扩展工具 %s 与内置工具重名，已跳过", tool.name)
                continue
            if tool.name.startswith(DESKTOP_TOOL_PREFIXES) and not desktop:
                # 总开关关着就"不暴露"（appplan Phase 4 的 off 档），而不是让模型看见一堆必然失败的工具
                logger.debug("电脑操作没开，不暴露 %s", tool.name)
                continue
            if chat and not getattr(self._runtime_of.get(tool.name), "chat_safe", False):
                # 对话模式：只有声明了 chat_safe 的扩展才进纯聊天（见 manifest）
                logger.debug("对话模式，不暴露动手类扩展工具 %s", tool.name)
                continue
            if not self._visible(tool.name):
                continue
            schema = tool.schema()
            if tool.name == "win_shot" and not images:
                continue
            if tool.name == "win_look" and not vision:
                fn = schema["function"]
                fn["description"] = "当前仅可读取整桌面控件文本。若用户只允许查看特定区域，请停止并说明。"
                fn["parameters"] = {"type": "object", "properties": {}, "required": []}
            extra.append(schema)
        return base + extra

    def risk_of(self, name: str) -> str:
        """返回工具风险等级：'confirm'（需人工确认）或 'safe'（默认直接执行）。"""
        tool = self._by_name.get(name)
        if tool is not None:
            raw = str(getattr(tool, "risk", "safe") or "safe").strip().lower()
            return "confirm" if raw == "confirm" else "safe"
        if name in BUILTIN_CONFIRM_TOOLS:
            return "confirm"
        return "safe"

    async def run(self, call: dict, stim, conversation=None):
        function = call.get("function") or {}
        name = str(function.get("name") or "")
        desktop = name.startswith(DESKTOP_TOOL_PREFIXES)

        def blocked(message):
            self.desktop.stop()
            return (desktop_policy.Receipt("denied", message), None, False)

        if desktop:
            if session_mode.is_chat():
                return blocked("当前是「对话」模式。电脑操作需要「工作任务」模式。")
            runtime = self._runtime_of.get(name)
            if (not self.desktop_available(stim) or getattr(runtime, "name", "") != "windows_mcp"
                    or not self._visible(name)):
                return blocked("桌面操作已关闭、已暂停或当前会话无权使用此工具。请勿重试。")
        # 对话模式的**执行闸门**（2026-11-21）：
        # `schemas()` 只是"不暴露"，模型仍然可能照着自己上下文里的旧工具名硬叫一嗓子，
        # 而 `_by_name` 里所有工具都在 —— 于是对话模式下她照样能调 win_look/win_status。
        # 用户实测：特意切到对话模式让她别动，她还是截了屏。
        if name and session_mode.is_chat():
            runtime = self._runtime_of.get(name)
            if runtime is not None and not getattr(runtime, "chat_safe", False):
                logger.info("对话模式，拒绝执行动手类工具 %s", name)
                return stamp_result(
                    name,
                    (
                        "现在是「对话」模式，这个工具不能用（不能看屏幕、点按、跑脚本）。"
                        "要动手请先让 master 把会话模式切成「工作任务」。",
                        None,
                        False,
                    ),
                )
        try:
            args = json.loads(function.get("arguments") or "{}")
        except (ValueError, TypeError):
            if desktop:
                return blocked("桌面工具参数无法解析。")
            args = {}
        if not isinstance(args, dict):
            if desktop:
                return blocked("桌面工具参数需要是对象。")
            args = {}
        if desktop:
            params = getattr(self._by_name[name], "parameters", {})
            if args.keys() - params.keys():
                return blocked("桌面工具收到不支持的参数。请检查观察范围和操作目标。")
            try:
                denial = await self.desktop.authorize(stim, name, args, high_risk=self.risk_of(name) == "confirm")
            except Exception:  # noqa: BLE001 - 权限检查异常时不得继续执行
                logger.warning("电脑操作授权失败", exc_info=True)
                return blocked("无法核验电脑操作权限。")
            if denial:
                self.desktop.stop()
                return denial, None, False
        elif name and self.risk_of(name) == "confirm" and self.confirm_tool is not None:
            session_key = str(getattr(stim, "session_key", "") or "")
            allowed, reason = await self.confirm_tool(name, args, session_key)
            if not allowed:
                logger.info("高危工具 %s 未获确认，已拦截", name)
                return stamp_result(
                    name,
                    (
                        reason
                        or f"用户拒绝执行高危工具 {name}，请尊重用户决定，不要继续尝试。",
                        None,
                        False,
                    ),
                )
        if name and self.on_tool is not None:
            try:
                self.on_tool(name)
            except Exception:  # noqa: BLE001 - 上报失败绝不能影响工具调用
                logger.warning("工具事件上报失败：%s", name, exc_info=True)
        tool = self._by_name.get(name)
        if tool is None:
            return stamp_result(name, await super().run(call, stim, conversation))
        if desktop:
            try:
                if not desktop_policy.can_dispatch():
                    return blocked("授权或目标已变化，本次未执行。")
                result = await tool.call(args)
            finally:
                desktop_policy.finish_dispatch()
            if isinstance(result, str) and result.startswith("扩展「windows_mcp」"):
                result = desktop_policy.Receipt("unknown", result)
            if isinstance(result, desktop_policy.Receipt):
                if result.status == "pending":
                    desktop_policy.set_observation(None)
                else:
                    self.desktop.stop()
        else:
            result = await tool.call(args)
        # 扩展工具可以返回 (说明, png, 要不要发给主人) 三元组（Phase 4 的 PC 截图）：
        # 内核本来就给 Android 截图写过「工具返回图片 → 自动交视觉模型看图」那条路，
        # 这里原样透传，`agent\` 一行都不用改。
        if isinstance(result, tuple) and len(result) == 3:
            return stamp_result(name, result)
        return stamp_result(name, (result, None, False))
