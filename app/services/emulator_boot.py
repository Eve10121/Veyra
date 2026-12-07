r"""「要不要开模拟器」是**每个游戏脚本自己的事**，不是全局条件。

- manifest 里写了 `"emulator": "mumu"` 的扩展，跑之前才会把模拟器拉起来；
- PC 端游戏（根本不用模拟器）什么都不写，永远不碰 MuMu；
- 已经在线就直接用，不重复开机。

目前只有 MAA（`data\extensions\maa`）声明了，而且是 `mode=adb` 时才会走到这里。
"""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import threading
from pathlib import Path

from paths import WORKSPACE

logger = logging.getLogger("emulator_boot")

EXT_DIR = WORKSPACE / "data" / "extensions"
CREATE_NO_WINDOW = 0x08000000


def manifest_emulator(ext_name: str) -> str:
    """扩展声明的模拟器类型；空串 = 这个脚本不需要模拟器。"""
    path = EXT_DIR / str(ext_name) / "manifest.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    value = data.get("emulator")
    if isinstance(value, bool):
        return "mumu" if value else ""
    return str(value or "").strip().lower()


def adb_online(adb_path: str, address: str) -> bool:
    """adb 里能看到设备在线吗（先 connect 一次，adb server 重启后 devices 会是空的）。"""
    try:
        subprocess.run(
            [adb_path, "connect", address],
            capture_output=True,
            timeout=20,
            creationflags=CREATE_NO_WINDOW,
        )
        done = subprocess.run(
            [adb_path, "devices"],
            capture_output=True,
            timeout=20,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    for line in (done.stdout or b"").decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == address and parts[1] == "device":
            return True
    return False


def ensure(ext_name: str, adb_path: str, address: str, timeout: float = 180.0) -> str:
    """按扩展声明决定要不要开机。

    返回空串 = 就绪（或者这个脚本压根不需要模拟器）；非空 = 给模型看的失败原因。
    """
    if not manifest_emulator(ext_name):
        return ""  # 这个脚本不需要模拟器，什么都不做
    if adb_online(adb_path, address):
        return ""
    try:
        import bootstrap
        from agent_core.android.emulator import EmulatorController
    except ImportError:  # pragma: no cover - 脱离宿主单独跑时不管开机
        return ""
    try:
        settings = bootstrap.load_settings(WORKSPACE / "app" / ".env")
    except Exception as exc:  # noqa: BLE001
        return f"读取模拟器配置失败：{exc}"
    if not settings.android_enabled:
        return ""
    note = {"text": ""}

    def _boot() -> None:
        note["text"] = asyncio.run(EmulatorController(settings).power_on(timeout))

    thread = threading.Thread(target=_boot, name=f"boot-{ext_name}")
    thread.start()
    thread.join(timeout + 60)
    if adb_online(adb_path, address):
        return ""
    return f"模拟器没起来：{note['text'] or '开机超时'}"
