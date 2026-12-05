"""桌面端单用户：QQ 时代的「主人 / 群友」标记必须关掉（2026-11-29）。

背景：`.env` 里的 `OWNER_QQ` 还留着，界面把「称呼」清成空串之后，系统提示里出现
「的 QQ 号是…，你平时管他叫「」」「我的主人是呀」，每条用户消息还被加上 `【】` 前缀。
现在只有一个用户、没有群，这套标记整个不需要。

`bootstrap.drop_owner_marker()` 就是那处开关；这里钉住它的效果。
"""

from __future__ import annotations

from agent_core.config import Settings

from bootstrap import drop_owner_marker


def test_owner_marker_is_dropped_from_settings():
    settings = Settings(api_key="test-key", owner_qqs=("1000000001",), owner_name="", owner_title="")

    cleaned = drop_owner_marker(settings)

    assert cleaned.owner_qqs == ()
    assert cleaned.is_owner("1000000001") is False
    # 没配过的照原样返回（同一个对象就够，不必重建）
    assert drop_owner_marker(cleaned) is cleaned


def test_prompt_and_user_prefix_have_no_owner_mark():
    """清空 owner_qqs 之后，旧的【关于…】段和 `【名字】` 前缀都不该再出现。"""
    from agent_core.engine.context import Stimulus, annotate
    from agent_core.engine.persona import Persona
    from agent_core.engine.tools import Capabilities

    settings = drop_owner_marker(
        Settings(api_key="test-key", owner_qqs=("1000000001",), owner_name="大喵", owner_title="master")
    )
    prompt = Persona(settings).system_prompt(Capabilities())
    assert "【关于大喵】" not in prompt
    assert "群友" not in prompt

    stim = Stimulus(
        session_key="web:main",
        text="你好",
        images=[],
        is_owner=True,
        user_name="你",
        channel="web",
    )
    assert annotate("你好", stim, settings) == "你好"
