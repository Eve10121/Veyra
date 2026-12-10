r"""「要不要开模拟器」是**每个游戏脚本自己的事**，不是全局条件。

- manifest 里写了 `"emulator": "mumu"` 的扩展，跑之前才会把模拟器拉起来；
- PC 端游戏（根本不用模拟器）什么都不写，永远不碰 MuMu；
- 已经在线就直接用，不重复开机。

目前只有 MAA（`data\extensions\maa`）声明了，而且是 `mode=adb` 时才会走到这里。
"""

from __future__ import annotations

import asyncio
from dataclasses import is_dataclass, replace
import json
import logging
import subprocess
import threading
from pathlib import Path

from paths import WORKSPACE

logger = logging.getLogger("emulator_boot")

EXT_DIR = WORKSPACE / "data" / "extensions"
CREATE_NO_WINDOW = 0x08000000

DEFAULT_MUMU_MANAGERS = (
    Path(r"C:\Program Files\Netease\MuMuPlayer-12.0\shell\MuMuManager.exe"),
    Path(r"D:\Program Files\Netease\MuMuPlayer-12.0\shell\MuMuManager.exe"),
    Path(r"E:\Program Files\Netease\MuMuPlayer-12.0\shell\MuMuManager.exe"),
    Path(r"C:\Program Files\Netease\MuMu Player 12\nx_main\MuMuManager.exe"),
    Path(r"D:\Program Files\Netease\MuMu Player 12\nx_main\MuMuManager.exe"),
    Path(r"E:\Program Files\Netease\MuMu Player 12\nx_main\MuMuManager.exe"),
)

MUMU_GUI_NAMES = ("MuMuPlayer.exe", "MuMuNxMain.exe")


def _discover_mumu_exe(manager_path: Path) -> str:
    """从 MuMuManager.exe 同目录推导主程序（MuMuPlayer.exe / MuMuNxMain.exe）。"""
    folder = manager_path.parent
    for name in MUMU_GUI_NAMES:
        cand = folder / name
        try:
            if cand.is_file():
                return str(cand)
        except OSError:
            continue
    return ""


def discover_mumu_manager(adb_path: str) -> tuple[str, str]:
    """按 adb_path 与常见安装路径推导 (MuMuManager.exe, 主程序 exe)。"""
    candidates: list[Path] = []
    if adb_path:
        adb = Path(adb_path)
        candidates.append(adb.parent / "MuMuManager.exe")
        if len(adb.parents) > 1:
            candidates.append(adb.parents[1] / "nx_main" / "MuMuManager.exe")
        if len(adb.parents) > 2:
            candidates.append(adb.parents[2] / "nx_main" / "MuMuManager.exe")
    candidates.extend(DEFAULT_MUMU_MANAGERS)

    seen: set[str] = set()
    for cand in candidates:
        key = str(cand).lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            if cand.is_file():
                return str(cand), _discover_mumu_exe(cand)
        except OSError:
            continue
    return "", ""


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


def _discover_adb_beside(manager_path: Path) -> str:
    """从 MuMuManager.exe 同目录找 adb.exe。"""
    cand = manager_path.parent / "adb.exe"
    try:
        if cand.is_file():
            return str(cand)
    except OSError:
        pass
    return ""


def ensure(
    ext_name: str,
    adb_path: str = "",
    address: str = "",
    timeout: float = 180.0,
    *,
    emulator: str | None = None,
) -> str:
    """按扩展或清单声明决定要不要开机。

    - 传入 `emulator="mumu"` 时直接按声明值生效，跳过 `data/extensions/<ext_name>/manifest.json` 探测；
    - 未传 `adb_path` / `address` 时，回退使用 `settings.adb_path`（为空或默认 `adb` 时顺手查
      `MuMuManager.exe` 同目录 `adb.exe`）与 `settings.android_serial or "127.0.0.1:16384"`；
    - 安全退让：本机未配置也推导不到 MuMu，或 `settings.emulator_tool` 为 False 时返回空串放行，
      交给游戏脚本自行处理，避免误伤其他模拟器或 PC 端用户。

    返回空串 = 就绪 / 放行 / 不需要模拟器；非空 = 给模型或战报看的失败原因。
    """
    emu = str(emulator).strip().lower() if emulator is not None else manifest_emulator(ext_name)
    if not emu:
        return ""  # 这个脚本不需要模拟器，什么都不做
    if adb_path and address and adb_online(adb_path, address):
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
    if not getattr(settings, "emulator_tool", True):
        return ""

    cfg_adb = str(getattr(settings, "adb_path", "") or "").strip()
    effective_adb = str(adb_path or "").strip() or (cfg_adb if cfg_adb not in ("", "adb") else "")

    updates: dict[str, object] = {}
    manager = str(getattr(settings, "mumu_manager", "") or "").strip()
    if not manager:
        manager, exe = discover_mumu_manager(effective_adb)
        if manager:
            updates["mumu_manager"] = manager
            logger.info("自动推导 MuMuManager：%s", manager)
            if exe and not getattr(settings, "mumu_exe", ""):
                updates["mumu_exe"] = exe
    elif not getattr(settings, "mumu_exe", ""):
        exe = _discover_mumu_exe(Path(manager))
        if exe:
            updates["mumu_exe"] = exe

    if not manager:
        logger.info("未检测到 MuMu 安装（%s），放行由游戏脚本自行处理", ext_name)
        return ""

    resolved_adb = effective_adb or _discover_adb_beside(Path(manager)) or cfg_adb or "adb"
    resolved_address = (
        str(address or "").strip()
        or str(getattr(settings, "android_serial", "") or "").strip()
        or "127.0.0.1:16384"
    )

    if not (adb_path and address) and adb_online(resolved_adb, resolved_address):
        return ""

    if resolved_adb and cfg_adb in ("", "adb"):
        updates["adb_path"] = resolved_adb
    if resolved_address and not getattr(settings, "android_serial", ""):
        updates["android_serial"] = resolved_address
    if updates and is_dataclass(settings):
        settings = replace(settings, **updates)

    note = {"text": ""}

    def _boot() -> None:
        note["text"] = asyncio.run(EmulatorController(settings).power_on(timeout))

    thread = threading.Thread(target=_boot, name=f"boot-{ext_name}")
    thread.start()
    thread.join(timeout + 60)
    if adb_online(resolved_adb, resolved_address):
        return ""
    return f"模拟器没起来：{note['text'] or '开机超时'}"


