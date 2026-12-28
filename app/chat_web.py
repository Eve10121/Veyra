r"""本地网页对话窗口：不开 QQ，直接在浏览器里跟 Agent 聊天。

启动（在 app 目录下）：

    & 'D:\Veyra\.python\python.exe' chat_web.py

默认 http://127.0.0.1:8765 ，启动后会自动打开浏览器。也可以双击
`网页对话.cmd`。

实现很简单：网页是 `web/chat.html`（单文件，无外部依赖），后端只用标准库
`http.server` + SSE：

    GET  /                 网页
    GET  /api/meta         名字 / 模型 / 会话条数
    GET  /api/history      当前会话的历史（刷新页面后恢复）
    GET  /api/events       SSE：status / tool / image / reply / error / reset
    POST /api/send         {"text": "..."} 开一轮对话
    POST /api/reset        清空当前会话
    POST /api/ping         页面心跳（桌面版靠它判断窗口关没关）

Agent 跑在一个独立线程的 asyncio 循环里；HTTP 线程只负责搬运事件，
所以模型思考时页面不会卡住。渠道能力只有一个 send_image——和终端版一样，
这正是"渠道只是适配层"的第二个例子。
"""

from __future__ import annotations

import argparse
import logging
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent

# 便携版 Python 的 sys.path 里没有 app\，也不会自动加脚本目录
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import host_webview  # noqa: E402  - WebView2 宿主；没构建好时自动退回 Chrome
import bootstrap  # noqa: E402  - 三个入口共用的启动装配
from agent_core.config import ConfigError  # noqa: E402
from agent_setup import build_agent  # noqa: E402
from paths import DATA_DIR, WORKSPACE  # noqa: E402
from server import router as web_router  # noqa: E402  - HTTP 路由表（server/routes_*.py）

from services import asr as asr_service  # noqa: E402
from services import auth  # noqa: E402
from services import backup as backup_service  # noqa: E402  - 数据备份（记忆/人设/配置/扩展状态）
from services import context_watcher  # noqa: E402  - Windows 桌宠轻量情境感知
from services import game_queue  # noqa: E402  - 多游戏日常队列（接入主动战报与截图推送）
from services import kb_index  # noqa: E402  - 本地知识库启动静默增量同步
from services import proactive_web  # noqa: E402  - 网页版主动开口：自己挑时机说一句
from services import scheduler as scheduler_service  # noqa: E402  - 核心定时任务与每日简报
from services import game_tasks, task_manager, task_store  # noqa: E402
from services import session_repair  # noqa: E402  - 洗掉"工具调用写进正文"的坏历史（§27.10）
from services import tts as tts_service  # noqa: E402
from services import ui_prefs  # noqa: E402
from services.chat_bridge import Bridge, WebChannel  # noqa: E402, F401
from services.idle_watchdog import (  # noqa: E402
    Heartbeat,
    already_running,
    focus_window,
    has_window,
    open_app_window,
    start_idle_watchdog,
    window_titles,
)
from services.pet_controller import (  # noqa: E402, F401
    PET_ACT_DEFAULT_MS,
    PET_ACTIONS,
    PET_ASK_MAX_OPTIONS,
    PET_ASK_QUESTION_MAX,
    PET_ASK_TIMEOUT,
    PET_CMD_QUEUE_MAX,
    PET_CMD_TTL,
    PET_CMDS,
    PET_EVENT_WINDOW,
    PET_EVENTS,
    PET_MOUTH_MAX_MS,
    PET_MOUTH_MS_MIN,
    PET_MOUTH_MS_PER_CHAR,
    PET_MOVE_TARGETS,
    PET_QUIET_MAX_MINUTES,
    PET_STATUSES,
    PET_TOOL_STATUS,
    PetController,
    compose_pet_event_text,
    decode_pet_cmd_arg,
    encode_pet_cmd_arg,
    mouth_ms_for,
    pet_style,
)
from services.remote_access import RemoteAccess  # noqa: E402
from services.session_service import (  # noqa: E402, F401
    CHAT_MODE_PROMPT,
    DESKTOP_KEY,
    SESSION_KEY,
    SessionService,
    bot_name,
    format_history,
)

logger = logging.getLogger("chat_web")


