r"""窗口宿主：把「怎么开窗、怎么把窗叫回前台」关在这一个文件里。

T1 用的是 Chrome / Edge 的 `--app` 应用窗口。T2 换成 WebView2 / pywebview 时，
只需要换掉下面的两个实现，`chat_web.py` 和 `app\web\chat.html` 都不用动：

    open_window(url, profiles_dir) -> str     开窗，返回实际用的方式（给日志用）
    focus_window(title_part) -> bool          按标题把已有窗口叫到最前面

为什么参数集中在这里：这台机器上 Chromium 子进程的沙箱初始化会失败（0x80000003，
见 HANDOFF-T1 §9），所以 Chrome 和 Edge 都得带 `--no-sandbox`。两条回退分支共用
`BROWSER_ARGS` 一份定义，实际使用的参数会写进 `data\logs\chat_web.log`。
"""

from __future__ import annotations

import ctypes
import logging
import os
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

logger = logging.getLogger("window_host")

# 默认先用 Chrome 开应用窗口：这台机器上 Edge 的渲染进程容易崩（根因同 §9）。
BROWSER_CANDIDATES = (
    (
        "Chrome",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Google"
        / "Chrome"
        / "Application"
        / "chrome.exe",
    ),
    (
        "Chrome",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Google"
        / "Chrome"
        / "Application"
        / "chrome.exe",
    ),
    (
        "Chrome",
        Path(os.environ.get("LOCALAPPDATA", ""))
        / "Google"
        / "Chrome"
        / "Application"
        / "chrome.exe",
    ),
    (
        "Edge",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Microsoft"
        / "Edge"
        / "Application"
        / "msedge.exe",
    ),
    (
        "Edge",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Microsoft"
        / "Edge"
        / "Application"
        / "msedge.exe",
    ),
)

# —— 浏览器启动参数：只在这一处定义 ——
# 要改参数只改这里；launcher 和 desktop.pyw 不拼浏览器参数，所以各条路径必然一致。
BROWSER_ARGS: tuple[str, ...] = (
    # 从 Python 拉起的 Chromium 开沙箱会在启动瞬间以 0x80000003（STATUS_BREAKPOINT）
    # 退出，窗口不出现；关掉沙箱才正常。边界见 README「桌面版的安全边界」，
    # T3 对外分发前必须重新评估（换 WebView2 宿主后这条会消失）。
    "--no-sandbox",
    # 去掉「不受支持的命令行标记」黄条；它也会关掉一些检查，同样只限本机页面场景
    "--test-type",
    "--app={url}",
    "--user-data-dir={profile}",
    "--window-size=1180,900",
    "--no-first-run",
    "--no-default-browser-check",
    # profile 里留着「上次没正常退出」标志时（崩溃、断电、任务管理器结束进程），
    # Chrome 会先弹「要恢复页面吗？」，我们的 --app 窗口就再也出不来；日志却写着
    # 窗口已打开，用户双击后什么都看不到。这个开关把那个气泡按掉（实测 0.5s 弹窗
    # 消失、0.4s 正常出窗）。
    "--hide-crash-restore-bubble",
)

# 开窗后等窗口真的出现：正常冷启动 2~3 秒，超过这个时间就当没打开
WINDOW_WAIT_SECONDS = 3.0
WINDOW_POLL_SECONDS = 0.1


def browser_args(url: str, profile: Path) -> list[str]:
    """把上面的常量展开成实际命令行；{url} / {profile} 只在这里替换。"""
    return [item.format(url=url, profile=profile) for item in BROWSER_ARGS]


