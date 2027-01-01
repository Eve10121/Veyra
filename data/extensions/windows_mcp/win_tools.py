"""Windows-MCP 的扩展外壳。

我们自己的 `pc_cua` 是直接调 Win32；这一套改成走 MCP 协议（stdio JSON-RPC），
由 `windows-mcp.exe` 那个进程干活。好处是截图带界面元素树、能按元素 id 点，
不用再靠像素坐标猜。
"""

from __future__ import annotations

import importlib.util
import json
import logging
import shutil
import sys
import time
from pathlib import Path

try:
    from services import mcp_client
except ImportError:  # 单独跑调试时补路径
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "app"))
    from services import mcp_client

from services import cua_win32, desktop_observation
from services.desktop_policy import Receipt, can_dispatch, confirmation_age, observation, set_observation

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
    args = [*base, "serve"]
    # MCP 客户端按名称缓存。不要让外部服务或独立调用复用免倒计时的进程。
    managed = (command in (str(BUNDLED_PYTHON), str(BUNDLED_EXE))
               and ctx is not None and can_dispatch())
    if managed:
        args.extend(["--config", str(Path(__file__).with_name("veyra.toml").resolve())])
    server = mcp_client.get("windows-veyra" if managed else "windows", command, args, call_timeout=timeout)
    if not server.alive:
        server.start()
    if managed:
        # 点击确认卡也会触发人工接管。只等这一次，不轮询、不重试，返回后再检查权限。
        age = confirmation_age()
        if age is not None and age < 1.15:
            time.sleep(1.15 - age)
    return server


_ARRAY = {"loc", "from_loc", "window_loc", "window_size", "region", "display", "args"}
_INT = {"clicks", "wheel_times", "duration", "timeout", "interval",
        "width_reference_line", "height_reference_line"}
_BOOL = {"drag", "clear", "press_enter", "use_vision", "use_dom",
         "use_annotation", "use_ui_tree", "recursive", "append", "overwrite",
         "show_hidden", "press_ctrl"}


def _coerce(name: str, value):
    if value is None or value == "":
        return None
    if name in _BOOL:
        text = str(value).strip().lower()
        if text not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
            raise ValueError(f"{name} 需要布尔值。")
        return text in {"1", "true", "yes", "on"}
    if isinstance(value, str):
        text = value.strip()
        if name in _ARRAY:
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = [int(p) for p in text.replace("，", ",").split(",")]
            if name == "display" and type(parsed) is int:
                return [parsed]
            if not isinstance(parsed, list):
                raise ValueError(f"{name} 需要数组。")
            return parsed
        if name in _INT or name == "label":
            return int(text)
    return value


def _clean(args: dict) -> dict:
    out = {}
    for key, value in args.items():
        converted = _coerce(key, value)
        if converted is not None:
            out[key] = converted
    return out


def _check_args(tool, args):
    if tool in {"Click", "Type"}:
        if ("label" in args) == ("loc" in args):
            raise ValueError("请在 label 和 loc 中提供一个明确的目标。")
        if "label" in args and (type(args["label"]) is not int or args["label"] < 0):
            raise ValueError("元素编号需要是非负整数。")
    if tool == "Move" and "loc" not in args:
        raise ValueError("请提供移动终点。")
    for key in ("loc", "from_loc", "window_loc", "window_size"):
        if key in args:
            pair = args[key]
            if not isinstance(pair, list) or len(pair) != 2 or not all(type(n) is int for n in pair):
                raise ValueError(f"{key} 需要两个整数。")
    for key in ("clicks", "wheel_times"):
        if key in args and (type(args[key]) is not int or args[key] < 1):
            raise ValueError(f"{key} 需要正整数。")
    if tool == "Scroll" and args.get("direction") not in ("up", "down", "left", "right"):
        raise ValueError("滚动方向仅支持 up、down、left、right。")


def _coordinate_frame(clean, identifier, space, *, for_click):
    if "loc" not in clean:
        if identifier or space:
            raise ValueError("观察编号和坐标系仅适用于 loc，不能与 label 混用。")
        return None
    if space == "desktop" and not identifier:
        return None
    if not identifier or space not in ("", "image"):
        raise ValueError("图内坐标需要本轮 observation_id，禁止猜测坐标系。")
    frame = observation(identifier)
    with cua_win32.physical_pixels():
        frame.validate(for_click=for_click)
    return frame


