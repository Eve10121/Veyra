from __future__ import annotations

import json

from agent_core.android.emulator import EmulatorController


class FakeManager:
    """模拟 MuMuManager 的行为。"""

    def __init__(self, running: bool = False, boot_polls: int = 2) -> None:
        self.running = running
        self.boot_polls = boot_polls
        self.calls: list[list[str]] = []
        self._polls = 0
        self._booting = False

    async def __call__(self, argv, timeout):
        self.calls.append([str(a) for a in argv])
        joined = " ".join(self.calls[-1])

        if " info " in joined + " ":
            if self._booting:
                self._polls += 1
                running = self._polls >= self.boot_polls
                if running:
                    self._booting = False
                    self.running = True
            else:
                running = self.running
            payload = {"is_android_started": running, "adb_port": 16384, "index": "0"}
            return 0, json.dumps(payload).encode(), b""

        if joined.endswith(" launch"):
            self._booting = True
            return 0, b"", b""

        if joined.endswith(" shutdown"):
            self.running = False
            self._booting = False
            return 0, b"", b""

        return 0, b"", b""

    def commands(self) -> list[str]:
        return [" ".join(c[1:]) for c in self.calls]


def build(make_settings, manager: FakeManager, timeout: float = 60.0, _launcher=None, **overrides):
    # 绝大多数测试写的是"只连 adb"的行为，默认用 adb 模式；
    # 想测别的模式就传 emulator_boot_mode=...
    overrides.setdefault("emulator_boot_mode", "adb")
    overrides.setdefault("mumu_manager", r"C:\fake\MuMuManager.exe")
    overrides.setdefault("mumu_instance", 0)
    settings = make_settings(**overrides)
    clock = [0.0]

    async def sleep(seconds: float) -> None:
        clock[0] += seconds

    return EmulatorController(
        settings,
        runner=manager,
        sleep=sleep,
        clock=lambda: clock[0],
        launch=_launcher,
    )


async def test_status_running(make_settings):
    manager = FakeManager(running=True)
    controller = build(make_settings, manager)
    assert await controller.is_running() is True


async def test_status_stopped(make_settings):
    manager = FakeManager(running=False)
    controller = build(make_settings, manager)
    assert await controller.is_running() is False


async def test_manager_mode_launches_via_mumumanager(make_settings):
    """manager 模式：用 control launch 拉起虚拟机，再连 adb 并确认设备在线。"""
    import json as _json

    class Full(FakeManager):
        async def __call__(self, argv, timeout):
            joined = " ".join(str(a) for a in argv)
            self.calls.append([str(a) for a in argv])
            if " info " in joined + " ":
                self._polls += 1
                started = self._booting and self._polls >= self.boot_polls
                if started:
                    self._booting = False
                    self.running = True
                return 0, _json.dumps({"is_android_started": started}).encode(), b""
            if joined.endswith("launch"):
                self._booting = True
                return 0, b"", b""
            if " devices" in joined:
                body = (
                    b"List of devices attached\n127.0.0.1:16384\tdevice\n"
                    if self.running
                    else b"List of devices attached\n"
                )
                return 0, body, b""
            return 0, b"", b""

    manager = Full(running=False, boot_polls=2)
    controller = build(make_settings, manager, emulator_boot_mode="manager")

    note = await controller.power_on(wait_seconds=60)

    assert "开机完成" in note
    assert any(c.endswith("launch") for c in manager.commands())
    assert any("connect" in c for c in manager.commands())


async def test_manager_mode_already_running(make_settings):
    manager = FakeManager(running=True)
    controller = build(make_settings, manager, emulator_boot_mode="manager")

    note = await controller.power_on(wait_seconds=10)

    assert "本来就开着" in note
    assert not any(c.endswith("launch") for c in manager.commands())


async def test_manager_mode_without_mumumanager(make_settings):
    manager = FakeManager(running=False)
    controller = build(
        make_settings, manager, emulator_boot_mode="manager", mumu_manager=""
    )

    note = await controller.power_on(wait_seconds=10)

    assert "找不到 MuMuManager" in note


