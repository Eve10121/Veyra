"""桌宠控制器：气泡、状态、触摸互动合并、具身命令队列、右键菜单与进程生命周期。"""

from __future__ import annotations

import base64
import logging
import secrets
import threading
import time
from typing import Callable

import host_webview
import window_host
from agent_setup import body_action_for
from services import ui_prefs

logger = logging.getLogger("chat_web")

# 桌宠状态标记：C# 侧按这几个值画不同的小图标和文字（见 petwindow.cs）
PET_STATUSES = ("think", "search", "memory", "look", "work")

# —— 桌宠触摸互动（Step 2.3）——
# 桌宠只发原始事件名，措辞和"要不要开口"全在这里决定（宿主保持哑、行为可单测）。
PET_EVENTS = ("poke", "pat", "throw")
PET_ZONES = {"head": "头顶", "face": "脸颊", "body": "身体"}
PET_EVENT_WINDOW = 2.5   # 秒：这之内的同类事件合并成一句话

# —— 桌宠具身（Phase 3：data\extensions\desktop_pet）——
# 桌宠不是网页，收不到 SSE；它和服务端之间只有「它来轮询」这一条通道，所以命令也走轮询：
# /api/pet/state 的响应头带 X-Pet-Cmd / X-Pet-Cmd-Seq / X-Pet-Cmd-Arg，
# 桌宠按序号只执行一次（见 petwindow.cs 的 PollState / ExecuteCommand）。
PET_CMDS = ("move_to", "act", "ask", "input", "mouth")
PET_CMD_TTL = 10.0        # 秒：没人取的命令就作废，别让桌宠下次启动执行一条陈年指令
# 待发队列上限。桌面动作是给人看的，攒到 6 条以上只说明在乱按/连发，留最后几条就够。
PET_CMD_QUEUE_MAX = 6
PET_ACTIONS = ("stand", "sit", "sleep", "happy", "shy", "angry", "excited")
# 情绪类动作默认几秒后自己恢复：happy/angry 要是"一直保持"，她会永无止境地抖下去。
# sit/sleep 是姿势，不给 seconds 就一直保持（这才是"趴着睡"该有的行为）。
PET_ACT_DEFAULT_MS = {"happy": 8000, "shy": 6000, "angry": 6000, "excited": 6000}
PET_MOVE_TARGETS = ("left", "center", "right", "cursor")
PET_ASK_TIMEOUT = 60.0    # 秒：等她等到主人点下选项的上限（工具调用会一直挂着等）
PET_ASK_MAX_OPTIONS = 3
PET_ASK_QUESTION_MAX = 60
PET_QUIET_MAX_MINUTES = 1440.0   # 安静模式上限 24 小时，免得一句"别打扰我"变成永久闭嘴

# —— 口型（Phase 5 第二刀：ParamMouthOpenY）——
# 时长按字数估：普通话约 5~6 字/秒，取 180ms/字（略慢一点更像在说话），
# 地板 500ms（太短看不见嘴动）、天花板 5s（气泡本身只挂 7s）。
PET_MOUTH_MS_PER_CHAR = 180
PET_MOUTH_MS_MIN = 500
PET_MOUTH_MAX_MS = 5000

# 工具名 → 状态。按顺序匹配子串，命中第一条就走；都不中就是 work。
# 名字可能来自内核工具、skills、扩展，所以用子串匹配而不是精确表。
# 2026-10-27：漏了 get_weather（天气扩展），落到兜底 work 显示"在忙" —— 用户问天气时
# 该显示"在搜"。凡是"去外面查东西"的都归 search。
PET_TOOL_STATUS: tuple[tuple[str, str], ...] = (
    ("search", "search"),
    ("fetch", "search"),
    ("web", "search"),
    ("bili", "search"),
    ("video", "search"),
    ("weather", "search"),
    ("forecast", "search"),
    ("memory", "memory"),
    ("recall", "memory"),
    ("remember", "memory"),
    ("fact", "memory"),
    ("screen", "look"),
    ("image", "look"),
    ("vision", "look"),
    ("see", "look"),
)


