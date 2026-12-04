from __future__ import annotations

import asyncio

from agent_core.android.adb import AdbError
from agent_core.android.agent import AndroidAgent, Step

PNG = b"\x89PNG\r\n\x1a\n" + b"screen"
XML = """<hierarchy>
  <node text="搜索" resource-id="tv.danmaku.bili:id/search" class="android.widget.ImageView"
        bounds="[900,120][1040,200]" enabled="true" clickable="true" package="tv.danmaku.bili"/>
</hierarchy>"""


class StubAdb:
    def __init__(self, *, xml: str | None = XML, fail_tap_times: int = 0) -> None:
        self.taps: list[tuple[int, int]] = []
        self.swipes: list[tuple] = []
        self.texts: list[str] = []
        self.keys: list[str] = []
        self.launches: list[str] = []
        self._xml = xml
        self._fail_left = fail_tap_times

    async def screen_size(self):
        return (1080, 2400)

    async def screencap(self):
        return PNG

    async def dump_ui(self):
        if self._xml is None:
            raise AdbError("dump 失败")
        return self._xml

    async def tap(self, x, y):
        if self._fail_left > 0:
            self._fail_left -= 1
            raise AdbError("设备忙")
        self.taps.append((x, y))

    async def swipe(self, x1, y1, x2, y2, duration=300):
        self.swipes.append((x1, y1, x2, y2, duration))

    async def text(self, value):
        self.texts.append(value)

    async def key(self, code):
        self.keys.append(str(code))

    async def launch(self, package):
        self.launches.append(package)


class FakeVision:
    def __init__(self, *replies) -> None:
        self.replies = list(replies)
        self.prompts: list[str] = []

    async def decide(self, *, system, prompt, image, mime="image/jpeg", max_tokens=512):
        self.prompts.append(prompt)
        if not self.replies:
            return '{"action":"done","message":"没想法了"}'
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def build(make_settings, *replies, adb=None, **kwargs) -> tuple[AndroidAgent, StubAdb, FakeVision]:
    adb = adb or StubAdb()
    vision = FakeVision(*replies)
    settings = make_settings(**{"op_settle_seconds": 0, **kwargs})
    return AndroidAgent(adb, vision, settings), adb, vision


async def test_tap_then_done(make_settings):
    agent, adb, vision = build(
        make_settings,
        '{"action":"tap","x":970,"y":160}',
        '{"action":"done","message":"打开了搜索"}',
    )
    result = await agent.run("点开搜索")
    assert result.ok
    assert result.message == "打开了搜索"
    assert adb.taps == [(970, 160)]
    assert result.step_count == 1
    assert "点开搜索" in vision.prompts[0]


async def test_prompt_contains_ui_tree(make_settings):
    agent, _, vision = build(make_settings, '{"action":"done","message":"ok"}')
    await agent.run("看看屏幕")
    assert '"搜索"' in vision.prompts[0]
    assert "1080x2400" in vision.prompts[0]


async def test_invalid_json_is_fed_back(make_settings):
    agent, adb, vision = build(
        make_settings,
        "我想点一下搜索",
        '{"action":"tap","x":100,"y":200}',
        '{"action":"done","message":"好了"}',
    )
    result = await agent.run("点搜索")
    assert result.ok
    assert "有问题" in vision.prompts[1]
    assert adb.taps == [(100, 200)]


async def test_repeat_guard_stops(make_settings):
    tap = '{"action":"tap","x":10,"y":20}'
    agent, adb, _ = build(make_settings, tap, tap, tap, tap, op_max_steps=10)
    result = await agent.run("一直点")
    assert not result.ok
    assert "两次" in result.message
    assert len(adb.taps) == 2


async def test_max_steps(make_settings):
    agent, adb, _ = build(
        make_settings,
        '{"action":"tap","x":1,"y":1}',
        '{"action":"tap","x":2,"y":2}',
        '{"action":"tap","x":3,"y":3}',
        op_max_steps=2,
    )
    result = await agent.run("瞎点")
    assert not result.ok
    assert "2 步" in result.message
    assert len(adb.taps) == 2


async def test_cancel(make_settings):
    agent, _, _ = build(make_settings, '{"action":"tap","x":1,"y":1}')
    cancel = asyncio.Event()
    cancel.set()
    result = await agent.run("随便", cancel=cancel)
    assert not result.ok
    assert "已停止" in result.message


async def test_adb_error_recovers(make_settings):
    adb = StubAdb(fail_tap_times=1)
    agent, _, vision = build(
        make_settings,
        '{"action":"tap","x":10,"y":20}',
        '{"action":"done","message":"终于好了"}',
        adb=adb,
    )
    result = await agent.run("点一下")
    assert result.ok
    assert "执行失败" in vision.prompts[1]
    assert adb.taps == []  # 第一次失败，第二次直接 done 了


async def test_launch_action(make_settings):
    agent, adb, _ = build(
        make_settings,
        '{"action":"launch","package":"tv.danmaku.bili"}',
        '{"action":"done","message":"打开了"}',
    )
    result = await agent.run("打开B站")
    assert result.ok
    assert adb.launches == ["tv.danmaku.bili"]


async def test_ui_tree_failure_is_tolerated(make_settings):
    adb = StubAdb(xml=None)
    agent, _, vision = build(make_settings, '{"action":"done","message":"ok"}', adb=adb)
    result = await agent.run("看看")
    assert result.ok
    assert "没有解析到控件" in vision.prompts[0]


async def test_back_and_home(make_settings):
    agent, adb, _ = build(
        make_settings,
        '{"action":"back"}',
        '{"action":"home"}',
        '{"action":"done","message":"ok"}',
    )
    await agent.run("回去")
    assert adb.keys == ["back", "home"]


async def test_unchanged_screen_is_reported(make_settings):
    """屏幕没变时要主动提醒模型换个方式，避免原地打转。"""
    agent, adb, vision = build(
        make_settings,
        '{"action":"tap","x":1,"y":2}',
        '{"action":"done","message":"ok"}',
    )
    await agent.run("点一下")
    assert "没有任何变化" in vision.prompts[1]


async def test_on_step_callback(make_settings):
    seen: list[Step] = []

    async def on_step(step: Step) -> None:
        seen.append(step)

    agent, _, _ = build(
        make_settings,
        '{"action":"tap","x":5,"y":6}',
        '{"action":"done","message":"完成"}',
    )
    await agent.run("点", on_step=on_step)
    assert len(seen) == 2
    assert seen[0].action.type == "tap"
    assert seen[0].screenshot.startswith(b"\x89PNG")
    assert seen[-1].action.type == "done"


async def test_empty_task(make_settings):
    agent, _, _ = build(make_settings)
    result = await agent.run("   ")
    assert not result.ok


async def test_vision_error_aborts(make_settings):
    from agent_core.android.vision import VisionError

    agent, _, _ = build(make_settings, VisionError("模型挂了"))
    result = await agent.run("看看")
    assert not result.ok
    assert "视觉模型出错" in result.message


async def test_timeout(make_settings):
    class SlowVision(FakeVision):
        async def decide(self, **kwargs):
            return '{"action":"wait","seconds":0.1}'

    adb = StubAdb()
    settings = make_settings(op_settle_seconds=0, op_timeout=0.0, op_max_steps=5)
    agent = AndroidAgent(adb, SlowVision(), settings)
    result = await agent.run("等")
    assert not result.ok
    assert "太久" in result.message