class Handler(BaseHTTPRequestHandler):
    bridge: Bridge | None = None
    heartbeat: Heartbeat | None = None
    server_version = "Veyra/1.0"

    def log_message(self, fmt: str, *args) -> None:  # 静音默认访问日志
        return

    def end_headers(self) -> None:  # noqa: N802
        """给所有响应加跨源隔离头。

        语音识别的 WASM 想开多线程，多线程要 SharedArrayBuffer，而 SAB 只在
        `crossOriginIsolated` 的页面里可用——就得这两个头。页面只加载同源资源
        （模型、wasm、表情图都是本机的），require-corp 不会挡到东西。
        """
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        # credentialless：现代 Chromium / WebView2 下仍保留 SharedArrayBuffer 所需的 crossOriginIsolated，
        # 又不会把第三方图床立绘拦成 NotSameOriginAfterDefaultedToSameOriginByCoep（require-corp 会）
        self.send_header("Cross-Origin-Embedder-Policy", "credentialless")
        super().end_headers()

    def do_GET(self) -> None:  # noqa: N802
        if not auth.guard(self):
            return
        web_router.dispatch(self, "GET")

    def do_POST(self) -> None:  # noqa: N802
        if not auth.guard(self):
            return
        web_router.dispatch(self, "POST")

    def do_PUT(self) -> None:  # noqa: N802
        if not auth.guard(self):
            return
        web_router.dispatch(self, "PUT")

    def do_DELETE(self) -> None:  # noqa: N802
        if not auth.guard(self):
            return
        web_router.dispatch(self, "DELETE")


# 浏览器候选、启动参数、开窗方式都在 window_host.py 里（T2 换宿主只改那一个文件）。


def setup_logging() -> None:
    """控制台 + data\\logs\\chat_web.log；打不开窗口时，日志里能看到卡在哪。"""
    LOG_DIR = DATA_DIR / "logs"
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = []
    # pythonw 下没有控制台，sys.stderr 是 None，别往里挂 StreamHandler
    if getattr(sys, "stderr", None) is not None:
        handlers.append(logging.StreamHandler())
    handlers.append(logging.FileHandler(LOG_DIR / "chat_web.log", encoding="utf-8"))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
    )