def mouth_ms_for(text: str, cap: int = PET_MOUTH_MAX_MS) -> int:
    """这句话大概说多久（毫秒）→ 口型动多久。纯函数，好单测。"""
    line = "".join(str(text or "").split())
    if not line:
        return 0
    return int(min(max(1, int(cap)), max(PET_MOUTH_MS_MIN, PET_MOUTH_MS_PER_CHAR * len(line))))


def encode_pet_cmd_arg(args: dict) -> str:
    """命令参数 → 能放进响应头的一串 ASCII（base64url，去掉填充）。

    为什么不直接塞原文：HTTP 头只能是 ASCII，中文得转义。percent-encoding 下一个汉字
    占 9 个字符，base64 只占 4 个，头短得多；C# 侧解它只要有 Convert.FromBase64String。
    解出来的正文是「k=v」按行拼 —— 宿主没有 JSON 库，按行 + 首个 `=` 切开就够。
    """
    lines = []
    for key, value in (args or {}).items():
        text = " ".join(str(value if value is not None else "").split())
        if not text:
            continue
        lines.append(f"{key}={text}")
    if not lines:
        return ""
    raw = "\n".join(lines).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_pet_cmd_arg(raw: str) -> dict:
    """encode_pet_cmd_arg 的逆运算（只给离线验协议用，宿主那边是 C# 自己解）。"""
    text = (raw or "").strip()
    if not text:
        return {}
    padded = text + "=" * (-len(text) % 4)
    data = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    args = {}
    for line in data.split("\n"):
        if "=" in line:
            key, _, value = line.partition("=")
            args[key] = value
    return args


def compose_pet_event_text(counts: dict) -> str:
    """把一轮互动计数拼成一句给模型看的话。纯函数，好测。

    counts 形如 {"poke": 3, "pat": 1} 或 {"poke:head": 3, "poke:face": 1}；
    返回空串表示没什么可说的。
    """
    parts = []
    poke = int(counts.get("poke") or 0)
    if poke == 1:
        parts.append("刚戳了你一下")
    elif poke > 1:
        parts.append(f"刚戳了你 {poke} 下")
    for zone_key, zone_label in PET_ZONES.items():
        zcount = int(counts.get(f"poke:{zone_key}") or 0)
        if zcount == 1:
            parts.append(f"刚戳了你一下（{zone_label}）")
        elif zcount > 1:
            parts.append(f"连续戳了你 {zcount} 下（{zone_label}）")
    if int(counts.get("pat") or 0) > 0:
        parts.append("温柔地摸了摸你的头")
    if int(counts.get("throw") or 0) > 0:
        parts.append("把你拎起来甩了一下")
    if not parts:
        return ""
    return "（互动）主人" + "；".join(parts) + "。"


def pet_style() -> dict:
    """「习惯」里的气泡倍率 → 宿主参数。

    每次开窗时现读 `ui.json`，不缓存：滑块一保存就重开桌宠，读到的就是新值。
    读失败就返回空字典，让宿主用默认值（1.0），别为了一个字号把桌宠开不起来。
    """
    try:
        prefs = ui_prefs.load()
    except Exception:  # noqa: BLE001 - 偏好读不到不该拦住开窗
        logger.warning("读桌宠气泡偏好失败，用默认值", exc_info=True)
        return {}
    return {
        "bubble_font": float(prefs.get("pet_bubble_font") or 1.0),
        "bubble_width": float(prefs.get("pet_bubble_width") or 1.0),
        # 桌宠多大（逻辑像素 DIP 宽）；0 = 让宿主用自己的默认值
        "pet_width": int(prefs.get("pet_width") or 0),
        # 用哪套形象；目录不在了就交回宿主（它会退回静态图）
        "pet_model": str(prefs.get("pet_model") or ""),
        # 允许待机时自主走动
        "pet_roam_enabled": bool(prefs.get("pet_roam_enabled", True)),
    }


def tool_status_for(name: str) -> str:
    """工具名 → 桌宠状态标记（search / memory / look / work）。"""
    raw = (name or "").lower()
    for needle, token in PET_TOOL_STATUS:
        if needle in raw:
            return token
    return "work"


