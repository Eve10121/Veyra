r"""电脑操作兜底「补一句」（2026-11-27 补的回归测试）。

`_cua_nudge_plan` 判「她嘴上答应截图/动手，却没调 win_* 工具」时，
`enable_cua_nudge()` 装的补丁会**多带两轮**（她那句回答 + 一句催促）再让她重来。

2026-11-19（固化快照 a0bda2d）里那行写成了 `convo = list(convo) + [...]` ——
`convo` 在函数里被赋值就成了局部变量，`list(convo)` 读它时还没赋值，
于是**只要真的触发截图兜底就崩**：
`UnboundLocalError: cannot access local variable 'convo' where it is not associated with a value`
（2026-11-27 用户发「截图呢」时实机撞上）。这里钉住它必须用 `messages`。
"""

from __future__ import annotations

import agent_setup
from agent_core.engine import agent as agent_module
from services import session_mode, turn_guards


class _Tools:
    """`_has_desktop_tools` 只认 `_by_name` 里以 win_ 开头的键。"""

    _by_name = {"win_shot": object(), "win_look": object()}


class _Self:
    tools = _Tools()


class _Stim:
    def __init__(self, text: str, extra_note: str = "") -> None:
        self.text = text
        self.extra_note = extra_note


EVENT_TEXT = "（事件·明日方舟日常）日常跑完了……（截图已经发到聊天里了）"


def _install_fake_loop(reply: str):
    """把 Agent._tool_loop 换成假实现，返回 (记录用的 list, 还原函数)。"""
    seen: list[list[dict]] = []

    async def fake(self, stim, messages, image_blocks, **kwargs):
        seen.append(list(messages))
        return reply

    saved_loop = agent_module.Agent._tool_loop
    saved_flag = agent_setup._CUA_NUDGE_PATCHED
    agent_module.Agent._tool_loop = fake
    agent_setup._CUA_NUDGE_PATCHED = False

    def restore() -> None:
        agent_module.Agent._tool_loop = saved_loop
        agent_setup._CUA_NUDGE_PATCHED = saved_flag

    return seen, restore


def test_cua_nudge_plan_asks_for_shot_when_she_only_promised():
    needed, kind = agent_setup._cua_nudge_plan([], "截图呢", "截图我发你了")
    assert (needed, kind) == (True, "shot")


async def test_cua_nudge_retry_passes_messages_plus_two_turns():
    seen, restore = _install_fake_loop("（重试后的回复）")
    token = session_mode.set_current("work")
    try:
        agent_setup.enable_cua_nudge()
        patched = agent_module.Agent._tool_loop
        out = await patched(_Self(), _Stim("截图呢"), [{"role": "user", "content": "截图呢"}], [], actions=[])
    finally:
        session_mode.reset(token)
        restore()

    assert out == "（重试后的回复）"
    # 两次调用：先正常回一次（1 条），发现只是嘴上答应 → 补两句再要一次（3 条）
    assert [len(item) for item in seen] == [1, 3]
    passed = seen[-1]
    assert passed[1]["role"] == "assistant"
    assert passed[-1]["role"] == "user"


async def test_cua_nudge_is_skipped_in_chat_mode():
    """对话模式不催她动手：原样转发，不追加任何东西。"""
    seen, restore = _install_fake_loop("原文")
    token = session_mode.set_current("chat")
    try:
        agent_setup.enable_cua_nudge()
        patched = agent_module.Agent._tool_loop
        await patched(_Self(), _Stim("截图呢"), [{"role": "user", "content": "截图呢"}], [], actions=[])
    finally:
        session_mode.reset(token)
        restore()

    assert len(seen[-1]) == 1


async def test_event_broadcast_is_not_cua_view_only_and_skips_nudge():
    """扩展事件播报（含「截图」字样）不是主人要截图，不触发 CUA 补话重跑。"""
    assert turn_guards.cua_view_only(EVENT_TEXT) is False
    seen, restore = _install_fake_loop("日常跑完了，截图我也发你了")
    token = session_mode.set_current("work")
    try:
        agent_setup.enable_cua_nudge()
        patched = agent_module.Agent._tool_loop
        out = await patched(
            _Self(),
            _Stim(EVENT_TEXT),
            [{"role": "user", "content": EVENT_TEXT}],
            [],
            actions=[],
        )
    finally:
        session_mode.reset(token)
        restore()

    assert out == "日常跑完了，截图我也发你了"
    assert len(seen) == 1, "事件播报不应被补话后二次重跑"
    assert "你只是答应了，还没真的截" not in str(seen[-1])


async def test_auto_shot_extra_note_skips_cua_nudge():
    """渠道已自动附带截图提示时，不再催她截图。"""
    seen, restore = _install_fake_loop("截图已经随这条消息发给你了")
    token = session_mode.set_current("work")
    note = (
        "（系统提示：这条消息已经自动附带 1 张任务截图，会随你的回复一起发给主人。"
        "你不需要调用截图工具，直接告诉主人结果并说明截图已附上即可，"
        "不要说自己没有截图工具或无法截屏。）"
    )
    try:
        agent_setup.enable_cua_nudge()
        patched = agent_module.Agent._tool_loop
        await patched(
            _Self(),
            _Stim("截图呢", extra_note=note),
            [{"role": "user", "content": "截图呢"}],
            [],
            actions=[],
        )
    finally:
        session_mode.reset(token)
        restore()

    assert len(seen) == 1, "自动附带截图提示时不应补话重跑"
    assert "你只是答应了，还没真的截" not in str(seen[-1])
