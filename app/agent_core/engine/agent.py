"""Agent：一轮对话的编排。

阶段式搬迁：这一版仍然把「工具循环 / 系统提示 / 自动执行 / 摘要」借给
dispatcher 做，Agent 只接手一轮对话的骨架（取历史 → 拼 content → 调模型 →
记录 → 产出 Reply）。后续步骤会把这些能力逐个搬进 agent 包。
"""

from __future__ import annotations

import logging
import time

from agent_core.images import sniff_mime, text_with_images, to_block
from agent_core.llm import LLMError, reset_stream_sink, set_stream_sink
from agent_core.text_utils import strip_markdown
from agent_core.tools import all_calls

from . import context as ctx
from .context import (
    ACTION_HINTS,
    POWER_WORDS,
    SEARCH_HINTS,
    THINK_WORDS,
    Channel,
    Reply,
    Stimulus,
    TurnContext,
)
from .persona import Persona
from .pre_actions import PreActions
from .memory import Memory
from .tool_breaker import ToolCircuitBreaker
from .tools import ToolRegistry

logger = logging.getLogger("veyra.agent")


def _norm_vision_base(url: str) -> str:
    value = str(url or "").strip().lower().rstrip("/")
    if value.endswith("/chat/completions"):
        value = value[: -len("/chat/completions")].rstrip("/")
    return value


def _vision_is_main_model(settings) -> bool:
    """主模型与视觉模型是否实际指向同一服务商的同一模型。"""
    same_provider = (not settings.has_separate_vision) or (
        _norm_vision_base(settings.vision_base_url)
        == _norm_vision_base(settings.base_url)
    )
    same_model = (
        str(settings.vision_model or "").strip()
        == str(settings.model or "").strip()
    )
    return same_provider and same_model


def desktop_vision_model(settings, vision_client=None) -> str:
    """桌面观察能实际使用的模型。独立视觉服务未就绪时禁止改投主服务。"""
    if not settings.vision_enabled or not settings.vision_model:
        return ""
    if _vision_is_main_model(settings):
        return settings.model
    if not settings.vision_describe or (settings.has_separate_vision and vision_client is None):
        return ""
    return getattr(vision_client, "model", None) or settings.vision_model