async def test_manager_mode_launch_failure(make_settings):
    class Failing(FakeManager):
        async def __call__(self, argv, timeout):
            joined = " ".join(str(a) for a in argv)
            self.calls.append([str(a) for a in argv])
            if " info " in joined + " ":
                return 0, json.dumps({"is_android_started": False}).encode(), b""
            if joined.endswith("launch"):
                return 1, b"", b"boom"
            return 0, b"", b""

    controller = build(make_settings, Failing(running=False), emulator_boot_mode="manager")
    note = await controller.power_on(wait_seconds=10)

    assert "启动失败" in note


async def test_manager_mode_timeout(make_settings):
    manager = FakeManager(running=False, boot_polls=999)
    controller = build(make_settings, manager, emulator_boot_mode="manager")

    note = await controller.power_on(wait_seconds=9)

    assert "还没起来" in note


async def test_nxmain_mode_starts_program(make_settings):
    from tests.test_persistence import scratch

    exe = scratch() / "MuMuNxMain.exe"
    exe.write_bytes(b"fake")
    launched: list[str] = []
    state = {"online": False}

    class Manager(FakeManager):
        async def __call__(self, argv, timeout):
            joined = " ".join(str(a) for a in argv)
            self.calls.append([str(a) for a in argv])
            if " devices" in joined:
                if state["online"]:
                    return 0, b"List of devices attached\n127.0.0.1:16384\tdevice\n", b""
                return 0, b"List of devices attached\n", b""
            if " connect" in joined:
                state["online"] = True
                return 0, b"connected", b""
            return 0, b"", b""

    controller = build(
        make_settings,
        Manager(running=False),
        emulator_boot_mode="nxmain",
        mumu_exe=str(exe),
        _launcher=launched.append,
    )
    note = await controller.power_on(wait_seconds=30)

    assert launched == [str(exe)]
    assert "安卓界面" in note


async def test_power_on_connects_adb_when_already_running(make_settings):
    """设备已经在线：只重连 adb，不重复启动程序。"""
    launched: list[str] = []
    manager = FakeManager(running=True)

    class Online(FakeManager):
        async def __call__(self, argv, timeout):
            joined = " ".join(str(a) for a in argv)
            self.calls.append([str(a) for a in argv])
            if " devices" in joined:
                return 0, b"List of devices attached\n127.0.0.1:16384\tdevice\n", b""
            return 0, b"", b""

    controller = build(make_settings, Online(running=True), _launcher=launched.append)
    note = await controller.power_on()

    assert "本来就开着" in note
    assert launched == []


async def test_power_on_just_connects_adb(make_settings):
    """开机 = 只 adb connect，不启动任何程序。"""
    from tests.test_persistence import scratch

    exe = scratch() / "MuMuNxMain.exe"
    exe.write_bytes(b"fake")

    launched: list[str] = []
    state = {"online": False}

    class Manager(FakeManager):
        async def __call__(self, argv, timeout):
            joined = " ".join(str(a) for a in argv)
            self.calls.append([str(a) for a in argv])
            if " devices" in joined:
                if state["online"]:
                    return 0, b"List of devices attached\n127.0.0.1:16384\tdevice\n", b""
                return 0, b"List of devices attached\n", b""
            if " connect" in joined:
                state["online"] = True
                return 0, b"connected", b""
            return 0, b"", b""

    controller = build(
        make_settings, Manager(running=False), mumu_exe=str(exe), _launcher=launched.append
    )
    note = await controller.power_on(wait_seconds=20)

    assert launched == []  # 不启动主程序
    assert "已经连上手机" in note


async def test_power_on_without_program_config(make_settings):
    """没配主程序就只连 adb，不假装自己启动了东西。"""
    launched: list[str] = []
    manager = FakeManager(running=False)
    controller = build(make_settings, manager, _launcher=launched.append)

    note = await controller.power_on(wait_seconds=3)
    assert launched == []
    assert "连不上" in note


