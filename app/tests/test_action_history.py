from __future__ import annotations

import time

from agent_core.session import Conversation

from tests.support_agent import AgentHarness


class TapLLM:
    """第一轮调工具，之后正常说话。"""

    def __init__(self) -> None:
        self.rounds: list[list] = []
        self.done = False

    async def chat(self, messages, **kwargs):
        self.rounds.append(list(messages))
        return "好了"

    async def chat_raw(self, messages, *, tools=None, **kwargs):
        self.rounds.append(list(messages))
        if not self.done:
            self.done = True
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "get_time", "arguments": "{}"},
                    }
                ],
            }
        return {"role": "assistant", "content": "现在三点多"}


# —— 会话层 ——


def test_conversation_records_actions():
    conv = Conversation(key="k")
    conv.add_action("open_app", "已执行：打开 tv.danmaku.bili")

    assert len(conv.actions) == 1
    note = conv.actions_note()
    assert "open_app" in note
    assert "别重复做" in note


def test_actions_survive_reload():
    conv = Conversation(key="k")
    conv.add_action("power_on_emulator", "开机完成，已经连上 adb")

    restored = Conversation.from_dict(conv.to_dict())

    assert len(restored.actions) == 1
    assert "开机完成" in restored.actions_note()


def test_stale_actions_are_not_injected():
    """半小时前的动作不能再当"刚才"讲给她听（2026-11-18 的模拟器念叨就是这么来的）。"""
    conv = Conversation(key="k")
    conv.add_action("power_on_emulator", "开机完成")
    conv.actions[-1]["at"] = time.time() - 3600

    assert conv.actions_note() == ""


def test_old_actions_without_time_are_dropped_on_reload():
    """老文件里的 actions 没有 at，按"很久以前"处理，别再喂给模型。"""
    conv = Conversation.from_dict(
        {
            "key": "k",
            "turns": [{"role": "user", "content": "hi"}],
            "actions": [{"tool": "power_on_emulator", "summary": "开机完成"}],
        }
    )

    assert conv.actions_note() == ""


def test_clear_also_clears_actions():
    conv = Conversation(key="k")
    conv.add_action("tap", "已执行：点击")
    conv.clear()

    assert conv.actions_note() == ""


def test_actions_note_keeps_only_last_three():
    conv = Conversation(key="k")
    for i in range(6):
        conv.add_action(f"tool{i}", f"结果{i}")

    note = conv.actions_note()

    assert "tool5" in note
    assert "tool2" not in note


# —— 调度层 ——


async def test_tool_call_is_written_into_history(make_settings):
    """她调过工具之后，下一轮能看见自己做过什么。"""
    llm = TapLLM()
    settings = make_settings(rate_limit_seconds=0, time_aware=False)
    harness = AgentHarness(settings, llm)

    await harness.send("现在几点")

    conv = harness.conversation()
    assert any(a["tool"] == "get_time" for a in conv.actions)

    # 下一轮的提示里应该带上「你最近做过」
    await harness.send("那我该干嘛")
    last = llm.rounds[-1]
    joined = " ".join(str(m.get("content")) for m in last)
    assert "你最近做过" in joined


async def test_auto_screenshot_is_recorded(make_settings):
    """系统代截的图也要记进历史，下一轮她才知道刚才截过。"""

    class Phone:
        async def screen_size(self):
            return (1080, 1920)

        async def screencap(self):
            from tests.test_tools import PNG

            return PNG

        async def dump_ui(self):
            from tests.test_tools import XML

            return XML

    class ChatLLM:
        def __init__(self):
            self.rounds = []

        async def chat(self, messages, **kwargs):
            self.rounds.append(list(messages))
            return "截好了"

        async def chat_raw(self, messages, *, tools=None, **kwargs):
            self.rounds.append(list(messages))
            return {"role": "assistant", "content": "截好了"}

    llm = ChatLLM()
    settings = make_settings(rate_limit_seconds=0, time_aware=False)
    harness = AgentHarness(settings, llm, phone=Phone())

    await harness.send("截个图我看看")
    conv = harness.conversation()
    assert any(a["tool"] == "send_screenshot" for a in conv.actions)

    await harness.send("刚才那张是啥")
    joined = " ".join(str(m.get("content")) for m in llm.rounds[-1])
    assert "你最近做过" in joined


async def test_no_action_note_when_nothing_happened(make_settings):
    llm = TapLLM()
    llm.done = True
    settings = make_settings(rate_limit_seconds=0, time_aware=False)
    harness = AgentHarness(settings, llm)

    await harness.send("你好")
    await harness.send("在吗")

    joined = " ".join(str(m.get("content")) for m in llm.rounds[-1])
    assert "你最近做过" not in joined