def _close_mumu_gui() -> list[str]:
    """在虚拟机已正常关机后，关闭残留的 MuMu 12 主界面/托盘进程（MuMuNxMain.exe / MuMuPlayer.exe）。"""
    import os

    if os.name != "nt":
        return []
    taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
    closed: list[str] = []
    for image in MUMU_GUI_NAMES:
        try:
            proc = subprocess.run(
                [taskkill, "/F", "/T", "/IM", image],
                capture_output=True,
                timeout=10,
                creationflags=CREATE_NO_WINDOW,
            )
            if proc.returncode == 0:
                closed.append(image)
        except (OSError, subprocess.SubprocessError):
            pass
    return closed


def shutdown(
    ext_name: str,
    adb_path: str = "",
    *,
    emulator: str | None = None,
    timeout: float = 60.0,
) -> tuple[bool, str]:
    """按扩展或清单声明温和关闭 MuMu 模拟器（含 MuMuNxMain.exe 主程序）。

    安全退让：未声明模拟器、未开启 emulator_tool 或找不到 MuMuManager 时静默返回 (False, "")。
    """
    emu = str(emulator).strip().lower() if emulator is not None else manifest_emulator(ext_name)
    if not emu:
        return False, ""
    try:
        import bootstrap
        from agent_core.android.emulator import EmulatorController
    except ImportError:  # pragma: no cover
        return False, ""
    try:
        settings = bootstrap.load_settings(WORKSPACE / "app" / ".env")
    except Exception as exc:  # noqa: BLE001
        logger.warning("关闭模拟器前读取配置失败：%s", exc)
        return False, f"读取模拟器配置失败：{exc}"
    if not getattr(settings, "emulator_tool", True):
        return False, ""

    cfg_adb = str(getattr(settings, "adb_path", "") or "").strip()
    effective_adb = str(adb_path or "").strip() or (cfg_adb if cfg_adb not in ("", "adb") else "")

    updates: dict[str, object] = {}
    manager = str(getattr(settings, "mumu_manager", "") or "").strip()
    if not manager:
        manager, exe = discover_mumu_manager(effective_adb)
        if manager:
            updates["mumu_manager"] = manager
            if exe and not getattr(settings, "mumu_exe", ""):
                updates["mumu_exe"] = exe
    if not manager:
        return False, ""

    if updates and is_dataclass(settings):
        settings = replace(settings, **updates)

    note = {"text": ""}

    def _off() -> None:
        try:
            note["text"] = asyncio.run(EmulatorController(settings).power_off())
        except Exception as exc:  # noqa: BLE001
            note["text"] = f"关机失败：{exc}"

    thread = threading.Thread(target=_off, name=f"shutdown-{ext_name}")
    thread.start()
    thread.join(timeout + 10)
    text = str(note.get("text") or "").strip()
    ok = bool(text) and ("失败" not in text) and ("找不到" not in text)
    if ok:
        gui_closed = _close_mumu_gui()
        if gui_closed:
            text = f"{text}（并关闭 {'、'.join(gui_closed)}）"
        logger.info("已关闭模拟器（%s）：%s", ext_name, text)
    elif text:
        logger.warning("关闭模拟器未成功（%s）：%s", ext_name, text)
    return ok, text


def capture_adb_screenshot(
    ext_name: str,
    adb_path: str = "",
    address: str = "",
    *,
    emulator: str | None = None,
    timeout: float = 15.0,
) -> bytes:
    """通过 adb exec-out screencap -p 直接截取模拟器内部画面（不受窗口遮挡/最小化影响）。"""
    emu = str(emulator).strip().lower() if emulator is not None else manifest_emulator(ext_name)
    if not emu:
        return b""

    cfg_adb = ""
    cfg_addr = ""
    manager = ""
    try:
        import bootstrap

        settings = bootstrap.load_settings(WORKSPACE / "app" / ".env")
        cfg_adb = str(getattr(settings, "adb_path", "") or "").strip()
        cfg_addr = str(getattr(settings, "android_serial", "") or "").strip()
        manager = str(getattr(settings, "mumu_manager", "") or "").strip()
    except Exception:  # noqa: BLE001
        pass

    effective_adb = str(adb_path or "").strip() or (cfg_adb if cfg_adb not in ("", "adb") else "")
    if not effective_adb:
        if not manager:
            manager, _ = discover_mumu_manager("")
        if manager:
            effective_adb = _discover_adb_beside(Path(manager))
    resolved_adb = effective_adb or cfg_adb or "adb"
    resolved_address = str(address or "").strip() or cfg_addr or "127.0.0.1:16384"

    cmd = [resolved_adb] + (["-s", resolved_address] if resolved_address else []) + [
        "exec-out",
        "screencap",
        "-p",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        logger.debug("adb 截屏失败（%s）", ext_name, exc_info=True)
        return b""
    data = proc.stdout or b""
    return data if proc.returncode == 0 and data.startswith(b"\x89PNG") else b""
