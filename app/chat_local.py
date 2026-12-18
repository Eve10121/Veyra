"""不接 QQ，直接在终端里跟这个 Agent 聊天。

用法（在 app 目录下）：

    python chat_local.py                        # 读同目录的 .env
    python chat_local.py --env D:\\qqpet\\.env     # 借用原项目的配置（只读，不写它）
    python chat_local.py --check                # 只检查配置，不进对话

它跑的是同一套内核：agent_core/dispatcher.py 只是把 QQ 消息包成 Stimulus 再交给
``agent.Agent.turn``；这里把输入输出换成终端，所以不需要 NapCat，也不需要
启动 WebSocket 服务。人设、记忆、表情、工具循环、自动执行全都照常生效。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent

# 工作区自带的是便携版 Python（.python\python312._pth）：sys.path 里没有 app\，
# 也不会自动加脚本目录；先把 app\ 放最前面，保证用的是这个副本里的 agent_core。
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from agent_core.config import ConfigError, Settings  # noqa: E402
from agent_core.llm import LLMError  # noqa: E402
from agent_core.session import SessionStore  # noqa: E402

from agent_core.engine.agent import Agent  # noqa: E402
from agent_core.engine.context import Stimulus  # noqa: E402

from agent_setup import build_agent  # noqa: E402

import bootstrap  # noqa: E402  - 三个入口共用的启动装配（含 data\config 覆盖层）

HELP = """命令：
  /reset   清空这段对话（摘要一起清）
  /ctx     看上下文用了多少
  /help    这句
  /quit    退出（直接回车也行）"""


class TerminalChannel:
    """Agent 唯一需要的渠道能力是「发图」；终端里只报一句。"""

    async def send_image(self, png: bytes, *, max_width: int = 800) -> bool:
        print(f"  [生成了一张截图 {len(png)} 字节，终端模式没有图片通道]")
        return False


async def chat(settings: Settings, agent: Agent, sessions: SessionStore) -> None:
    key = "local:me"
    conversation = sessions.get(key)
    # 终端是调试入口，不是"纯聊天"的对话界面：固定按工作任务跑，
    # 否则新会话默认的对话模式会让它少一半工具（§75）。
    conversation.mode = "work"
    print(f"会话：{key}（/help 看命令；直接回车退出）\n")

    while True:
        try:
            line = input("你 > ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        text = line.strip()
        if not text or text == "/quit":
            break

        if text == "/help":
            print(HELP)
            continue
        if text == "/reset":
            sessions.reset(key)
            print("（已清空，重新开始）")
            continue
        if text == "/ctx":
            print(
                f"（对话 {len(conversation.turns)} 条，"
                f"摘要 {len(conversation.summary)} 字）"
            )
            continue

        stim = Stimulus(
            session_key=key,
            text=text,
            channel="terminal",
        )
        try:
            from services import game_lock

            async with conversation.lock, game_lock.turn_scope(prefix="local"):
                reply = await agent.turn(stim, TerminalChannel(), conversation)
        except LLMError as exc:
            print(f"她 > （模型调用失败：{exc}）")
            continue

        usage = getattr(agent.llm, "last_usage", {}) or {}
        if usage.get("prompt_tokens"):
            agent.memory.prompt_tokens[key] = int(usage["prompt_tokens"])

        print(f"她 > {reply.text or '（这条没说话）'}")
        if reply.elapsed:
            print(f"      （{reply.elapsed:.1f}s）")

        # 窗口满了就把旧对话压成摘要，和线上一样在后台跑
        agent.memory.schedule_summary(conversation)

    for task in list(agent.memory.summary_tasks):
        await task


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="在终端里跟 Agent 聊天（不连 QQ）")
    parser.add_argument(
        "--env",
        default=".env",
        help=r"配置文件路径，默认 .env；也可以指向原项目，例如 D:\qqpet\.env",
    )
    parser.add_argument("--check", action="store_true", help="只检查配置，不进对话")
    args = parser.parse_args(argv)

    env_path = Path(args.env)
    if not env_path.is_absolute():
        env_path = Path.cwd() / env_path

    try:
        settings = bootstrap.load_settings(env_path)
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        if not (Path.cwd() / ".env").exists():
            print(
                "\n这个副本里没有 .env。两种办法：\n"
                r"  1) 借用原项目的配置（只读）：python chat_local.py --env D:\qqpet\.env"
                "\n"
                "  2) 自己建一个 app\\.env，写一行：DEEPSEEK_API_KEY=sk-..."
                "",
                file=sys.stderr,
            )
        return 2

    print("当前配置：")
    for name, value in settings.masked().items():
        print(f"  {name:<12} {value}")

    if args.check:
        print("\n配置检查通过。")
        return 0

    agent = build_agent(settings)
    sessions = bootstrap.build_session_store(settings)
    try:
        asyncio.run(chat(settings, agent, sessions))
    except KeyboardInterrupt:
        print("\n再见。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