async def test_manager_mode_starts_main_when_launch_says_mainnx_failed(make_settings):
    """MuMu 主程序没跑时 control launch 回 errcode -503（退出码还是 0）。

    以前直接当成启动失败就卡住了；现在要补一步 main launch 再重试。
    """

    class NeedsMain(FakeManager):
        def __init__(self):
            super().__init__(running=False, boot_polls=1)
            self.main_launched = False
            self.launch_calls = 0

        async def __call__(self, argv, timeout):
            joined = " ".join(str(a) for a in argv)
            self.calls.append([str(a) for a in argv])
            if joined.endswith("main launch"):
                self.main_launched = True
                return 0, json.dumps({"errcode": 0, "errmsg": ""}).encode(), b""
            if joined.endswith(" launch"):
                self.launch_calls += 1
                if not self.main_launched:
                    # 退出码 0，但 JSON 里 errcode 是 -503
                    return 0, json.dumps(
                        {"errcode": -503, "errmsg": "mainnx connect failed"}
                    ).encode(), b""
                self._booting = True
                return 0, json.dumps({"errcode": 0, "errmsg": ""}).encode(), b""
            if " info " in joined + " ":
                self._polls += 1
                started = self._booting
                if started:
                    self.running = True
                return 0, json.dumps({"is_android_started": started}).encode(), b""
            if " devices" in joined:
                body = (
                    b"List of devices attached\n127.0.0.1:16384\tdevice\n"
                    if self.running
                    else b"List of devices attached\n"
                )
                return 0, body, b""
            return 0, b"", b""

    manager = NeedsMain()
    controller = build(make_settings, manager, emulator_boot_mode="manager")

    note = await controller.power_on(wait_seconds=60)

    assert "开机完成" in note
    assert manager.launch_calls == 2  # 失败一次，补 main launch 后重试成功
    assert any(c.endswith("main launch") for c in manager.commands())


async def test_manager_mode_reports_when_main_cannot_start(make_settings):
    """main launch 也起不来时，如实报启动失败，而不是干等。"""

    class Broken(FakeManager):
        async def __call__(self, argv, timeout):
            joined = " ".join(str(a) for a in argv)
            self.calls.append([str(a) for a in argv])
            if " info " in joined + " ":
                return 0, json.dumps({"is_android_started": False}).encode(), b""
            if joined.endswith(" launch"):
                return 0, json.dumps({"errcode": -503, "errmsg": "mainnx connect failed"}).encode(), b""
            if joined.endswith("main launch"):
                return 1, b"", b"no main"
            return 0, b"", b""

    controller = build(make_settings, Broken(running=False), emulator_boot_mode="manager")
    note = await controller.power_on(wait_seconds=10)

    assert "启动失败" in note
    assert "mainnx" in note


async def test_power_off(make_settings):
    manager = FakeManager(running=True)
    controller = build(make_settings, manager)

    note = await controller.power_off()
    assert "关了" in note
    assert any(c.endswith("shutdown") for c in manager.commands())
    assert manager.running is False


async def test_power_off_reports_command_failure(make_settings):
    """shutdown 指令返回非 0 时如实报错。"""

    class Failing(FakeManager):
        async def __call__(self, argv, timeout):
            joined = " ".join(str(a) for a in argv)
            self.calls.append([str(a) for a in argv])
            if joined.endswith("shutdown"):
                return 1, b"", b"no such vm"
            return 0, b"", b""

    controller = build(make_settings, Failing(running=True))
    note = await controller.power_off()

    assert "关机失败" in note


async def test_power_off_returns_quickly(make_settings):
    """最早那版：发一条指令就回话，不轮询、不强杀。"""
    manager = FakeManager(running=True)
    controller = build(make_settings, manager)

    note = await controller.power_off()

    assert "已经把模拟器关了" in note
    commands = " ".join(manager.commands()).lower()
    assert "shutdown" in commands
    assert "taskkill" not in commands
    assert " info " not in f" {commands} "  # 没有轮询状态


async def test_missing_manager_is_reported(make_settings):
    settings = make_settings(mumu_manager="", adb_path="")
    controller = EmulatorController(settings)
    assert controller.can_power_on is False
    assert "找不到" in await controller.power_off()


async def test_power_on_retries_adb_connect_until_online(make_settings):
    """端口开得慢时要反复重连，不能只在开头连一次。"""
    from tests.test_persistence import scratch

    exe = scratch() / "MuMuNxMain.exe"
    exe.write_bytes(b"fake")

    state = {"connects": 0, "device_at": 3}

    class SlowManager(FakeManager):
        async def __call__(self, argv, timeout):
            joined = " ".join(str(a) for a in argv)
            self.calls.append([str(a) for a in argv])
            if " info " in joined + " ":
                return 0, json.dumps({"is_android_started": False}).encode(), b""
            if " devices" in joined:
                online = state["connects"] >= state["device_at"]
                body = (
                    b"List of devices attached\n127.0.0.1:16384\tdevice\n"
                    if online
                    else b"List of devices attached\n"
                )
                return 0, body, b""
            if " connect" in joined:
                state["connects"] += 1
                return 0, b"connected", b""
            return 0, b"", b""

    manager = SlowManager(running=False)
    controller = build(
        make_settings, manager, mumu_exe=str(exe), _launcher=lambda path: None
    )
    note = await controller.power_on(wait_seconds=120)

    assert "已经连上手机" in note
    assert state["connects"] >= 3