def _browser_candidates() -> list[tuple[str, Path]]:
    """按平台返回可用浏览器候选；Windows 沿用 BROWSER_CANDIDATES（方便测试替换）。"""
    if sys.platform == "win32":
        return list(BROWSER_CANDIDATES)
    found: list[tuple[str, Path]] = []
    if sys.platform == "darwin":
        mac_paths = (
            ("Chrome", Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")),
            ("Edge", Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")),
            ("Chromium", Path("/Applications/Chromium.app/Contents/MacOS/Chromium")),
            ("Brave", Path("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser")),
        )
        for name, exe in mac_paths:
            if exe.is_file():
                found.append((name, exe))
        return found
    for name, binary in (
        ("Chrome", "google-chrome"),
        ("Chrome", "google-chrome-stable"),
        ("Chromium", "chromium"),
        ("Chromium", "chromium-browser"),
        ("Edge", "microsoft-edge"),
        ("Brave", "brave-browser"),
    ):
        resolved = shutil.which(binary)
        if resolved:
            found.append((name, Path(resolved)))
    return found


# 认窗口=认类名+认进程+认标题前缀。进程是最后一道、也是最硬的一道：
# 光看窗口类会认错人（DSH / QQ 的窗口类都是 Chrome_WidgetWin_1）。
_CHROME_PROCESSES = ("chrome.exe", "msedge.exe", "brave.exe", "chromium.exe")
_WEBVIEW_PROCESSES = ("veyra.exe",)   # 2026-11-06：旧名 dsa-webview.exe 已从 runtime\webview 删除


def _allowed_processes(class_prefix: str) -> tuple[str, ...]:
    if (class_prefix or "").startswith("WindowsForms10"):
        return _WEBVIEW_PROCESSES
    return _CHROME_PROCESSES


def _process_name(hwnd: int) -> str:
    """这个窗口的进程可执行文件名（小写）。拿不到返回空串 —— 空串会被当成"不是我们的"。"""
    if not hasattr(ctypes, "windll"):
        return ""
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        # 64 位下不设 restype，HANDLE 会被截成 int 再喂回去 —— 必须先声明
        user32.GetWindowThreadProcessId.argtypes = (
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        )
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = (
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        )
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        handle = kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        try:
            size = wintypes.DWORD(512)
            buffer = ctypes.create_unicode_buffer(512)
            if not kernel32.QueryFullProcessImageNameW(
                handle, 0, buffer, ctypes.byref(size)
            ):
                return ""
            return os.path.basename(buffer.value).lower()
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001 - 认不出进程就按"不是我们的"处理，绝不乱认
        logger.debug("读窗口进程名失败", exc_info=True)
        return ""


def _match_titles(
    titles: list[str],
    class_prefix: str = "Chrome_WidgetWin",
    visible_only: bool = True,
) -> list[int]:
    """按标题找我们的窗口；`class_prefix` 决定认哪一类窗口类。

    默认只认 Chrome/Edge 的应用窗口（避开普通浏览器标签页）；换 WebView2 宿主时传
    `WindowsForms10`，那是 .NET WinForms 窗口的类名前缀。
    `visible_only=False` 连隐藏的也算——托盘模式窗口收起来时，重复打开要能把它叫回来。

    认三条：**标题前缀 + 窗口类 + 进程**。2026-10-28 血案：DSH 的窗口类也是
    `Chrome_WidgetWin_1`，标题是会话名「你现在接手 MineAgent（桌面版叫「旧人设名」）…」，
    旧代码用子串匹配就把 DSH 认成了我们的窗口 —— 双击 Ctrl 把 DSH 叫到前面。
    """
    if not hasattr(ctypes, "windll"):
        return []
    wanted = [item.lower() for item in titles if item]
    if not wanted:
        return []
    allowed = _allowed_processes(class_prefix)
    user32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _callback(hwnd, _lparam):  # noqa: ANN001 - Win32 回调
        if visible_only and not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        class_buffer = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_buffer, 256)
        if not _is_ours(
            buffer.value,
            class_buffer.value,
            _process_name(hwnd),
            wanted,
            class_prefix,
            allowed,
        ):
            return True
        found.append(hwnd)
        return True

    user32.EnumWindows(_callback, 0)
    return found


def _is_ours(
    title: str,
    class_name: str,
    process: str,
    wanted: list[str],
    class_prefix: str,
    allowed: tuple[str, ...] = (),
) -> bool:
    """一个窗口是不是"我们那个"（纯函数，好测；`wanted` 必须已经小写）。"""
    low = (title or "").lower()
    if not any(low.startswith(item) for item in wanted):
        return False
    if not (class_name or "").startswith(class_prefix):
        return False
    # 进程认不出来时**放行**：这一条只是多一道防线，
    # 别让它变成"连自己的窗口都认不出来"（那会让双击直接再开一个窗）。
    if allowed and process and process not in allowed:
        return False
    return True


def _raise(hwnd: int) -> bool:
    """还原并实际激活窗口；后台热键线程用 AttachThreadInput 争取前台权。"""
    from ctypes import wintypes  # Windows-only；保持模块在非 Windows 可导入

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = (
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    )
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.BringWindowToTop.argtypes = (wintypes.HWND,)
    user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.SwitchToThisWindow.argtypes = (wintypes.HWND, wintypes.BOOL)
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    target_hwnd = hwnd.value if isinstance(hwnd, ctypes.c_void_p) else int(hwnd)
    user32.PeekMessageW.argtypes = (
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
        wintypes.UINT,
    )
    user32.PeekMessageW.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = (wintypes.HWND,)
    user32.IsIconic.restype = wintypes.BOOL

    # 已经在前台：**什么也别做**。
    # 老代码是先 ShowWindow 再判断前台，所以连按 Ctrl×2 时，除了第一次，
    # 后面每一次都在对「已经在前台、尺寸没变」的窗口重复 ShowWindow ——
    # 2026-10-27 用户实测：只有反复双击才会出现「内容空白、只剩背景色和标题栏」，
    # 藏到后台再召唤一次就恢复（因为那一次触发了可见性变化）。见 §19。
    foreground = user32.GetForegroundWindow()
    if foreground == target_hwnd:
        return True

    # 只有「看不见了」（收进托盘 / 最小化）才需要 ShowWindow 把它弄回来；
    # 可见但没在前台，交给下面的 SetForegroundWindow，不要多此一举。
    if not user32.IsWindowVisible(target_hwnd) or user32.IsIconic(target_hwnd):
        user32.ShowWindow(target_hwnd, 9)  # SW_RESTORE：最小化了也能还原
        if user32.GetForegroundWindow() == target_hwnd:
            return True

    current_thread = kernel32.GetCurrentThreadId()
    foreground_thread = (
        user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
    )
    target_thread = user32.GetWindowThreadProcessId(target_hwnd, None)
    # AttachThreadInput requires the calling thread to own a message queue.
    message = wintypes.MSG()
    user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)

    attached: list[int] = []
    try:
        for thread_id in (foreground_thread, target_thread):
            if not thread_id or thread_id == current_thread or thread_id in attached:
                continue
            if user32.AttachThreadInput(current_thread, thread_id, True):
                attached.append(thread_id)

        user32.BringWindowToTop(target_hwnd)
        activated = bool(user32.SetForegroundWindow(target_hwnd))
        if not activated:
            # 保留原来的 Windows API 兜底，但不把调用成功误报成已置前。
            user32.SwitchToThisWindow(target_hwnd, True)
        actual_foreground = user32.GetForegroundWindow()
        if actual_foreground != target_hwnd:
            logger.warning(
                "前台激活未生效：target=%s actual=%s attach=%s",
                target_hwnd,
                actual_foreground,
                attached,
            )
            return False
        return True
    finally:
        for thread_id in reversed(attached):
            user32.AttachThreadInput(current_thread, thread_id, False)