def _map_points(inventory, clean, frame, *, for_click):
    remote = desktop_observation.executor_bounds(inventory, frame.layout)
    with cua_win32.physical_pixels():
        frame.validate(for_click=for_click)
        for key in ("loc", "from_loc"):
            if key in clean:
                clean[key] = frame.point(clean[key], remote)


def _observation_stopped(tool, reason):
    action = {"Click": "点击", "Type": "输入", "Move": "移动", "Scroll": "滚动"}.get(tool, "操作")
    return Receipt("invalid", f"{reason}本轮已停止。",
                   reply=f"这次{action}未执行。{reason}请确认目标后重新发起。",
                   followup_reply=f"后续{action}未执行。{reason}")


_CONTROL_REASONS = {
    "USER_CONTROL": "你正在使用电脑，控制权在你手里。",
    "TAKEOVER_PENDING": "系统正在把控制权交给你。",
    "PHYSICAL_INPUT_HELD": "检测到键盘或鼠标按键仍被按住。",
    "CONTROL_DENIED": "桌面授权已被拒绝。",
    "CONTROL_UNAVAILABLE": "Windows-MCP 无法取得控制权，请检查桌面是否已解锁、控制服务是否可用。",
    "CONTROL_PREEMPTED": "操作过程中失去了控制权。",
}


def _control_receipt(tool, payload, *, before_action=False):
    """控制器可能返回结构化结果，也可能通过 FastMCP ToolError 返回 JSON 文本。"""
    data = payload.get("structuredContent")
    if not isinstance(data, dict) or "code" not in data:
        text = mcp_client.text_of(payload)
        if text in _CONTROL_REASONS:
            data = {"code": text}
        else:
            if not payload.get("isError") and not text.startswith("{"):
                return None
            try:
                data, _ = json.JSONDecoder().raw_decode(text[text.index("{"):])
            except ValueError:
                if not payload.get("isError"):
                    return None
                data = {"code": next((key for key in _CONTROL_REASONS if key in text), None)}
    code = data.get("code") if isinstance(data, dict) else None
    if not isinstance(code, str) or code not in _CONTROL_REASONS:
        return None
    status = data.get("status")
    status = status if isinstance(status, dict) else {}
    steps = status.get("executed_steps")
    detail = code
    if type(steps) is int and steps >= 0:
        detail += f"，已记录 {steps} 步"
    action = "点击" if tool == "Click" else "电脑操作"
    # 计数发生在底层输入返回后。中途失去控制权时，0 步也不能证明没有发出输入。
    if not before_action and (code == "CONTROL_PREEMPTED" or "executed_steps" in status
                              or (code == "CONTROL_UNAVAILABLE" and not status)):
        state = "unknown"
        reply = f"我无法确认这次{action}是否生效。{_CONTROL_REASONS[code]}请先核对目标窗口。"
    else:
        state = "denied" if code == "CONTROL_DENIED" else "paused"
        reply = f"这次{action}未执行。{_CONTROL_REASONS[code]}"
    return Receipt(state, f"{reply}（{detail}）", reply=reply)


