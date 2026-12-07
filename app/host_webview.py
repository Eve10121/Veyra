r"""WebView2 宿主：用自带的小壳托管页面，替代 Chrome 的 `--app` 窗口。

`window_host` 是「借别人的窗口」，这里是「自己的窗口」。两边契约一致
（`open_window` / `focus_window`），`chat_web` 只按 `--host` 选，不关心实现。

宿主是 C# 写的（`tools\webview-host\host.cs`），编译产物放在 `runtime\webview\`，
不进版本库——和 `.python\` 一样，属于「跑起来需要、但可以随时重建」的东西。
首次用之前跑一次：

    powershell -ExecutionPolicy Bypass -File tools\webview-host\build.ps1

缺 exe 或 DLL 时 `available()` 返回 False，调用方自动退回 Chrome。这是兜底不是失败：
Chrome 那条路跑了很久，WebView2 只是更干净的那条（没有 `--no-sandbox` 的安全债）。
"""

from __future__ import annotations

import logging
import os
import subprocess
import time

from services import live2d_models
import window_host
from paths import DATA_DIR, WORKSPACE

logger = logging.getLogger("host_webview")

HOST_DIR = WORKSPACE / "runtime" / "webview"
HOST_EXE = HOST_DIR / "Veyra.exe"
ICON = WORKSPACE / "assets" / "app.ico"
# 桌宠窗标题：主窗标题是「Veyra · 本地对话」，两个必须能区分开 ——
# focus_window 是子串匹配，标题撞了打字热键就会把桌宠叫到前台
PET_TITLE = "Veyra · 桌宠"
# 窗口大小/位置记在这里：换版本、重建宿主都不会丢
STATE_FILE = DATA_DIR / "config" / "window.txt"

REQUIRED_DLLS = (
    "Microsoft.Web.WebView2.Core.dll",
    "Microsoft.Web.WebView2.WinForms.dll",
    "WebView2Loader.dll",
)

# WinForms 顶层窗口的类名是 WindowsForms10.Window.8.app.<hash>，前缀够用了
WINDOW_CLASS = "WindowsForms10"

# WebView2 首次启动要拉浏览器进程 + 初始化 runtime，比 Chrome 慢，给足时间
WINDOW_WAIT_SECONDS = 8.0
WINDOW_POLL_SECONDS = 0.1
# 第一次没出窗口就再拉一次（2026-11-27）：实测 8 秒超时后重开往往就成功了，
# 而回退 Chrome 会丢托盘图标（还换了个窗口宿主）。重试前等一下，让旧进程松开 userdata。
WINDOW_ATTEMPTS = 2
WINDOW_RETRY_PAUSE = 1.5


class HostUnavailable(RuntimeError):
    """宿主没构建好，或者起来了却没出窗口——调用方拿这个去回退 Chrome。"""


def missing_parts() -> list[str]:
    """还缺哪些文件；空列表表示可以直接用。"""
    missing = [name for name in REQUIRED_DLLS if not (HOST_DIR / name).is_file()]
    if not HOST_EXE.is_file():
        missing.insert(0, HOST_EXE.name)
    return missing


def available() -> bool:
    return not missing_parts()


def describe() -> str:
    """给日志看的一句话状态。"""
    missing = missing_parts()
    if missing:
        return f"未就绪（缺 {', '.join(missing)}；跑 tools\\webview-host\\build.ps1）"
    return f"就绪（{HOST_EXE}）"


def _wait_for_window(titles: list[str], timeout: float) -> bool:
    """等 WinForms 窗口真的出现。"""
    deadline = time.monotonic() + timeout
    while True:
        if window_host._match_titles(titles, WINDOW_CLASS):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(WINDOW_POLL_SECONDS)