async def test_power_on_never_launches_program(make_settings):
    """开机只连 adb，绝不启动 MuMuNxMain.exe。"""
    from tests.test_persistence import scratch

    exe = scratch() / "MuMuNxMain.exe"
    exe.write_bytes(b"fake")
    launched: list[str] = []
    state = {"connected": False}

    class ManagerOpen(FakeManager):
        async def __call__(self, argv, timeout):
            joined = " ".join(str(a) for a in argv)
            self.calls.append([str(a) for a in argv])
            if " devices" in joined:
                if state["connected"]:
                    return 0, b"List of devices attached\n127.0.0.1:16384\tdevice\n", b""
                return 0, b"List of devices attached\n", b""
            if " connect" in joined:
                state["connected"] = True
                return 0, b"connected", b""
            return 0, b"", b""

    controller = build(
        make_settings,
        ManagerOpen(running=False),
        mumu_exe=str(exe),
        _launcher=launched.append,
    )
    note = await controller.power_on(wait_seconds=30)

    assert launched == []  # 一次都没启动
    assert "已经连上手机" in note


async def test_power_on_reports_when_device_off(make_settings):
    """设备不在线、adb 也连不上：如实说，让人自己开模拟器。"""
    manager = FakeManager(running=False)
    controller = build(make_settings, manager, _launcher=lambda path: None)

    note = await controller.power_on(wait_seconds=3)

    assert "手机没开" in note
    assert "自己打开" in note


async def test_power_on_does_not_call_mumumanager_launch(make_settings):
    manager = FakeManager(running=False)
    controller = build(make_settings, manager, _launcher=lambda path: None)

    await controller.power_on(wait_seconds=3)

    assert not any(c.endswith("launch") for c in manager.commands())


async def test_power_on_never_launches_without_config(make_settings):
    """没配主程序时，也不能凭空启动任何程序。"""
    launched: list[str] = []
    manager = FakeManager(running=False)

    controller = build(make_settings, manager, _launcher=launched.append)
    note = await controller.power_on(wait_seconds=3)

    assert launched == []
    assert not any(c.endswith("launch") for c in manager.commands())
    assert "手机没开" in note


async def test_manager_mode_retries_control_launch_multiple_times_after_main_launch(make_settings):
    """main launch 之后主服务就绪较慢时，control launch 应多次重试直到成功。"""

    class SlowMain(FakeManager):
        def __init__(self):
            super().__init__(running=False, boot_polls=1)
            self.main_launched = False
            self.launch_calls = 0

        async def __call__(self, argv, timeout):
            joined = " ".join(str(a) for a in argv)
            self.calls.append([str(a) for a in argv])
            if joined.endswith("main launch"):
                self.main_launched = True
                return 0, json.dumps({"errcode": 0, "errmsg": ""}).encode(), b""
            if joined.endswith(" launch"):
                self.launch_calls += 1
                # 第 1 次（首次）+ 第 2/3 次重试仍报 -503，第 4 次（第 3 次重试）成功
                if not self.main_launched or self.launch_calls < 4:
                    return 0, json.dumps(
                        {"errcode": -503, "errmsg": "mainnx connect failed"}
                    ).encode(), b""
                self._booting = True
                return 0, json.dumps({"errcode": 0, "errmsg": ""}).encode(), b""
            if " info " in joined + " ":
                started = self._booting
                if started:
                    self.running = True
                return 0, json.dumps({"is_android_started": started}).encode(), b""
            if " devices" in joined:
                body = (
                    b"List of devices attached\n127.0.0.1:16384\tdevice\n"
                    if self.running
                    else b"List of devices attached\n"
                )
                return 0, body, b""
            return 0, b"", b""

    manager = SlowMain()
    controller = build(make_settings, manager, emulator_boot_mode="manager")
    note = await controller.power_on(wait_seconds=60)

    assert "开机完成" in note
    assert manager.launch_calls == 4
    assert any(c.endswith("main launch") for c in manager.commands())


