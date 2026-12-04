"""QQ 渠道已于 2026-11-12 取消。

原来的 `main.py` 是 NapCat + OneBot 的 QQ 机器人入口。现在产品主线只有：
  - 桌面：Veyra.exe（WebView2 窗口）
  - 手机：浏览器打开局域网 / Tailscale 地址，或安装成 PWA

保留这个文件只是为了老快捷方式/脚本点进来时给一句明确的话，不再连接 QQ。
`app\\agent_core\\` 目录仍然保留：Agent 内核、会话、记忆、工具、图片解析等
共享模块还在里面，删掉整个包会把桌面版一起弄坏；但 QQ 的收发/OneBot
服务已经不再作为入口启动。
"""

from __future__ import annotations

import sys

MESSAGE = (
    "QQ 渠道已取消。\n"
    "请用 Veyra.exe 打开桌面窗口，或运行 app\\chat_web.py 起本地网页。"
)


def main(argv: list[str] | None = None) -> int:
    print(MESSAGE, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
