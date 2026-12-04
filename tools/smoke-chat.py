r"""冒烟测试：真的跟模型说一句话，确认「能说话」而不只是「能启动」。

之前只验证了「窗口能开、接口 200、页面能渲染」，结果第一次真对话才暴露
NO_PROXY 的坑——这个脚本就是补那一步。成本约几十 token（几分钱以内）。

    & '.python\python.exe' tools\smoke-chat.py
    & '.python\python.exe' tools\smoke-chat.py --text "用一句话介绍你自己"

退出码：0 = 成功，1 = 失败（stderr 会给出可读原因）。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import bootstrap  # noqa: E402
from agent_setup import build_agent  # noqa: E402
from agent_core.engine.context import Stimulus  # noqa: E402
from agent_core.session import SessionStore  # noqa: E402


class NoopChannel:
    """冒烟用：不真的发图片。"""

    async def send_image(self, png: bytes, *, max_width: int = 800) -> bool:
        return True


async def run(text: str) -> int:
    settings = bootstrap.load_settings(APP_DIR / ".env")
    agent = build_agent(settings)
    # 纯内存会话：不写 data\memory，不碰你的真实对话
    sessions = SessionStore()
    conversation = sessions.get("smoke:test")
    stim = Stimulus(
        session_key="smoke:test",
        text=text,
        is_owner=True,
        user_name="你",
        channel="smoke",
    )
    print(f"模型：{settings.model}｜地址：{settings.base_url}")
    print(f"你：{text}")
    try:
        reply = await agent.turn(stim, NoopChannel(), conversation)
    except Exception as exc:  # noqa: BLE001 - 冒烟脚本要把原因原样打出来
        print(f"\n❌ 失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"她：{reply.text or '（只发了个表情）'}")
    print(f"\n✅ 成功（{reply.elapsed:.1f}s）")
    return 0


def keep_console_alive() -> None:
    """GBK 控制台下打印 ✅ 会抛 UnicodeEncodeError，把一次成功的冒烟变成退出码 1。

    只放宽错误处理（编不出来的字符打成 ?），不动编码本身：这样中文照常显示，
    也不会再出现「模型答对了、脚本却说自己失败了」的假失败。
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(errors="replace")
        except Exception:  # noqa: BLE001 - 改不了字符流也得继续跑
            pass


def main(argv: list[str] | None = None) -> int:
    keep_console_alive()
    parser = argparse.ArgumentParser(description="真对话冒烟测试")
    parser.add_argument("--text", default="用一句话打个招呼，不超过十个字")
    args = parser.parse_args(argv)
    return asyncio.run(run(args.text))


if __name__ == "__main__":
    raise SystemExit(main())