async def test_manager_mode_falls_back_to_mumu_exe_when_main_launch_fails(make_settings):
    """main launch 失败且配置了 mumu_exe 时，兜底用 _launch(mumu_exe) 拉起主程序再重试。"""
    from tests.test_persistence import scratch

    exe = scratch() / "MuMuNxMain.exe"
    exe.write_bytes(b"fake")
    launched: list[str] = []

    class MainNeedsExe(FakeManager):
        def __init__(self):
            super().__init__(running=False, boot_polls=1)
            self.launch_calls = 0

        async def __call__(self, argv, timeout):
            joined = " ".join(str(a) for a in argv)
            self.calls.append([str(a) for a in argv])
            if joined.endswith("main launch"):
                return 1, b"", b"main launch unsupported"
            if joined.endswith(" launch"):
                self.launch_calls += 1
                if not launched:
                    return 0, json.dumps(
                        {"errcode": -503, "errmsg": "mainnx connect failed"}
                    ).encode(), b""
                self._booting = True
                return 0, json.dumps({"errcode": 0, "errmsg": ""}).encode(), b""
            if " info " in joined + " ":
                started = self._booting
                if started:
                    self.running = True
                return 0, json.dumps({"is_android_started": started}).encode(), b""
            if " devices" in joined:
                body = (
                    b"List of devices attached\n127.0.0.1:16384\tdevice\n"
                    if self.running
                    else b"List of devices attached\n"
                )
                return 0, body, b""
            return 0, b"", b""

    manager = MainNeedsExe()
    controller = build(
        make_settings,
        manager,
        emulator_boot_mode="manager",
        mumu_exe=str(exe),
        _launcher=launched.append,
    )
    note = await controller.power_on(wait_seconds=60)

    assert "开机完成" in note
    assert launched == [str(exe)]
    assert manager.launch_calls == 2


async def test_manager_mode_falls_back_to_legacy_api_on_unknown_subcommand(make_settings):
    """旧版 MuMu 12 不识别 control 子命令时，回退调用 api -v <idx> launch_player。"""

    class LegacyMuMu(FakeManager):
        async def __call__(self, argv, timeout):
            joined = " ".join(str(a) for a in argv)
            self.calls.append([str(a) for a in argv])
            if " control " in joined and joined.endswith(" launch"):
                return 1, b"", b"unknown command: control"
            if " api " in joined and joined.endswith(" launch_player"):
                self._booting = True
                return 0, b"", b""
            if " info " in joined + " ":
                started = self._booting
                if started:
                    self.running = True
                return 0, json.dumps({"is_android_started": started}).encode(), b""
            if " devices" in joined:
                body = (
                    b"List of devices attached\n127.0.0.1:16384\tdevice\n"
                    if self.running
                    else b"List of devices attached\n"
                )
                return 0, body, b""
            return 0, b"", b""

    manager = LegacyMuMu(running=False)
    controller = build(make_settings, manager, emulator_boot_mode="manager")
    note = await controller.power_on(wait_seconds=60)

    assert "开机完成" in note
    assert any("api -v 0 launch_player" in c for c in manager.commands())
    assert not any(c.endswith("main launch") for c in manager.commands())


async def test_manager_mode_failure_includes_exe_and_errcode_diagnostics(make_settings):
    """启动失败文案必须带上使用的 exe 与 errcode / errmsg 诊断信息。"""

    class AlwaysFails(FakeManager):
        async def __call__(self, argv, timeout):
            joined = " ".join(str(a) for a in argv)
            self.calls.append([str(a) for a in argv])
            if " info " in joined + " ":
                return 0, json.dumps({"is_android_started": False}).encode(), b""
            if joined.endswith("main launch"):
                return 1, b"", b"service denied"
            if joined.endswith(" launch"):
                return 0, json.dumps({"errcode": -503, "errmsg": "mainnx connect failed"}).encode(), b""
            return 0, b"", b""

    controller = build(
        make_settings,
        AlwaysFails(running=False),
        emulator_boot_mode="manager",
        mumu_manager=r"D:\MuMu\nx_main\MuMuManager.exe",
    )
    note = await controller.power_on(wait_seconds=10)

    assert "启动失败" in note
    assert r"D:\MuMu\nx_main\MuMuManager.exe" in note
    assert "-503" in note
    assert "mainnx connect failed" in note