def _call(tool: str, args: dict, ctx, *, timeout: float | None = None, observation_id="", coordinate_space=""):
    """一个动作最多发出一次。MCP 收到请求和目标应用达到预期状态分别判断。"""
    if tool != "ControlStatus" and _screen_locked():
        return LOCKED_TEXT
    try:
        clean = _clean(args)
        _check_args(tool, clean)
        frame = _coordinate_frame(clean, observation_id, coordinate_space, for_click=tool == "Click")
    except (desktop_observation.ObservationError, cua_win32.CuaUnavailable) as exc:
        return _observation_stopped(tool, str(exc))
    except (ValueError, TypeError, OverflowError) as exc:
        return Receipt("invalid", f"参数无效。{exc}")

    writing = tool in {"App", "Click", "Type", "Shortcut", "Move", "Scroll"} or (
        tool == "Clipboard" and clean.get("mode") == "set"
    )
    release = False
    try:
        server = _server(ctx)
        if tool != "ControlStatus" and _screen_locked():
            return LOCKED_TEXT
        if ctx is not None and not can_dispatch():
            return Receipt("denied", "启动服务期间权限或操作目标已变化，本次未执行。")
        release = tool != "ControlStatus"
        if frame:
            try:
                inventory = server.call("DisplayInventory", {}, timeout=10).get("result") or {}
                blocked = _control_receipt(tool, inventory, before_action=True)
                if blocked:
                    return blocked
                _map_points(inventory, clean, frame, for_click=tool == "Click")
            except (desktop_observation.ObservationError, cua_win32.CuaUnavailable) as exc:
                return _observation_stopped(tool, str(exc))
            except Exception:  # noqa: BLE001 - 不回退到原始图内坐标，不把服务端异常文本带回聊天
                return _observation_stopped(tool, "无法核对执行端的显示器坐标。")
            if _screen_locked():
                return LOCKED_TEXT
            if ctx is not None and not can_dispatch():
                return Receipt("denied", "校准期间权限或操作目标已变化，本次未执行。")
        result = server.call(tool, clean, timeout=timeout)
        payload = result.get("result") or {}
        blocked = _control_receipt(tool, payload)
        if blocked:
            return blocked
        text = mcp_client.text_of(payload)
        structured = payload.get("structuredContent") or {}
        if not isinstance(structured, dict):
            structured = {}
    except McpUnavailable as exc:
        return Receipt("error", str(exc))
    except Exception as exc:  # noqa: BLE001 - 通信异常无法证明已发送的动作被取消
        return Receipt("unknown" if writing else "error", f"Windows-MCP 通信异常。{exc}")
    finally:
        # 0.9.1 在请求返回后仍会持有键鼠。不能带着控制权等待下一轮模型或用户确认。
        if release:
            try:
                server.call("ControlStatus", {"release": True}, timeout=3)
            except Exception:  # noqa: BLE001 - 不重发动作，也不覆盖原始回执
                logging.getLogger(__name__).warning("无法确认 Windows-MCP 是否已归还控制权")

    lower = text.lower()
    if (payload.get("isError") or structured.get("success") is False or structured.get("error")
            or lower.startswith(("error ", "error:", "failed", "timed out", "no active window"))
            or (tool == "App" and ("not found" in lower or "no windows found" in lower))
            or (tool == "Click" and "click went nowhere" in lower)):
        if writing and ("timed out" in lower or "timeout" in lower or "超时" in text):
            return Receipt("unknown", text[:1500])
        reply = ""
        if tool == "Click":
            reply = ("目标窗口被对话框挡住了，这次点击没有到达目标。"
                     if "click went nowhere" in lower else
                     "点击工具返回错误，我无法确认点击是否生效。请先核对目标窗口。")
        return Receipt("error", f"Windows-MCP 报错：{text[:1500] or '没有说明'}", reply=reply)

    if not text:
        return Receipt("unknown" if writing else "error", "Windows-MCP 没有返回结果。")
    if writing:
        if tool == "Type":
            text = "已请求输入文字，请核对目标输入框。"
        return Receipt("pending", text)
    return text


# —— 工具 ——


def _screen_locked() -> bool:
    """当前会话是不是锁屏了。锁屏时截图全黑、模拟输入也进不去。"""
    try:
        from services import cua_win32

        return cua_win32.session_locked()
    except Exception:  # noqa: BLE001 - 判断不了就当没锁
        return False


LOCKED_TEXT = Receipt("paused", "当前桌面已锁定或不可用。请解锁后重新发起。")


def _local_shot(display, window, region, observation_id, *, send):
    if not can_dispatch():
        return Receipt("denied", "桌面权限已变化，未截图。")
    if _screen_locked():
        return LOCKED_TEXT
    try:
        if (not isinstance(window, str) or not isinstance(observation_id, str)
                or display is None or region is None):
            raise ValueError("请明确指定观察范围，不接受空目标。")
        previous = observation(observation_id) if observation_id else None
        frame, png = desktop_observation.capture(
            display=_coerce("display", display), window=window, region=_coerce("region", region),
            previous=previous, locate=not send,
        )
        if not can_dispatch() or _screen_locked():
            return Receipt("denied", "截图期间权限或桌面状态已改变，已丢弃图像。")
        if send:
            return (f"电脑{frame.source}截图，仅供用户查看。", png, True)
        set_observation(frame)
        return (frame.describe(), png, False)
    except (desktop_observation.ObservationError, cua_win32.CuaUnavailable) as exc:
        return _observation_stopped("Screenshot", str(exc))
    except (ValueError, TypeError, OverflowError, OSError) as exc:
        return Receipt("invalid", f"未取得指定画面。{exc}")


