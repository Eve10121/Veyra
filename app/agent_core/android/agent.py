"""「看屏幕 → 决定 → 动手 → 再看」的循环。

几个现实约束决定了这里的写法：
- 单台设备同一时刻只能干一件事，所以并发由上层（Operator）串行化；
- 模型偶尔胡说，动作校验失败时把原因回喂给下一轮，而不是整个任务崩掉；
- 同一个动作连点三次基本就是卡住了，直接收手，别把时间耗光；
- 每一步都慢（截图 + 模型 2~5 秒），所以必须有步数和总时长双保险。
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from ..config import Settings
from . import imageutil, uitree
from .actions import Action, ActionError, parse_action
from .adb import AdbClient, AdbError
from .executor import execute
from .vision import VisionClient, VisionError

logger = logging.getLogger("agent_core.agent")

SYSTEM_PROMPT = """你是一个安卓手机操作助手。你会看到当前屏幕的截图和控件清单，需要一步步完成任务。

规则：
1. 只输出一个 JSON 对象，不要解释、不要用 ``` 包裹。
2. 坐标必须在屏幕范围内，优先用控件清单里给出的 @(x,y)。
3. 找不到目标就滑动列表，或者返回上一页，不要原地重复点同一个位置。
4. 输入框要先点击聚焦，再输出 text 动作。
5. adb 原生输入不支持中文；需要中文时可以先把内容读出来再说，或者改用英文/拼音搜索。
6. 任务完成时输出 {"action":"done","message":"用一句话说明结果"}。
7. 只有标着「可点」的控件才值得点。标「不可点」的是标题、分组名或说明文字，点下去不会有任何反应；想看屏幕下面的内容就滑动，不要点标题。
8. 同一个位置连续两次没有反应，立刻换别的方式（滑动、返回、换坐标），不要第三次重复。

滑动技巧（很重要）：
- 起点放在列表中间的空白处，不要落在按钮或标题栏上；
- 纵向距离至少是屏幕高度的三分之一；
- duration 用 150~250 毫秒，太长会被系统当成“长按”而不是滑动；
- 滑完看不清变化就加大距离再试一次，不要连续用同样的参数。

可用动作：
{"action":"tap","x":120,"y":340}
{"action":"swipe","x1":540,"y1":1600,"x2":540,"y2":700,"duration":200}
{"action":"text","text":"要输入的内容"}
{"action":"key","key":"back|home|enter"}
{"action":"launch","package":"com.example.app"}
{"action":"wait","seconds":1.5}
{"action":"done","message":"……"}

每个动作都可以带 "think" 字段写一句你的判断，方便用户理解你在干什么。"""

MAX_HISTORY_LINES = 6


class AgentCancelled(RuntimeError):
    pass


@dataclass
class Step:
    index: int
    action: Action
    ok: bool
    note: str = ""
    screenshot: bytes = b""
    elapsed: float = 0.0


@dataclass
class AgentResult:
    ok: bool
    message: str
    steps: list[Step] = field(default_factory=list)
    elapsed: float = 0.0

    @property
    def step_count(self) -> int:
        return len(self.steps)


StepCallback = Callable[[Step], Awaitable[None]]


class AndroidAgent:
    def __init__(
        self,
        adb: AdbClient,
        vision: VisionClient,
        settings: Settings,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.adb = adb
        self.vision = vision
        self.settings = settings
        self._sleep = sleep
        self._clock = clock

    # —— 主循环 ——
    async def run(
        self,
        task: str,
        *,
        on_step: StepCallback | None = None,
        cancel: asyncio.Event | None = None,
    ) -> AgentResult:
        if not task.strip():
            return AgentResult(False, "任务描述是空的")

        started = self._clock()
        steps: list[Step] = []
        history: list[str] = []
        feedback = ""
        screen = await self.adb.screen_size()
        last_key: tuple | None = None
        repeats = 0
        last_png: bytes | None = None
        last_action: Action | None = None

        for index in range(1, max(1, self.settings.op_max_steps) + 1):
            if cancel is not None and cancel.is_set():
                return self._finish(False, "已停止。", steps, started)

            if self._clock() - started > self.settings.op_timeout:
                return self._finish(False, "花了太久还没做完，先停下了。", steps, started)

            step_started = self._clock()
            try:
                png = await self.adb.screencap()
            except AdbError as exc:
                return self._finish(False, f"截图失败：{exc}", steps, started)

            # 屏幕上一步没有任何变化 → 多半是点空了或者滑动没生效，提前提醒它
            if (
                not feedback
                and last_png is not None
                and png == last_png
                and last_action is not None
                and last_action.type in {"tap", "swipe"}
            ):
                feedback = (
                    f"上一次动作（{last_action.describe()}）执行后，屏幕完全没有任何变化。"
                    "多半是点空了、或者滑动没被系统识别。"
                    "请换个坐标，或者把滑动距离拉大、持续时间调到 150~250 毫秒再试。"
                )

            image, mime = imageutil.prepare(png, max_width=self.settings.vlm_image_width)
            views = await self._safe_ui()
            prompt = self._build_prompt(task, views, history, feedback, screen)

            try:
                raw = await self.vision.decide(system=SYSTEM_PROMPT, prompt=prompt, image=image, mime=mime)
            except VisionError as exc:
                return self._finish(False, f"视觉模型出错：{exc}", steps, started)

            try:
                action = parse_action(
                    raw,
                    screen=screen,
                    allow_packages=self.settings.op_allow_packages,
                    deny_packages=self.settings.op_deny_packages,
                )
            except ActionError as exc:
                logger.warning("模型给了非法动作：%s", exc)
                feedback = f"你上一次的输出有问题：{exc}\n请重新输出一个合法的 JSON 动作。"
                history.append(f"（无效输出）{exc}")
                continue

            if action.type == "done":
                result = AgentResult(
                    ok=True,
                    message=action.message or "完成了",
                    steps=steps,
                    elapsed=self._clock() - started,
                )
                if on_step is not None:
                    await on_step(
                        Step(index=index, action=action, ok=True, note=action.message, screenshot=png)
                    )
                return result

            try:
                await self._execute(action)
            except AdbError as exc:
                feedback = f"上一个动作执行失败：{exc}\n换个思路，或者先回到桌面重试。"
                history.append(f"（执行失败）{action.describe()}：{exc}")
                await self._sleep(self.settings.op_settle_seconds)
                continue

            note = action.think or action.describe()
            history.append(f"{index}. {action.describe()}" + (f"（{action.think}）" if action.think else ""))
            del history[: max(0, len(history) - MAX_HISTORY_LINES)]
            feedback = ""
            last_png = png
            last_action = action

            step = Step(
                index=index,
                action=action,
                ok=True,
                note=note,
                screenshot=png,
                elapsed=self._clock() - step_started,
            )
            steps.append(step)
            if on_step is not None:
                await on_step(step)

            key = (action.type, action.x, action.y, action.text)
            repeats = repeats + 1 if key == last_key else 1
            last_key = key
            if repeats >= 2:
                return self._finish(
                    False,
                    f"同一个位置（{action.describe()}）点了两次都没反应，先停下了。"
                    "那个位置多半是不可点的文字，或者界面已经卡住。",
                    steps,
                    started,
                )

            await self._sleep(self.settings.op_settle_seconds)

        return self._finish(
            False,
            f"已经做了 {self.settings.op_max_steps} 步还没完成，先停下了。可以让我继续。",
            steps,
            started,
        )

    # —— 执行 ——
    async def _execute(self, action: Action) -> None:
        await execute(self.adb, action, sleep=self._sleep)

    async def _safe_ui(self) -> list[uitree.UiView]:
        """控件树拿不到不算错，还有截图兜底。"""
        try:
            xml = await self.adb.dump_ui()
            return uitree.interactive(uitree.parse(xml))
        except (AdbError, ValueError) as exc:
            logger.debug("控件树不可用：%s", exc)
            return []

    # —— 提示词 ——
    def _build_prompt(
        self,
        task: str,
        views: list[uitree.UiView],
        history: list[str],
        feedback: str,
        screen: tuple[int, int],
    ) -> str:
        lines = [
            f"任务：{task}",
            "",
            f"屏幕尺寸：{screen[0]}x{screen[1]}",
            "",
            "当前可操作控件（[编号] 文字 坐标）：",
            uitree.format_for_prompt(views),
            "",
        ]
        if history:
            lines.append("最近的操作：")
            lines.extend(history[-MAX_HISTORY_LINES :])
            lines.append("")
        if feedback:
            lines.append(feedback)
            lines.append("")
        lines.append("现在输出下一步动作的 JSON：")
        return "\n".join(lines)

    def _finish(self, ok: bool, message: str, steps: list[Step], started: float) -> AgentResult:
        return AgentResult(ok=ok, message=message, steps=steps, elapsed=self._clock() - started)
