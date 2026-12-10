"""模拟器电源控制：开机、关机、查状态。

MuMu 自带的 MuMuManager 支持：
    MuMuManager.exe info -v 0                     查状态（JSON）
    MuMuManager.exe control -v 0 launch           开机
    MuMuManager.exe control -v 0 shutdown         关机
    MuMuManager.exe control -v 0 restart          重启
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import time
from typing import Awaitable, Callable, Sequence

from ..config import Settings

logger = logging.getLogger("agent_core.emulator")

Runner = Callable[[Sequence[str], float], Awaitable[tuple[int, bytes, bytes]]]


def _startfile(path: str) -> None:
    """Windows 上双击式的启动：不等待、不阻塞。"""
    if hasattr(os, "startfile"):
        os.startfile(path)  # type: ignore[attr-defined]
    else:  # pragma: no cover - 非 Windows 用不上
        import subprocess

        subprocess.Popen([path])


def _errcode(text: str) -> int | None:
    """MuMu 的 CLI 有个坑：退出码 0，但 JSON 里 errcode 非 0。

    典型就是主程序没跑时 `control launch` 回
    `{"errcode": -503, "errmsg": "mainnx connect failed"}`。
    只看退出码会把这种失败当成功。
    """
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if isinstance(data, dict) and "errcode" in data:
        try:
            return int(data["errcode"])
        except (TypeError, ValueError):
            return None
    return None


def _format_diag(code: int, text: str) -> str:
    """提取可读的错误诊断（优先 JSON 里的 errcode / errmsg）。"""
    raw = (text or "").strip()
    if raw:
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if isinstance(data, dict) and ("errcode" in data or "errmsg" in data):
            parts = []
            if "errcode" in data:
                parts.append(f"errcode={data['errcode']}")
            if data.get("errmsg"):
                parts.append(f"errmsg={data['errmsg']}")
            if parts:
                return ", ".join(parts)
        return f"code={code}, {raw[:160]}"
    return f"code={code}, 未知错误"


def _is_unknown_subcommand(text: str) -> bool:
    """判断是否为旧版 MuMuManager 不识别 control 子命令的报错。"""
    low = (text or "").lower()
    return any(
        tok in low
        for tok in (
            "unknown command",
            "unknown subcommand",
            "unrecognized",
            "invalid command",
            "invalid option",
            "usage:",
            "未知命令",
            "未知子命令",
        )
    )


def _is_non_retryable_launch_error(code: int, text: str) -> bool:
    """判断 control launch 报错是否属于非连接类的确定性错误（不必继续等）。"""
    raw = (text or "").strip()
    if raw.startswith("找不到 ") or raw.startswith("启动 "):
        return True
    if _is_unknown_subcommand(raw):
        return True
    low = raw.lower()
    # 连接类 / 主程序启动中：需要重试
    if _errcode(raw) == -503 or any(
        tok in low for tok in ("connect", "mainnx", "ipc", "timeout", "busy", "starting", "pipe", "refused")
    ):
        return False
    # 明确的非连接类错误（实例不存在 / 参数错误 / 权限不足等）
    return any(
        tok in low for tok in ("no such", "not exist", "not found", "invalid index", "permission", "不存在")
    )


async def default_runner(argv: Sequence[str], timeout: float) -> tuple[int, bytes, bytes]:
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            # 同上：MuMuManager 也是控制台程序，不屏蔽就会一直闪黑框
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as exc:
        raise RuntimeError(f"找不到 {argv[0]}") from exc
    except OSError as exc:
        raise RuntimeError(f"启动 {argv[0]} 失败：{exc}") from exc
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        return 1, b"", b"timeout"
    return process.returncode or 0, out, err


class EmulatorController:
    def __init__(
        self,
        settings: Settings,
        *,
        runner: Runner | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        launch: Callable[[str], None] | None = None,
    ) -> None:
        self.settings = settings
        self._runner = runner or default_runner
        self._sleep = sleep
        self._clock = clock
        self._launch = launch or _startfile

    @property
    def can_power_on(self) -> bool:
        """开机只需要 adb；模拟器本体由人自己打开。"""
        return bool(self.settings.adb_path)

    @property
    def available(self) -> bool:
        """只检查有没有配置路径；路径不存在会在真正调用时给出可读的报错。"""
        return bool(self.settings.mumu_manager)

    async def _run(self, args: Sequence[str], timeout: float = 60.0) -> tuple[int, str]:
        try:
            code, out, err = await self._runner(list(args), timeout)
        except RuntimeError as exc:
            return 1, str(exc)
        text = out.decode("utf-8", "replace").strip()
        if code != 0 and not text:
            text = err.decode("utf-8", "replace").strip()
        return code, text

    def _base(self) -> list[str]:
        return [self.settings.mumu_manager, "control", "-v", str(self.settings.mumu_instance)]

    # —— 状态 ——
    async def info(self) -> dict | None:
        code, text = await self._run(
            [self.settings.mumu_manager, "info", "-v", str(self.settings.mumu_instance)], 30.0
        )
        if code != 0 or not text:
            return None
        try:
            return json.loads(text)
        except ValueError:
            logger.debug("解析 MuMu 状态失败：%s", text[:200])
            return None

    async def is_running(self) -> bool:
        data = await self.info()
        if not isinstance(data, dict):
            return False
        return bool(data.get("is_android_started"))

    # —— 开机：按配置选一种方式 ——
    async def power_on(self, wait_seconds: float | None = None) -> str:
        mode = (getattr(self.settings, "emulator_boot_mode", "") or "manager").strip().lower()
        if mode == "adb":
            return await self._boot_adb(60.0 if wait_seconds is None else wait_seconds)
        if mode == "nxmain":
            return await self._boot_nxmain(150.0 if wait_seconds is None else wait_seconds)
        return await self._boot_manager(150.0 if wait_seconds is None else wait_seconds)

    async def _boot_manager(self, wait_seconds: float) -> str:
        """MuMuManager control -v 0 launch 真正把虚拟机拉起来。

        MuMu 的「主程序」（后台服务）没在跑时，`control launch` 会直接回
        `mainnx connect failed`（errcode -503）。先补 `main launch`（失败且有
        `mumu_exe` 时兜底拉主程序），再最多重试 5 次（每次间隔 3 秒）；若遇旧版
        MuMu 12 不支持 `control` 或持续失败，回退尝试 `api -v <idx> launch_player`。
        """
        if not self.available:
            return "找不到 MuMuManager，开不了机"
        if await self.is_running():
            await self.adb_connect()
            return "模拟器本来就开着，已经重新连上 adb"

        exe = self.settings.mumu_manager
        extra_notes: list[str] = []
        code, text = await self._launch_instance()
        if code != 0:
            if _is_unknown_subcommand(text):
                logger.info("control launch 不受支持（%s），回退尝试 api launch_player", text[:80])
                legacy_code, legacy_text = await self._launch_instance_legacy()
                if legacy_code == 0:
                    code, text = 0, legacy_text
                else:
                    extra_notes.append(f"api launch_player 亦失败（{_format_diag(legacy_code, legacy_text)}）")
            else:
                logger.info("control launch 失败（%s），先把 MuMu 主程序拉起来再试", text[:80])
                main_ok, main_note = await self._ensure_main()
                if main_ok:
                    for attempt_idx in range(1, 6):
                        await self._sleep(3.0)
                        code, text = await self._launch_instance()
                        if code == 0:
                            break
                        logger.info(
                            "control launch 第 %d/5 次重试失败（%s）",
                            attempt_idx,
                            _format_diag(code, text),
                        )
                        if _is_non_retryable_launch_error(code, text):
                            break
                    if code != 0:
                        logger.info("control launch 持续失败，回退尝试 api launch_player")
                        legacy_code, legacy_text = await self._launch_instance_legacy()
                        if legacy_code == 0:
                            code, text = 0, legacy_text
                        else:
                            extra_notes.append(
                                f"api launch_player 亦失败（{_format_diag(legacy_code, legacy_text)}）"
                            )
                elif main_note:
                    extra_notes.append(main_note)
        if code != 0:
            diag = _format_diag(code, text)
            if extra_notes:
                diag = f"{diag}；{'；'.join(extra_notes)}"
            return f"启动失败（{exe}：{diag}）"

        # 端口以 MuMu 自己报的为准（默认 16384，但不是所有版本都用它）
        serial = await self._serial_from_info()
        if serial != self._serial():
            logger.info("MuMu 报的 adb 地址是 %s，跟配置的 %s 不一样，按它的来", serial, self._serial())

        # 一边等系统起来，一边反复连 adb：
        # 只等 is_android_started 的话，系统起来了但 adb 没连上的情况会漏掉
        deadline = self._clock() + wait_seconds
        attempt = 0
        while self._clock() < deadline:
            await self._sleep(3.0)
            attempt += 1

            if await self._device_online(serial):
                await self.adb_connect(serial)
                return "开机完成，已经连上 adb"

            if attempt % 5 == 0:  # 每 ~15 秒重连一次
                await self.adb_connect(serial)

            if await self.is_running():
                # MuMu 说系统起来了，那就再连一次并确认
                await self.adb_connect(serial)
                if await self._device_online(serial):
                    return "开机完成，已经连上 adb"

        return f"已经发出开机指令（{exe}，serial={serial}），但等了 {int(wait_seconds)} 秒还没起来"

    async def _launch_instance(self) -> tuple[int, str]:
        """拉起实例；把 MuMu 的 errcode 也当成失败。"""
        code, text = await self._run(self._base() + ["launch"], 60.0)
        errcode = _errcode(text)
        if code == 0 and errcode not in (None, 0):
            return int(errcode), text
        return code, text

    async def _launch_instance_legacy(self) -> tuple[int, str]:
        """旧版 MuMu 12 回退：MuMuManager.exe api -v <idx> launch_player。"""
        code, text = await self._run(
            [self.settings.mumu_manager, "api", "-v", str(self.settings.mumu_instance), "launch_player"],
            60.0,
        )
        errcode = _errcode(text)
        if code == 0 and errcode not in (None, 0):
            return int(errcode), text
        return code, text

    async def _ensure_main(self) -> tuple[bool, str]:
        """把 MuMu 主程序（后台服务）拉起来——`control launch` 依赖它。"""
        exe = self.settings.mumu_manager
        if not exe:
            return False, "未配置 MuMuManager"
        code, text = await self._run([exe, "main", "launch"], 60.0)
        errcode = _errcode(text)
        if code == 0 and errcode in (None, 0):
            logger.info("已启动 MuMu 主程序，准备重试拉起实例")
            return True, ""
        main_diag = _format_diag(errcode if (code == 0 and errcode is not None) else code, text)
        logger.warning("MuMu main launch 失败（%s）", main_diag)
        if await self._start_main_program():
            logger.info("已兜底拉起主程序 %s，准备重试拉起实例", self.settings.mumu_exe)
            return True, ""
        return False, f"main launch 失败（{main_diag}）"

    async def _boot_adb(self, wait_seconds: float) -> str:
        """只连 adb，不启动任何程序——模拟器由人自己打开。"""
        if await self._device_online():
            if await self.adb_connect():
                return "手机本来就开着，已经重新连上 adb"
            return "手机开着，但 adb 连不上，可能端口被占了"

        await self.adb_connect()
        deadline = self._clock() + wait_seconds
        attempt = 0
        while self._clock() < deadline:
            await self._sleep(3.0)
            attempt += 1
            if await self._device_online():
                return "已经连上手机了，可以截图了"
            if attempt % 5 == 0:
                await self.adb_connect()

        logger.info("等 adb 超时（%d 秒），设备一直没上线", int(wait_seconds))
        return "手机没开，adb 连不上。你先自己打开 MuMu，我再连。"

    async def _boot_nxmain(self, wait_seconds: float) -> str:
        """启动 MuMuNxMain.exe（多开器），再用 adb 把安卓拉起来。"""
        if await self._device_online():
            await self.adb_connect()
            return "手机本来就开着，已经重新连上 adb"

        launched = await self._start_main_program()
        if launched:
            await self._sleep(5.0)

        await self.adb_connect()
        deadline = self._clock() + wait_seconds
        attempt = 0
        while self._clock() < deadline:
            await self._sleep(3.0)
            attempt += 1
            if await self._device_online():
                return "开机完成，已经进到安卓界面了"
            if attempt % 5 == 0:
                await self.adb_connect()

        if launched:
            return "MuMu 主程序开了，但安卓系统还没起来，你可能要手动点一下启动"
        return "连不上手机：adb 一直没通"

    async def _start_main_program(self) -> bool:
        exe = self.settings.mumu_exe
        if not exe or not os.path.isfile(exe):
            return False
        try:
            self._launch(exe)
            logger.info("已启动模拟器主程序：%s", exe)
            return True
        except OSError as exc:
            logger.warning("启动 %s 失败：%s", exe, exc)
            return False

    def _serial(self) -> str:
        return self.settings.android_serial or "127.0.0.1:16384"

    async def _serial_from_info(self) -> str:
        """MuMu 自己报的 adb 地址；问不到就退回配置里的。"""
        data = await self.info()
        if isinstance(data, dict):
            port = data.get("adb_port")
            host = str(data.get("adb_host_ip") or "127.0.0.1")
            if port:
                try:
                    return f"{host}:{int(port)}"
                except (TypeError, ValueError):
                    pass
        return self._serial()

    async def device_online(self) -> bool:
        """公开的查询接口，给"这条消息提到手机关没关"时用。"""
        return await self._device_online()

    async def _device_online(self, serial: str | None = None) -> bool:
        want = serial or self._serial()
        code, text = await self._run([self.settings.adb_path, "devices"], 30.0)
        if code != 0:
            return False
        for line in text.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] == want and parts[1] == "device":
                return True
        return False

    # —— 关机：最早那版，发一条指令就完事 ——
    async def power_off(self) -> str:
        if not self.available:
            return "找不到 MuMuManager，关不了机"
        code, text = await self._run(self._base() + ["shutdown"], 60.0)
        if code != 0:
            return f"关机失败：{text[:120] or '未知错误'}"
        return "已经把模拟器关了"

    async def _kill_processes(self) -> bool:
        taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
        found = False
        for image in ("MuMuVMMHeadless.exe", "MuMuPlayer.exe", "MuMuNxMain.exe"):
            code, _ = await self._run([taskkill, "/f", "/im", image], 30.0)
            if code == 0:
                found = True
        return found

    # —— adb ——
    async def adb_connect(self, serial: str | None = None) -> bool:
        want = serial or self._serial()
        code, text = await self._run([self.settings.adb_path, "connect", want], 30.0)
        if code != 0:
            logger.warning("adb connect 失败：%s", text[:120])
            return False
        return True