def win_look(ctx=None, region="", image="", display="", window="", observation_id=""):
    """只读控件和带图观察分开，限定范围的请求不得回退到整屏。"""
    try:
        want_image = _coerce("image", image)
    except ValueError as exc:
        return Receipt("invalid", str(exc))
    if want_image:
        return _local_shot(display, window, region, observation_id, send=False)
    if any(arg not in (None, "") for arg in (region, display, window, observation_id)):
        return Receipt("invalid", "控件树暂不支持限定范围，未读取其他窗口。")
    return _call("Snapshot", {"use_vision": False}, ctx, timeout=30)


def win_shot(ctx=None, display="", region="", window="", observation_id=""):
    """发图到聊天。内部观察使用 win_look(image=true)。"""
    return _local_shot(display, window, region, observation_id, send=True)


def win_click(ctx=None, label="", loc="", button="", clicks="", observation_id="", coordinate_space=""):
    return _call("Click", {"label": label, "loc": loc, "button": button or "left",
                           "clicks": clicks or 1}, ctx, observation_id=observation_id,
                 coordinate_space=coordinate_space)


def win_type(ctx=None, text="", label="", loc="", clear="", press_enter="",
             observation_id="", coordinate_space=""):
    if not text:
        return Receipt("invalid", "要给 win_type 一个 text。")
    return _call("Type", {"text": text, "label": label, "loc": loc,
                          "clear": clear, "press_enter": press_enter}, ctx,
                 observation_id=observation_id, coordinate_space=coordinate_space)


def win_scroll(ctx=None, direction="down", wheel_times="", loc="", observation_id="", coordinate_space=""):
    return _call("Scroll", {"direction": direction or "down",
                            "wheel_times": wheel_times or 3, "loc": loc,
                            "type": "horizontal" if direction in ("left", "right") else "vertical"}, ctx,
                 observation_id=observation_id, coordinate_space=coordinate_space)


def win_move(ctx=None, loc="", from_loc="", drag="", duration="", observation_id="", coordinate_space=""):
    return _call("Move", {"loc": loc, "from_loc": from_loc, "drag": drag,
                          "duration": duration}, ctx, observation_id=observation_id,
                 coordinate_space=coordinate_space)




def win_keys(ctx=None, shortcut: str = ""):
    if not shortcut:
        return Receipt("invalid", "请提供需要按下的组合键。")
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
            return _call("App", {"mode": "launch_executable", "executable": path}, ctx)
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
        return Receipt("error", "找不到 Chrome / Edge，开不了网页。")
    out = _call("App", {"mode": "launch_executable", "executable": exe, "args": [url]}, ctx)
    if isinstance(out, Receipt) and out.status == "pending":
        return Receipt("pending", "已向浏览器发送打开请求，尚未核实目标页面是否加载。")
    return out


def win_open_url(ctx=None, url: str = ""):
    """打开一个网址，或者常用站点的首页（bilibili / 知乎 / GitHub…）。"""
    sites = _web()
    raw = str(url or "").strip()
    if not raw:
        return Receipt("invalid", "请提供网址或站名。")
    target = sites.homepage_url(raw) or sites.normalize_url(raw)
    if not target:
        return Receipt("invalid", "无法识别网址或站名。")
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
    if not can_dispatch():
        return Receipt("denied", "当前会话无权查看显示器布局。")
    try:
        with cua_win32.physical_pixels():
            layout = cua_win32.monitors()
        return "\n".join(
            f"显示器 {i}（{'主屏' if m.primary else '副屏'}），物理范围 {list(m.bounds)}，"
            f"缩放 {m.dpi / 96:.0%}。region 相对此屏左上角。"
            for i, m in enumerate(layout)
        )
    except cua_win32.CuaUnavailable as exc:
        return Receipt("error", str(exc))


def win_status(ctx=None):
    """ControlStatus 是较新版本才有的工具；内置 0.8.5 没有时给一句人话。"""
    out = _call("ControlStatus", {}, ctx)
    if isinstance(out, str) and "Unknown tool" in out:
        return Receipt("error", "当前 Windows-MCP 版本（如 0.8.5）不支持 ControlStatus，无法核实控制权。")
    return out
