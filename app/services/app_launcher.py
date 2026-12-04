r"""按名字打开 Windows 应用：**不点图标**，直接起 Start Menu 里那个快捷方式。

为什么要有它（2026-10-27 实机教训）：让模型"看截图找图标再点"是不确定的行为 ——
说「把浏览器打开」，它照着桌面/任务栏猜坐标，点了 Steam。按名字启动是确定性的：
Start Menu 的 `.lnk` 里写的就是真名，命中就启动、没命中就诚实报错，不会误开别的程序。

匹配规则（照 dsh-orb-cordis 的 app-match 思路，代码是自己的）：
1. 先按**名字关键词**找快捷方式（`浏览器` → chrome / edge / firefox 依次试）；
2. 多个候选时按别名顺序取第一个命中的（中文口语往往不知道具体品牌）；
3. 找不到就返回 None，**绝不猜**。

窗口那边对应用 `cua_win32.matches_window()`：进程名优先、标题按词首/分段规则。
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

logger = logging.getLogger("apps")

# 口语 → 快捷方式名里的关键词（按顺序试，第一个命中就用）
ALIASES: dict[str, tuple[str, ...]] = {
    "浏览器": ("chrome", "edge", "firefox", "浏览器"),
    "browser": ("chrome", "edge", "firefox"),
    "网页": ("chrome", "edge", "firefox"),
    "上网": ("chrome", "edge", "firefox"),
    "chrome": ("chrome",),
    "谷歌浏览器": ("chrome",),
    "edge": ("edge",),
    "微软浏览器": ("edge",),
    "firefox": ("firefox",),
    "记事本": ("notepad", "记事本"),
    "notepad": ("notepad", "记事本"),
    "计算器": ("calculator", "计算器"),
    "画图": ("paint", "画图"),
    "paint": ("paint", "画图"),
    "终端": ("wt", "windows terminal", "terminal"),
    "terminal": ("wt", "windows terminal", "terminal"),
    "powershell": ("powershell",),
    "命令提示符": ("cmd", "命令提示符", "powershell"),
    "资源管理器": ("explorer", "资源管理器"),
    "文件管理器": ("explorer", "资源管理器"),
    "设置": ("settings", "设置"),
    "任务管理器": ("taskmgr", "任务管理器"),
    "微信": ("wechat", "微信"),
    "qq": ("qq",),
}

# "帮我打开浏览器" 这种整句：先剥掉动词，别拿整句去匹配
_VERBS = ("帮我", "请", "麻烦", "给我", "打开", "开一下", "启动", "运行", "open", "launch", "start")

_START_MENU_DIRS = (
    r"%ProgramData%\Microsoft\Windows\Start Menu\Programs",
    r"%APPDATA%\Microsoft\Windows\Start Menu\Programs",
)

_CACHE: dict[str, object] = {"at": 0.0, "items": []}
_CACHE_SECONDS = 60.0

# Win11 的记事本/计算器/画图是 Store 应用，Start Menu 里**没有 .lnk**（只有 exe 别名）。
# 这些补一张确定性的表：exe 走 PATH 找，URI 直接交给 shell。
BUILTIN: dict[str, str] = {
    "记事本": "notepad.exe",
    "notepad": "notepad.exe",
    "计算器": "calc.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "画图": "mspaint.exe",
    "paint": "mspaint.exe",
    "mspaint": "mspaint.exe",
    "任务管理器": "taskmgr.exe",
    "taskmgr": "taskmgr.exe",
    "资源管理器": "explorer.exe",
    "文件管理器": "explorer.exe",
    "explorer": "explorer.exe",
    "terminal": ("wt.exe", "powershell.exe"),
    "终端": ("wt.exe", "powershell.exe"),
    "wt": ("wt.exe", "powershell.exe"),
    "windows terminal": ("wt.exe", "powershell.exe"),
    "命令提示符": "cmd.exe",
    "cmd": "cmd.exe",
    "powershell": "powershell.exe",
    "设置": "ms-settings:",
    "settings": "ms-settings:",
    "控制面板": "control.exe",
    "control panel": "control.exe",
    "任务栏设置": "ms-settings:taskbar",
}


def clean_name(name: str) -> str:
    """剥掉"帮我打开"这类动词、引号、.exe 后缀。"""
    text = str(name or "").strip().strip('"').strip("'").strip()
    changed = True
    while changed:
        changed = False
        low = text.lower()
        for verb in _VERBS:
            if low.startswith(verb):
                text = text[len(verb):].strip(" ：:，,。.")
                changed = True
                break
    if text.lower().endswith(".exe"):
        text = text[:-4]
    return text.strip()


def _shortcut_dirs() -> list[Path]:
    dirs = []
    for raw in _START_MENU_DIRS:
        try:
            path = Path(os.path.expandvars(raw))
        except (KeyError, OSError):
            continue
        if path.is_dir():
            dirs.append(path)
    return dirs


def shortcuts(refresh: bool = False) -> list[tuple[str, str]]:
    """Start Menu 里所有 .lnk：(显示名, 完整路径)。结果缓存 60 秒（扫描很便宜但不是免费）。"""
    now = time.monotonic()
    if not refresh and _CACHE["items"] and now - float(_CACHE["at"]) < _CACHE_SECONDS:
        return list(_CACHE["items"])  # type: ignore[arg-type]
    items: list[tuple[str, str]] = []
    for folder in _shortcut_dirs():
        try:
            for path in folder.rglob("*.lnk"):
                items.append((path.stem, str(path)))
        except OSError:  # 某个目录没权限就跳过，别让整个功能失效
            logger.debug("扫 Start Menu 时跳过 %s", folder, exc_info=True)
    items.sort(key=lambda item: item[0].lower())
    _CACHE["items"] = items
    _CACHE["at"] = now
    logger.info("Start Menu 快捷方式：%d 个", len(items))
    return list(items)


def candidates(name: str) -> tuple[str, ...]:
    """这个名字可能对应的关键词（别名展开优先，然后是名字本身）。"""
    key = clean_name(name).lower()
    if not key:
        return ()
    alias = ALIASES.get(key)
    if alias:
        return alias
    # 「Google Chrome」这种带空格的也认：拆成词试一遍
    return (key,) + tuple(word for word in key.split() if len(word) >= 3)


def _builtin(name: str) -> tuple[str, str] | None:
    """系统级别名：exe 走 PATH 找，`ms-…:` 这类 URI 直接当目标。"""
    key = clean_name(name).lower()
    if not key:
        return None
    for candidate in (key, *[word for word in key.split() if len(word) >= 3]):
        target = BUILTIN.get(candidate)
        if not target:
            continue
        for option in (target if isinstance(target, tuple) else (target,)):
            if option.endswith(".exe"):
                found = shutil.which(option)
                if found:
                    return (Path(found).stem, found)
            else:
                return (candidate, option)
    return None


def resolve(name: str) -> tuple[str, str] | None:
    """名字 → (显示名, 启动目标)；找不到返回 None（绝不猜）。

    顺序：完整路径 → Start Menu 快捷方式（先精确、再包含）→ 系统别名表。
    """
    key = clean_name(name).lower()
    if not key:
        return None
    # 直接给完整路径也认
    if ("\\" in name or "/" in name) and Path(name).is_file():
        return (Path(name).stem, str(Path(name)))
    items = shortcuts()
    # 1) 显示名完全等于关键词（"notepad" 命中 "Notepad"）
    for wanted in candidates(name):
        exact = [item for item in items if item[0].lower() == wanted]
        if exact:
            return exact[0]
    # 2) 名称里含关键词（"Microsoft Edge" 命中 "edge"）
    for wanted in candidates(name):
        if len(wanted) < 2:
            continue
        partial = [item for item in items if wanted in item[0].lower()]
        if partial:
            return partial[0]
    # 3) 系统别名（Store 应用没有 .lnk）
    return _builtin(name)


def open_app(name: str, *, dry_run: bool = False) -> dict:
    """按名字启动一个应用。返回 {"ok", "app", "path", "launched"}。"""
    found = resolve(name)
    if found is None:
        available = "、".join(item[0] for item in shortcuts()[:8])
        return {
            "ok": False,
            "error": f"Start Menu 里没找到「{clean_name(name)}」。有这些可以试：{available}…",
        }
    display, path = found
    if dry_run:
        return {"ok": True, "app": display, "path": path, "launched": False}
    try:
        if sys.platform == "win32":
            os.startfile(path)  # noqa: S606 - 就是要起外部程序
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])  # noqa: S603, S607
        else:
            subprocess.Popen(["xdg-open", path])  # noqa: S603, S607
    except OSError as exc:
        return {"ok": False, "error": f"启动 {display} 失败：{exc}"}
    logger.info("打开应用：%s（%s）", display, path)
    return {"ok": True, "app": display, "path": path, "launched": True}


def matches_window(name: str, window: dict) -> bool:
    """这个窗口是不是刚打开的那个应用（进程名优先，其次标题）。"""
    from services import cua_win32

    words = [word for word in candidates(name) if word]
    process = str(window.get("process") or "").lower()
    title = str(window.get("title") or "")
    for word in words:
        if word and word in process:
            return True
    return any(cua_win32.title_matches(title, word) for word in words)
