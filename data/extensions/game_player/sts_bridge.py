"""《杀戮尖塔》CommunicationMod / CommunicationModCJK 纯标准库桥接脚本。

由 CommunicationMod 作为外部子进程拉起：
1. 首行输出 ready 完成握手；
2. 循环读取 stdin 的 JSON 局面，POST 到 Veyra 本地接口；
3. 当 Veyra 返回 mode == "auto" 且 command 非空时，把指令写回 stdout；
4. 仅在模式从非 auto 切换为 auto 且近期未收到新帧时，发一次 STATE 唤醒推帧，
   严格遵守 CommunicationMod 的单步请求响应协议，绝不高频刷 STATE；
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


def _start_mode_watcher(
    status_url: str, stop_event: threading.Event, state_box: dict
) -> None:
    """仅在模式从非 auto 切到 auto 且处于空闲等待时发一次 STATE 唤醒。"""

    def _loop() -> None:
        last_mode = ""
        while not stop_event.wait(POLL_INTERVAL_SECONDS):
            info = _http_json(status_url, timeout=2.0)
            if not info:
                continue
            cur_mode = str(info.get("mode") or "")
            idle_for = time.monotonic() - float(state_box.get("last_frame_ts", 0.0))
            if (
                cur_mode == "auto"
                and last_mode
                and last_mode != "auto"
                and not state_box.get("in_flight")
                and idle_for >= 1.5
            ):
                _log("mode switched to auto while idle -> sending single STATE")
                _send_line("STATE")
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
    state_box = {"last_frame_ts": 0.0, "in_flight": False}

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
                _log(
                    f"in frame in_game={state.get('in_game')} "
                    f"screen={gs.get('screen_type')} avail={avail} err={state.get('error')}"
                )
                state_box["in_flight"] = True
                try:
                    reply = _http_json(endpoint, payload=state, timeout=TIMEOUT_SECONDS)
                finally:
                    state_box["in_flight"] = False
                if not reply or reply.get("mode") != "auto":
                    _log(f"idle reply={reply}")
                    continue
                command = str(reply.get("command") or "").strip()
                _log(
                    f"auto reply source={reply.get('source')} cmd={command!r} "
                    f"conf={reply.get('confidence')}"
                )
                if command:
                    _send_line(command)
            except Exception:  # noqa: BLE001
                _log("loop error:\n" + traceback.format_exc())
    except Exception:  # noqa: BLE001
        _log("fatal error:\n" + traceback.format_exc())
    finally:
        stop_event.set()
        _log("bridge exiting")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