def pick_port(host: str, start: int, tries: int = 12) -> int:
    for offset in range(tries):
        port = start + offset
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((host, port))
            except OSError:
                continue
        return port
    raise SystemExit(f"{host}:{start}~{start + tries - 1} 都被占用了，换个端口吧")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="网页对话窗口（本地 Agent，不连 QQ）")
    parser.add_argument("--env", default=".env", help="配置文件，默认 app/.env")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true", help="不要自动打开浏览器")
    parser.add_argument(
        "--window-host",
        choices=("auto", "webview", "chrome"),
        default="auto",
        help="窗口宿主：auto=有 WebView2 就用、否则 Chrome（默认）；chrome=强制用浏览器窗口",
    )
    parser.add_argument(
        "--tray",
        action="store_true",
        help="关窗只收进托盘（要 WebView2 宿主）；退出用托盘右键，不再按空闲自动退出",
    )
    parser.add_argument(
        "--pet",
        action="store_true",
        help="再开一个透明桌宠窗（要 WebView2 宿主；Phase 2 试验开关，默认关）",
    )
    parser.add_argument(
        "--breath-ms",
        type=float,
        default=0.0,
        help="桌宠呼吸周期（毫秒），0 = 用宿主默认值",
    )
    parser.add_argument(
        "--breath-drop",
        type=int,
        default=-1,
        help="桌宠呼吸峰值的下移像素，-1 = 用宿主默认值",
    )
    parser.add_argument(
        "--exit-if-idle",
        type=float,
        default=0.0,
        help="页面超过这么多秒没报到就退出（桌面版传 15；默认关闭）",
    )
    args = parser.parse_args(argv)

    # 人设、表情包、.env 都是相对 app\ 的，先切过去，从哪里启动都行
    os.chdir(APP_DIR)
    setup_logging()

    try:
        # 基线（.env）+ 叠加 data\config；会话固定到 data\memory\sessions（bootstrap 默认）
        base_settings, settings = bootstrap.load_settings_pair(args.env)
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        logger.error("配置错误：%s", exc)
        return 2

    launcher_path = str(WORKSPACE / "Veyra.exe") if os.name == "nt" else None
    running_url = f"http://{args.host}:{args.port}/"
    titles = window_titles(settings)
    if already_running(running_url):
        print(f"\n  已经有一个在跑了：{auth.url_with_token(running_url)}")
        if args.no_open or os.name != "nt":
            print("  这个窗口可以关掉。\n")
            return 0
        # 先把已有窗口叫到前面；成功就绝不再开新窗（Chrome 不会复用 --app 窗口）
        # 叫到前面之后要复查：匹配到的可能是个同名标签页之类，人眼看不到
        if focus_window(titles) and has_window(titles):
            print("  已经把开着的窗口叫到最前面了。\n")
            logger.info("已有窗口已叫到最前面")
            return 0
        print("  没找到开着的窗口（可能被关掉了），重新打开一个。\n")
        logger.info("没找到已有窗口，重新打开")
        print(
            "  打开窗口："
            f"{open_app_window(auth.url_with_token(running_url), titles, args.window_host, tray=args.tray, launcher=launcher_path)}"
        )
        return 0

    agent = build_agent(settings)
    # 启动时先把落盘的会话洗一遍：把「工具调用写成正文」的坏轮剔掉，
    # 否则模型会一直模仿那串标记，看起来像"突然不会操作了"（§27.10）
    repaired = session_repair.scrub_files(Path(settings.session_dir))
    if repaired["turns"]:
        logger.warning(
            "启动清洗：%d 个会话文件、%d 轮工具标记（原件留在 *.bak-toolmark）",
            repaired["files"],
            repaired["turns"],
        )
    sessions = bootstrap.build_session_store(settings)
    bridge = Bridge(settings, agent, sessions, base_settings=base_settings)
    # 先核对未结执行，再开放 HTTP 与定时调度。恢复失败时禁止新委托，普通聊天仍可用。
    try:
        store = task_store.TaskStore()
        recovered = game_tasks.recover_queues(store)
        recovered += task_manager.recover_unfinished(store)
        bridge.task_store = store
        if recovered:
            logger.info("已核对 %d 条未结束的伙伴任务执行记录", recovered)
    except Exception:  # noqa: BLE001
        logger.exception("伙伴任务数据库初始化失败，已停用委托服务")
    game_queue.QUEUE.set_default_proactive(bridge._proactive, bridge=bridge)
    Handler.bridge = bridge
    # 归档完推一条 session 事件：页面会重画历史，把「以上 N 条已归档」那条分隔线补上。
    # 否则压完摘要要等下次重开窗口才看得到分界（2026-11-19）。
    if hasattr(agent.memory, "on_archived"):
        agent.memory.on_archived = lambda key: bridge.emit(
            {"type": "session", "key": key}
        )
        logger.info("记忆归档：页面会自动刷新归档分隔线")
    if hasattr(agent.memory, "on_facts_added"):
        agent.memory.on_facts_added = lambda key, items: bridge.emit(
            {"type": "memory_saved", "key": key, "items": items}
        )
    # 手机访问：偏好开着就顺手把额外监听拉起来（主服务仍然只绑 127.0.0.1）
    bridge.remote = RemoteAccess()
    # 工具一开始跑就把状态推给桌宠（ExtToolRegistry.run 是所有工具的唯一入口）
    if hasattr(agent.tools, "on_tool"):
        agent.tools.on_tool = bridge.note_tool
        logger.info("桌宠状态：工具事件已接入（每次调用会记一行「工具：X → 状态 Y」）")
    else:
        logger.warning("桌宠状态：工具表没有 on_tool，桌宠只会停在 think/work")
    heartbeat = Heartbeat(args.exit_if_idle)
    Handler.heartbeat = heartbeat

    port = pick_port(args.host, args.port)
    server = ThreadingHTTPServer((args.host, port), Handler)
    server.daemon_threads = True
    bridge.server = server
    bridge.heartbeat = heartbeat
    if ui_prefs.load().get("remote_access"):
        bridge.remote.start(Handler)
    url = f"http://{args.host}:{port}/"
    private_url = auth.url_with_token(url)

    print(f"\n  对话窗口：{private_url}")
    print(f"  模型：{settings.model}｜人设：{bot_name(settings)}")
    if args.tray:
        print("  关掉窗口只是收进托盘；退出请右键托盘图标。")
    else:
        print("  这个窗口就是服务本体，聊的时候留着它；关掉它程序才退出。")
    print("  手动在浏览器打开时用上面带 ?t= 的地址（去掉就 401）。\n")
    logger.info("服务已启动：%s", url)
    logger.info("窗口宿主：--window-host %s；WebView2 %s", args.window_host, host_webview.describe())

    # 自动备份：超过 7 天没备份就打一份（记忆/人设/配置/扩展状态，通常不到 1 MB）。
    # 扔在守护线程里：压缩几秒也好、失败也好，都不能拖慢或拖垮启动。
    def _auto_backup() -> None:
        try:
            item = backup_service.ensure_recent()
            if item:
                logger.info("自动备份完成：%s（%.2f MB，%d 个文件）",
                            item["name"], item["mb"], item["files"])
        except Exception:  # noqa: BLE001 - 备份是保险，不是必需品
            logger.warning("自动备份没做成", exc_info=True)

    threading.Thread(target=_auto_backup, name="auto-backup", daemon=True).start()
    kb_index.sync_all_async(settings=settings)

    # 主动开口：每分钟问一次「该不该由她先说话」（决策在 services\proactive_web.py）。
    # 默认关闭；会话开关在页面上，状态存 data\config\proactive.json。
    def _proactive_watch() -> None:
        while True:
            time.sleep(60)
            try:
                bridge._proactive_tick()
            except Exception:  # noqa: BLE001 - 她主动说话失败不影响任何正常对话
                logger.warning("主动开口检查出错", exc_info=True)

    logger.info(
        "主动开口：%s（每分钟检查一次；会话开关在页面上）",
        "开" if proactive_web.load()["enabled"] else "关",
    )
    threading.Thread(target=_proactive_watch, name="proactive-watch", daemon=True).start()
    scheduler_service.start_loop(bridge._proactive)
    context_watcher.start_watcher(bridge)
    # 本地 SenseVoice 后台预热：第一次按麦克风不用再等模型加载（约 2~3 秒）。
    # 失败无所谓（没装就退回 whisper），所以扔在守护线程里，别拖慢启动。
    try:
        threading.Thread(
            target=lambda: asr_service.ensure_running(wait=40.0),
            name="asr-warmup",
            daemon=True,
        ).start()
    except Exception:  # noqa: BLE001 - 预热失败不该影响启动
        logger.debug("ASR 预热线程没起来", exc_info=True)
    if args.tray:
        # 托盘模式下关窗只是隐藏，不能按空闲自动退出，否则托盘图标会变成一个孤儿
        logger.info("托盘模式：关窗收进托盘，退出用托盘右键")
    elif args.exit_if_idle > 0:
        # --no-open 时没有窗口，别用「没有窗口就退出」那套去误杀（调试要用）
        start_idle_watchdog(
            server, heartbeat, bridge, None if args.no_open else titles
        )
        logger.info("关掉窗口 %.0f 秒后自动退出", args.exit_if_idle)

    # 语音服务：开了自动拉起就在后台起，起不来也不影响聊天
    _tts_cfg = tts_service.load_config()
    logger.info("语音配置：backend=%s autostart=%s", _tts_cfg.get("backend"), _tts_cfg.get("autostart"))
    if _tts_cfg.get("autostart") and _tts_cfg["backend"] == "gpt_sovits":
        def _boot_tts() -> None:
            cfg = tts_service.load_config()
            state = tts_service.ensure_started(cfg)
            if state["state"] == "ready":
                logger.info("语音服务已就绪（%s）", cfg.get("endpoint"))
            else:
                logger.warning("语音服务没起来：%s", state.get("error") or state["state"])

        threading.Thread(target=_boot_tts, name="tts-boot", daemon=True).start()

    if not args.no_open:
        def _open() -> None:
            try:
                how = open_app_window(
                    private_url,
                    titles,
                    args.window_host,
                    tray=args.tray,
                    launcher=launcher_path,
                )
            except Exception:  # noqa: BLE001 - 打不开窗口也不能让服务挂掉
                logger.exception("打开窗口失败，请手动访问 %s", private_url)
                return
            if how.startswith("默认浏览器"):
                # 已经弹过框了；日志别写「已打开」，那正是之前骗人的地方
                logger.warning("应用窗口没能打开，已回退默认浏览器：%s", how)
            else:
                logger.info("窗口已用 %s 打开", how)

        threading.Timer(0.15, _open).start()

    # 桌宠：命令行 --pet 或「习惯」里的开关，任一为真就开（仅 Windows WebView2 宿主支持）
    bridge.pet_url = auth.url_with_token(f"{url}pet")
    _pet_pref = bool(ui_prefs.load().get("pet_enabled"))
    if os.name == "nt" and (args.pet or _pet_pref) and not args.no_open:
        def _open_pet() -> None:
            try:
                if args.pet:
                    how = host_webview.open_pet_window(
                        bridge.pet_url,
                        breath_ms=args.breath_ms,
                        breath_drop=args.breath_drop,
                        **pet_style(),
                    )
                    # 同 set_pet_enabled：新窗口别重播旧命令
                    bridge.clear_pet_cmd()
                    logger.info("桌宠窗口已打开（%s）", how)
                else:
                    bridge.set_pet_enabled(True)
            except Exception:  # noqa: BLE001 - 桌宠起不来不能影响聊天
                logger.warning("桌宠窗口没打开（不影响聊天）", exc_info=True)

        # 主窗先出来再开桌宠
        threading.Timer(2.5, _open_pet).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n再见。")
    finally:
        # 桌宠是独立子进程，先收掉它：它是这个 App 里唯一"不跟着服务端退出"的东西
        bridge.stop_pet()
        if bridge.remote is not None:
            bridge.remote.stop()
        heartbeat.stop()
        server.shutdown()
        tts_service.stop_server()
        asr_service.stop()
        bridge.shutdown()
    logger.info("服务已停止")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
