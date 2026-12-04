from __future__ import annotations

from agent_core.android.adb import AdbClient, AdbError
from tests.support import raises

PNG = b"\x89PNG\r\n\x1a\n" + b"fake-image-data"


class FakeRunner:
    """按命令前缀返回预设结果，并记录所有调用。"""

    def __init__(self, handlers: dict[str, tuple[int, bytes]]) -> None:
        self.handlers = handlers
        self.calls: list[list[str]] = []

    async def __call__(self, argv, timeout):
        self.calls.append(list(argv))
        key = " ".join(argv[1:])
        for prefix, result in self.handlers.items():
            if key.startswith(prefix):
                return result[0], result[1], b""
        return 0, b"", b""

    def last(self) -> list[str]:
        return self.calls[-1]


async def test_devices_parsing():
    runner = FakeRunner(
        {
            "devices": (
                0,
                b"List of devices attached\n127.0.0.1:16384\tdevice\nemulator-5554\toffline\n",
            )
        }
    )
    adb = AdbClient(runner=runner)
    assert await adb.devices() == ["127.0.0.1:16384"]


async def test_ensure_device_picks_first():
    runner = FakeRunner({"devices": (0, b"List of devices attached\nabc\tdevice\n")})
    adb = AdbClient(runner=runner)
    assert await adb.ensure_device() == "abc"
    assert adb.serial == "abc"


async def test_ensure_device_without_device():
    adb = AdbClient(runner=FakeRunner({"devices": (0, b"List of devices attached\n")}))
    with raises(AdbError) as info:
        await adb.ensure_device()
    assert "没有检测到安卓设备" in str(info.value)


async def test_serial_is_passed_through():
    runner = FakeRunner({})
    adb = AdbClient(serial="emulator-5554", runner=runner)
    await adb.shell("echo", "hi")
    assert runner.last() == ["adb", "-s", "emulator-5554", "shell", "echo", "hi"]


async def test_screen_size_parsed_and_cached():
    runner = FakeRunner({"shell wm size": (0, b"Physical size: 1080x2400\n")})
    adb = AdbClient(runner=runner)
    assert await adb.screen_size() == (1080, 2400)
    await adb.screen_size()
    assert len([c for c in runner.calls if "wm" in c]) == 1


async def test_screen_size_override():
    runner = FakeRunner({"shell wm size": (0, b"Physical size: 1080x2400\nOverride size: 720x1600\n")})
    assert await AdbClient(runner=runner).screen_size() == (720, 1600)


async def test_screencap_returns_png():
    runner = FakeRunner({"exec-out screencap -p": (0, PNG)})
    assert await AdbClient(runner=runner).screencap() == PNG


async def test_screencap_rejects_garbage():
    runner = FakeRunner({"exec-out screencap -p": (0, b"error: no display")})
    with raises(AdbError) as info:
        await AdbClient(runner=runner).screencap()
    assert "截图失败" in str(info.value)


async def test_tap_and_swipe():
    runner = FakeRunner({})
    adb = AdbClient(runner=runner)
    await adb.tap(120, 340)
    assert runner.last() == ["adb", "shell", "input", "tap", "120", "340"]
    await adb.swipe(540, 1600, 540, 700, 250)
    assert runner.last() == ["adb", "shell", "input", "swipe", "540", "1600", "540", "700", "250"]


async def test_key_by_name_and_code():
    runner = FakeRunner({})
    adb = AdbClient(runner=runner)
    await adb.key("back")
    assert runner.last() == ["adb", "shell", "input", "keyevent", "4"]
    await adb.key(66)
    assert runner.last()[-1] == "66"


async def test_key_unknown_name():
    with raises(AdbError):
        await AdbClient(runner=FakeRunner({})).key("nope")


async def test_text_escapes_spaces():
    runner = FakeRunner({})
    await AdbClient(runner=runner).text("hello world")
    assert runner.last()[-1] == "hello%sworld"


async def test_launch_validates_package():
    runner = FakeRunner({})
    adb = AdbClient(runner=runner)
    await adb.launch("tv.danmaku.bili")
    assert "monkey" in runner.last()
    with raises(AdbError):
        await adb.launch("not a package")


async def test_shell_failure_raises():
    runner = FakeRunner({"shell boom": (1, b"")})
    with raises(AdbError) as info:
        await AdbClient(runner=runner).shell("boom")
    assert "exit=1" in str(info.value)


async def test_dump_ui_reads_file():
    runner = FakeRunner(
        {
            "shell uiautomator dump": (0, b"UI hierchary dumped to: /sdcard/veyra_ui.xml"),
            "exec-out cat /sdcard/veyra_ui.xml": (0, b"<hierarchy/>"),
        }
    )
    assert await AdbClient(runner=runner).dump_ui() == "<hierarchy/>"


async def test_current_package():
    output = b"  mCurrentFocus=Window{1a2b u0 tv.danmaku.bili/tv.danmaku.bili.MainActivityV2}"
    runner = FakeRunner({"shell dumpsys window": (0, output)})
    assert await AdbClient(runner=runner).current_package() == "tv.danmaku.bili"