class Agent:
    """一轮对话。渠道把 Stimulus 递进来，Agent 把 Reply 递出去。"""

    def __init__(
        self,
        settings,
        llm,
        *,
        vision_llm=None,
        decision_llm=None,
        tools: ToolRegistry | None = None,
        persona: Persona | None = None,
        pre_actions: PreActions | None = None,
        bili_browser=None,
        memory: Memory | None = None,
    ) -> None:
        self.settings = settings
        self.llm = llm
        self.vision_llm = vision_llm
        self.decision_llm = decision_llm
        self.tools = tools or ToolRegistry(settings)
        self.persona = persona or Persona(settings)
        self.memory = memory or Memory(settings, llm)
        self.pre = pre_actions or PreActions(
            settings,
            self.tools,
            phone=self.tools.phone,
            emulator=self.tools.emulator,
            search=self.tools.search,
        )
        self.bili_browser = bili_browser

    async def turn(
        self, stim: Stimulus, channel: Channel, conversation
    ) -> Reply:
        settings = self.settings
        text = stim.text
        tc = TurnContext(stim=stim, conversation=conversation, text=text)

        # 1. 看图：先把图片转成 block，必要时让视觉模型转述一遍
        image_blocks = list(stim.images)
        if image_blocks and not _vision_is_main_model(self.settings):
            tc.image_note = await self.describe_images(image_blocks, text)
            if tc.image_note is not None:
                image_blocks = []
        tc.image_blocks = image_blocks

        # 2. 拼这一轮的 user content
        content = ctx.with_time(text, settings)
        extra_note = str(getattr(stim, "extra_note", "") or "").strip()
        if extra_note:
            content = f"{content}\n{extra_note}"
        # 这一轮做过的事（自动执行 + 工具调用），只活在这一次 turn 里
        actions: list[tuple[str, str]] = []
        auto_note = ""
        auto_png: bytes | None = None
        # 系统/扩展事件播报不是主人下的指令：事件摘要里的「截图」「打开」等词
        # 不能误触发自动开机/开应用/截图/搜索。
        if not str(text or "").lstrip().startswith("（事件·"):
            auto_note = await self.pre.auto_power(stim, text, conversation, actions)
            if not auto_note:
                # 先看是不是「打开某个应用」，它比截图优先
                auto_note, auto_png = await self.pre.auto_app(
                    stim, text, conversation, actions, channel
                )
            if not auto_note:
                auto_note, auto_png = await self.pre.auto_screen(
                    stim, text, conversation, actions, channel
                )
            if not auto_note:
                auto_note = await self.pre.auto_search(stim, text, conversation, actions)
        if auto_note:
            content = f"{auto_note}\n{content}"
        reply_note = ctx.reply_context(self.bili_browser, stim.reply_id or "")
        if reply_note:
            content = f"{reply_note}\n{content}"
        if self.bili_browser is not None:
            try:
                self.bili_browser.record_feedback(text, stim.reply_id or "")
            except Exception:  # noqa: BLE001 - 记偏好失败不影响聊天
                logger.debug("记录视频偏好失败", exc_info=True)
        actions_note = conversation.actions_note()
        if actions_note:
            content = f"{content}\n{actions_note}"
        # 注入钩子（2026-12-01）：资料本下线后，这里由 app 侧的 memory_recall
        # 在运行期替换成「翻到的旧账 + 长期档案」。
        try:
            recall_note = conversation.recall_note(text)
        except Exception:  # noqa: BLE001 - 注入失败绝不影响聊天
            recall_note = ""
        if recall_note:
            content = f"{content}\n{recall_note}"
        if tc.image_note:
            image_block = f"（对方发来一张图片：{tc.image_note}）"
            if text.strip():
                image_block += (
                    "\n（以上是图片内容的转述，请结合对方的提问直接、准确作答；"
                    "涉及文字、数值或界面细节时严格以转述为准，不要编造）"
                )
            else:
                image_block += (
                    "\n（画面你已经看到了，不用复述图里有什么，"
                    "就像平时聊天那样接一句：可以是你的反应、联想，或者问对方一句）"
                )
            # 前置到已有 content，保留时间、记忆召回、动作记录与 extra_note
            content = f"{image_block}\n{content}"
        tc.content = content
        tc.auto_note = auto_note
        tc.auto_png = auto_png

        # 3. 历史 + 这一轮
        messages = conversation.build_messages(
            self.persona.system_prompt(self.tools.capabilities()),
            max_turns=settings.max_history_turns,
            char_budget=settings.history_char_budget,
            # 宿主已经 add_user 过这句（echo_pending），历史里要剔掉，本轮只追加一次
            drop_last_user=bool(getattr(conversation, "echo_pending", False)),
        )
        messages.append(
            {
                "role": "user",
                "content": text_with_images(content, image_blocks),
            }
        )
        if auto_png is not None:
            # 把刚发出去的截图也给模型看一眼，不然它不知道画面上有什么
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": "（这张就是你刚发出去的截图，画面如上。"
                            "用一句话说画面里有什么，不要再承诺去截图）",
                        },
                        to_block(
                            auto_png,
                            sniff_mime(auto_png) or "image/png",
                            settings.vision_detail,
                        ),
                    ],
                }
            )

        # 这一轮的路由决策：优先用 Jev 决策小模型，未开启或调用失败时自动回退关键词规则
        kw_think = any(word in text for word in THINK_WORDS)
        kw_search = any(word in text for word in SEARCH_HINTS)
        kw_power = any(word in text for word in POWER_WORDS)
        kw_action = any(word in text for word in ACTION_HINTS)

        decision = None
        if self.decision_llm is not None and not auto_note and text.strip():
            try:
                decision = await self.decision_llm.decide_turn(text)
            except Exception:  # noqa: BLE001 - 决策异常绝不影响主对话
                logger.warning("Jev 决策调用异常，回退关键词规则", exc_info=True)
                decision = None

        if decision is not None:
            tc.decision = decision
            wants_think = bool(decision.needs_thinking)
            wants_search = bool(decision.wants_search)
            wants_power = bool(decision.wants_power)
            wants_action = bool(decision.wants_action)
        else:
            wants_think = kw_think
            wants_search = kw_search
            wants_power = kw_power
            wants_action = kw_action

        # 这一条要不要开思考：会话里 /think on 过，或者决策/关键词判定需要深度思考
        effort: str | None = None
        if settings.thinking != "enabled":
            if stim.think or wants_think:
                effort = "enabled"
        tc.effort = effort

        # 4. 让模型说话（工具循环）
        started = time.monotonic()
        if auto_note:
            # 系统已经替她做完了，这一轮只让她说一句话，别再催她调工具
            reply_text = await self.llm.chat(messages, thinking=effort)
        else:
            reply_text = await self._tool_loop(
                stim,
                messages,
                image_blocks,
                wants_search=wants_search,
                wants_power=wants_power,
                wants_action=wants_action,
                effort=effort,
                channel=channel,
                conversation=conversation,
                actions=actions,
            )
        elapsed = time.monotonic() - started

        # 5. 收尾：去 markdown
        if settings.strip_markdown:
            reply_text = strip_markdown(reply_text)

        # 6. 记进会话（失败和不进历史的路径由调用方拦截）
        recorded = list(actions)
        conversation.add_user(text)
        conversation.add_assistant(reply_text or "（无正文）")
        for tool_name, summary in recorded:
            conversation.add_action(tool_name, summary)

        reply = Reply(
            text=reply_text,
            actions=recorded,
            elapsed=elapsed,
        )
        tc.actions = reply.actions
        return reply

    # —— 看图（原 dispatcher._describe_images） ——
    async def describe_images(self, blocks: list[dict], text: str) -> str | None:
        """先让模型"看图说话"，拿到一段客观描述，再回到正常对话流程。

        主模型与视觉模型实际指向同一服务商且同一模型时，直接把原图随完整上下文
        发给主模型，不再做二手转述；只有视觉模型与主模型不同且开启转述时才走这里。

        返回 None 表示没走这条链路（直接保留原图，或关闭了描述）。
        """
        settings = self.settings
        if _vision_is_main_model(settings):
            return None
        if not settings.vision_describe:
            return None

        question = str(text or "").strip()
        if question:
            prompt = (
                "请把图片内容如实转述出来，供另一个人参考。\n"
                f"对方的问题/指令：{question[:500]}\n"
                "请紧扣对方的问题重点观察，并完整提取相关细节，不要笼统概括成三句话：\n"
                "- 如果是界面截图：逐项说明界面元素、按钮/开关状态、数值、报错信息，"
                "以及关键内容的布局位置；\n"
                "- 如果图里有文字（题目、截图、文档、聊天记录、表格）："
                "逐字完整抄下来，保留换行、题号、选项、公式符号，不要概括，不要省略，"
                "不要改写，不要解题；\n"
                "- 如果是多张图片：分别说明每张图的要点以及图片之间的差异；\n"
                "只转述客观内容，不评价，不加语气词。"
            )
        else:
            prompt = (
                "请把这张图片的内容如实转述出来，供另一个人参考。\n"
                "如果图里有文字（题目、截图、文档、聊天记录、表格）：\n"
                "- 逐字完整抄下来，保留换行、题号、选项、公式符号\n"
                "- 不要概括，不要省略，不要改写，不要解题\n"
                "如果是人物/场景/表情包：\n"
                "- 简明说清画面细节（人物、动作、场景、表情等）\n"
                "只转述，不评价，不加语气词。"
            )

        client = self.vision_llm or self.llm
        model = None if self.vision_llm is not None else self.settings.vision_model
        messages = [
            {"role": "user", "content": [{"type": "text", "text": prompt}, *blocks]}
        ]
        stream_token = set_stream_sink(None)
        try:
            described = await client.chat(messages, model=model, max_tokens=2048)
        except LLMError as exc:
            logger.warning("图片描述失败：%s", exc)
            return "图片没看清"
        finally:
            reset_stream_sink(stream_token)
        cleaned = (described or "").strip()[:4000]
        return cleaned or "图片没看清"

    def _report_tool_blocked(self, name: str, message: str) -> None:
        """熔断拦截时记录一条错误过程步骤（优先宿主钩子，其次 narration 兜底）。"""
        hook = getattr(self, "on_tool_blocked", None)
        if hook is None:
            hook = getattr(getattr(self, "tools", None), "on_tool_blocked", None)
        if callable(hook):
            try:
                hook(str(name or "工具"), str(message or ""))
                return
            except Exception:  # noqa: BLE001 - 钩子失败继续走 narration
                logger.debug("熔断过程钩子失败", exc_info=True)
        try:
            from services import narration

            narration.note(str(message or ""))
        except Exception:  # noqa: BLE001 - 记录步骤失败绝不影响熔断本身
            logger.debug("熔断过程记录失败", exc_info=True)

    # —— 工具循环（原 dispatcher._ask） ——
    async def _tool_loop(
        self,
        stim: Stimulus,
        messages,
        image_blocks,
        *,
        wants_search: bool = False,
        wants_power: bool = False,
        wants_action: bool = False,
        effort: str | None = None,
        channel: Channel,
        conversation,
        actions: list[tuple[str, str]],
    ) -> str:
        settings = self.settings
        client = (
            self.vision_llm
            if (image_blocks and self.vision_llm is not None)
            else self.llm
        )
        model = settings.vision_model if (image_blocks and client is self.llm) else None
        # 视觉模型只负责看图，不给它工具：它多半不支持 function calling
        tools = self.tools.schemas(stim) if client is self.llm else []

        # 没有工具就用最普通的一次调用
        if not tools:
            return await client.chat(
                messages,
                model=model,
                thinking=effort,
                max_tokens=settings.think_max_tokens if effort == "enabled" else None,
            )

        convo = list(messages)
        last_text = ""
        shots = 0
        desktop_sent = 0
        clicks_sent = 0
        nudged = False
        acted = False

        def _tool_failed(note):
            try:
                from services.chat_bridge import step_failed

                return bool(step_failed(note))
            except Exception:  # noqa: BLE001 - 脱离宿主时用内置判据兜底
                from .tool_breaker import _default_failed

                return bool(_default_failed(note))

        breaker = ToolCircuitBreaker(is_failure=_tool_failed)
        for _ in range(max(1, settings.tool_rounds)):
            message = await client.chat_raw(
                convo,
                model=model,
                tools=tools,
                thinking=effort,
                max_tokens=settings.think_max_tokens if effort == "enabled" else None,
            )
            last_text = str(message.get("content") or "").strip()
            calls = all_calls(message)
            if not calls:
                # 对方明说要搜 / 说开机关机，她却不调工具——推她一把
                # 只在她一次都没动手时催，别在动完之后再催
                if not acted and not nudged and wants_search and self.tools.search is not None:
                    nudged = True
                    convo.append({"role": "assistant", "content": last_text})
                    convo.append(
                        {
                            "role": "user",
                            "content": "（对方明确让你搜一下，先调用 web_search，别凭记忆回答）",
                        }
                    )
                    continue
                if (
                    not acted
                    and not nudged
                    and wants_power
                    and self.tools.emulator is not None
                    and settings.emulator_tool
                ):
                    nudged = True
                    convo.append({"role": "assistant", "content": last_text})
                    convo.append(
                        {
                            "role": "user",
                            "content": (
                                "（你刚才只是在描述打算做什么，还没有真的动手。"
                                "现在就调用 power_on_emulator 或 power_off_emulator，"
                                "不要只回一句「我先试着开一下」）"
                            ),
                        }
                    )
                    continue
                if (
                    not acted
                    and not nudged
                    and wants_action
                    and self.tools.phone is not None
                    and settings.action_tool
                ):
                    nudged = True
                    convo.append({"role": "assistant", "content": last_text})
                    convo.append(
                        {
                            "role": "user",
                            "content": (
                                "（对方在让你操作手机，但你还一次工具都没调用。"
                                "现在调用对应的工具：打开应用用 open_app（参数填中文名也行），"
                                "点击用 tap，滑动用 swipe，返回用 press_key，看画面用 look_at_screen。"
                                "不要只回一句「我点开」）"
                            ),
                        }
                    )
                    continue
                if last_text:
                    return last_text
                break

            assistant_turn: dict = {"role": "assistant", "content": last_text}
            assistant_turn["tool_calls"] = calls
            convo.append(assistant_turn)
            tool_images = []

            for call in calls:
                blocked_note = breaker.check(call)
                if blocked_note:
                    blocked_name = str((call.get("function") or {}).get("name") or "工具")
                    self._report_tool_blocked(blocked_name, blocked_note)
                    note, png, want_send = blocked_note, None, False
                else:
                    try:
                        note, png, want_send = await self.tools.run(call, stim, conversation)
                    except Exception as exc:  # noqa: BLE001 - 抛异常也算连续失败
                        breaker.record(call, f"出错：{exc}")
                        raise
                    breaker.record(call, note)
                acted = True
                name = str((call.get("function") or {}).get("name") or "工具")
                actions.append(
                    (
                        name,
                        note.replace("\n", " ").strip()[:60],
                    )
                )
                # 让权或结果不明时直接使用宿主回执。不要继续同批操作或让模型猜测执行结果。
                if name.startswith("win_"):
                    if getattr(note, "terminal_reply", ""):
                        if not desktop_sent:
                            return note.terminal_reply
                        # 后续步骤被拦截不能抹掉之前的回执。只报告已知的发送次数，
                        # 不把工具原文、输入内容或未经核实的命中结果带进答复。
                        sent = (f"{clicks_sent} 次点击请求" if clicks_sent == desktop_sent
                                else f"{desktop_sent} 次桌面操作请求（含 {clicks_sent} 次点击）")
                        later = getattr(note, "followup_reply", "") or f"接下来的一步遇到问题。{note.terminal_reply}"
                        return f"本轮已发出 {sent}。{later}\n请先核对已发出的操作，避免重复执行。"
                    if getattr(note, "status", "") == "pending":
                        desktop_sent += 1
                        clicks_sent += int(name == "win_click")
                        note = (f"{note}\n本轮累计已发出 {desktop_sent} 次桌面操作请求，含 {clicks_sent} 次点击请求。"
                                "核对结果时请区分已发出的操作和后续步骤。若只要求点一次，看到下一个目标也不要继续点。")
                if want_send and png is not None:
                    if shots < settings.screen_shots_max:
                        await channel.send_image(png, max_width=900)
                        shots += 1
                        note += "（已发给对方）"
                    else:
                        note += "（截图发送已达上限，这次没发出去）"

                if png is not None and name != "win_shot":
                    block = to_block(png, sniff_mime(png) or "image/png", settings.vision_detail)
                    if name == "win_look" and not desktop_vision_model(settings, self.vision_llm):
                        note = "桌面视觉不可用，未发送图片。请在原范围内改用控件文本。"
                    elif name == "win_look" and not _vision_is_main_model(settings):
                        description = await self.describe_images(
                            [block], f"这是电脑桌面观察。若能识别目标，请给出图内像素坐标。"
                            f"用户要求：{stim.text[:240]}\n{note}"
                        )
                        note += "\n视觉模型转述：" + (description or "未能识别，请勿猜测坐标。")
                    else:
                        caption = f"电脑桌面观察。{note}" if name == "win_look" else "（这是当前手机屏幕的截图）"
                        tool_images.append({"role": "user", "content": [{"type": "text", "text": caption}, block]})
                convo.append(
                    {"role": "tool", "tool_call_id": call.get("id"), "content": note}
                )
            # 同批所有 tool 消息都返回后再追加图片，避免拆散 tool_calls 与回执。
            convo.extend(tool_images)

        # 轮数用完还没收尾，就再要一次纯文本结论
        try:
            return await client.chat(convo, model=model, thinking=effort)
        except LLMError:
            return last_text or "我弄到一半，你可以再让我继续。"