class PetController:
    """管理桌面宠物窗口、状态/气泡轮询视图、触摸事件合并与具身命令队列。"""

    def __init__(
        self,
        *,
        emit: Callable[[dict], None],
        submit: Callable[[str], tuple[bool, str]],
        focus_main: Callable[[], bool],
        request_shutdown: Callable[[], None],
        pet_url: str = "",
    ) -> None:
        self._emit = emit
        self._submit = submit
        self._focus_main = focus_main
        self._request_shutdown = request_shutdown
        self.pet_url = pet_url

        self._proc = None
        self._lock = threading.Lock()
        self._seq = 0
        self._bubble = ""
        self._status = ""

        self._events: dict[str, int] = {}
        self._event_lock = threading.Lock()
        self._event_timer: threading.Timer | None = None

        self._cmd = ""
        self._cmd_arg = ""
        self._cmd_seq = 0
        self._cmd_until = 0.0
        self._cmd_queue: list[tuple[str, str, float]] = []
        self._asks: dict[str, dict] = {}
        self._quiet_until = 0.0

    def focus_for_hotkey(self, action: str) -> bool:
        """Ctrl×2 / Alt×2 按下时要"出现"的东西。"""
        if action == "type_open" and self.can_take_text():
            try:
                seq = self.publish_cmd("input")
                logger.info("桌宠输入条：type_open → 命令 #%s", seq)
                return True
            except Exception:  # noqa: BLE001 - 命令发不出去就退回叫主窗
                logger.warning("桌宠输入条：发命令失败，退回主窗", exc_info=True)
        return self._focus_main()

    def can_take_text(self) -> bool:
        """桌宠现在能不能接住"弹出输入条"这条命令（开着 + 窗口还在）。"""
        try:
            if not bool(ui_prefs.load().get("pet_enabled")):
                return False
        except Exception:  # noqa: BLE001 - 读不到偏好就当没有桌宠
            return False
        try:
            rect = window_host.window_rect(
                host_webview.PET_TITLE, host_webview.WINDOW_CLASS
            )
        except Exception:  # noqa: BLE001
            return False
        return rect is not None

    # —— 桌宠气泡与状态（原生窗轮询，不走 SSE）——
    def publish_bubble(self, text: str) -> None:
        line = " ".join(str(text or "").split())
        if not line:
            return
        with self._lock:
            self._seq += 1
            self._bubble = line[:160]
        # 气泡出现 = 她正在说这句话：嘴跟着动一下（TTS 真正放音时另有一条更准的时长）。
        # 放在锁外面：publish_cmd 自己也要拿这把锁。
        self.mouth_for_text(line[:160], source="bubble")

    def state_view(self) -> tuple[int, str, str]:
        """(气泡序号, 气泡文字, 当前状态)。"""
        with self._lock:
            return self._seq, self._bubble, self._status

    def note_status(self, status: str) -> None:
        """只接受几个固定标记，别把任意字符串写进响应头。"""
        token = str(status or "")
        if token not in PET_STATUSES:
            token = ""
        with self._lock:
            self._status = token

    def note_tool(self, name: str) -> None:
        """工具开始跑：按名字猜一个状态。猜不到就「在忙」。"""
        status = tool_status_for(name)
        logger.info("工具：%s → 状态 %s", name or "?", status)
        self.note_status(status)
        self._emit({"type": "tool", "name": name})

    # —— 桌宠窗口开关（习惯面板）——
    def set_enabled(self, on: bool) -> bool:
        """开/关桌宠窗口，返回「现在是否在显示」。可反复调用。"""
        proc = self._proc
        live = proc is not None and proc.poll() is None
        if on and not live:
            if not self.pet_url:
                logger.warning("桌宠没配 URL，跳过")
                return False
            try:
                self._proc = host_webview.spawn_pet_window(self.pet_url, **pet_style())
            except Exception:  # noqa: BLE001 - 开不起来不影响聊天
                logger.warning("打开桌宠失败", exc_info=True)
                self._proc = None
                return False
            # 新窗口从「没执行过任何命令」开始，旧命令不该重播（搬个家可就不好看了）
            self.clear_cmd()
            logger.info("桌宠已开启（习惯面板）")
            return True
        if not on and live:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:  # noqa: BLE001 - 关不掉就让它自己随服务退出
                logger.warning("关闭桌宠失败（忽略）", exc_info=True)
            self._proc = None
            logger.info("桌宠已关闭（习惯面板）")
            return False
        return live

    def apply_style(self) -> bool:
        """字号/宽度改了：桌宠在跑就重开一个，并把它挪回用户放的位置。"""
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return False
        rect = None
        try:
            rect = window_host.window_rect(host_webview.PET_TITLE, host_webview.WINDOW_CLASS)
        except Exception:  # noqa: BLE001 - 读不到位置就让它回到底部居中
            logger.warning("读桌宠位置失败", exc_info=True)
        threading.Thread(target=self._restart, args=(rect,), daemon=True).start()
        return True

    def _restart(self, rect) -> None:
        try:
            self.set_enabled(False)
            if not self.set_enabled(True):
                logger.warning("桌宠重开失败（新字号没生效）")
                return
            if rect and host_webview.wait_for_pet_window(5.0):
                if window_host.move_window(
                    host_webview.PET_TITLE, rect[0], rect[1], host_webview.WINDOW_CLASS
                ):
                    logger.info("桌宠已按新字号重开，并挪回原位 (%s,%s)", rect[0], rect[1])
                else:
                    logger.info("桌宠已按新字号重开（挪位置失败，回到底部居中）")
            else:
                logger.info("桌宠已按新字号重开（没拿到原位置，回到底部居中）")
        except Exception:  # noqa: BLE001 - 重开失败不能拖垮保存
            logger.warning("重开桌宠失败", exc_info=True)

    # —— 桌宠触摸互动（戳 / 摸头 / 甩出）——
    def note_event(self, kind: str, zone: str = "") -> dict:
        """记一次互动；`PET_EVENT_WINDOW` 秒内的同类/同部位事件合并成一句话再投递。"""
        name = (kind or "").strip().lower()
        if name not in PET_EVENTS:
            return {"ok": False, "error": "未知互动"}
        z = (zone or "").strip().lower()
        bucket = f"poke:{z}" if (name == "poke" and z in PET_ZONES) else name
        with self._event_lock:
            self._events[bucket] = self._events.get(bucket, 0) + 1
            if self._event_timer is None:
                timer = threading.Timer(PET_EVENT_WINDOW, self._flush_events)
                timer.daemon = True
                self._event_timer = timer
                timer.start()
        out = {"ok": True, "kind": name}
        if name == "poke" and z in PET_ZONES:
            out["zone"] = z
        return out

    def _flush_events(self) -> None:
        """合并窗口到点：拼一句话，按模式决定要不要真让她开口。"""
        with self._event_lock:
            counts = dict(self._events)
            self._events.clear()
            self._event_timer = None
        line = compose_pet_event_text(counts)
        if not line:
            return
        if self.quiet_left() > 0:
            logger.info("互动（安静中，不回应）：%s", line)
            return
        try:
            mode = str(ui_prefs.load().get("pet_interact_mode") or "poke")
        except Exception:  # noqa: BLE001 - 读不到偏好就按默认
            mode = "poke"
        if mode == "silent":
            logger.info("互动（静默模式，不开口）：%s", line)
            return
        has_poke = any(
            (key == "poke" or key.startswith("poke:")) and int(val or 0) > 0
            for key, val in counts.items()
        )
        if mode == "poke" and not has_poke:
            logger.info("互动（只在被戳时回应）：%s", line)
            return
        try:
            ok, why = self._submit(line)
        except Exception:  # noqa: BLE001 - 互动投递失败不能影响聊天
            logger.warning("互动投递失败：%s", line, exc_info=True)
            return
        logger.info("互动投递：%s → ok=%s %s", line, ok, why if not ok else "")

    # —— 桌宠右键菜单 ——
    def action(self, action: str) -> dict:
        """桌宠右键菜单的一项：宿主只发动作名，行为全在这里。"""
        name = (action or "").strip().lower()
        if name in {"type", "voice", "settings"}:
            try:
                focused = self._focus_main()
            except Exception:  # noqa: BLE001 - 聚焦失败也要把事件发出去
                logger.warning("桌宠菜单：聚焦主窗失败", exc_info=True)
                focused = False
            if name == "type":
                self._emit({"type": "hotkey", "action": "type_open"})
            elif name == "voice":
                self._emit({"type": "hotkey", "action": "voice_toggle"})
            else:
                self._emit({"type": "panel", "name": "habits"})
            logger.info("桌宠菜单：%s（focus=%s）", name, focused)
            return {"ok": True, "action": name, "focused": bool(focused)}
        if name in {"roam_on", "roam_off"}:
            enabled = name == "roam_on"
            try:
                ui_prefs.save({"pet_roam_enabled": enabled})
            except Exception:  # noqa: BLE001 - 记不住也不拦住宿主生效
                logger.warning("桌宠菜单：记住自主走动状态失败", exc_info=True)
            logger.info("桌宠菜单：自主走动=%s", enabled)
            return {"ok": True, "action": name, "pet_roam_enabled": enabled}
        if name == "hide":
            try:
                ui_prefs.save({"pet_enabled": False})
            except Exception:  # noqa: BLE001 - 记不住也要收起来
                logger.warning("桌宠菜单：记住隐藏状态失败", exc_info=True)
            shown = self.set_enabled(False)
            logger.info("桌宠菜单：隐藏（shown=%s）", shown)
            return {"ok": True, "action": name, "shown": shown}
        if name == "quit":
            logger.info("桌宠菜单：退出")
            threading.Timer(0.3, self._request_shutdown).start()
            return {"ok": True, "action": name}
        logger.warning("桌宠菜单：未知动作 %r", action)
        return {"ok": False, "action": name, "error": "未知动作"}

    # —— 桌宠命令通道（Phase 3：服务端 → 桌宠）——
    def publish_cmd(self, cmd: str, ttl: float = PET_CMD_TTL, **args) -> int:
        """把一条命令放进待发队列，返回它大概会拿到的序号。"""
        name = str(cmd or "")
        if name not in PET_CMDS:
            raise ValueError(f"没这种桌宠命令：{name}")
        with self._lock:
            self._cmd_queue.append(
                (name, encode_pet_cmd_arg(args), time.monotonic() + max(1.0, float(ttl)))
            )
            del self._cmd_queue[:-PET_CMD_QUEUE_MAX]
            return self._cmd_seq + len(self._cmd_queue)

    def clear_cmd(self) -> None:
        """丢掉还没取走的命令（桌宠重开时用：新窗口不该重播旧指令）。"""
        with self._lock:
            self._cmd_queue.clear()
            self._cmd_seq += 1
            self._cmd = ""
            self._cmd_arg = ""
            self._cmd_until = 0.0

    def cmd_view(self) -> tuple[str, int, str]:
        """(命令名, 序号, 参数)。一次交一条：队列里有就取队头，没有就沿用上一条（序号不变）。"""
        with self._lock:
            now = time.monotonic()
            if self._cmd_queue:
                self._cmd_queue = [item for item in self._cmd_queue if item[2] > now]
            if self._cmd_queue:
                name, arg, until = self._cmd_queue.pop(0)
                self._cmd = name
                self._cmd_arg = arg
                self._cmd_until = until
                self._cmd_seq += 1
            elif self._cmd and self._cmd_until and now > self._cmd_until:
                self._cmd = ""
                self._cmd_arg = ""
                self._cmd_until = 0.0
            return self._cmd, self._cmd_seq, self._cmd_arg

    def stop(self) -> None:
        """退出时把桌宠收掉。"""
        procs = []
        proc = self._proc
        self._proc = None
        if proc is not None:
            procs.append(proc)
        try:
            last = host_webview.last_pet_process()
        except Exception:  # noqa: BLE001 - 拿不到就算了，别拖住退出
            last = None
        if last is not None and last is not proc:
            procs.append(last)
        for p in procs:
            try:
                if p.poll() is not None:
                    continue
                p.terminate()
                p.wait(timeout=3)
                logger.info("退出：桌宠已关闭")
            except Exception:  # noqa: BLE001 - 关不掉也不能拖住退出
                logger.warning("退出：关闭桌宠失败（忽略）", exc_info=True)

    def running(self) -> bool:
        """桌宠窗现在开着吗。"""
        proc = self._proc
        if proc is not None and proc.poll() is None:
            return True
        try:
            return (
                window_host.window_rect(host_webview.PET_TITLE, host_webview.WINDOW_CLASS)
                is not None
            )
        except Exception:  # noqa: BLE001 - 查不到就当没开着，别抛到工具里
            logger.warning("查桌宠窗口失败", exc_info=True)
            return False

    # —— 桌宠具身工具（扩展 data\extensions\desktop_pet 调这几个）——
    def apply_body_fallback(self, text: str, actions) -> str:
        """她嘴上答应、身体没动时的最后一道兜底：服务端直接替她把姿势/位置改了。"""
        action = body_action_for(text)
        if action is None:
            return ""
        if any(str(name).startswith("pet_") for name, _note in (actions or [])):
            return ""
        if not self.running():
            return ""
        kind, value = action
        result = self.act(value) if kind == "act" else self.move_to(value)
        if not result.get("ok"):
            logger.warning("身体动作兜底没做成（%s）：%s", text[:20], result.get("error"))
            return ""
        logger.info(
            "身体动作兜底执行（这一轮她没调工具）：%s → %s %s", text[:20], kind, value
        )
        return f"{kind}:{value}"

    def act(self, action: str, seconds: float = 0.0) -> dict:
        """做个动作/姿势。`seconds` = 0 表示一直保持（只有 sit/sleep 有意义）。"""
        name = str(action or "").strip().lower()
        if name not in PET_ACTIONS:
            return {
                "ok": False,
                "error": f"不认识的动作 {action!r}，可选：{' / '.join(PET_ACTIONS)}",
            }
        if not self.running():
            return {"ok": False, "error": "桌宠没开着（「习惯」里勾上「显示桌宠」）"}
        ms = 0 if name == "stand" else max(0, int(round(float(seconds or 0) * 1000)))
        if name != "stand" and ms <= 0:
            ms = PET_ACT_DEFAULT_MS.get(name, 0)
        seq = self.publish_cmd(
            "act",
            ttl=max(PET_CMD_TTL, ms / 1000.0 + 5.0),
            action=name,
            ms=ms,
        )
        logger.info("桌宠动作：%s（%s，排队第 %s 号）", name, f"{ms / 1000.0:g}s" if ms else "保持", seq)
        return {"ok": True, "action": name, "seconds": ms / 1000.0, "seq": seq}

    def mouth(self, ms: float, source: str = "") -> dict:
        """让嘴动 ms 毫秒（一条 TTS / 一句气泡的时长）。"""
        try:
            millis = int(round(float(ms or 0)))
        except (TypeError, ValueError):
            millis = 0
        if millis <= 0:
            return {"ok": False, "error": "时长要是正数"}
        millis = max(100, min(PET_MOUTH_MAX_MS, millis))
        seq = self.publish_cmd(
            "mouth", ttl=max(PET_CMD_TTL, millis / 1000.0 + 2.0), ms=millis
        )
        logger.debug("桌宠口型：%dms（%s，排队第 %s 号）", millis, source or "-", seq)
        return {"ok": True, "ms": millis, "seq": seq}

    def mouth_for_text(self, text: str, source: str = "") -> dict:
        """按字数估时长再让嘴动（估不出来就什么都不发）。口型失败绝不能影响聊天/语音。"""
        try:
            ms = mouth_ms_for(text)
            if ms <= 0:
                return {"ok": False, "error": "没有要说的字"}
            return self.mouth(ms, source=source)
        except Exception:  # noqa: BLE001 - 嘴动不了也不能把正事搞坏
            logger.warning("口型命令没发出去（%s）", source or "-", exc_info=True)
            return {"ok": False, "error": "口型命令没发出去"}

    def move_to(
        self, target: str, x: float | None = None, y: float | None = None
    ) -> dict:
        """走到屏幕上的位置：left / center / right / cursor，也可以给绝对坐标 x,y。"""
        where = str(target or "").strip().lower()
        if where and where not in PET_MOVE_TARGETS:
            return {
                "ok": False,
                "error": f"不认识的位置 {target!r}，可选：{' / '.join(PET_MOVE_TARGETS)}",
            }
        if not self.running():
            return {"ok": False, "error": "桌宠没开着（「习惯」里勾上「显示桌宠」）"}
        seq = self.publish_cmd(
            "move_to",
            target=where or ("center" if x is None and y is None else "xy"),
            x=x,
            y=y,
        )
        logger.info("桌宠走位：%s x=%s y=%s（排队第 %s 号）", where or "xy", x, y, seq)
        return {"ok": True, "target": where or "xy", "x": x, "y": y, "seq": seq}

    def ask(
        self, question: str, options: list[str], timeout: float = PET_ASK_TIMEOUT
    ) -> dict:
        """在她头顶弹一个带选项的提问气泡，等主人点（最多 timeout 秒）。"""
        text = " ".join(str(question or "").split())
        if not text:
            return {"ok": False, "error": "问题不能是空的"}
        labels = [" ".join(str(item).split()) for item in (options or [])]
        labels = [item for item in labels if item][:PET_ASK_MAX_OPTIONS]
        if len(labels) < 2:
            return {"ok": False, "error": "至少给两个选项"}
        if not self.running():
            return {"ok": False, "error": "桌宠没开着（「习惯」里勾上「显示桌宠」）"}

        ask_id = secrets.token_hex(4)
        entry = {"event": threading.Event(), "index": 0, "options": labels}
        with self._lock:
            self._asks[ask_id] = entry
        seq = self.publish_cmd(
            "ask",
            ttl=max(PET_CMD_TTL, float(timeout) + 3.0),
            id=ask_id,
            q=text[:PET_ASK_QUESTION_MAX],
            o1=labels[0],
            o2=labels[1],
            o3=labels[2] if len(labels) > 2 else "",
            ms=int(max(1.0, float(timeout)) * 1000),
        )
        logger.info("桌宠提问 %s（排队第 %s 号）：%s → %s", ask_id, seq, text[:40], labels)

        deadline = time.monotonic() + max(1.0, float(timeout))
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            if entry["event"].wait(min(1.0, left)):
                break
            if not self.running():
                with self._lock:
                    self._asks.pop(ask_id, None)
                logger.info("桌宠提问 %s 中断：桌宠被关掉了", ask_id)
                return {"ok": False, "error": "桌宠被关掉了，这个问题没问成", "id": ask_id}

        with self._lock:
            self._asks.pop(ask_id, None)
        if not entry["event"].is_set():
            logger.info("桌宠提问 %s 超时（%.0fs 没人点）", ask_id, timeout)
            return {"ok": False, "error": "主人没有回答（等超时了）", "id": ask_id}
        index = int(entry.get("index") or 0)
        label = labels[index - 1] if 1 <= index <= len(labels) else ""
        logger.info("桌宠提问 %s 有答案：%s", ask_id, label)
        return {"ok": True, "id": ask_id, "index": index, "label": label}

    def note_answer(self, ask_id: str, index: int) -> dict:
        """桌宠回传「主人点了第几个选项」。"""
        name = str(ask_id or "").strip()
        try:
            picked = int(index)
        except (TypeError, ValueError):
            return {"ok": False, "error": "index 要是数字"}
        with self._lock:
            entry = self._asks.get(name)
            if entry is None:
                return {"ok": False, "error": "这个提问已经过期，或者压根没人问过"}
            options = list(entry.get("options") or [])
            if not 1 <= picked <= len(options):
                return {"ok": False, "error": f"选项只有 1..{len(options)} 个"}
            entry["index"] = picked
        entry["event"].set()
        logger.info("桌宠选了：%s → %s", name, options[picked - 1])
        return {"ok": True, "id": name, "index": picked, "label": options[picked - 1]}

    def quiet(self, minutes: float) -> dict:
        """让她安静 `minutes` 分钟（0 = 取消，负数按 0 算，上限 24 小时）。"""
        try:
            span = float(minutes)
        except (TypeError, ValueError):
            span = 0.0
        span = max(0.0, min(PET_QUIET_MAX_MINUTES, span))
        with self._lock:
            self._quiet_until = time.monotonic() + span * 60.0 if span else 0.0
        if span:
            logger.info("桌宠安静模式：%.0f 分钟", span)
            return {"ok": True, "minutes": span}
        logger.info("桌宠安静模式：取消")
        return {"ok": True, "minutes": 0.0}

    def quiet_left(self) -> float:
        """还要安静多少分钟（0 = 没在安静）。"""
        with self._lock:
            left = self._quiet_until - time.monotonic()
        return max(0.0, left / 60.0)