def open_window(
    url: str,
    titles: list[str] | None = None,
    *,
    tray: bool = False,
    launcher: str | None = None,
) -> str:
    """启动宿主并等窗口出现；起不来抛 HostUnavailable，交给调用方回退。

    `tray=True` 时关窗只收进托盘，退出要右键托盘；`launcher` 是开机启动要写的那个 exe。
    """
    missing = missing_parts()
    if missing:
        raise HostUnavailable(f"缺 {', '.join(missing)}")

    window_title = titles[0] if titles else "Veyra"
    args = [str(HOST_EXE), url, window_title]
    if ICON.is_file():
        args.append(str(ICON))
    args.append(f"--state={STATE_FILE}")
    if tray:
        args.append("--tray")
        if launcher:
            args.append(f"--launcher={launcher}")
    logger.info("用 WebView2 宿主打开窗口：%s", " ".join(args))

    for attempt in range(1, WINDOW_ATTEMPTS + 1):
        try:
            process = subprocess.Popen(
                args,
                cwd=str(HOST_DIR),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            raise HostUnavailable(f"宿主启动失败：{exc}") from exc

        if titles is None:
            return "WebView2 窗口"
        if _wait_for_window(list(titles), WINDOW_WAIT_SECONDS):
            logger.info("WebView2 窗口已出现（第 %d/%d 次）", attempt, WINDOW_ATTEMPTS)
            return "WebView2 窗口"

        # 进程在、窗口不在：和 Chrome 那个坑一样，别把空进程留在后台占着 userdata
        logger.error(
            "宿主进程起来了，但 %.0f 秒内没有窗口（第 %d/%d 次），关掉它",
            WINDOW_WAIT_SECONDS,
            attempt,
            WINDOW_ATTEMPTS,
        )
        try:
            process.terminate()
            process.wait(timeout=3)
        except Exception:  # noqa: BLE001 - 关不掉也不该盖住原始错误
            logger.warning("关闭没出窗口的宿主进程失败", exc_info=True)

        if attempt < WINDOW_ATTEMPTS:
            time.sleep(WINDOW_RETRY_PAUSE)

    raise HostUnavailable(f"宿主 {WINDOW_ATTEMPTS} 次都没出窗口，回退 Chrome")


# 最近一次拉起的桌宠进程。`--pet` 那条路只把"窗口出现了"这个结果交回去（返回值是字符串），
# 进程句柄没进 Bridge，退出时就没法收 —— 所以在这里记一份，`chat_web.stop_pet()` 用。
_LAST_PET_PROC = None


def last_pet_process():
    """最近一次拉起的桌宠进程（可能已经退出），给退出收尾用。"""
    return _LAST_PET_PROC


def spawn_pet_window(
    url: str,
    *,
    title: str = PET_TITLE,
    breath_ms: float = 0.0,
    breath_drop: int = -1,
    bubble_font: float = 1.0,
    bubble_width: float = 1.0,
    pet_width: int = 0,
    pet_model: str = "",
    pet_roam_enabled: bool = True,
) -> subprocess.Popen:
    r"""只把桌宠进程拉起来，不等窗口——给「习惯」里的开关用（要能拿句柄关掉它）。

    `bubble_font` / `bubble_width` 是气泡的字号倍率与宽度倍率（1.0 = 基准），
    对应宿主自己的 `--bubble-font=` / `--bubble-width=`；等于 1.0 就不传。
    `pet_model` 是 `assets\live2d\` 下的目录名，或 `__rig__`（分件形象，默认）、
    `__static__`（老选项，已等同于分件形象）。
    """
    missing = missing_parts()
    if missing:
        raise HostUnavailable(f"缺 {', '.join(missing)}")
    # 兜底立绘换成默认头像 PNG（旧的 figure.webp 已删）：分件形象不读它，
    # Live2D 只拿它算初始尺寸 / 渲染失败时兜底。
    figure = live2d_models.STATIC_FIGURE
    if pet_model in ("", live2d_models.STATIC):
        # 「静态图」已经没有静态立绘了：有分件形象就走分件，没有才让宿主画兜底图
        pet_model = live2d_models.RIG if live2d_models.rig_json() is not None else ""
    args = [str(HOST_EXE), url, title, "--pet", f"--figure={figure}"]
    if breath_ms > 0:
        args.append(f"--breath-ms={breath_ms:g}")
    if breath_drop >= 0:
        args.append(f"--breath-drop={breath_drop}")
    if bubble_font and abs(float(bubble_font) - 1.0) > 0.001:
        args.append(f"--bubble-font={float(bubble_font):g}")
    if bubble_width and abs(float(bubble_width) - 1.0) > 0.001:
        args.append(f"--bubble-width={float(bubble_width):g}")
    if pet_model:
        # 分件形象：传 --rig=<pet.data.json>；其它值是 Live2D 目录名
        rig_path = live2d_models.rig_json() if pet_model == live2d_models.RIG else None
        if rig_path is not None:
            args.append(f"--rig={rig_path}")
        else:
            args.append(f"--pet-model={pet_model}")
    else:
        # 只给测试用的兜底：没选模型时，环境变量也能指到分件数据
        rig_env = os.environ.get("VEYRA_PET_RIG", "").strip()
        if rig_env and os.path.isfile(rig_env):
            args.append(f"--rig={rig_env}")
    if pet_width and int(pet_width) > 0:
        args.append(f"--pet-width={int(pet_width)}")
    if not pet_roam_enabled:
        args.append("--pet-roam=0")
    logger.info("打开桌宠窗口：%s", " ".join(args))
    global _LAST_PET_PROC
    try:
        proc = subprocess.Popen(
            args,
            cwd=str(HOST_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _LAST_PET_PROC = proc
        return proc
    except OSError as exc:
        raise HostUnavailable(f"桌宠窗口启动失败：{exc}") from exc


def open_pet_window(
    url: str,
    *,
    title: str = PET_TITLE,
    breath_ms: float = 0.0,
    breath_drop: int = -1,
    bubble_font: float = 1.0,
    bubble_width: float = 1.0,
    pet_width: int = 0,
    pet_model: str = "",
    pet_roam_enabled: bool = True,
) -> str:
    """启动桌宠窗口（`--pet`）并等它真的出现。

    桌宠是原生分层窗（逐像素 alpha），不是网页；`url` 只用来取 origin 做健康检查。
    标题必须和主窗区分开：`focus_window` 是子串匹配，主窗标题里有
    「Veyra · 本地对话」，桌宠窗要是也叫这个名字，打字热键就会把桌宠
    叫到前台而不是聊天窗。

    `breath_ms` / `breath_drop` 为 0 / -1 时不传，用宿主默认值；
    `bubble_font` / `bubble_width` 等于 1.0 时同样不传。
    """
    process = spawn_pet_window(
        url,
        title=title,
        breath_ms=breath_ms,
        breath_drop=breath_drop,
        bubble_font=bubble_font,
        bubble_width=bubble_width,
        pet_width=pet_width,
        pet_model=pet_model,
        pet_roam_enabled=pet_roam_enabled,
    )
    # 等窗口标题出现：分层窗也是带标题的顶层窗口，_match_titles 能认
    if _wait_for_window([title], WINDOW_WAIT_SECONDS):
        logger.info("桌宠窗口已出现")
        return "桌宠窗口"
    logger.error("桌宠宿主起来了但没有窗口，关掉它")
    try:
        process.terminate()
        process.wait(timeout=3)
    except Exception:  # noqa: BLE001 - 关不掉也别盖住原始错误
        logger.warning("关闭没出窗口的桌宠进程失败", exc_info=True)
    raise HostUnavailable("桌宠宿主起来了但没有窗口")


def wait_for_pet_window(timeout: float = 5.0, title: str = PET_TITLE) -> bool:
    """等桌宠窗出现（重开窗口后要挪回原位，得先确认它在了）。"""
    return _wait_for_window([title], timeout)


def focus_window(titles: str | list[str]) -> bool:
    """把已经开着的 WebView2 窗口叫到最前面（重复双击时用）。

    连隐藏的窗口也找：托盘模式下窗口是收起来的，重复打开应该把它叫回来，而不是再开一个。
    """
    return window_host.focus_window(titles, WINDOW_CLASS, visible_only=False)
