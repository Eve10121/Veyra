"""手动跑一遍模拟器开机流程，看真实返回。

    cd app && python tools/emulator-boot-check.py

用来复现「MAA 卡在启动模拟器」：先手动把 MuMu 关干净，再跑这个。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))


async def main() -> int:
    from agent_core.android.emulator import EmulatorController
    from agent_core.config import Settings

    settings = Settings.load(APP / ".env")
    print("mumu_manager =", settings.mumu_manager)
    print("mumu_exe     =", settings.mumu_exe)
    print("boot_mode    =", settings.emulator_boot_mode)
    print("serial       =", settings.android_serial)
    print()

    controller = EmulatorController(settings)
    print("is_running() ->", await controller.is_running())
    print("device_online() ->", await controller.device_online())
    print()
    print("power_on() 开始…")
    note = await controller.power_on(150.0)
    print("power_on() ->", note)
    print()
    print("is_running() ->", await controller.is_running())
    print("device_online() ->", await controller.device_online())
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
