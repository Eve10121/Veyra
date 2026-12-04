"""工具注册表：有哪些工具、按谁能看见下发、以及每个工具怎么执行。

原先这些逻辑散在 dispatcher 的 ``_screen_tools`` / ``_memory_tools`` /
``_skill_schemas`` / ``_tools`` / ``_run_tool`` 里，入参是 QQ 事件。
现在统一改成 ``Stimulus``，这一层不再 import ``onebot``。

权限判断用的都是 Stimulus 上的 ``is_owner`` / ``is_group``；
技能（skills/）仍旧拿 ``ctx.dispatcher``，这是它对外文档里写明的接口。
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass

from agent_core import appnames, recall, skill
from agent_core.android import uitree
from agent_core.android.actions import ActionError, parse_action
from agent_core.android.adb import AdbError
from agent_core.android.executor import execute
from agent_core.bilibili import BiliError, digest
from agent_core.recall import archive_path
from agent_core.tools import (
    ACTION_TOOLS,
    FETCH_PAGE,
    MEMORY_TOOLS,
    SCREEN_TOOLS,
    WATCH_VIDEO,
    WEB_SEARCH,
)
from agent_core.websearch import SearchError, format_page, format_results

from .context import Stimulus, time_text

logger = logging.getLogger("veyra.agent.tools")


@dataclass(frozen=True)
class Capabilities:
    """这一轮手上有什么能力。人设层据此决定拼哪几段提示。"""

    has_phone: bool = False
    has_emulator: bool = False
    has_search: bool = False
    multi_message: bool = False
    time_tool: bool = False
    vision_enabled: bool = False
    owner_qqs: tuple[str, ...] = ()


class ToolRegistry:
    def __init__(
        self,
        settings,
        *,
        phone=None,
        emulator=None,
        search=None,
        bili=None,
        host=None,
    ) -> None:
        self.settings = settings
        self.phone = phone
        self.emulator = emulator
        self.search = search
        self.bili = bili
        # 技能要 ctx.dispatcher；那是插件 API，暂时还指向 dispatcher。
        self.host = host

    # —— 能力 ——
    def capabilities(self) -> Capabilities:
        settings = self.settings
        return Capabilities(
            has_phone=self.phone is not None,
            has_emulator=self.emulator is not None,
            has_search=bool(settings.search_tool) and self.search is not None,
            multi_message=bool(settings.multi_message),
            time_tool=bool(settings.time_tool),
            vision_enabled=bool(settings.vision_enabled),
            owner_qqs=tuple(settings.owner_qqs or ()),
        )

    # —— 下发哪些工具 ——
    def screen_tools(self, stim: Stimulus) -> list[dict]:
        settings = self.settings
        if self.phone is None or not settings.screen_tool:
            return []
        # 只有主人能指挥设备
        if settings.owner_only_tools and settings.owner_qqs and not stim.is_owner:
            return []
        # 群里默认不给，截图可能拍到隐私
        if stim.is_group and not settings.screen_tool_group:
            return []
        actions_ok = settings.action_tool and not (
            stim.is_group and not settings.action_tool_group
        )
        tools = list(ACTION_TOOLS if actions_ok else SCREEN_TOOLS)
        emulator_ok = (
            settings.emulator_tool
            and self.emulator is not None
            and self.emulator.can_power_on
        )
        if not emulator_ok:
            tools = [
                t for t in tools if not str(t["function"]["name"]).startswith("power_")
            ]
        return tools

    def memory_tools(self, stim: Stimulus) -> list[dict]:
        settings = self.settings
        tools: list[dict] = []
        if settings.memory_recall:
            tools.extend(MEMORY_TOOLS)
        tools.extend(self.skill_schemas(stim))
        if settings.video_tool:
            tools.append(WATCH_VIDEO)
        if settings.search_tool and self.search is not None:
            tools.append(WEB_SEARCH)
            tools.append(FETCH_PAGE)
        return tools

    def skill_schemas(self, stim: Stimulus) -> list[dict]:
        """skills/ 目录里注册的工具，按需下发。"""
        settings = self.settings
        mine = settings.owner_qqs
        out: list[dict] = []
        for spec in skill.all_specs():
            if not spec.enabled(settings):
                continue
            if spec.owner_only and mine and not stim.is_owner:
                continue
            if stim.is_group and not spec.group:
                continue
            out.append(spec.schema())
        return out

    def schemas(self, stim: Stimulus) -> list[dict]:
        return self.screen_tools(stim) + self.memory_tools(stim)

    # —— 执行一个工具调用 ——
    async def run(
        self,
        call: dict,
        stim: Stimulus,
        conversation=None,
    ) -> tuple[str, bytes | None, bool]:
        """执行一个工具调用，返回 (给模型看的结果, 截图, 是否要发给对方)。"""
        settings = self.settings
        function = call.get("function") or {}
        name = str(function.get("name") or "")
        try:
            args = json.loads(function.get("arguments") or "{}")
        except ValueError:
            args = {}
        if not isinstance(args, dict):
            args = {}

        if name == "search_memory":
            return (self.search_memory(stim, str(args.get("query") or "")), None, False)

        spec = skill.get(name)
        if spec is not None:
            if spec.owner_only and settings.owner_qqs and not stim.is_owner:
                return ("只有主人能用这个。", None, False)
            if stim.is_group and not spec.group:
                return ("这个只能在私聊里用。", None, False)
            ctx = skill.ToolContext(
                dispatcher=self.host, event=stim.raw, settings=settings
            )
            try:
                result = await spec.handler(ctx, **args)
            except Exception as exc:  # noqa: BLE001 - 技能出错不能影响聊天
                logger.warning("技能 %s 执行失败：%s", name, exc, exc_info=True)
                return (f"执行出错：{exc}", None, False)
            if isinstance(result, tuple):
                note = str(result[0]) if result else ""
                png = result[1] if len(result) > 1 else None
                send = bool(result[2]) if len(result) > 2 else False
                return (note, png, send)
            return (str(result), None, False)

        if name == "get_time":
            return (f"现在是 {time_text()}", None, False)

        if name == "watch_video":
            return (await self.watch_video(str(args.get("url") or "")), None, False)

        if name == "web_search":
            return (await self.web_search(str(args.get("query") or ""), conversation), None, False)

        if name == "fetch_page":
            return (await self.fetch_page(str(args.get("url") or "")), None, False)

        # 电源控制不需要已有设备连接，它本身就是去把设备拉起来
        if name in {"power_on_emulator", "power_off_emulator"}:
            if self.emulator is None or not self.emulator.can_power_on:
                return ("没有配置 adb，连不上手机", None, False)
            note = (
                await self.emulator.power_on()
                if name == "power_on_emulator"
                else await self.emulator.power_off()
            )
            return (note, None, False)

        phone = self.phone
        if phone is None:
            return ("手机上没连上设备", None, False)

        if name in {"look_at_screen", "send_screenshot"}:
            try:
                png = await phone.screencap()
            except AdbError as exc:
                # 常见情况：模拟器开着但 adb 掉线了。先重连一次再试。
                logger.info("截屏失败（%s），尝试重连 adb", exc)
                retried = await self.retry_after_reconnect(phone)
                if retried is None:
                    return (f"截屏失败：{exc}", None, False)
                png = retried
            views = await self.screen_views(phone)
            try:
                width, height = await phone.screen_size()
            except AdbError:
                width, height = 1080, 1920
            listing = uitree.format_for_prompt(views)
            note = f"截图已获取。屏幕 {width}x{height}。当前控件：\n{listing}"
            return (note, png, name == "send_screenshot")

        payload: dict = {"action": name, **args}
        if name == "open_app":
            package = await self.resolve_package(phone, str(args.get("package") or ""))
            if not package:
                return (
                    f"没找到「{args.get('package') or ''}」对应的应用，"
                    "可以先用 look_at_screen 看看桌面上有什么",
                    None,
                    False,
                )
            payload = {"action": "launch", "package": package}
        elif name == "press_key":
            key = str(args.get("key") or "")
            payload = {"action": key} if key in {"home", "back"} else {"action": "key", "key": key}

        try:
            screen = await phone.screen_size()
            action = parse_action(
                json.dumps(payload),
                screen=screen,
                allow_packages=settings.op_allow_packages,
                deny_packages=settings.op_deny_packages,
            )
            await execute(phone, action)
        except (ActionError, AdbError) as exc:
            logger.info("工具执行失败：%s", exc)
            return (f"执行失败：{exc}", None, False)

        # 动作做完立刻截一张，让她看得见结果——不给画面她就会开始编
        png: bytes | None = None
        try:
            await asyncio.sleep(settings.op_settle_seconds)
            png = await phone.screencap()
        except AdbError as exc:
            logger.debug("动作后截图失败：%s", exc)

        if png is None:
            return (
                f"已执行：{action.describe()}。没截到图，请调用 look_at_screen 确认结果。",
                None,
                False,
            )
        return (
            f"已执行：{action.describe()}。（下面是执行后的实际画面，"
            "对比一下就知道有没有成功；没变化就说没成功，不要猜）",
            png,
            False,
        )

    # —— 各个工具的实现 ——
    def search_memory(self, stim: Stimulus, query: str) -> str:
        try:
            path = archive_path(self.settings.session_dir, stim.session_key)
            results = recall.search(path, query, limit=6)
        except OSError:
            logger.warning("翻旧账失败", exc_info=True)
            return "翻旧记录时出错了。"
        logger.info("翻旧账「%s」命中 %d 条", query, len(results))
        return recall.format_results(results)

    async def fetch_page(self, url: str) -> str:
        if self.search is None:
            return "联网工具没接上。"
        if not url.strip().lower().startswith(("http://", "https://")):
            return "这不是一个网页地址。"
        try:
            page = await self.search.fetch(url)
        except SearchError as exc:
            logger.info("抓网页失败：%s", exc)
            return f"没抓成：{exc}"
        logger.info("抓了网页 %s（%d 字）", url[:60], len(page.get("content") or ""))
        return format_page(page.get("title") or "", page.get("content") or "")

    async def web_search(self, query: str, conversation=None) -> str:
        if self.search is None:
            return "联网搜索没接上。"
        if not query.strip():
            return "没给搜索词。"
        try:
            results = await self.search.search(query)
        except SearchError as exc:
            logger.info("搜索失败：%s", exc)
            return f"没搜成：{exc}"
        logger.info("搜了「%s」，命中 %d 条", query, len(results))
        return format_results(results, limit=self.settings.search_count)

    async def watch_video(self, url: str) -> str:
        if self.bili is None:
            return "现在看不了视频。"
        if not url.strip():
            return "没给链接。"
        try:
            video = await self.bili.fetch(url)
        except BiliError as exc:
            logger.info("看视频失败：%s", exc)
            return f"没看成：{exc}"
        logger.info("看了视频 %s《%s》", video.bvid, video.title[:30])
        return digest(video)

    async def retry_after_reconnect(self, phone) -> bytes | None:
        """adb 掉线时重连一次，再截一次图。成功返回图片，失败返回 None。"""
        if self.emulator is None:
            return None
        try:
            await self.emulator.adb_connect()
            await asyncio.sleep(1.0)
            return await phone.screencap()
        except (AdbError, OSError) as exc:
            logger.info("重连后仍然截不了图：%s", exc)
            return None

    async def resolve_package(self, phone, name: str) -> str:
        """把「哔哩哔哩」这种名字翻译成包名。"""
        text = (name or "").strip()
        if not text:
            return ""
        if "." in text:  # 已经是包名
            return text
        mapped = appnames.lookup(text)
        if mapped:
            return mapped
        try:
            packages = await phone.packages()
        except (AdbError, AttributeError):
            return ""
        return appnames.guess_from_packages(text, packages)

    @staticmethod
    async def screen_views(phone) -> list:
        try:
            xml = await phone.dump_ui()
            return uitree.interactive(uitree.parse(xml))
        except (AdbError, ValueError):
            return []
