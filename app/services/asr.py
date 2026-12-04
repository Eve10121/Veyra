"""本地 ASR（sherpa-onnx + SenseVoice）的进程管理 + 转发。

进程为什么单开：sherpa-onnx 装不进 `.python`（embeddable 版没有 pip），
所以依赖放在 `runtime\\asr-venv`，脚本是 `tools\\asr-service.py`，
监听 127.0.0.1:9881。这里只负责「按需拉起 + 转发音频 + 收文字」。

页面侧：`voice.js` 在 `asr_backend = sensevoice` 时，把 16k 单声道 PCM
POST 到 `/api/asr`，这个模块再转给本地服务。
"""

from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

logger = logging.getLogger("asr")

HOST = "127.0.0.1"
PORT = 9881
ROOT = Path(__file__).resolve().parents[2]
VENV_PY = (
    ROOT / "runtime" / "asr-venv" / "Scripts" / "python.exe"
    if os.name == "nt"
    else ROOT / "runtime" / "asr-venv" / "bin" / "python"
)
SCRIPT = ROOT / "tools" / "asr-service.py"
MODEL_ROOT = ROOT / "runtime" / "asr" / "sensevoice"
MODEL_DIR_NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"

_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_started_at = 0.0


def model_dir() -> Path:
    return MODEL_ROOT / MODEL_DIR_NAME


def model_file() -> Path:
    base = model_dir()
    int8 = base / "model.int8.onnx"
    return int8 if int8.is_file() else base / "model.onnx"


def available() -> bool:
    """依赖和模型都在，才认为这个后端可用。"""
    return VENV_PY.is_file() and SCRIPT.is_file() and model_file().is_file()


def port_open(timeout: float = 0.3) -> bool:
    try:
        with socket.create_connection((HOST, PORT), timeout=timeout):
            return True
    except OSError:
        return False


def _spawn() -> None:
    global _proc, _started_at
    args = [
        str(VENV_PY),
        str(SCRIPT),
        "--model-dir",
        str(model_dir()),
        "--host",
        HOST,
        "--port",
        str(PORT),
    ]
    creationflags = 0
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        creationflags = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
    _proc = subprocess.Popen(  # noqa: S603 - 参数全部来自本地路径
        args,
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )
    _started_at = time.monotonic()
    logger.info("拉起 ASR 服务（pid=%s，端口 %s）", _proc.pid, PORT)


def ensure_running(wait: float = 60.0) -> tuple[bool, str]:
    """端口没开就拉起进程，等到能用为止（首次要加载模型，慢一点）。"""
    if port_open():
        return True, ""
    if not available():
        return False, "本地 SenseVoice 还没装好（runtime\\asr-venv 或模型缺失）"
    with _lock:
        if port_open():
            return True, ""
        try:
            _spawn()
        except OSError as exc:
            logger.exception("拉起 ASR 服务失败")
            return False, f"拉不起来：{exc}"
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if port_open():
                logger.info("ASR 服务已就绪（%.1fs）", time.monotonic() - _started_at)
                return True, ""
            if _proc is not None and _proc.poll() is not None:
                return False, "ASR 服务启动后立刻退出（看 runtime\\asr 下的模型是否完整）"
            time.sleep(0.25)
    return False, "ASR 服务 60 秒内没起来"


def stop(wait: float = 5.0) -> None:
    """关掉本进程拉起的 ASR 服务（退出时调）。

    只关 `_spawn()` 出来的那个：端口如果被上一次实例或别人占着，`_proc` 是 None，
    这里什么都不做（别人的服务不动）。
    2026-11-27 之前完全没有这个函数，退出后 ASR 服务会一直挂在后台占着 9881。
    """
    global _proc, _started_at
    proc = _proc
    _proc = None
    _started_at = 0.0
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=wait)
            except subprocess.TimeoutExpired:
                proc.kill()
            logger.info("ASR 服务已关闭（pid=%s）", proc.pid)
    except OSError:
        logger.exception("关闭 ASR 服务失败（不影响退出）")


def transcribe(pcm: bytes, timeout: float = 90.0) -> tuple[bool, str, str]:
    """把 PCM（裸 16k 单声道 16bit 或 WAV）交给本地服务，返回 (ok, text, error)。"""
    if not pcm:
        return False, "", "空音频"
    ok, error = ensure_running()
    if not ok:
        return False, "", error
    request = urllib.request.Request(
        f"http://{HOST}:{PORT}/asr",
        data=pcm,
        headers={"Content-Type": "application/octet-stream"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310 - 本机地址
            payload = json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")
        except OSError:
            pass
        logger.warning("ASR 返回 %s：%s", exc.code, body[:200])
        return False, "", f"识别服务返回 {exc.code}"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        logger.warning("ASR 请求失败：%s", exc)
        return False, "", f"连不上识别服务：{exc}"
    if not payload.get("ok"):
        return False, "", str(payload.get("error") or "识别失败")
    return True, str(payload.get("text") or ""), ""


def status() -> dict:
    return {
        "available": available(),
        "running": port_open(),
        "model": model_file().name if model_file().is_file() else "",
        "dir": str(model_dir()),
    }
