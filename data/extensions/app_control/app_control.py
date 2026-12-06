"""按中文名关程序：游戏 / 模拟器 / 助手。

为什么不塞进 `windows_mcp`：那套是第三方 MCP 的代理（`windows-mcp.exe`），
15 个工具里只有「开程序」，没有「关程序」；而 `maa_stop` / `m7a_stop` 只停任务、不关游戏。

这里只做一件事：**按一张白名单，把某个程序优雅关掉；关不掉就如实说，不硬杀**（除非 force）。

三个必须说清的语义（2026-11-21 用户确认）：
1. **《明日方舟》没有独立进程** —— 它跑在模拟器里，"关方舟" = 关 MuMu 实例，
   而不是去找一个不存在的 arknights.exe。
2. **MuMu 的常驻后台服务不能杀**（`MuMuNxService` / `MuMuRemoteService`），
   关模拟器要走它自己的 CLI（`MuMuManager control -v all shutdown`）。
3. 表里没有的词一律**反问**，绝不瞎关；Veyra 自己、explorer、系统进程永久拒绝。
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
_APP = HERE.parents[2] / "app"
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))

from services.game_lock import alive, current  # noqa: E402

logger = logging.getLogger("ext.app_control")

WM_CLOSE = 0x0010
TH32CS_SNAPPROCESS = 0x00000002
PROCESS_TERMINATE = 0x0001
CREATE_NO_WINDOW = 0x08000000

DEFAULTS = {
    "mumu_manager": "",
    "allow_extra": "",
    "wait_seconds": 4,
}

# 中文名 → 要关的东西。**表外的词一律反问**。
TARGETS: list[dict] = [
    {
        "label": "《崩坏：星穹铁道》",
        "aliases": [
            "崩坏：星穹铁道",
            "崩坏:星穹铁道",
            "星穹铁道",
            "星铁",
            "崩铁",
            "星穹",
            "starrail",
            "star rail",
            "hsr",
        ],
        "processes": ["StarRail.exe"],
    },
    {
        "label": "三月七小助手",
        "aliases": ["三月七小助手", "三月七", "小助手", "m7a"],
        "processes": ["March7th Assistant.exe", "March7th Launcher.exe"],
    },
    {
        "label": "MAA",
        "aliases": ["maa"],
        "processes": ["MAA.exe"],
    },
    {
        # 《明日方舟》跑在模拟器里，所以这里关的是模拟器：实例 + 主程序
        "label": "MuMu 模拟器（《明日方舟》跑在里面）",
        "aliases": ["mumu", "mumu模拟器", "模拟器", "明日方舟", "方舟", "arknights"],
        "action": "mumu_shutdown",
        # 这些只是"用来核对状态"的进程，不是靠杀它们来关模拟器
        "verify": ["MuMuNxMain.exe", "MuMuNxService.exe", "MuMuRemoteService.exe"],
    },
]

MUMU_MAIN = "MuMuNxMain.exe"
MUMU_SERVICES = ("MuMuNxService.exe", "MuMuRemoteService.exe")

# 永久拒绝：关它们等于关掉 Veyra 自己或系统
DENY = (
    "pythonw.exe",
    "veyra.exe",
    "python.exe",
    "explorer.exe",
    "winlogon.exe",
    "csrss.exe",
    "wininit.exe",
    "services.exe",
    "lsass.exe",
    "smss.exe",
    "svchost.exe",
    "dwm.exe",
)


def _cfg(ctx) -> dict:
    conf = dict(DEFAULTS)
    if ctx is not None:
        try:
            conf.update({k: v for k, v in dict(ctx.config).items() if v is not None})
        except Exception:  # noqa: BLE001
            pass
    return conf


def _extra_allowed(conf: dict) -> set[str]:
    raw = str(conf.get("allow_extra") or "")
    return {item.strip().lower() for item in raw.replace("，", ",").split(",") if item.strip()}


# —— 进程 / 窗口 ——


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def processes() -> list[dict]:
    """(pid, exe) 列表。用 Toolhelp 快照，不依赖 psutil。"""
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == wintypes.HANDLE(-1).value:
        return []
    found: list[dict] = []
    entry = _PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
    try:
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            found.append({"pid": int(entry.th32ProcessID), "exe": str(entry.szExeFile)})
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    return found


def _windows() -> list[dict]:
    """有标题的顶层窗口：hwnd / pid / title。"""
    user32 = ctypes.windll.user32
    items: list[dict] = []
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        items.append({"hwnd": hwnd, "pid": int(pid.value), "title": buf.value})
        return True

    user32.EnumWindows(proc_type(_cb), 0)
    return items


def _post_close(hwnd) -> bool:
    try:
        return bool(ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0))
    except Exception:  # noqa: BLE001
        return False


def _terminate(pid: int) -> bool:
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
    if not handle:
        return False
    try:
        return bool(kernel32.TerminateProcess(handle, 1))
    finally:
        kernel32.CloseHandle(handle)


def _running(names: set[str]) -> list[dict]:
    lowered = {name.lower() for name in names}
    return [item for item in processes() if item["exe"].lower() in lowered]


# —— MuMuManager 定位（不写死任何人的盘符）——

MUMU_MANAGER = "MuMuManager.exe"
MUMU_PROCESS_NAMES = {"mumunxmain.exe", "mumuplayer.exe"}


def _process_image_path(pid: int) -> str:
    """进程完整路径（QueryFullProcessImageNameW）；拿不到返回空串。"""
    if not sys.platform.startswith("win"):
        return ""
    kernel32 = ctypes.windll.kernel32
    # PROCESS_QUERY_LIMITED_INFORMATION（Vista+）；老系统退回 QUERY_INFORMATION
    handle = kernel32.OpenProcess(0x1000, False, int(pid))
    if not handle:
        handle = kernel32.OpenProcess(0x0400, False, int(pid))
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    except Exception:  # noqa: BLE001
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _mumu_process_candidates() -> list[Path]:
    """从正在跑的 MuMuNxMain.exe / MuMuPlayer.exe 所在目录推 MuMuManager.exe。"""
    found: list[Path] = []
    try:
        running = [p for p in processes() if str(p.get("exe", "")).lower() in MUMU_PROCESS_NAMES]
    except Exception:  # noqa: BLE001 - 枚举失败就当没有
        return found
    for proc in running:
        image = _process_image_path(int(proc.get("pid") or 0))
        if not image:
            continue
        exe = Path(image)
        for candidate in (
            exe.parent / MUMU_MANAGER,
            exe.parent.parent / "nx_main" / MUMU_MANAGER,
        ):
            if candidate.is_file():
                found.append(candidate)
    return found


def _mumu_common_candidates() -> list[Path]:
    """常见安装目录 + PATH；不写死具体盘符。"""
    found: list[Path] = []
    # 每个盘符顶层的便携目录（MuMu 允许装到任意盘，扫一遍存在的盘符，不做全盘搜索）
    for letter in "CDEFGHIJ":
        drive = Path(f"{letter}:/")
        if not drive.is_dir():
            continue
        for relative in (
            "MuMuPlayer/nx_main/MuMuManager.exe",
            "MuMuPlayer-12.0/nx_main/MuMuManager.exe",
            "MuMuPlayer-12.0/shell/MuMuManager.exe",
            "MuMu Player 12/shell/MuMuManager.exe",
            "MuMu Player 12/nx_main/MuMuManager.exe",
        ):
            candidate = drive / relative
            if candidate.is_file():
                found.append(candidate)

    roots: list[Path] = []
    for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        raw = os.environ.get(key)
        if raw:
            roots.append(Path(raw) / "Netease")
    patterns = (
        "MuMuPlayer*/nx_main/MuMuManager.exe",
        "MuMuPlayer*/shell/MuMuManager.exe",
        "MuMu Player 12/shell/MuMuManager.exe",
        "MuMu Player 12/nx_main/MuMuManager.exe",
    )
    for root in roots:
        for pattern in patterns:
            try:
                found.extend(sorted(root.glob(pattern)))
            except OSError:
                continue
    return found


def _resolve_mumu_manager(configured: str) -> str:
    """按 手动配置 → 运行中进程目录 → PATH/常见目录 找 MuMuManager.exe。

    都找不到返回空串；调用方负责给「去扩展页手动填写」的提示。
    """
    text = str(configured or "").strip().strip('"')
    if text:
        path = Path(text)
        if path.is_file():
            return str(path)
    for candidate in _mumu_process_candidates():
        if candidate.is_file():
            return str(candidate)
    found = shutil.which("MuMuManager")
    if found:
        return str(Path(found))
    for candidate in _mumu_common_candidates():
        if candidate.is_file():
            return str(candidate)
    return ""


# —— 名称匹配 ——


def resolve(word: str) -> tuple[dict | None, str]:
    """把用户说的话对到 TARGETS 里的一条。返回 (条目, 错误话)。"""
    text = str(word or "").strip().lower()
    if not text:
        return None, "要关哪个？"
    # 先按进程名直接匹配（比如他直接说 StarRail.exe）
    for item in TARGETS:
        for name in item.get("processes") or []:
            if name.lower() in text or Path(name).stem.lower() in text:
                return item, ""
    hits = [item for item in TARGETS if any(alias.lower() in text for alias in item["aliases"])]
    if not hits:
        known = "、".join(item["aliases"][0] for item in TARGETS)
        return None, f"我不确定「{word}」指的是哪个程序。我认得这些：{known}。"
    if len(hits) > 1:
        labels = "；".join(item["label"] for item in hits)
        return None, f"「{word}」同时像 {labels}，说具体一点。"
    return hits[0], ""


def _denied(item: dict) -> str:
    for name in item.get("processes") or []:
        if name.lower() in DENY:
            return f"「{name}」不能关（关掉它等于关掉这台机器上的东西）。"
    return ""


def _game_busy() -> str:
    lock = current()
    holder = str(lock.get("game") or "")
    pid = int(lock.get("pid") or 0)
    if holder and pid and alive(pid):
        return (
            f"「{holder}」的任务正在跑（pid={pid}），先把任务停了再关，"
            "别把游戏从底下抽走。"
        )
    return ""


# —— 工具 ——


def app_find(keyword: str = "", ctx=None) -> str:
    """看看某个程序现在在不在跑（按 exe 名或窗口标题找）。"""
    conf = _cfg(ctx)
    word = str(keyword or "").strip().lower()
    items = processes()
    windows = _windows()
    titles: dict[int, list[str]] = {}
    for win in windows:
        titles.setdefault(win["pid"], []).append(win["title"])

    interesting = {name.lower() for item in TARGETS for name in item.get("processes") or []}
    interesting |= {name.lower() for item in TARGETS for name in item.get("verify") or []}
    interesting |= _extra_allowed(conf)

    picked = []
    for item in items:
        exe = item["exe"].lower()
        title_text = " ".join(titles.get(item["pid"]) or []).lower()
        if word:
            if word not in exe and word not in title_text:
                continue
        elif exe not in interesting:
            continue
        picked.append((item, titles.get(item["pid"]) or []))

    if not picked:
        return f"没找到「{keyword}」相关的进程。" if word else "没有我认得的目标在跑。"

    closable = {name.lower() for item in TARGETS for name in item.get("processes") or []}
    closable |= _extra_allowed(conf)
    watched = {name.lower() for item in TARGETS for name in item.get("verify") or []}

    lines = [f"找到 {len(picked)} 个："]
    for item, titles_ in picked[:25]:
        exe = item["exe"].lower()
        if exe in closable:
            tag = "（可直接关）"
        elif exe in watched:
            tag = "（只是状态进程：关模拟器请用 app_close 走 MuMuManager）"
        else:
            tag = ""
        head = f"- {item['exe']}（pid {item['pid']}）{tag}"
        if titles_:
            head += " 窗口：" + " / ".join(t[:40] for t in titles_[:2])
        lines.append(head)
    return "\n".join(lines)


def app_close(target: str = "", force: str = "", ctx=None) -> str:
    """按中文名关一个程序：先优雅关，关不掉如实说；force=true 才强杀。"""
    conf = _cfg(ctx)
    item, err = resolve(target)
    if err:
        return err
    assert item is not None
    deny = _denied(item)
    if deny:
        return deny
    busy = _game_busy()
    if busy:
        return busy

    force_flag = str(force or "").strip().lower() in ("1", "true", "yes", "y", "强制")

    if item.get("action") == "mumu_shutdown":
        return _mumu_shutdown(conf, force=force_flag)

    names = set(item.get("processes") or [])
    extra = _extra_allowed(conf)
    if extra:
        names |= {name for name in extra if name.lower() not in DENY}

    running = _running(names)
    if not running:
        return f"{item['label']} 现在没在跑。"

    pids = {proc["pid"] for proc in running}
    windows = [win for win in _windows() if win["pid"] in pids]
    for win in windows:
        _post_close(win["hwnd"])
    try:
        wait = max(1.0, min(15.0, float(conf.get("wait_seconds") or 4)))
    except (TypeError, ValueError):
        wait = 4.0
    time.sleep(wait)

    left = _running(names)
    if not left:
        return f"{item['label']} 已经关了（{'、'.join(sorted(names))}）。"

    if not force_flag:
        note = "它可能弹了确认框" if windows else "它没有窗口，没法优雅关闭"
        return (
            f"{item['label']} 还开着（{len(left)} 个进程）。{note}。\n"
            "要我强制关掉吗？（说「强制关」我再动手）"
        )

    killed = [proc for proc in left if _terminate(proc["pid"])]
    time.sleep(0.8)
    still = _running(names)
    if not still:
        return f"{item['label']} 已强制关闭（强杀 {len(killed)} 个进程）。"
    return (
        f"{item['label']} 还有 {len(still)} 个进程关不掉："
        + "、".join(f"{proc['exe']}({proc['pid']})" for proc in still[:5])
        + "。可能是权限或保护进程。"
    )


def _mumu_info(manager: Path) -> dict:
    """读 0~7 号实例的状态。读不到就返回空。"""
    info: dict[int, dict] = {}
    for index in range(8):
        try:
            proc = subprocess.run(
                [str(manager), "info", "-v", str(index)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                creationflags=CREATE_NO_WINDOW,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        text = (proc.stdout or "").strip()
        if not text.startswith("{"):
            continue
        try:
            data = json.loads(text)
        except ValueError:
            continue
        if int(data.get("error_code", -1)) == 0:
            info[index] = data
    return info


def mumu_state(manager: Path) -> dict:
    """模拟器现在的真实状态：哪些实例在跑、主程序在不在、后台服务在不在。"""
    info = _mumu_info(manager)
    running = [index for index, data in info.items() if data.get("is_process_started")]
    by_exe = {item["exe"].lower(): item for item in processes()}
    main = by_exe.get(MUMU_MAIN.lower())
    services = [by_exe[name.lower()] for name in MUMU_SERVICES if name.lower() in by_exe]
    return {
        "instances_total": len(info),
        "instances_running": running,
        "main": main,
        "services": services,
    }


def mumu_report(state: dict) -> str:
    """把状态写成三行结论。**工具说什么就是什么**，别让模型自己加工。

    2026-11-21 的教训：旧版只关了实例、没管主程序，而她照着"实例已关"说成
    「模拟器已经全部关掉了」——用户看着主窗口还在，等于被骗。
    """
    running = list(state.get("instances_running") or [])
    main = state.get("main") or {}
    services = list(state.get("services") or [])
    lines: list[str] = []
    # 注意措辞：分项里**不出现"全部关闭"**，这四个字只留给最终结论，
    # 免得模型抓半句去说"已经全关了"（2026-11-21 就是这么骗到人的）。
    lines.append(
        "实例：" + ("已关闭（没有在跑的实例）" if not running else "仍在运行 → " + "、".join(str(i) for i in running))
    )
    lines.append(
        "主程序(MuMuNxMain)：" + (f"仍在运行（pid {main.get('pid')}）" if main else "已退出")
    )
    if services:
        lines.append("后台服务：" + "、".join(str(s.get("exe")) for s in services) + "（常驻，正常，不用关）")
    ok = not running and not main
    lines.append("结论：" + ("模拟器已全部关闭" if ok else "还有东西在跑，没关干净"))
    return "\n".join(lines)


def _mumu_call(manager: Path, args: list[str], timeout: float = 60) -> dict:
    try:
        proc = subprocess.run(
            [str(manager), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"errcode": -1, "errmsg": str(exc)}
    text = (proc.stdout or "").strip()
    if not text.startswith("{"):
        return {"errcode": -1, "errmsg": text[:200] or "没有输出"}
    try:
        data = json.loads(text)
    except ValueError:
        return {"errcode": -1, "errmsg": text[:200]}
    return data if isinstance(data, dict) else {"errcode": -1, "errmsg": "看不懂的输出"}


def _mumu_shutdown(conf: dict, force: bool = False) -> str:
    """关 MuMu：先关实例，再关主程序（`MuMuManager main close`），最后**按真实进程状态**回报。"""
    configured = str(conf.get("mumu_manager") or "").strip()
    manager_path = _resolve_mumu_manager(configured)
    if not manager_path:
        extra = f"\n（现在填的是：{configured}，这个文件不存在）" if configured else ""
        return (
            "找不到 MuMuManager.exe，没法用 MuMu 自带的 CLI 关模拟器。\n"
            "请到「扩展 → app_control」把「MuMuManager.exe 路径（留空则自动探测）」填上："
            "文件通常在 <MuMu 安装目录>\\nx_main\\MuMuManager.exe。" + extra
        )
    manager = Path(manager_path)

    before = mumu_state(manager)
    steps: list[str] = []

    running = list(before.get("instances_running") or [])
    if running:
        target = ",".join(str(index) for index in running)
        result = _mumu_call(manager, ["control", "-v", target, "shutdown"])
        code = result.get("errcode")
        if code in (0, None):
            steps.append(f"已让实例 {target} 关机")
        else:
            steps.append(f"实例 {target} 关机失败（errcode={code} {result.get('errmsg') or ''}）".strip())
        time.sleep(3)

    if (before.get("main") or {}).get("pid"):
        result = _mumu_call(manager, ["main", "close"], timeout=40)
        code = result.get("errcode")
        if code in (0, None):
            steps.append("已让主程序退出")
        else:
            steps.append(f"主程序 close 失败（errcode={code} {result.get('errmsg') or ''}）".strip())
        time.sleep(2)

    after = mumu_state(manager)
    still_main = bool(after.get("main"))
    if still_main and force:
        result = _mumu_call(manager, ["main", "kill"], timeout=40)
        steps.append("主程序 close 没退，已按你的要求 kill" if result.get("errcode") in (0, None) else "主程序 kill 失败")
        time.sleep(1.5)
        after = mumu_state(manager)

    head = "\n".join(f"· {step}" for step in steps) if steps else "· 本来就没有在跑的东西"
    return head + "\n" + mumu_report(after)
