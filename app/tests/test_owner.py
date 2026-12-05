from __future__ import annotations

from agent_core.engine.persona import Persona
from agent_core.engine.tools import Capabilities
from agent_core.session import SessionStore

from tests.support_agent import AgentHarness, FakeLLM, make_stimulus


def build(make_settings, *, phone=None, emulator=None, **overrides):
    overrides.setdefault("time_aware", False)
    settings = make_settings(rate_limit_seconds=0, **overrides)
    llm = FakeLLM("我是示例助手喵")
    harness = AgentHarness(
        settings, llm, sessions=SessionStore(), phone=phone, emulator=emulator
    )
    return harness, llm


async def test_owner_message_is_prefixed(make_settings):
    harness, llm = build(make_settings, owner_qqs=("10001",), owner_name="饲养员")

    await harness.send("在干嘛", session_key="private:10001")

    assert llm.seen[0][-1]["content"] == "【饲养员】在干嘛"


async def test_other_user_is_not_marked(make_settings):
    harness, llm = build(make_settings, owner_qqs=("10001",))

    await harness.send("在干嘛", session_key="private:20002")

    assert llm.seen[0][-1]["content"] == "在干嘛"


async def test_group_owner_gets_keeper_mark(make_settings):
    harness, llm = build(make_settings, owner_qqs=("10001",))

    await harness.send("在干嘛", session_key="group:90001", is_group=True, is_owner=True)

    assert llm.seen[0][-1]["content"].startswith("【饲养员】")


async def test_group_others_are_marked_as_guests(make_settings):
    harness, llm = build(make_settings, owner_qqs=("10001",))

    await harness.send(
        "在干嘛", session_key="group:90001", is_group=True, is_owner=False, user_name="路人"
    )

    content = llm.seen[0][-1]["content"]
    assert "【群友·" in content
    assert "饲养员" not in content


async def test_address_block_names_the_user_explicitly(make_settings):
    harness, llm = build(
        make_settings, owner_qqs=("1000000001",), owner_name="大喵", owner_title="master"
    )

    await harness.send("在吗", session_key="private:1000000001")

    system = llm.seen[0][0]["content"]
    assert "【关于对方】" in system
    assert "「大喵」" in system
    assert "「master」" in system
    assert "你的主人是谁" not in system, "QQ 时代的主人段已经删了"


async def test_owner_mark_uses_name_not_title(make_settings):
    harness, llm = build(
        make_settings, owner_qqs=("1000000001",), owner_name="大喵", owner_title="master"
    )

    await harness.send("在吗", session_key="private:1000000001")

    assert llm.seen[0][-1]["content"].startswith("【大喵】")


async def test_address_block_is_in_system_prompt(make_settings):
    harness, llm = build(make_settings, owner_qqs=("10001",), owner_name="饲养员")

    await harness.send("在干嘛", session_key="private:10001")

    system = llm.seen[0][0]["content"]
    assert "【关于对方】" in system
    assert "「饲养员」" in system
    assert "「master」" in system
    assert "群友" not in system


async def test_no_owner_configured_means_no_block(make_settings):
    harness, llm = build(make_settings)

    await harness.send("在干嘛", session_key="private:10001")

    assert "主人" not in llm.seen[0][0]["content"]


def test_desktop_address_block_uses_owner_name_and_title(make_settings):
    """桌面模式没有 QQ 主人标记，也要把「你的名字 / 她叫你」写进提示词。"""
    settings = make_settings(owner_qqs=(), owner_name="饲养员", owner_title="master")
    system = Persona(settings).system_prompt(Capabilities())

    assert "【关于对方】" in system
    assert "「饲养员」" in system
    assert "「master」" in system
    assert "主人" not in system, "桌面模式不该搬 QQ 主人那套"


def test_qq_settings_do_not_add_a_second_block(make_settings):
    settings = make_settings(owner_qqs=("10001",), owner_name="饲养员", owner_title="master")
    system = Persona(settings).system_prompt(Capabilities())

    assert system.count("【关于对方】") == 1
    assert "【关于饲养员】" not in system, "QQ 主人段已经删了，不该再出现"


def test_device_tools_blocked_for_non_owner(make_settings):
    emulator = type("_Emu", (), {"can_power_on": True})()
    harness, _ = build(
        make_settings,
        phone=object(),
        emulator=emulator,
        owner_qqs=("10001",),
        owner_only_tools=True,
        screen_tool=True,
    )
    stim = make_stimulus("打开设置", session_key="private:20002", is_owner=False)

    assert harness.tools.screen_tools(stim) == []


def test_device_tools_allowed_for_owner(make_settings):
    emulator = type("_Emu", (), {"can_power_on": True})()
    harness, _ = build(
        make_settings,
        phone=object(),
        emulator=emulator,
        owner_qqs=("10001",),
        owner_only_tools=True,
        screen_tool=True,
    )
    stim = make_stimulus("打开设置", session_key="private:10001", is_owner=True)

    assert harness.tools.screen_tools(stim)
