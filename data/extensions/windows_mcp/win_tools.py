"""Windows-MCP 的扩展外壳。

我们自己的 `pc_cua` 是直接调 Win32；这一套改成走 MCP 协议（stdio JSON-RPC），
由 `windows-mcp.exe` 那个进程干活。好处是截图带界面元素树、能按元素 id 点，
不用再靠像素坐标猜。
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

try:
    from services import mcp_client
except ImportError:  # 单独跑调试时补路径
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "app"))
    from services import mcp_client

WORKSPACE = Path(__file__).resolve().parents[3]
BUNDLED_EXE = WORKSPACE / "runtime" / "windows-mcp" / "windows-mcp.exe"
BUNDLED_PYTHON = WORKSPACE / "runtime" / "windows-mcp" / "python" / "python.exe"
BUNDLED_SITE = (
    WORKSPACE / "runtime" / "windows-mcp" / "python" / "Lib" / "site-packages" / "windows_mcp"
)
LOCAL_EXE = Path.home() / ".local" / "bin" / "windows-mcp.exe"


class McpUnavailable(RuntimeError):
    """没找到可用的 Windows-MCP（路径不存在 / 没装内置包）。"""


def _module_available() -> bool:
    try:
        return importlib.util.find_spec("windows_mcp") is not None
    except (ImportError, ValueError):
        return False


def _runtime_python_ready() -> bool:
    """内置的 Python 3.14 运行时（Windows-MCP 0.9.x 需要）。"""
    return BUNDLED_PYTHON.is_file() and (BUNDLED_SITE / "__init__.py").is_file()


def _resolve_command(configured: str) -> tuple[str, list[str]]:
    """按 配置 → 内置 exe → 内置 Python 3.14 → .python 模块 → PATH → 用户目录 找启动命令。"""
    text = str(configured or "").strip().strip('"')
    if text and (Path(text).is_file() or shutil.which(text)):
        return text, []
    if BUNDLED_EXE.is_file():
        return str(BUNDLED_EXE), []
    if _runtime_python_ready():
        # 安装包里带的是独立的 Python 3.14 + windows-mcp 0.9.x：
        # 用它的 python.exe -m 启动，完全不碰主程序用的 .python（3.12）。
        return str(BUNDLED_PYTHON), ["-m", "windows_mcp"]
    if _module_available():
        # 兼容旧包/开发机：windows-mcp 装在当前 .python 里
        return sys.executable, ["-m", "windows_mcp"]
    found = shutil.which("windows-mcp")
    if found:
        return found, []
    if LOCAL_EXE.is_file():
        return str(LOCAL_EXE), []
    return "", []


def _missing_message(configured: str = "") -> str:
    extra = f"\n（现在配置的是：{configured}，这个文件不存在）" if str(configured or "").strip() else ""
    return (
        "找不到 Windows-MCP，电脑操作暂时用不了。\n"
        "可以在「扩展 → windows_mcp」把 command 指到 windows-mcp.exe，"
        "或者重新安装最新版 Veyra（安装包已经内置 Windows-MCP）。" + extra
    )


def _conf(ctx) -> tuple[str, list[str], float, str]:
    cfg = {}
    if ctx is not None:
        try:
            cfg = dict(ctx.config)
        except Exception:  # noqa: BLE001
            cfg = {}
    configured = str(cfg.get("command") or "").strip()
    command, base = _resolve_command(configured)
    try:
        timeout = float(cfg.get("timeout_seconds") or 120)
    except (TypeError, ValueError):
        timeout = 120.0
    return command, base, timeout, configured


def _server(ctx) -> "mcp_client.McpServer":
    command, base, timeout, configured = _conf(ctx)
    if not command:
        raise McpUnavailable(_missing_message(configured))
    server = mcp_client.get("windows", command, [*base, "serve"], call_timeout=timeout)
    if not server.alive:
        server.start()
    return server


_ARRAY = {"loc", "from_loc", "window_loc", "window_size", "region", "display", "args"}
_INT = {"clicks", "wheel_times", "duration", "timeout", "interval",
        "width_reference_line", "height_reference_line"}
_BOOL = {"drag", "clear", "press_enter", "use_vision", "use_dom",
         "use_annotation", "use_ui_tree", "recursive", "append", "overwrite",
         "show_hidden", "press_ctrl"}


def _coerce(name: str, value):
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if text == "":
            return None
        if name in _ARRAY:
            try:
                return json.loads(text)
            except ValueError:
                return [int(float(p)) for p in text.replace("，", ",").split(",") if p.strip()]
        if name in _INT:
            try:
                return int(float(text))
            except ValueError:
                return value
        if name in _BOOL:
            return text.lower() in {"1", "true", "yes", "on"}
        if name == "label":
            try:
                return int(text)
            except ValueError:
                return text  # 有的版本 label 是字符串
    return value


def _clean(args: dict) -> dict:
    out = {}
    for key, value in args.items():
        converted = _coerce(key, value)
        if converted is not None:
            out[key] = converted
    return out


def _user_control_wait(payload: dict) -> float | None:
    """这次调用是不是被"让权"挡了；是就返回要等的秒数。"""
    structured = payload.get("structuredContent") or {}
    code = str(structured.get("code") or "")
    text = mcp_client.text_of(payload)
    if "USER_CONTROL" not in code and "USER_CONTROL" not in text:
        return None
    status = structured.get("status") or {}
    try:
        return max(1.0, min(float(status.get("wait_seconds") or 10.0), 15.0))
    except (TypeError, ValueError):
        return 10.0


def _call(tool: str, args: dict, ctx, *, want_image: bool = False, retries: int = 3,
          timeout: float | None = None, quiet: bool = False):
    """调一次 MCP 工具。

    Windows-MCP 的「让权」判断不可靠：2026-11-19 实测，主人坐在电脑前没碰键鼠、
    也从没锁屏，它照样连着三次 USER_CONTROL。这里等倒计时重试，
    但最后的说法要中性——别把「你手还在动」当成事实甩给主人。
    """
    import time

    # 锁屏/熄屏时做什么都没用：截图全黑、输入进不去，MCP 只会统一报 USER_CONTROL。
    # 先自己判断，省得把"键盘在动"这种假话丢给主人（2026-11-19 实测误判）。
    if tool not in {"ControlStatus", "PowerShell"} and _screen_locked():
        return LOCKED_TEXT

    payload: dict = {}
    for attempt in range(max(1, retries)):
        try:
            result = _server(ctx).call(tool, _clean(args), timeout=timeout)
        except McpUnavailable as exc:
            if quiet:
                raise
            return str(exc)
        except Exception as exc:  # noqa: BLE001 - 连不上/超时都要能说清楚
            if quiet:
                raise
            return (
                f"Windows-MCP 用不了：{type(exc).__name__}: {exc}\n"
                "（检查 windows-mcp.exe 路径；也可以在「扩展」里把 command 改对）"
            )
        payload = result.get("result") or {}
        wait = _user_control_wait(payload)
        if wait is None:
            break
        if attempt == max(1, retries) - 1:
            return (
                f"Windows-MCP 现在不让我操作（连续 {retries} 次 USER_CONTROL，"
                f"等了约 {wait * retries:.0f} 秒），这次没动手。"
                "它有时会把「没人动」误判成「主人在用电脑」；截图走本地，不受影响。"
            )
        time.sleep(wait + 0.5)

    text = mcp_client.text_of(payload)
    if payload.get("isError"):
        return f"Windows-MCP 报错：{text[:1500] or '（没有说明）'}"
    if not text:
        text = "（没有返回文字）"
    if want_image:
        png = mcp_client.png_of(payload)
        if png:
            return (text, png, True)
    return text


# —— 工具 ——


def _screen_locked() -> bool:
    """当前会话是不是锁屏了。锁屏时截图全黑、模拟输入也进不去。"""
    try:
        from services import cua_win32

        return cua_win32.session_locked()
    except Exception:  # noqa: BLE001 - 判断不了就当没锁
        return False


LOCKED_TEXT = (
    "电脑现在是锁屏（或熄屏）状态，我这边拿不到画面，也动不了——"
    "解锁/亮屏后跟我说一声，我马上来。"
)


def _local_shot(note: str = ""):
    """本地截图：不经过 Windows-MCP 的「让权」检查。

    截图是只读的，不碰主人的鼠标键盘，所以"主人在用电脑"不该拦它。
    2026-11-19 实测：主人明明坐在电脑前（没锁屏、没碰键鼠），
    Windows-MCP 连着三次 USER_CONTROL，她只能回"你手还在动"——纯误报。
    """
    from services import cua_win32

    meta = cua_win32.ENGINE.screenshot()
    extra = "（画面是黑的：屏幕可能锁着或熄屏）" if meta.get("dark") else ""
    # 把缩放比写进文字里：图是整屏按比例缩到 1024 宽的，模型按图上的坐标去点会点偏。
    # 2026-11-27：图按**物理**像素取、点按坐标按**逻辑**坐标算，两者在 DPI 150% 下差 1.5 倍，
    # 所以这里把两个数都写出来，scale 只用于「图上坐标 → 点按坐标」。
    scale = float(meta.get("scale") or 1.0)
    phys_w = int(meta.get("physical_w") or meta["screen_w"])
    phys_h = int(meta.get("physical_h") or meta["screen_h"])
    dpi = ""
    if (phys_w, phys_h) != (meta["screen_w"], meta["screen_h"]):
        dpi = (
            f"（物理 {phys_w}x{phys_h}，DPI 缩放 "
            f"{phys_w / float(max(1, meta['screen_w'])):.2f}x）"
        )
    border = (
        f"\n（整屏截图：图 {meta['width']}x{meta['height']}，"
        f"点按坐标系 {meta['screen_w']}x{meta['screen_h']}{dpi}，缩放 {scale:.2f}；"
        f"图上坐标 ÷ {scale:.2f} = 点按坐标）"
    )
    return (note + "截图已发出。" + extra + border, meta["png"], True)


def win_look(ctx=None, use_vision: str = "", region: str = "", image: str = ""):
    """看屏幕上的**可点元素**（UIA 元素树）；图是附带的，默认不给。

    本职不是截图 —— 它要的是窗口/按钮/输入框的 label 和 id，好让 `win_click(label=…)`
    精确点击。要看画面请用 `win_shot`。

    2026-11-21 实测（重要）：
    - MCP 的 `Snapshot` 要 **13~16 秒**（带图时返回 2.3MB 原图），而这里原来只等 8 秒
      —— 于是几乎每次都超时、退化成截图，**元素树等于从来没拿到过**。现在等 30 秒。
    - 所以要图就别等元素树：`image=true` 直接走本地整屏截图（0.6 秒）。
    - 附的图来自本地（和 win_shot 同一张），不再用 MCP 的标注图——两者尺寸/缩放不一致，
      坐标对不上，看起来就像"只截了一块"。

    已知坑：某些窗口的元素树会把 UIA 拖死（2026-11-09 实测 60 秒不返回），
    所以超时就退回截图，不硬等。
    """
    import time

    want_image = str(image or "").lower() in {"1", "true", "yes", "on"}
    t0 = time.time()

    # 要图 → 先给图（0.6 秒），不陪 Snapshot 等 15 秒
    if want_image:
        try:
            return _local_shot("")
        except Exception:  # noqa: BLE001 - 本地不行再走 MCP 的 Screenshot
            return _call("Screenshot", {}, ctx, want_image=True, timeout=20)

    tree = ""
    note = ""
    try:
        out = _call(
            "Snapshot",
            {"use_vision": False, "region": region},   # 只要元素树，不要它的截图
            ctx, want_image=False, timeout=30, quiet=True,
        )
        tree = out if isinstance(out, str) else str(out)
    except Exception as exc:  # noqa: BLE001 - Snapshot 卡住/报错就退回截图
        note = f"（界面元素树读不到：{type(exc).__name__}，用了 {time.time() - t0:.0f}s）\n"

    if not tree.strip():
        # 没元素树：退回本地整屏截图（她要"看"，总得给点东西）
        try:
            text, png, send = _local_shot(note)
            return (text, png, send)
        except Exception:  # noqa: BLE001
            shot = _call("Screenshot", {}, ctx, want_image=True, timeout=20)
            if isinstance(shot, tuple):
                return (note + str(shot[0]), shot[1], shot[2])
            return note + str(shot)
    return tree


def win_shot(ctx=None, display: str = ""):
    """整屏截图（本地，0.6 秒；不受 MCP 的「让权」误判影响）。

    图和 `win_look(image=true)` 附的是**同一张**：整屏缩到 1024 宽，
    文字里会给出缩放比；点按请用 `win_click` 的 `loc`（真实屏幕坐标）。
    """
    # 截图直接走本地：快（0.6s vs 它那边的重试 3~30s），也不受「让权」误判影响。
    # 本地起不来（理论上不会）再退回 Windows-MCP。
    try:
        return _local_shot("")
    except Exception:  # noqa: BLE001 - 本地异常就退回 MCP
        return _call("Screenshot", {"display": display}, ctx, want_image=True)

def win_click(ctx=None, label: str = "", loc: str = "", button: str = "", clicks: str = ""):
    return _call("Click", {"label": label, "loc": loc, "button": button or "left",
                           "clicks": clicks or 1}, ctx)


def win_type(ctx=None, text: str = "", label: str = "", loc: str = "",
             clear: str = "", press_enter: str = ""):
    if not text:
        return "要给 win_type 一个 text。"
    return _call("Type", {"text": text, "label": label, "loc": loc,
                          "clear": clear, "press_enter": press_enter}, ctx)


def win_scroll(ctx=None, direction: str = "down", wheel_times: str = "", loc: str = ""):
    return _call("Scroll", {"direction": direction or "down",
                            "wheel_times": wheel_times or 3, "loc": loc,
                            "type": "vertical"}, ctx)


def win_move(ctx=None, loc: str = "", from_loc: str = "", drag: str = "",
             duration: str = ""):
    return _call("Move", {"loc": loc, "from_loc": from_loc, "drag": drag,
                          "duration": duration}, ctx)


def win_keys(ctx=None, shortcut: str = ""):
    if not shortcut:
        return "要给 win_keys 一个 shortcut，比如 ctrl+s。"
    return _call("Shortcut", {"shortcut": shortcut}, ctx)


# 「浏览器 / 记事本」这种口语，Windows-MCP 的 App 认不出来（它查开始菜单的程序名）。
# 2026-11-08 实测：`App(launch, "浏览器")` 直接回 "浏览器 not found in start menu"。
_APP_ALIASES = {
    "浏览器": ["chrome.exe", "msedge.exe"],
    "edge": ["msedge.exe"],
    "chrome": ["chrome.exe"],
    "记事本": ["notepad.exe"],
    "计算器": ["calc.exe"],
    "资源管理器": ["explorer.exe"],
    "文件管理器": ["explorer.exe"],
    "终端": ["wt.exe", "cmd.exe"],
}

_EXE_HINTS = {
    "msedge.exe": [
        r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
        r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
    ],
    "chrome.exe": [
        r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
        r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    ],
    "wt.exe": [r"%LOCALAPPDATA%\Microsoft\WindowsApps\wt.exe"],
    "cmd.exe": [r"%SystemRoot%\System32\cmd.exe"],
    "notepad.exe": [r"%SystemRoot%\System32\notepad.exe"],
    "calc.exe": [r"%SystemRoot%\System32\calc.exe"],
    "explorer.exe": [r"%SystemRoot%\explorer.exe"],
}


def _resolve_exe(exe: str) -> str:
    import os
    import shutil

    for raw in _EXE_HINTS.get(exe, [exe]):
        path = os.path.expandvars(raw)
        if os.path.isfile(path):
            return path
    return shutil.which(exe) or ""


def win_app(ctx=None, mode: str = "", name: str = "", executable: str = "",
            window_size: str = "", window_loc: str = ""):
    mode = mode or "launch"
    key = (name or "").strip()
    aliases = _APP_ALIASES.get(key) or _APP_ALIASES.get(key.lower())
    if mode == "launch" and aliases:
        for exe in aliases:
            path = _resolve_exe(exe)
            if not path:
                continue
            out = _call("App", {"mode": "launch_executable", "executable": path}, ctx)
            if "not found" not in str(out).lower():
                return out
        # 一个都没启动成功，退回按名字试
    return _call("App", {"mode": mode, "name": name,
                         "executable": executable, "window_size": window_size,
                         "window_loc": window_loc}, ctx)


# —— 确定性捷径：开网址 / 站内搜索，不要靠"截图找地址栏" ——
#
# 2026-11-09 实证：让她"打开哔哩哔哩"，她用截图+点击+打字折腾了 3 分钟、
# 21 次工具调用，最后吐了个 [431, 21] 出来。这类需求本来就有固定 URL，
# 查表拼出来最稳（站点表在 app/services/web_sites.py，老 pc_cua 就是用它）。


def _web():
    try:
        from services import web_sites
    except ImportError:  # 单独跑调试
        from pathlib import Path

        sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "app"))
        from services import web_sites
    return web_sites


def _browser_exe() -> str:
    for exe in ("chrome.exe", "msedge.exe"):
        path = _resolve_exe(exe)
        if path:
            return path
    return ""


def _open_in_browser(url: str, ctx) -> str:
    exe = _browser_exe()
    if not exe:
        return "找不到 Chrome / Edge，开不了网页。"
    out = _call("App", {"mode": "launch_executable", "executable": exe,
                        "args": [url]}, ctx)
    if isinstance(out, tuple):
        return out
    return f"{out}\n（已经用浏览器打开：{url}）"


def win_open_url(ctx=None, url: str = ""):
    """打开一个网址，或者常用站点的首页（bilibili / 知乎 / GitHub…）。"""
    sites = _web()
    raw = str(url or "").strip()
    if not raw:
        return "要给 win_open_url 一个网址或站名。"
    target = sites.homepage_url(raw) or sites.normalize_url(raw)
    if not target:
        return f"「{raw}」不是能打开的网址。收录的站点有：{'、'.join(sites.known_sites())}"
    return _open_in_browser(target, ctx)


def win_search(ctx=None, site: str = "", keyword: str = ""):
    """在某个站点里搜索（拼好搜索地址直接打开，不要进站内点搜索框）。"""
    sites = _web()
    keyword = str(keyword or "").strip()
    if not keyword:
        return "要给 win_search 一个关键词。"
    target = sites.search_url(site, keyword)
    if not target:
        return (
            f"没收录「{site}」的站内搜索。收录的有：{'、'.join(sites.known_sites())}"
            f"；也可以用 win_open_url 打开首页后再搜。"
        )
    return _open_in_browser(target, ctx)


def win_wait(ctx=None, duration: str = "1"):
    return _call("Wait", {"duration": duration or 1}, ctx)


def win_waitfor(ctx=None, condition: str = "text_exists", text: str = "",
                window_name: str = "", timeout: str = ""):
    return _call("WaitFor", {"condition": condition or "text_exists", "text": text,
                             "window_name": window_name, "timeout": timeout or 10}, ctx)


def win_clipboard(ctx=None, mode: str = "get", text: str = ""):
    return _call("Clipboard", {"mode": mode or "get", "text": text}, ctx)


def win_displays(ctx=None):
    return _call("DisplayInventory", {}, ctx)


def win_status(ctx=None):
    """ControlStatus 是较新版本才有的工具；内置 0.8.5 没有时给一句人话。"""
    out = _call("ControlStatus", {}, ctx)
    if isinstance(out, str) and "Unknown tool" in out:
        return (
            "当前内置的 Windows-MCP（0.8.5）没有 ControlStatus 工具；"
            "截图、点击、输入、快捷键等其他电脑操作都正常。"
        )
    return out
