"""ADB 客户端：安卓设备的唯一操作入口。

为什么用 ADB 而不是纯视觉：
- `uiautomator dump` 能直接拿到控件树，比让模型看图猜坐标便宜、准确得多；
- `input tap` 是系统级注入，不受分辨率缩放影响；
- 直接可以拉起 App、返回、回桌面，不用模拟。
"""

from __future__ import annotations

import asyncio
import re
import subprocess
from typing import Awaitable, Callable, Sequence

Runner = Callable[[Sequence[str], float], Awaitable[tuple[int, bytes, bytes]]]

KEY_CODES = {
    "back": 4,
    "home": 3,
    "enter": 66,
    "menu": 82,
    "app_switch": 187,
    "power": 26,
    "volume_up": 24,
    "volume_down": 25,
}

_PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")
_SIZE_RE = re.compile(r"(?:Override|Physical) size:\s*(\d+)x(\d+)")
_OVERRIDE_RE = re.compile(r"Override size:\s*(\d+)x(\d+)")
_PHYSICAL_RE = re.compile(r"Physical size:\s*(\d+)x(\d+)")
_FOCUS_RE = re.compile(r"mCurrentFocus=.*?\s([A-Za-z0-9_.]+)/[A-Za-z0-9_.$]+")


class AdbError(RuntimeError):
    """adb 调用失败，message 可以直接给用户看。"""


async def default_runner(argv: Sequence[str], timeout: float) -> tuple[int, bytes, bytes]:
    """真正去 spawn adb。测试里会换成假的 runner。"""
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            # pythonw 里每调一次 adb 都会闪一个命令行黑框（轮询时一秒一个），
            # 桌面版看着像中毒。CREATE_NO_WINDOW 让它完全不出窗口。
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as exc:
        raise AdbError(
            f"找不到 adb：{argv[0]}。装一下 platform-tools，或在 .env 里把 ADB_PATH 指到 adb 的绝对路径"
        ) from exc
    except OSError as exc:
        raise AdbError(f"启动 adb 失败：{exc}") from exc

    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError as exc:
        process.kill()
        await process.wait()
        raise AdbError(f"adb 命令超时（{timeout:.0f}s）：{' '.join(argv[:4])}…") from exc
    return process.returncode or 0, out, err


class AdbClient:
    def __init__(
        self,
        adb_path: str = "adb",
        serial: str | None = None,
        *,
        timeout: float = 30.0,
        runner: Runner | None = None,
    ) -> None:
        self.adb_path = adb_path or "adb"
        self.serial = serial or None
        self.timeout = timeout
        self._runner: Runner = runner or default_runner
        self._size: tuple[int, int] | None = None

    # —— 基础 ——
    def command(self, *args: object) -> list[str]:
        argv = [self.adb_path]
        if self.serial:
            argv += ["-s", self.serial]
        argv += [str(arg) for arg in args]
        return argv

    async def _run(self, *args: object, timeout: float | None = None) -> bytes:
        argv = self.command(*args)
        code, out, err = await self._runner(argv, timeout or self.timeout)
        if code != 0:
            detail = err.decode("utf-8", "replace").strip()[:300]
            raise AdbError(f"adb 执行失败（exit={code}）：{detail or '无输出'}")
        return out

    async def shell(self, *args: object, timeout: float | None = None) -> str:
        raw = await self._run("shell", *args, timeout=timeout)
        return raw.decode("utf-8", "replace").strip()

    # —— 设备 ——
    async def devices(self) -> list[str]:
        text = (await self._run("devices")).decode("utf-8", "replace")
        result = []
        for line in text.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device":
                result.append(parts[0])
        return result

    async def ensure_device(self) -> str:
        """没有明确 serial 时，自动挑一台在线的设备。"""
        serials = await self.devices()
        if not serials:
            raise AdbError("没有检测到安卓设备。模拟器先启动，再执行 adb connect 127.0.0.1:16384")
        if self.serial and self.serial not in serials:
            raise AdbError(f"设备 {self.serial} 不在线，当前在线：{', '.join(serials)}")
        self.serial = self.serial or serials[0]
        return self.serial

    async def screen_size(self) -> tuple[int, int]:
        if self._size is not None:
            return self._size
        text = await self.shell("wm", "size")
        # 改过分辨率时 Override 才是实际生效的那个，必须优先
        match = _OVERRIDE_RE.search(text) or _PHYSICAL_RE.search(text)
        if not match:
            return 1080, 1920
        self._size = (int(match.group(1)), int(match.group(2)))
        return self._size

    async def current_package(self) -> str:
        text = await self.shell("dumpsys", "window")
        match = _FOCUS_RE.search(text)
        return match.group(1) if match else ""

    async def packages(self) -> list[str]:
        """设备上装了哪些应用（包名）。"""
        text = await self.shell("pm", "list", "packages", timeout=max(self.timeout, 30.0))
        names: list[str] = []
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("package:"):
                names.append(line[len("package:") :].strip())
        return names

    # —— 画面 ——
    async def screencap(self) -> bytes:
        data = await self._run("exec-out", "screencap", "-p", timeout=max(self.timeout, 60.0))
        if not data.startswith(b"\x89PNG"):
            raise AdbError("截图失败：返回的不是 PNG，可能是设备锁屏或 adb 没权限")
        return data

    async def dump_ui(self) -> str:
        """把控件树 dump 到文件再读回来，兼容性最好。"""
        await self.shell("uiautomator", "dump", "/sdcard/veyra_ui.xml", timeout=45.0)
        raw = await self._run("exec-out", "cat", "/sdcard/veyra_ui.xml", timeout=30.0)
        return raw.decode("utf-8", "replace")

    # —— 动作 ——
    async def tap(self, x: int, y: int) -> None:
        await self.shell("input", "tap", int(x), int(y))

    async def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300) -> None:
        await self.shell(
            "input", "swipe", int(x1), int(y1), int(x2), int(y2), max(50, int(duration_ms))
        )

    async def key(self, name_or_code: str | int) -> None:
        if isinstance(name_or_code, str):
            code = KEY_CODES.get(name_or_code.lower(), None)
            if code is None:
                if not name_or_code.isdigit():
                    raise AdbError(f"不认识的按键：{name_or_code}")
                code = int(name_or_code)
        else:
            code = int(name_or_code)
        await self.shell("input", "keyevent", code)

    async def text(self, value: str) -> None:
        """输入文本。注意：adb 原生不支持中文，中文需要装 ADBKeyBoard 输入法。"""
        if not value:
            return
        # adb input text 里空格要写成 %s
        escaped = value.replace(" ", "%s")
        await self.shell("input", "text", escaped)

    async def launch(self, package: str) -> None:
        if not _PACKAGE_RE.match(package):
            raise AdbError(f"包名不合法：{package}")
        await self.shell("monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1")

    async def aclose(self) -> None:
        return None
