"""《杀戮尖塔》CommunicationMod / CommunicationModCJK 纯标准库桥接脚本。

由 CommunicationMod 作为外部子进程拉起：
1. 首行输出 ready 完成握手；
2. 循环读取 stdin 的 JSON 局面，POST 到 Veyra 本地接口；
3. 当 Veyra 返回 mode == "auto" 且 command 非空时，把指令写回 stdout；
4. 后台轻量监听 Veyra 模式：
   - 模式从非 auto 切换为 auto 且近期未收到新帧时，发一次 STATE 唤醒推帧；
   - 处于 auto 模式且上一帧因超时或异常未发出任何指令、空闲超过 20 秒时，
     自动补发 STATE 唤醒（同一停滞帧最多重试 2 次，收到新帧后清零计数）；
5. 若 Veyra 未启动、超时或处于 manual/paused 模式，静默等待不报错退出。
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_ENDPOINT = "http://127.0.0.1:8765/api/game-play/slay_the_spire/step"
DEFAULT_STATUS_ENDPOINT = "http://127.0.0.1:8765/api/game-play/status?game_id=slay_the_spire"
TIMEOUT_SECONDS = 15.0
POLL_INTERVAL_SECONDS = 1.5
STALL_RETRY_SECONDS = 20.0
MAX_STALL_RETRIES = 2

_STDOUT_LOCK = threading.Lock()
_LOG_PATH = Path(__file__).resolve().parents[2] / "logs" / "sts_bridge.log"


def _log(msg: str) -> None:
    try:
        _LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%H:%M:%S")
        with _LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(f"{ts} {msg}\n")
    except OSError:
        pass


def _send_line(line: str) -> None:
    with _STDOUT_LOCK:
        print(line, flush=True)


def _read_token() -> str:
    env_token = os.environ.get("VEYRA_AUTH_TOKEN", "").strip()
    if env_token:
        return env_token
    token_path = Path(__file__).resolve().parents[2] / "config" / "server.token"
    try:
        return token_path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _http_json(
    url: str, *, payload: dict | None = None, timeout: float = TIMEOUT_SECONDS
) -> dict | None:
    headers: dict[str, str] = {}
    tok = _read_token()
    if tok:
        headers["X-Auth-Token"] = tok
    data = None
    method = "GET"
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
        method = "POST"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None


def _maybe_wake_action(
    cur_mode: str,
    last_mode: str,
    state_box: dict,
    now: float,
    *,
    stall_seconds: float = STALL_RETRY_SECONDS,
    max_retries: int = MAX_STALL_RETRIES,
) -> tuple[str | None, str]:
    """判定当前是否需要补发 STATE 唤醒，返回 (指令或None, 触发原因)。"""
    if cur_mode != "auto" or state_box.get("in_flight"):
        return None, ""
    idle_for = now - float(state_box.get("last_frame_ts", 0.0))
    if last_mode and last_mode != "auto" and idle_for >= 1.5:
        return "STATE", "mode_switch"
    if (
        not state_box.get("last_had_command", True)
        and int(state_box.get("retry_count", 0)) < max_retries
        and idle_for >= stall_seconds
    ):
        state_box["retry_count"] = int(state_box.get("retry_count", 0)) + 1
        state_box["last_frame_ts"] = now
        return "STATE", f"stall_retry#{state_box['retry_count']}"
    return None, ""


def _start_mode_watcher(
    status_url: str, stop_event: threading.Event, state_box: dict
) -> None:
    """监听模式切换与停滞空帧，按需补发一次 STATE 唤醒推帧。"""

    def _loop() -> None:
        last_mode = ""
        while not stop_event.wait(POLL_INTERVAL_SECONDS):
            info = _http_json(status_url, timeout=2.0)
            if not info:
                continue
            cur_mode = str(info.get("mode") or "")
            cmd, reason = _maybe_wake_action(cur_mode, last_mode, state_box, time.monotonic())
            if cmd:
                _log(f"watcher sending {cmd} ({reason})")
                _send_line(cmd)
            last_mode = cur_mode

    t = threading.Thread(target=_loop, name="sts-mode-watcher", daemon=True)
    t.start()


def main() -> int:
    # Windows 下子进程默认是 GBK，CommunicationModCJK 发来的中文 JSON 是 UTF-8，必须强制 UTF-8
    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

    endpoint = os.environ.get("VEYRA_STS_ENDPOINT", DEFAULT_ENDPOINT).strip() or DEFAULT_ENDPOINT
    status_url = (
        os.environ.get("VEYRA_STS_STATUS_ENDPOINT", DEFAULT_STATUS_ENDPOINT).strip()
        or DEFAULT_STATUS_ENDPOINT
    )
    stop_event = threading.Event()
    state_box = {
        "last_frame_ts": 0.0,
        "in_flight": False,
        "last_had_command": True,
        "retry_count": 0,
    }

    _log(f"bridge started endpoint={endpoint}")
    _send_line("ready")
    _start_mode_watcher(status_url, stop_event, state_box)
    try:
        while True:
            try:
                raw_line = sys.stdin.readline()
            except Exception:  # noqa: BLE001
                _log("stdin read error:\n" + traceback.format_exc())
                continue
            if not raw_line:
                break
            line = raw_line.strip()
            if not line:
                continue
            state_box["last_frame_ts"] = time.monotonic()
            state_box["retry_count"] = 0
            try:
                state = json.loads(line)
            except ValueError:
                _log(f"bad json: {line[:120]}")
                continue
            if not isinstance(state, dict):
                continue
            try:
                gs = state.get("game_state") if isinstance(state.get("game_state"), dict) else {}
                avail = state.get("available_commands")
                in_game = bool(state.get("in_game"))
                _log(
                    f"in frame in_game={in_game} "
                    f"screen={gs.get('screen_type')} avail={avail} err={state.get('error')}"
                )
                state_box["in_flight"] = True
                try:
                    reply = _http_json(endpoint, payload=state, timeout=TIMEOUT_SECONDS)
                finally:
                    state_box["in_flight"] = False
                if not reply:
                    _log("step request failed/timeout (no reply)")
                    if in_game:
                        state_box["last_had_command"] = False
                    continue
                if reply.get("mode") != "auto":
                    _log(f"idle reply={reply}")
                    state_box["last_had_command"] = True
                    continue
                command = str(reply.get("command") or "").strip()
                _log(
                    f"auto reply source={reply.get('source')} cmd={command!r} "
                    f"conf={reply.get('confidence')}"
                )
                if command:
                    state_box["last_had_command"] = True
                    _send_line(command)
                else:
                    # 主菜单无动作不算停滞；局内未发指令则记为 False，超时后允许自动补发 STATE
                    state_box["last_had_command"] = not in_game
            except Exception:  # noqa: BLE001
                _log("loop error:\n" + traceback.format_exc())
                state_box["last_had_command"] = False
    except Exception:  # noqa: BLE001
        _log("fatal error:\n" + traceback.format_exc())
    finally:
        stop_event.set()
        _log("bridge exiting")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