def focus_window(
    titles: str | list[str],
    class_prefix: str = "Chrome_WidgetWin",
    visible_only: bool = True,
) -> bool:
    """把已经开着的窗口叫到最前面（重复双击时用）。

    Chrome 收到同一个 profile 的第二次 `--app` 时不会复用窗口，而是再开一个；
    所以调用方要先尝试这里，成功了就不该再开新窗。多个旧窗口时只留一个：
    叫出最前面那个，其余用 WM_CLOSE 关掉。
    """
    if not hasattr(ctypes, "windll"):
        return False
    if isinstance(titles, str):
        titles = [titles]
    try:
        windows = _match_titles(list(titles), class_prefix, visible_only)
        if not windows:
            return False
        if not _raise(windows[0]):
            return False
        for extra in windows[1:]:
            logger.info("关闭重复的窗口：%s", extra)
            ctypes.windll.user32.PostMessageW(extra, 0x0010, 0, 0)  # WM_CLOSE
        return True
    except Exception:  # noqa: BLE001 - 叫不出来也不该影响服务
        logger.exception("叫出已有窗口失败")
        return False


# SetWindowPos：只挪位置，不动大小、不改 Z 序、不抢焦点
SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010


def _live_window(
    titles: str | list[str],
    class_prefix: str,
    visible_only: bool,
) -> int | None:
    """按标题找第一个「不是最小化」的窗口句柄。

    为什么要挑：`IsWindowVisible` 对最小化窗口仍然返回 TRUE，而最小化窗口的
    `GetWindowRect` 给的是 -32000 那一带的假坐标（DPI 缩放下实测读到 -21333）。
    拿这种坐标去挪窗口，等于把窗口扔到屏幕外。
    """
    if not hasattr(ctypes, "windll"):
        return None
    if isinstance(titles, str):
        titles = [titles]
    windows = _match_titles(list(titles), class_prefix, visible_only=visible_only)
    if not windows:
        return None
    if not hasattr(ctypes, "windll"):
        return windows[0]
    user32 = ctypes.windll.user32
    for hwnd in windows:
        if not user32.IsIconic(hwnd):
            return hwnd
    return None   # 全都是最小化的：宁可不认，也不要假坐标


