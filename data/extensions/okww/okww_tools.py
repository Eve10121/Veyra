r"""鸣潮（OK-WW）高阶扩展适配：无头日常执行、配置查询与单键修改、状态检查与进程窗口战报截图。

核心优势：
1. 优先通过内置 Python 调用 `python -m ok.cli run_task <TaskClass> -e` 无头执行，
   不弹 OK-WW 主界面，直接复用用户在 GUI 里保存的 `working/configs/*.json` 设置；
2. 兼容老版无 `ok/cli.py` 的 OK-WW，自动回退 `main.py -t <idx> -e`；
3. 共用 `services.game_lock` 全局锁，与 MAA / M7A / 队列互斥；
4. 跑完或失败后优先抓取 `Client-Win64-Shipping.exe` 主窗口画面发到聊天。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from services import bg_tasks
from services import game_lock
from services import game_queue

logger = logging.getLogger("ext.okww")

LOCK_GAME = "wuthering_waves"
GAME_PROCESS = "Client-Win64-Shipping.exe"

DEFAULTS: dict[str, Any] = {
    "okww_dir": "",
    "feat_daily": True,
    "feat_extra": False,
    "feat_config_write": False,
    "timeout_min": 45,
    "shot_after_run": True,
}

# (任务代号 -> (任务类名, 中文名, 1-based 回退序号, 所属功能开关))
TASKS: dict[str, tuple[str, str, int, str]] = {
    "daily": ("DailyTask", "一键日常", 1, "feat_daily"),
    "tacet": ("TacetTask", "无音区", 6, "feat_daily"),
    "forgery": ("ForgeryTask", "凝素领域", 7, "feat_daily"),
    "simulation": ("SimulationTask", "模拟领域", 8, "feat_daily"),
    "nightmare": ("NightmareNestTask", "梦魇聚落", 5, "feat_daily"),
    "multi": ("MultiAccountDailyTask", "多账号日常", 10, "feat_daily"),
    "echo": ("FarmEchoTask", "刷声骸", 4, "feat_extra"),
    "cultivation": ("CultivationTask", "养成材料", 9, "feat_extra"),
    "merge_echo": ("MergeEchoTask", "声骸融合", 12, "feat_extra"),
    "enhance_echo": ("EnhanceEchoTask", "声骸强化", 13, "feat_extra"),
    "garden": ("GardenTask", "千道门扉", 15, "feat_extra"),
}

_TASK_ALIASES: dict[str, str] = {
    "一键日常": "daily",
    "日常": "daily",
    "dailytask": "daily",
    "无音区": "tacet",
    "tacettask": "tacet",
    "凝素": "forgery",
    "凝素领域": "forgery",
    "forgerytask": "forgery",
    "模拟": "simulation",
    "模拟领域": "simulation",
    "simulationtask": "simulation",
    "梦魇": "nightmare",
    "梦魇聚落": "nightmare",
    "nightmarenesttask": "nightmare",
    "多账号": "multi",
    "multiaccountdailytask": "multi",
    "刷声骸": "echo",
    "声骸": "echo",
    "farmechotask": "echo",
    "养成": "cultivation",
    "cultivationtask": "cultivation",
    "声骸融合": "merge_echo",
    "mergeechotask": "merge_echo",
    "声骸强化": "enhance_echo",
    "enhanceechotask": "enhance_echo",
    "肉鸽": "garden",
    "千道门扉": "garden",
    "gardentask": "garden",
}

# 禁止通过对话修改的敏感配置文件/键关键词
_FORBIDDEN_CONFIG_FILES = frozenset(
    {
        "game hotkey",
        "devices",
        "notification",
        "multiaccountconfigtask",
        "child_session",
        "main_window",
        "log_window",
        "_ok",
    }
)
_FORBIDDEN_KEY_TOKENS = (
    "path",
    "exe",
    "token",
    "secret",
    "password",
    "account",
    "hotkey",
    "key",
    "webhook",
    "url",
    "port",
    "shortcut",
    "mcp",
)

_PRIORITY_CONFIGS = (
    "DailyTask",
    "Basic Options",
    "TacetTask",
    "ForgeryTask",
    "SimulationTask",
    "NightmareNestTask",
    "FarmEchoTask",
    "CultivationTask",
)


def _conf(ctx: Any) -> dict[str, Any]:
    raw = getattr(ctx, "config", None) or {}
    merged = dict(DEFAULTS)
    merged.update(raw)
    return merged


def _okww_dir(conf: dict[str, Any]) -> Path | None:
    raw = str(conf.get("okww_dir") or "").strip()
    if raw:
        p = Path(raw).expanduser()
        if p.is_dir():
            return p
    # 兜底：若用户已在游戏管家 link 了 okww，尝试复用其路径
    try:
        from services import game_queue

        state = game_queue.load_state()
        entry = (state.get("games") or {}).get("okww") or {}
        linked = str(entry.get("path") or "").strip()
        if linked and Path(linked).is_dir():
            return Path(linked)
    except Exception:  # noqa: BLE001
        pass
    return None


def _python_exe(root: Path) -> Path | None:
    for rel in (
        Path("data/apps/ok-ww/python/python.exe"),
        Path("python/python.exe"),
    ):
        cand = root / rel
        if cand.is_file():
            return cand
    return None


def _working_dir(root: Path) -> Path:
    cand = root / "data/apps/ok-ww/working"
    if cand.is_dir():
        return cand
    return root


def _configs_dir(root: Path) -> Path:
    return _working_dir(root) / "configs"


def _log_file(root: Path) -> Path:
    working = _working_dir(root)
    for rel in ("logs/ok-script.log", "logs/ok-ww.log"):
        cand = working / rel
        if cand.is_file():
            return cand
    return working / "logs/ok-script.log"


def _read_version(root: Path) -> str:
    cfg_py = _working_dir(root) / "config.py"
    try:
        text = cfg_py.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    m = re.search(r'^\s*version\s*=\s*["\']([^"\']+)["\']', text, re.MULTILINE)
    return m.group(1).strip() if m else ""


def _supports_headless_cli(root: Path) -> bool:
    return (_working_dir(root) / "ok" / "cli.py").is_file()


def _resolve_task(raw: str) -> tuple[str, tuple[str, str, int, str]] | None:
    clean = str(raw or "").strip()
    if not clean:
        return "daily", TASKS["daily"]
    low = clean.lower()
    if low in TASKS:
        return low, TASKS[low]
    if low in _TASK_ALIASES:
        key = _TASK_ALIASES[low]
        return key, TASKS[key]
    if clean in _TASK_ALIASES:
        key = _TASK_ALIASES[clean]
        return key, TASKS[key]
    return None


def _prepare_env(root: Path) -> dict[str, str]:
    env = os.environ.copy()
    for var in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "PYTHONUSERBASE", "PYTHONSTARTUP"):
        env.pop(var, None)
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    tmp_dir = root / ".veyra_tmp"
    try:
        tmp_dir.mkdir(parents=True, exist_ok=True)
        env["TEMP"] = str(tmp_dir)
        env["TMP"] = str(tmp_dir)
    except OSError:
        pass
    return env


def _tail_log_lines(log_path: Path, max_lines: int = 30) -> list[str]:
    if not log_path.is_file():
        return []
    try:
        data = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [line.strip() for line in data.splitlines() if line.strip()][-max_lines:]


def _extract_error_hint(lines: list[str]) -> str:
    for line in reversed(lines):
        low = line.lower()
        if any(tok in low for tok in ("error", "exception", "traceback", "failed", "失败", "超时", "未找到")):
            return line[:180]
    return lines[-1][:180] if lines else ""


def _capture_game_shot() -> bytes:
    """优先截鸣潮主窗口（Client-Win64-Shipping.exe），找不到再兜底截桌面。"""
    if os.name != "nt":
        return b""
    try:
        from services import cua_win32, game_queue

        engine = cua_win32.CuaEngine()
        pids = [
            pid
            for pid, name, _ in game_queue._list_running_processes()
            if pid > 0 and name.lower() == GAME_PROCESS.lower()
        ]
        if pids:
            win_shot = engine.screenshot_process_window(pids, max_width=1280, max_height=720)
            if win_shot and not win_shot.get("dark"):
                wpng = win_shot.get("png")
                if isinstance(wpng, (bytes, bytearray)) and wpng:
                    return bytes(wpng)

        shot = engine.screenshot(max_width=1280, max_height=720, show_cursor=False)
        if shot.get("dark"):
            return b""
        png = shot.get("png")
        return bytes(png) if isinstance(png, (bytes, bytearray)) and png else b""
    except Exception:  # noqa: BLE001
        logger.debug("鸣潮截图失败", exc_info=True)
        return b""


def _share_shot(ctx: Any, conf: dict[str, Any]) -> str:
    if ctx is None or not conf.get("shot_after_run", True):
        return ""
    bridge = getattr(ctx, "bridge", None)
    if bridge is None:
        return ""
    png = _capture_game_shot()
    if not png:
        return ""
    try:
        from services import chat_media

        ref = chat_media.save(png, "image/png")
        url = chat_media.url(ref)
        capture = getattr(ctx, "_bg_capture", None)
        if isinstance(capture, list):
            capture.append(bytes(png))
            return url
        bridge.emit({"type": "image", "url": url})
        return url
    except Exception:  # noqa: BLE001
        logger.debug("鸣潮发送截图失败", exc_info=True)
        return ""


def _read_daily_summary(root: Path) -> str:
    path = _configs_dir(root) / "DailyTask.json"
    if not path.is_file():
        return "未找到 DailyTask.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return "DailyTask.json 解析失败"
    if not isinstance(data, dict):
        return "DailyTask.json 格式异常"
    parts = [
        f"清体力项目={data.get('Which to Farm', '?')}",
        f"无音区序号={data.get('Which Tacet Suppression to Farm', '?')}",
        f"完成后退出={data.get('Exit After Task', '?')}",
    ]
    return "，".join(parts)


def okww_status(ctx: Any = None) -> str:
    conf = _conf(ctx)
    root = _okww_dir(conf)
    if root is None:
        return "还没找到 OK-WW 目录；请先在「游戏」面板里配置 OK-WW 安装目录或先安装。"

    py_exe = _python_exe(root)
    ver = _read_version(root) or "未知"
    headless = _supports_headless_cli(root)
    lock_info = game_lock.current()
    lock_pid = int(lock_info.get("pid") or 0)
    busy_text = (
        f"运行中（{lock_info.get('game')}，pid={lock_pid}）"
        if lock_pid and game_lock.alive(lock_pid)
        else "空闲"
    )
    lines = [
        f"OK-WW 目录：{root}",
        f"版本：{ver}",
        f"Python 环境：{'就绪' if py_exe else '缺失'}（无头 CLI：{'支持' if headless else '回退 main.py'}）",
        f"日常配置：{_read_daily_summary(root)}",
        f"功能开关：日常={'开' if conf.get('feat_daily') else '关'}，耗时专项={'开' if conf.get('feat_extra') else '关'}，改配置={'开' if conf.get('feat_config_write') else '关'}",
        f"当前锁状态：{busy_text}",
    ]
    tail = _tail_log_lines(_log_file(root), max_lines=3)
    if tail:
        lines.append("最近日志：" + " | ".join(tail[-2:]))
    return "\n".join(lines)


def _iter_config_entries(cfg_dir: Path) -> list[tuple[str, str, Any]]:
    """枚举 configs/*.json 的所有标量与短列表项 [(stem, key, value)]。"""
    if not cfg_dir.is_dir():
        return []
    files = sorted(cfg_dir.glob("*.json"), key=lambda p: (p.stem not in _PRIORITY_CONFIGS, p.stem.lower()))
    out: list[tuple[str, str, Any]] = []
    for path in files:
        if path.stem.lower() in _FORBIDDEN_CONFIG_FILES:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        for k, v in data.items():
            out.append((path.stem, str(k), v))
    return out


def okww_config(query: str = "", limit: int = 30, ctx: Any = None) -> str:
    conf = _conf(ctx)
    root = _okww_dir(conf)
    if root is None:
        return "还没找到 OK-WW 目录；请先在「游戏」面板配置路径。"
    cfg_dir = _configs_dir(root)
    entries = _iter_config_entries(cfg_dir)
    if not entries:
        return f"在 {cfg_dir} 里没找到可读取的任务配置文件。"

    terms = [t.strip().lower() for t in re.split(r"[,，\s]+", str(query or "")) if t.strip()]
    cap = max(1, min(int(limit or 30), 80))

    matched: list[tuple[str, str, Any]] = []
    for stem, k, v in entries:
        if not terms:
            if stem in _PRIORITY_CONFIGS:
                matched.append((stem, k, v))
            continue
        hay = f"{stem}.{k} {v}".lower()
        if all(t in hay for t in terms):
            matched.append((stem, k, v))

    if not matched:
        return f"没找到包含「{query}」的 OK-WW 配置项。"

    lines = [f"共匹配 {len(matched)} 项（显示前 {min(len(matched), cap)} 项）："]
    for stem, k, v in matched[:cap]:
        lines.append(f"- {stem}.{k} = {json.dumps(v, ensure_ascii=False)}")
    return "\n".join(lines)


def _coerce_value(raw: str, old_val: Any) -> tuple[bool, Any, str]:
    text = str(raw).strip()
    if isinstance(old_val, bool):
        low = text.lower()
        if low in ("true", "1", "yes", "on", "开", "是"):
            return True, True, ""
        if low in ("false", "0", "no", "off", "关", "否"):
            return True, False, ""
        return False, None, "该项是布尔开关，请传 true 或 false。"
    if isinstance(old_val, int):
        try:
            return True, int(text), ""
        except ValueError:
            return False, None, "该项是整数，请传数字。"
    if isinstance(old_val, float):
        try:
            return True, float(text), ""
        except ValueError:
            return False, None, "该项是数值，请传数字。"
    if isinstance(old_val, str):
        return True, text, ""
    return False, None, "列表或对象类型不支持通过对话直接修改，请在 OK-WW 界面里调整。"


def okww_set(key: str, value: str, ctx: Any = None) -> str:
    conf = _conf(ctx)
    if not conf.get("feat_config_write", False):
        return "改配置开关没开：请在「游戏」面板打开「允许她改鸣潮配置文件」后再试。"
    root = _okww_dir(conf)
    if root is None:
        return "还没找到 OK-WW 目录；请先在「游戏」面板配置路径。"

    raw_key = str(key or "").strip()
    if "." not in raw_key:
        return "键名格式应为「文件名.键名」，例如 DailyTask.Exit After Task。先用 okww_config 查准确键名。"
    stem, field = raw_key.split(".", 1)
    stem = stem.strip()
    field = field.strip()
    if not stem or not field:
        return "键名不完整，请写成「文件名.键名」。"
    if stem.lower() in _FORBIDDEN_CONFIG_FILES or any(tok in field.lower() for tok in _FORBIDDEN_KEY_TOKENS):
        return f"拒绝修改敏感键 {stem}.{field}；请直接在 OK-WW 界面中修改。"

    cfg_path = _configs_dir(root) / f"{stem}.json"
    if not cfg_path.is_file():
        return f"找不到配置文件：{cfg_path.name}。先用 okww_config 查准确文件名。"
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return f"读取配置失败：{exc}"
    if not isinstance(data, dict) or field not in data:
        return f"{cfg_path.name} 里没有键「{field}」。先用 okww_config 确认准确键名。"

    old_val = data[field]
    ok_coerce, new_val, err = _coerce_value(value, old_val)
    if not ok_coerce:
        return err

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = cfg_path.with_suffix(f".json.{stamp}.bak")
    try:
        shutil.copy2(cfg_path, backup)
        data[field] = new_val
        cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding="utf-8")
        verify = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return f"写入配置失败：{exc}"

    if verify.get(field) != new_val:
        return f"回读校验不一致（备份：{backup.name}），请检查 {cfg_path.name}。"
    return (
        f"改好了：{stem}.{field}  {json.dumps(old_val, ensure_ascii=False)} → "
        f"{json.dumps(new_val, ensure_ascii=False)}（备份：{backup.name}，下一轮任务生效）"
    )


def _is_admin() -> bool:
    if os.name != "nt":
        return True
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def _run_elevated_windows(
    exe: Path,
    args: list[str],
    cwd: Path,
    timeout_s: int,
) -> tuple[int, bool, str]:
    """非管理员宿主下通过 ShellExecuteExW(runas) 提权运行 OK-WW，返回 (exit_code, timed_out, err_msg)。"""
    import ctypes
    from ctypes import wintypes

    SEE_MASK_NOCLOSEPROCESS = 0x00000040
    SW_HIDE = 0
    WAIT_OBJECT_0 = 0x00000000
    WAIT_TIMEOUT = 0x00000102
    ERROR_CANCELLED = 1223

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", wintypes.ULONG),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIconOrMonitor", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = (ctypes.POINTER(SHELLEXECUTEINFOW),)
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.GetProcessId.argtypes = (wintypes.HANDLE,)
    kernel32.GetProcessId.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL

    sei = SHELLEXECUTEINFOW()
    sei.cbSize = ctypes.sizeof(SHELLEXECUTEINFOW)
    sei.fMask = SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "runas"
    sei.lpFile = str(exe)
    sei.lpParameters = subprocess.list2cmdline(args)
    sei.lpDirectory = str(cwd)
    sei.nShow = SW_HIDE

    if not shell32.ShellExecuteExW(ctypes.byref(sei)):
        err = ctypes.get_last_error()
        if err == ERROR_CANCELLED:
            return -1, False, "需要管理员权限启动鸣潮，但 UAC 弹窗被取消了"
        return -1, False, f"提权启动 OK-WW 失败（Win32 错误码 {err}）"

    hproc = sei.hProcess
    if not hproc:
        return -1, False, "提权启动后未能获取进程句柄"

    try:
        pid = int(kernel32.GetProcessId(hproc) or 0)
        if pid:
            game_lock.set_pid(LOCK_GAME, pid)
        deadline = time.monotonic() + timeout_s
        while True:
            wait_res = kernel32.WaitForSingleObject(hproc, 500)
            if wait_res == WAIT_OBJECT_0:
                code = wintypes.DWORD(0)
                kernel32.GetExitCodeProcess(hproc, ctypes.byref(code))
                return int(code.value), False, ""
            if wait_res != WAIT_TIMEOUT:
                return -1, False, f"等待 OK-WW 进程异常（状态码 {wait_res}）"
            if time.monotonic() >= deadline:
                return -1, True, ""
    finally:
        kernel32.CloseHandle(hproc)


def okww_daily(task: str = "daily", ctx: Any = None, sync: bool = False) -> str:
    conf = _conf(ctx)
    # 同回合硬拦截：本回合已经真实跑过鸣潮日常，绝不再拉起第二次进程
    blocked = game_lock.reentry_block(LOCK_GAME, "okww_daily")
    if blocked:
        return blocked
    resolved = _resolve_task(task)
    if resolved is None:
        valid = "、".join(TASKS.keys())
        return f"不认识的鸣潮任务「{task}」；可选：{valid}。"
    task_key, (cls_name, label, fallback_idx, feat_key) = resolved

    if not conf.get(feat_key, False):
        hint = "允许跑鸣潮日常" if feat_key == "feat_daily" else "允许跑耗时专项任务"
        return f"鸣潮「{label}」被你在「游戏」面板里关掉了；要跑先打开「{hint}」。"

    root = _okww_dir(conf)
    if root is None:
        return "还没找到 OK-WW 目录；请先在「游戏」面板里配置 OK-WW 安装目录。"
    py_exe = _python_exe(root)
    if py_exe is None:
        return f"找不到 OK-WW 内置 Python：{root}\\data\\apps\\ok-ww\\python\\python.exe。"

    ok_lock, reason = game_lock.claim(LOCK_GAME, f"okww_daily:{task_key}")
    if not ok_lock:
        return reason or "另一个游戏脚本正在运行，请等它结束或先停止。"

    working = _working_dir(root)
    if _supports_headless_cli(root):
        cmd = [str(py_exe), "-m", "ok.cli", "run_task", cls_name, "-e"]
        mode_note = "无头模式"
    else:
        cmd = [str(py_exe), "main.py", "-t", str(fallback_idx), "-e"]
        mode_note = "兼容模式"

    bridge = getattr(ctx, "bridge", None) if ctx is not None else None
    timeout_s = max(5, int(conf.get("timeout_min") or 45)) * 60
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

    def _worker(run_ctx, update_stage=None):
        out_lines: list[str] = []
        started_wall = datetime.now()

        def _record_external(
            ok: bool, text: str, exit_code: int, error: str = "", tail_logs=None
        ) -> None:
            """对话独立触发时回写管家（队列内部调用跳过，队列自己会写）。"""
            if game_queue.in_queue_call():
                return
            try:
                game_queue.record_external_run(
                    "okww",
                    ok=ok,
                    summary=text,
                    started_at=started_wall,
                    finished_at=datetime.now(),
                    duration_s=max(0.0, time.monotonic() - started),
                    exit_code=exit_code,
                    tail_logs=tail_logs if tail_logs is not None else out_lines,
                    error=error,
                )
            except Exception:  # noqa: BLE001 - 回写失败不能影响日常结果
                logger.debug("OKWW 外部运行回写失败", exc_info=True)

        if bridge is not None:
            try:
                bridge.emit({"type": "event", "source": "okww", "text": f"开始跑鸣潮·{label}（{mode_note}），跑完发结果和截图"})
            except Exception:  # noqa: BLE001
                pass
        if callable(update_stage):
            update_stage("正在运行 OK-WW…")
        started = time.monotonic()
        proc: subprocess.Popen | None = None
        try:
            if bg_tasks.current_stopped():
                game_lock.cancel_run(LOCK_GAME)
                return {"text": "", "ok": False}
            if not _is_admin():
                if bridge is not None:
                    try:
                        bridge.emit({"type": "event", "source": "okww", "text": "需要管理员权限拉起鸣潮，请在 UAC 弹窗里点「是」"})
                    except Exception:  # noqa: BLE001
                        pass
                code, timed_out, elev_err = _run_elevated_windows(py_exe, cmd[1:], working, timeout_s)
                if bg_tasks.current_stopped():
                    game_lock.cancel_run(LOCK_GAME)
                    return {"text": "", "ok": False}
                if elev_err:
                    game_lock.cancel_run(LOCK_GAME)
                    return {"text": f"鸣潮「{label}」没跑成：{elev_err}。", "ok": False}
                if timed_out:
                    elapsed_s = max(0.0, time.monotonic() - started)
                    timeout_text = f"鸣潮「{label}」超时未完成（已超过 {timeout_s // 60} 分钟）。"
                    game_lock.finish_run(
                        LOCK_GAME,
                        exit_code=-1,
                        summary=timeout_text,
                        elapsed_s=elapsed_s,
                        status="timeout",
                        tool="okww_daily",
                    )
                    _share_shot(run_ctx, conf)
                    _record_external(False, timeout_text, -1, "timeout")
                    return {"text": timeout_text, "ok": False}
            else:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(working),
                    env=_prepare_env(root),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    creationflags=creationflags,
                )
                game_lock.set_pid(LOCK_GAME, proc.pid)
                try:
                    stdout_bytes, _ = proc.communicate(timeout=timeout_s)
                except subprocess.TimeoutExpired:
                    game_lock.kill(proc.pid)
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    if bg_tasks.current_stopped():
                        game_lock.cancel_run(LOCK_GAME)
                        return {"text": "", "ok": False}
                    elapsed_s = max(0.0, time.monotonic() - started)
                    timeout_text = (
                        f"鸣潮「{label}」超时未完成（已超过 {timeout_s // 60} 分钟），已强制停止。"
                    )
                    game_lock.finish_run(
                        LOCK_GAME,
                        exit_code=-1,
                        summary=timeout_text,
                        elapsed_s=elapsed_s,
                        status="timeout",
                        tool="okww_daily",
                    )
                    _share_shot(run_ctx, conf)
                    _record_external(False, timeout_text, -1, "timeout")
                    return {"text": timeout_text, "ok": False}

                text_out = (stdout_bytes or b"").decode("utf-8", errors="replace")
                out_lines = [line.strip() for line in text_out.splitlines() if line.strip()][-30:]
                code = int(proc.returncode or 0)

            if bg_tasks.current_stopped():
                game_lock.cancel_run(LOCK_GAME)
                return {"text": "", "ok": False}
            elapsed_s = max(0.0, time.monotonic() - started)
            elapsed_min = round(elapsed_s / 60.0, 1)

            shot = _share_shot(run_ctx, conf)
            shot_note = "\n（截图已经发到聊天里了）" if shot else ""

            if code == 0:
                result_text = f"鸣潮日常跑完了，用时 {elapsed_min} 分钟（退出码 0）。任务：{label}（{cls_name}）。{shot_note}"
                game_lock.finish_run(
                    LOCK_GAME,
                    exit_code=0,
                    summary=result_text,
                    elapsed_s=elapsed_s,
                    status="success",
                    tool="okww_daily",
                )
                _record_external(True, result_text, 0)
                return {"text": result_text, "ok": True}

            log_tail = _tail_log_lines(_log_file(root), max_lines=20)
            hint = _extract_error_hint(out_lines) or _extract_error_hint(log_tail) or "未知错误"
            result_text = f"鸣潮「{label}」没跑成（退出码 {code}，用时 {elapsed_min} 分钟）：{hint}{shot_note}"
            game_lock.finish_run(
                LOCK_GAME,
                exit_code=code,
                summary=result_text,
                elapsed_s=elapsed_s,
                status="failed",
                tool="okww_daily",
            )
            _record_external(False, result_text, code, hint, log_tail or out_lines)
            return {"text": result_text, "ok": False}
        except Exception as exc:  # noqa: BLE001
            return {"text": f"启动 OK-WW 出错：{exc}", "ok": False}
        finally:
            game_lock.release(LOCK_GAME)

    if bg_tasks.should_defer(ctx, sync):
        images: list[bytes] = []
        worker_ctx = bg_tasks.background_ctx(ctx, images)
        title = f"鸣潮·{label}"

        def _bg_worker(update_stage):
            result = _worker(worker_ctx, update_stage)
            result["images"] = images
            return result

        try:
            task = bg_tasks.start(
                "game_daily",
                title,
                _bg_worker,
                game=LOCK_GAME,
                cancel_fn=lambda: okww_stop(ctx),
                bridge=bridge,
            )
        except Exception as exc:  # noqa: BLE001 - 后台线程起不来要把锁还回去
            game_lock.cancel_run(LOCK_GAME)
            game_lock.release(LOCK_GAME)
            return f"后台启动{title}失败：{exc}"
        return (
            f"已在后台启动{title}（任务编号 #{task['task_id']}），跑完后会自动把结果和截图发到聊天里；"
            "这期间可以正常聊别的，不需要等待或重复调用。"
        )

    result = _worker(ctx, None)
    return str(result.get("text") or "")


def okww_stop(ctx: Any = None) -> str:
    info = game_lock.current()
    holder = str(info.get("game") or "")
    pid = int(info.get("pid") or 0)
    if holder != LOCK_GAME or not pid:
        return "当前没有正在运行的鸣潮任务。"
    if pid == os.getpid():
        return "任务尚在准备阶段，已标记停止（未拉起游戏子进程）。"
    if game_lock.alive(pid):
        game_lock.kill(pid)
        game_lock.release(LOCK_GAME)
        return f"已停止正在运行的鸣潮任务（pid={pid}）。"
    game_lock.release(LOCK_GAME)
    return "鸣潮任务进程已经结束，已清理运行锁。"
