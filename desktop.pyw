r"""桌面版入口：双击 MineAgent.exe 后由 pythonw 跑这个文件。

    MineAgent.exe ──► pythonw desktop.pyw ──► chat_web（起服务 + 开 Chrome 应用窗口）
                                                └─ 窗口关掉 15 秒后自己退出

为什么要有这一层：pythonw 没有控制台，`sys.stdout` / `sys.stderr` 是 `None`，
`print()` 会直接抛异常。所以先把这两个流接到 `data\logs\desktop.log`，再进
`chat_web.main()`。窗口由 `chat_web` 自己打开（它有 Chrome → Edge → 默认浏览器的
回退顺序），这里只负责传参和兜底记录。

命令行版（`chat_web.py`）的行为不受影响：不传 `--exit-if-idle` 就不会自己退出。
"""

from __future__ import annotations

import ctypes
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path

# 工作区根目录（这个文件就在根上，和 .python\ / app\ / assets\ 平级）
HERE = Path(__file__).resolve().parent
APP_DIR = HERE / "app"
LOG_DIR = HERE / "data" / "logs"
LOG_FILE = LOG_DIR / "desktop.log"

# 窗口关掉这么久没心跳就退出；给 15 秒是为了容忍关闭瞬间的几帧延迟
IDLE_SECONDS = 15
MAX_LOG_BYTES = 1_000_000


def open_log() -> object:
    """把 stdout/stderr 接到日志文件，返回文件对象（保持引用别被回收）。"""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        if LOG_FILE.is_file() and LOG_FILE.stat().st_size > MAX_LOG_BYTES:
            LOG_FILE.replace(LOG_FILE.with_suffix(".log.old"))
    except OSError:
        pass
    stream = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
    sys.stdout = stream
    sys.stderr = stream
    return stream


def alert(text: str) -> None:
    """双击后如果什么都没发生，至少弹个框说清楚原因。"""
    try:
        ctypes.windll.user32.MessageBoxW(None, text, "Veyra · 启动失败", 0x10)
    except Exception:  # noqa: BLE001 - 弹框失败也不该盖住原始错误
        pass


def main() -> int:
    stream = open_log()
    stream.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} 桌面版启动 =====\n")
    stream.flush()

    try:
        if not (APP_DIR / "chat_web.py").is_file():
            raise SystemExit(f"找不到 {APP_DIR / 'chat_web.py'}，程序是不是被拆开了？")
        if str(APP_DIR) not in sys.path:
            sys.path.insert(0, str(APP_DIR))
        os.chdir(APP_DIR)

        import chat_web  # noqa: PLC0415 - 必须在改好 sys.path / cwd 之后再导入

        # --tray：关窗只收进托盘，退出用托盘右键（不再按空闲自己退）
        # 额外开关从命令行透传：--pet 开桌宠；--breath-* 调呼吸手感（重启即生效，不用重编译）
        extra = [
            item for item in sys.argv[1:]
            if item in {"--pet"} or item.startswith("--breath-")
        ]
        code = chat_web.main(["--exit-if-idle", str(IDLE_SECONDS), "--tray", *extra])
        stream.write(f"===== 退出，返回码 {code} =====\n")
        return code
    except SystemExit as exc:
        message = str(exc) or "启动被中止"
        traceback.print_exc()
        alert(message)
        return 1
    except BaseException as exc:  # noqa: BLE001 - pythonw 下没人看得见异常
        traceback.print_exc()
        alert(f"{type(exc).__name__}: {exc}\n\n详细日志：{LOG_FILE}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