def window_rect(
    titles: str | list[str],
    class_prefix: str = "Chrome_WidgetWin",
    visible_only: bool = True,
) -> tuple[int, int, int, int] | None:
    """取窗口的屏幕矩形 (left, top, right, bottom)；找不到返回 None。

    桌宠重开（改气泡字号）要靠它把窗口挪回用户放的位置——桌宠位置没存在任何地方，
    只能现取现挪。
    """
    if not hasattr(ctypes, "windll"):
        return None
    try:
        hwnd = _live_window(titles, class_prefix, visible_only)
        if hwnd is None:
            return None
        from ctypes import wintypes  # Windows-only；保持模块在非 Windows 可导入

        user32 = ctypes.windll.user32
        user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
        user32.GetWindowRect.restype = wintypes.BOOL
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        # 兜底：退化的矩形一律不认（宁可不挪，也不要把桌宠扔到屏幕外）
        if rect.right <= rect.left or rect.bottom <= rect.top:
            return None
        if rect.left <= -10000 or rect.top <= -10000:
            return None
        return (rect.left, rect.top, rect.right, rect.bottom)
    except Exception:  # noqa: BLE001 - 拿不到位置不影响主流程
        logger.warning("读取窗口位置失败", exc_info=True)
        return None


def move_window(
    titles: str | list[str],
    x: int,
    y: int,
    class_prefix: str = "Chrome_WidgetWin",
    visible_only: bool = True,
) -> bool:
    """把窗口左上角挪到 (x, y)，大小和 Z 序都不动。返回是否成功。"""
    if not hasattr(ctypes, "windll"):
        return False
    try:
        hwnd = _live_window(titles, class_prefix, visible_only)
        if hwnd is None:
            return False
        from ctypes import wintypes  # Windows-only

        user32 = ctypes.windll.user32
        user32.SetWindowPos.argtypes = (
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        )
        user32.SetWindowPos.restype = wintypes.BOOL
        ok = user32.SetWindowPos(
            hwnd,
            0,
            int(x),
            int(y),
            0,
            0,
            SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
        )
        if not ok:
            logger.warning("挪窗口失败：hwnd=%s target=(%s,%s)", hwnd, x, y)
        return bool(ok)
    except Exception:  # noqa: BLE001
        logger.warning("挪窗口失败", exc_info=True)
        return False


