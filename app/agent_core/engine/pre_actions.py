"""自动执行：开关机 / 打开应用 / 截图 / 搜索。

这四个的顺序不能变：开关机 → 打开应用 → 截图 → 搜索。
而且它们都发生在**模型调用之前**：系统先替她把事做了，再把结果告诉她，
这一轮只让她说一句话（单次 ``chat``），不能再进工具循环——否则同一件事
会被做两遍。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re

from agent_core.android.adb import AdbError
from agent_core.websearch import SearchError, format_results
from .context import SEARCH_HINTS, Stimulus

logger = logging.getLogger("veyra.agent.pre_actions")


class PreActions:
    def __init__(self, settings, tools, *, phone=None, emulator=None, search=None) -> None:
        self.settings = settings
        self.tools = tools
        self.phone = phone
        self.emulator = emulator
        self.search = search

    # —— 纯函数 ——
    # 明确的开关机说法：命中就直接执行，不问模型
    POWER_ON_PHRASES = (
        "开机",
        "打开手机",
        "打开模拟器",
        "把手机打开",
        "把模拟器打开",
        "启动手机",
        "启动模拟器",
        "手机打开",
    )
    POWER_OFF_PHRASES = (
        "关机",
        "关掉手机",
        "关掉模拟器",
        "把手机关了",
        "把模拟器关了",
        "关闭手机",
        "关闭模拟器",
        "手机关了",
    )

    # 明确的截图要求（「截图」「再截一张」「截屏」「看看屏幕」都算）
    SCREENSHOT_RE = re.compile(
        r"截.{0,4}(图|屏|一张|张)|看看屏幕|看一下屏幕|屏幕截|来个图|来一张"
    )

    # 「打开 XX」这类：直接开应用，顺手截一张
    APP_RE = re.compile(r"(?:打开|点开|点进去|点进|启动|进入|进到|进去)\s*([^\s，,。；;、！!？?]{1,12})")

    def power_action(self, text: str) -> str:
        """只在「像命令」的时候返回动作：话要短，而且关键词出现在开头。"""
        value = (text or "").strip()
        if not value or len(value) > 16:
            return ""
        head = value[:8]
        if any(word in head for word in self.POWER_OFF_PHRASES):
            return "power_off_emulator"
        if any(word in head for word in self.POWER_ON_PHRASES):
            return "power_on_emulator"
        return ""

    def search_query(self, text: str) -> str:
        """从「你查一下江苏盐城的天气」里抠出真正的搜索词。"""
        value = (text or "").strip()
        for word in sorted(SEARCH_HINTS, key=len, reverse=True):
            value = value.replace(word, " ")
        for word in (
            "帮我",
            "帮忙",
            "麻烦",
            "你给我",
            "给我",
            "请你",
            "帮我查",
            "你能",
            "你能不能",
            "能不能",
            "可以",
            "一下",
            "吧",
            "呢",
            "呗",
        ):
            value = value.replace(word, " ")
        value = " ".join(value.split())
        # 开头的「你」「您」是称呼，不是关键词
        while value[:1] in {"你", "您", "请"}:
            value = value[1:].lstrip()
        return value.strip("，。！？、,.!? ")

    # —— 自动执行 ——
    async def auto_power(
        self, stim: Stimulus, text: str, conversation, actions: list[tuple[str, str]]
    ) -> str:
        """明确的开关机指令直接执行，避免她只回一句「好的我开」。"""
        if self.emulator is None or not self.settings.emulator_tool:
            return ""
        action = self.power_action(text)
        if not action:
            return ""
        try:
            note, _, _ = await self.tools.run(
                {"function": {"name": action, "arguments": "{}"}}, stim, conversation
            )
        except Exception as exc:  # noqa: BLE001 - 自动执行失败也不能让消息挂了
            logger.warning("自动执行 %s 失败：%s", action, exc)
            return ""
        logger.info("自动执行 %s：%s", action, note)
        actions.append((action, str(note).replace("\n", " ")[:60]))
        return f"（系统已经替你执行了，结果：{note}）"

    async def auto_app(
        self, stim: Stimulus, text: str, conversation, actions: list[tuple[str, str]], channel
    ) -> tuple[str, bytes | None]:
        """对方说「打开/点开 某应用」时，直接打开并截图，不等模型决定。"""
        if self.phone is None or not self.settings.action_tool:
            return "", None
        value = (text or "").strip()
        match = self.APP_RE.search(value)
        if not match:
            return "", None

        name = match.group(1)
        for tail in ("然后", "再", "之后", "顺便", "看看", "一下"):
            name = name.split(tail)[0]
        name = name.strip()
        if not name:
            return "", None

        package = await self.tools.resolve_package(self.phone, name)
        if not package:
            return "", None

        try:
            note, png, _ = await self.tools.run(
                {
                    "function": {
                        "name": "open_app",
                        "arguments": json.dumps({"package": package}),
                    }
                },
                stim,
                conversation,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("自动打开应用失败：%s", exc)
            return "", None

        if "没找到" in note or "执行失败" in note:
            return "", None

        # 应用刚打开时往往还是白屏，多等一会儿再截，避免发一张空白图
        await asyncio.sleep(max(2.5, self.settings.op_settle_seconds))
        try:
            png = await self.phone.screencap()
        except AdbError as exc:
            logger.info("打开应用后截图失败：%s", exc)
            png = None

        if png is not None:
            await channel.send_image(png, max_width=900)
        logger.info("自动打开应用：%s -> %s", name, package)
        actions.append(("open_app", f"打开了「{name}」并截图"))
        return (
            f"（系统已经打开了「{name}」，截图也发给他了，"
            "不要再承诺去打开或截图。直接说画面里有什么。）\n" + note[:300],
            png,
        )

    async def auto_screen(
        self, stim: Stimulus, text: str, conversation, actions: list[tuple[str, str]], channel
    ) -> tuple[str, bytes | None]:
        """对方要截图时，先查 adb 再截，三种结果分开说清楚。

        1. adb 没有在线设备 → 告诉她「手机没连上」，让她照实说
        2. adb 通着但截图失败（重连一次仍失败）→ 告诉她「连上了但截不到」
        3. 截到了 → 直接把图发给对方，并让她描述画面
        """
        if self.phone is None or not self.settings.screen_tool:
            return "", None
        value = (text or "").strip()
        if not value or not self.SCREENSHOT_RE.search(value):
            return "", None
        # 「多发几张」这种要连发的，交给她自己走工具循环，别抢
        if any(word in value for word in ("多发", "几张", "多张")):
            return "", None

        # ① 先看 adb 有没有在线设备
        online = True
        if self.emulator is not None:
            try:
                online = await self.emulator.device_online()
            except Exception:  # noqa: BLE001
                online = False
        if not online:
            logger.info("自动截图跳过：adb 里没有在线设备")
            return (
                "（手机没连上：adb 里没有在线设备，可能模拟器没开。"
                "别假装截到了，如实告诉对方「手机好像没开／没连上」，"
                "让他先打开 MuMu 或者让你开机。）",
                None,
            )

        # ② 截图，失败就重连一次再试
        png: bytes | None = None
        last_error = ""
        for attempt in range(2):
            try:
                png = await self.phone.screencap()
                break
            except (AdbError, OSError) as exc:
                last_error = str(exc)
                logger.info("截图失败（第 %d 次）：%s", attempt + 1, exc)
                if attempt == 0 and self.emulator is not None:
                    await self.emulator.adb_connect()
                    await asyncio.sleep(1.0)

        if png is None:
            return (
                "（adb 是通的，但截图取不到画面："
                f"{last_error[:80]}。如实告诉对方「连上了但截不到图」，别编画面内容。）",
                None,
            )

        # ③ 截到了就发
        show_it = any(
            word in value
            for word in ("截图", "截个图", "截屏", "发张图", "屏幕截", "发我", "给我看", "截一张")
        ) or "再截" in value
        if show_it:
            await channel.send_image(png, max_width=900)
        views = await self.tools.screen_views(self.phone)
        logger.info("自动截图完成（%s，%d 字节）", "已发送" if show_it else "只看", len(png))
        actions.append(
            (
                "send_screenshot" if show_it else "look_at_screen",
                "截了一张图" + ("并发给对方" if show_it else "（只看）"),
            )
        )
        note = "（截图已经发出去了，不要再承诺去截图。直接说画面里有什么。）"
        labels = [view.node.text for view in views[:8] if getattr(view.node, "text", "")]
        if labels:
            note += "\n当前可点控件：" + "、".join(labels)
        return note, png

    async def auto_search(
        self, stim: Stimulus, text: str, conversation, actions: list[tuple[str, str]]
    ) -> str:
        """对方明确让搜时，系统直接搜好塞给她，不等模型决定调不调工具。"""
        if self.search is None or not self.settings.search_tool:
            return ""
        value = (text or "").strip()
        if not any(word in value for word in SEARCH_HINTS):
            return ""
        query = self.search_query(value)
        if len(query) < 2:
            return ""
        try:
            results = await self.search.search(query)
        except SearchError as exc:
            logger.info("自动搜索失败：%s", exc)
            return (
                f"（系统替你搜了「{query}」，但没搜成：{exc}。"
                "如实告诉对方搜不到，别凭记忆编。）"
            )
        actions.append(("web_search", f"搜了「{query}」，命中 {len(results)} 条"))
        titles = "、".join(str(item.get("title") or "")[:24] for item in results[:3])
        logger.info("自动搜索「%s」命中 %d 条：%s", query, len(results), titles or "（无标题）")
        if not results:
            return f"（系统替你搜了「{query}」，一条都没搜到。如实说没搜到就行。）"
        return (
            "（系统已经替你搜好了，结果在下面。直接基于这些回答，"
            "不要再调用 web_search。）\n"
            + format_results(results, limit=self.settings.search_count)
        )
