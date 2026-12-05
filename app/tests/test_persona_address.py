r"""桌面端称呼：【关于对方】要带上 owner_name / owner_title。"""

from __future__ import annotations

from agent_core.engine.persona import Persona
from agent_core.engine.tools import Capabilities


def test_address_block_uses_owner_name_and_title(make_settings):
    settings = make_settings(owner_name="饲养员", owner_title="master")
    text = Persona(settings).address_block()

    assert "【关于对方】" in text
    assert "「饲养员」" in text
    assert "「master」" in text
    assert "群友" not in text


def test_address_block_is_empty_without_name_or_title(make_settings):
    settings = make_settings(owner_name="", owner_title="")
    assert Persona(settings).address_block() == ""


def test_system_prompt_has_one_address_block(make_settings):
    settings = make_settings(owner_name="大喵", owner_title="老板")
    system = Persona(settings).system_prompt(Capabilities())

    assert system.count("【关于对方】") == 1
    assert "「大喵」" in system
    assert "「老板」" in system
    assert "你的主人是谁" not in system