def _alert(text: str) -> None:
    """pythonw 下面没有控制台，出问题只能靠弹框说清楚（双击的人看不到日志）。"""
    try:
        if hasattr(ctypes, "windll"):
            ctypes.windll.user32.MessageBoxW(None, text, "Veyra · 窗口没打开", 0x30)
    except Exception:  # noqa: BLE001 - 弹框失败也不该盖住原始错误
        logger.exception("弹框失败")


def _wait_for_window(titles: list[str], timeout: float) -> bool:
    """等我们的窗口真的出现在桌面上；等到了才算开窗成功。"""
    deadline = time.monotonic() + timeout
    while True:
        if _match_titles(titles):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(WINDOW_POLL_SECONDS)


def _terminate(process: "subprocess.Popen[bytes]") -> None:
    """关掉「起了进程但没有窗口」的浏览器，别让它占住 profile。"""
    try:
        process.terminate()
        process.wait(timeout=3)
    except Exception:  # noqa: BLE001 - 关不掉就算了，最多留个没窗口的进程
        logger.warning("关掉空窗口的浏览器进程失败", exc_info=True)


def open_window(url: str, profiles_dir: Path, titles: list[str] | None = None) -> str:
    """用 Chrome/Edge 的 --app 打开无地址栏窗口；都不行再退回默认浏览器。

    `titles` 给了就**真的等窗口出现**才返回成功。Chrome 有时候进程起来了却没有
    窗口（profile 带着「未正常关闭」标志、启动瞬间就退），这时如果只看 Popen 有没有
    抛异常就报成功，日志会写「窗口已打开」而用户双击后什么都看不到。等不到就关掉
    那个空进程、换下一个浏览器，最后退回系统默认浏览器并弹框说明。
    """
    failures: list[str] = []
    for name, exe in _browser_candidates():
        if not exe.is_file():
            continue
        profile = profiles_dir / f"browser-{name.lower()}"
        args = browser_args(url, profile)
        # 参数落日志：以后排查「为什么窗口没起来」先看这一行
        logger.info("用 %s 打开窗口，参数：%s", name, " ".join(args))
        try:
            profile.mkdir(parents=True, exist_ok=True)
            process = subprocess.Popen(
                [str(exe), *args],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            logger.warning("用 %s 打开窗口失败：%s", name, exc)
            failures.append(f"{name}：{exc}")
            continue
        if titles is None or not hasattr(ctypes, "windll"):
            # 没有标题可等（或非 Windows 无法 EnumWindows）：进程起来了就算开了
            return f"{name} 应用窗口"
        if _wait_for_window(titles, WINDOW_WAIT_SECONDS):
            logger.info("%s 窗口已出现（%.1f 秒内）", name, WINDOW_WAIT_SECONDS)
            return f"{name} 应用窗口"
        logger.error(
            "%s 进程起来了，但 %.0f 秒内没有出现窗口（可能 profile 损坏或被占用），关掉它换下一个",
            name,
            WINDOW_WAIT_SECONDS,
        )
        failures.append(f"{name}：进程起来了但没有窗口")
        _terminate(process)
    # 默认浏览器这条路径没法传参数，沙箱状态由系统浏览器自己决定——记一笔，别让人以为参数丢了
    logger.warning(
        "没能打开应用窗口（%s），回退到系统默认浏览器：%s（该路径无法传参，沙箱由浏览器自己决定）",
        "；".join(failures) or "没有可用的 Chrome/Edge",
        url,
    )
    try:
        webbrowser.open(url)
    except Exception:  # noqa: BLE001 - 连默认浏览器都打不开就只剩弹框了
        logger.exception("回退默认浏览器也失败了")
    _alert(
        "没能打开对话窗口。\n\n"
        + ("已经改用系统默认浏览器打开。\n\n" if failures else "")
        + f"地址：{url}\n\n"
        "原因：" + ("；".join(failures) if failures else "没有可用的 Chrome/Edge") + "\n"
        f"详细日志：{profiles_dir.parent / 'logs' / 'chat_web.log'}"
    )
    return "默认浏览器（应用窗口没能打开）"
