"""本地语音识别服务（sherpa-onnx + SenseVoice）。

为什么单独起一个进程：sherpa-onnx 只有 Python/原生包，没法和现在的 embeddable
Python（`.python` 里没有 pip）混用，所以单独建了一个 venv
（`runtime\\asr-venv`）跑这个脚本，页面通过 `POST /api/asr` 让主进程转发进来。

和 TTS 的 gpt_sovits 服务一个套路：127.0.0.1 本地端口，只给本机用。

接口：
    GET  /health          -> {"ok": true, "model": "..."}
    POST /asr             -> 请求体是 16kHz 单声道 16bit PCM（裸字节或 WAV）
                            响应 {"ok": true, "text": "..."}
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import sys
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

logger = logging.getLogger("asr-service")

RECOGNIZER = None
MODEL_NAME = ""


def load(model_dir: Path, threads: int, language: str) -> None:
    """加载 SenseVoice 模型（int8 优先，找不到退回 fp32）。"""
    global RECOGNIZER, MODEL_NAME
    import sherpa_onnx

    int8 = model_dir / "model.int8.onnx"
    fp32 = model_dir / "model.onnx"
    model = int8 if int8.is_file() else fp32
    tokens = model_dir / "tokens.txt"
    if not model.is_file():
        raise SystemExit(f"模型不存在：{int8} / {fp32}")
    if not tokens.is_file():
        raise SystemExit(f"tokens.txt 不存在：{tokens}")

    RECOGNIZER = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(model),
        tokens=str(tokens),
        num_threads=max(1, int(threads)),
        use_itn=True,
        language=language or "auto",
        debug=False,
    )
    MODEL_NAME = model.name
    logger.info("SenseVoice 已加载：%s（%s 线程，language=%s）", model, threads, language)


def pcm_from_body(body: bytes) -> tuple[bytes, int]:
    """裸 PCM16 或 WAV 都收，返回 (pcm16 字节, 采样率)。"""
    if body[:4] == b"RIFF" and body[8:12] == b"WAVE":
        with wave.open(io.BytesIO(body), "rb") as wf:
            if wf.getsampwidth() != 2:
                raise ValueError("只支持 16bit WAV")
            return wf.readframes(wf.getnframes()), wf.getframerate()
    return body, 16000


def transcribe(body: bytes) -> str:
    import numpy as np

    pcm, rate = pcm_from_body(body)
    if len(pcm) < 2:
        return ""
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    if rate != 16000:
        # 页面那边已经按 16k 解码，真不一样就线性重采样，别让识别瞎掉
        ratio = 16000 / float(rate)
        idx = np.arange(int(len(samples) * ratio)) / ratio
        samples = np.interp(idx, np.arange(len(samples)), samples).astype(np.float32)
    stream = RECOGNIZER.create_stream()
    stream.accept_waveform(16000, samples)
    RECOGNIZER.decode_stream(stream)
    return str(getattr(stream.result, "text", "") or "").strip()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003 - 基类签名
        logger.debug("%s - %s", self.address_string(), fmt % args)

    def _reply(self, code: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802 - 基类命名
        if self.path.split("?")[0] == "/health":
            self._reply(200, {"ok": True, "model": MODEL_NAME})
        else:
            self._reply(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802 - 基类命名
        if self.path.split("?")[0] != "/asr":
            self._reply(404, {"ok": False, "error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            if not body:
                self._reply(400, {"ok": False, "error": "空音频"})
                return
            text = transcribe(body)
            self._reply(200, {"ok": True, "text": text})
        except Exception as exc:  # noqa: BLE001 - 服务不能因为一句坏音频就挂
            logger.exception("识别失败")
            self._reply(500, {"ok": False, "error": str(exc)})


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9881)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--language", default="zh")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    load(Path(args.model_dir), args.threads, args.language)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    logger.info("ASR 服务已启动：http://%s:%d/", args.host, args.port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        while True:
            threading.Event().wait(1.0)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
