"""语音识别（ASR）服务：支持本地 SenseVoice、OpenAI 兼容云端转写与浏览器离线 Whisper 状态/下载。

后端模式（`data/config/asr.json`）：
- `auto`（默认）：本地 SenseVoice 可用时优先走 SenseVoice；否则若配置了云端 API Key 则走云端转写；
  否则返回不可用，前端可退回浏览器离线 Whisper。
- `cloud`：直接使用 OpenAI 兼容 `/audio/transcriptions` 接口（SiliconFlow / Groq / OpenAI 等）。
- `sensevoice`：仅使用本地 sherpa-onnx SenseVoice 子进程（`tools/asr-service.py`，127.0.0.1:9881）。
- `local`：仅使用浏览器端 transformers.js + ONNX WASM（Whisper）。
"""

from __future__ import annotations

import io
import json
import logging
import os
import socket
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any

import httpx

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
ASR_ROOT = ROOT / "runtime" / "asr"
MODEL_ROOT = ASR_ROOT / "sensevoice"
MODEL_DIR_NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
LIB_DIR = ASR_ROOT / "lib"
WHISPER_DIR = ASR_ROOT / "models"
CONFIG_FILE = ROOT / "data" / "config" / "asr.json"

BACKENDS = ("auto", "cloud", "sensevoice", "local")
WHISPER_MODELS = ("tiny", "base", "small")

DEFAULTS: dict[str, Any] = {
    "backend": "auto",
    "cloud_base_url": "https://api.siliconflow.cn/v1",
    "cloud_model": "FunAudioLLM/SenseVoiceSmall",
    "cloud_api_key": "",
    "cloud_language": "zh",
    "whisper_model": "small",
}

# 浏览器端 Whisper 离线资源（与 tools/asr-fetch.py 保持一致，发行包内无 tools/ 时也能一键下载）
NPM_VERSION = "2.17.2"
NPM_URL = f"https://registry.npmmirror.com/@xenova/transformers/-/transformers-{NPM_VERSION}.tgz"
LIB_MEMBERS = {
    "package/dist/transformers.min.js": "transformers.min.js",
    "package/dist/ort-wasm-simd.wasm": "ort-wasm-simd.wasm",
    "package/dist/ort-wasm-simd-threaded.wasm": "ort-wasm-simd-threaded.wasm",
}
WHISPER_FILES = (
    "config.json",
    "generation_config.json",
    "preprocessor_config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "onnx/encoder_model_quantized.onnx",
    "onnx/decoder_model_merged_quantized.onnx",
)
WHISPER_REQUIRED = (
    "config.json",
    "tokenizer.json",
    "onnx/encoder_model_quantized.onnx",
    "onnx/decoder_model_merged_quantized.onnx",
)
_DOWNLOAD_UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
}

_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_started_at = 0.0

_dl_lock = threading.Lock()
_download: dict[str, Any] = {
    "state": "idle",
    "model": "small",
    "step": "",
    "done_files": 0,
    "total_files": 0,
    "error": "",
}


# —— 配置读写 ——

def load_config() -> dict[str, Any]:
    cfg = dict(DEFAULTS)
    if CONFIG_FILE.is_file():
        try:
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key in DEFAULTS:
                    if key in raw and raw[key] is not None:
                        cfg[key] = str(raw[key])
        except (OSError, ValueError) as exc:
            logger.warning("读取 ASR 配置失败，回退默认：%s", exc)
    if cfg["backend"] not in BACKENDS:
        cfg["backend"] = DEFAULTS["backend"]
    if cfg["whisper_model"] not in WHISPER_MODELS:
        cfg["whisper_model"] = DEFAULTS["whisper_model"]
    return cfg


def save_config(patch: dict[str, Any] | None) -> tuple[bool, str, dict[str, Any]]:
    if not isinstance(patch, dict):
        return False, "配置格式不对", load_config()
    cfg = load_config()
    if "backend" in patch:
        backend = str(patch["backend"] or "").strip()
        if backend not in BACKENDS:
            return False, f"不支持的识别后端：{backend}", cfg
        cfg["backend"] = backend
    if "cloud_base_url" in patch:
        url = str(patch["cloud_base_url"] or "").strip()
        if url and not (url.startswith("http://") or url.startswith("https://")):
            return False, "云端 API 地址必须以 http:// 或 https:// 开头", cfg
        cfg["cloud_base_url"] = url
    if "cloud_model" in patch:
        cfg["cloud_model"] = str(patch["cloud_model"] or "").strip()
    if "cloud_language" in patch:
        cfg["cloud_language"] = str(patch["cloud_language"] or "").strip()
    if "cloud_api_key" in patch:
        key = str(patch["cloud_api_key"] or "").strip()
        if key:
            cfg["cloud_api_key"] = key
    if patch.get("clear_cloud_api_key"):
        cfg["cloud_api_key"] = ""
    if "whisper_model" in patch:
        model = str(patch["whisper_model"] or "").strip()
        if model not in WHISPER_MODELS:
            return False, f"不支持的离线模型规格：{model}", cfg
        cfg["whisper_model"] = model

    try:
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(CONFIG_FILE.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
            os.replace(tmp, CONFIG_FILE)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
    except OSError as exc:
        logger.warning("保存 ASR 配置失败：%s", exc)
        return False, f"保存失败：{exc}", cfg
    return True, "", cfg


def cloud_configured(cfg: dict[str, Any] | None = None) -> bool:
    cur = cfg if cfg is not None else load_config()
    return bool(str(cur.get("cloud_base_url") or "").strip() and str(cur.get("cloud_api_key") or "").strip())


# —— 本地 SenseVoice 子进程 ——

def model_dir() -> Path:
    return MODEL_ROOT / MODEL_DIR_NAME


def model_file() -> Path:
    base = model_dir()
    int8 = base / "model.int8.onnx"
    return int8 if int8.is_file() else base / "model.onnx"


def available() -> bool:
    """本地 SenseVoice 依赖和模型都在，才认为这个后端可用。"""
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
    """关掉本进程拉起的 ASR 服务（退出时调）。"""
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


def transcribe_sensevoice(pcm: bytes, timeout: float = 90.0) -> tuple[bool, str, str]:
    """把 PCM（裸 16k 单声道 16bit 或 WAV）交给本地 SenseVoice 服务。"""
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


# —— 云端 OpenAI 兼容转写 ——

def _pcm_to_wav(pcm: bytes, sample_rate: int = 16000) -> bytes:
    """把 16k 单声道 16bit 裸 PCM 包成标准 WAV；若已是 WAV 则原样返回。"""
    if len(pcm) >= 12 and pcm[:4] == b"RIFF" and pcm[8:12] == b"WAVE":
        return pcm
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def _transcriptions_url(base_url: str) -> str:
    clean = base_url.strip().rstrip("/")
    if clean.endswith("/audio/transcriptions"):
        return clean
    return f"{clean}/audio/transcriptions"


def transcribe_cloud(
    pcm: bytes,
    *,
    base_url: str,
    api_key: str,
    model: str,
    language: str = "",
    timeout: float = 45.0,
) -> tuple[bool, str, str]:
    """调用 OpenAI 兼容 `/audio/transcriptions` 接口转写音频。"""
    if not pcm:
        return False, "", "空音频"
    if not base_url.strip():
        return False, "", "请先在语音设置里填写云端转写 API 地址"
    if not api_key.strip():
        return False, "", "请先在语音设置里填写云端转写 API Key"
    use_model = model.strip() or DEFAULTS["cloud_model"]
    url = _transcriptions_url(base_url)
    wav_bytes = _pcm_to_wav(pcm)
    form_data: dict[str, str] = {"model": use_model}
    if language.strip():
        form_data["language"] = language.strip()
    try:
        resp = httpx.post(
            url,
            headers={"Authorization": f"Bearer {api_key.strip()}"},
            data=form_data,
            files={"file": ("audio.wav", wav_bytes, "audio/wav")},
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        logger.warning("云端 ASR 请求失败：%s", exc)
        return False, "", f"连不上云端转写服务：{exc}"

    if resp.status_code >= 400:
        detail = ""
        try:
            err_json = resp.json()
            if isinstance(err_json, dict):
                err_obj = err_json.get("error")
                if isinstance(err_obj, dict):
                    detail = str(err_obj.get("message") or "")
                elif err_obj:
                    detail = str(err_obj)
                elif err_json.get("message"):
                    detail = str(err_json["message"])
        except ValueError:
            detail = resp.text[:160].strip()
        logger.warning("云端 ASR 返回 %s：%s", resp.status_code, detail)
        msg = f"云端转写返回 {resp.status_code}" + (f"：{detail}" if detail else "")
        return False, "", msg

    try:
        payload = resp.json()
        if isinstance(payload, dict):
            text = str(payload.get("text") or "").strip()
        else:
            text = str(payload or "").strip()
    except ValueError:
        text = resp.text.strip()
    return True, text, ""


def transcribe(pcm: bytes, timeout: float = 90.0) -> tuple[bool, str, str]:
    """按当前配置路由到云端转写或本地 SenseVoice。"""
    if not pcm:
        return False, "", "空音频"
    cfg = load_config()
    backend = cfg["backend"]
    if backend == "cloud":
        return transcribe_cloud(
            pcm,
            base_url=cfg["cloud_base_url"],
            api_key=cfg["cloud_api_key"],
            model=cfg["cloud_model"],
            language=cfg["cloud_language"],
            timeout=min(timeout, 60.0),
        )
    if backend == "sensevoice":
        return transcribe_sensevoice(pcm, timeout=timeout)
    if backend == "local":
        return False, "", "当前已设置为仅使用浏览器离线 Whisper"
    # auto 模式：本地 SenseVoice 优先，其次云端转写
    if available() or port_open():
        return transcribe_sensevoice(pcm, timeout=timeout)
    if cloud_configured(cfg):
        return transcribe_cloud(
            pcm,
            base_url=cfg["cloud_base_url"],
            api_key=cfg["cloud_api_key"],
            model=cfg["cloud_model"],
            language=cfg["cloud_language"],
            timeout=min(timeout, 60.0),
        )
    return False, "", "未配置语音识别引擎：请在「语音与朗读」中填写云端转写 Key 或下载离线模型"


# —— 浏览器离线 Whisper 状态检查与一键下载 ——

def whisper_status(model: str | None = None) -> dict[str, Any]:
    want = model if model in WHISPER_MODELS else load_config()["whisper_model"]
    lib_missing = [
        name
        for name in LIB_MEMBERS.values()
        if not ((LIB_DIR / name).is_file() and (LIB_DIR / name).stat().st_size > 0)
    ]
    model_path = WHISPER_DIR / f"whisper-{want}"
    model_missing = [
        rel
        for rel in WHISPER_REQUIRED
        if not ((model_path / rel).is_file() and (model_path / rel).stat().st_size > 0)
    ]
    installed = [
        m
        for m in WHISPER_MODELS
        if all(
            ((WHISPER_DIR / f"whisper-{m}" / rel).is_file() and (WHISPER_DIR / f"whisper-{m}" / rel).stat().st_size > 0)
            for rel in WHISPER_REQUIRED
        )
    ]
    return {
        "ready": not lib_missing and not model_missing,
        "lib_ready": not lib_missing,
        "model": f"whisper-{want}",
        "model_size": want,
        "installed_models": installed,
        "missing": lib_missing + model_missing,
    }


def download_state() -> dict[str, Any]:
    with _dl_lock:
        return dict(_download)


def _set_download(**fields: Any) -> None:
    with _dl_lock:
        _download.update(fields)


def _fetch_file(url: str, target: Path) -> None:
    if target.is_file() and target.stat().st_size > 0:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".part")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        req = urllib.request.Request(url, headers=_DOWNLOAD_UA)
        with opener.open(req, timeout=120) as resp, tmp.open("wb") as fh:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
        tmp.replace(target)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _download_whisper_worker(model: str) -> None:
    total = 1 + len(WHISPER_FILES)
    done = 0
    try:
        _set_download(state="downloading", model=model, step="正在下载浏览器推理库 transformers.js…", done_files=0, total_files=total, error="")
        LIB_DIR.mkdir(parents=True, exist_ok=True)
        missing_lib = [
            name
            for name in LIB_MEMBERS.values()
            if not ((LIB_DIR / name).is_file() and (LIB_DIR / name).stat().st_size > 0)
        ]
        if missing_lib:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            req = urllib.request.Request(NPM_URL, headers=_DOWNLOAD_UA)
            with opener.open(req, timeout=120) as resp:
                blob = resp.read()
            with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
                for member, name in LIB_MEMBERS.items():
                    target = LIB_DIR / name
                    if target.is_file() and target.stat().st_size > 0:
                        continue
                    extracted = tar.extractfile(member)
                    if extracted is None:
                        raise RuntimeError(f"推理库缺少文件 {member}")
                    target.write_bytes(extracted.read())
        done += 1
        _set_download(done_files=done)

        target_dir = WHISPER_DIR / f"whisper-{model}"
        target_dir.mkdir(parents=True, exist_ok=True)
        base = f"https://hf-mirror.com/Xenova/whisper-{model}/resolve/main/"
        for rel in WHISPER_FILES:
            _set_download(step=f"正在下载 whisper-{model}/{rel}…", done_files=done)
            try:
                _fetch_file(base + rel, target_dir / rel)
            except Exception as exc:
                if rel in WHISPER_REQUIRED:
                    raise RuntimeError(f"下载 {rel} 失败：{exc}") from exc
                logger.warning("可选文件 %s 下载失败（已忽略）：%s", rel, exc)
            done += 1
            _set_download(done_files=done)

        st = whisper_status(model)
        if not st["ready"]:
            raise RuntimeError("下载不完整，缺少：" + ", ".join(st["missing"]))
        save_config({"whisper_model": model})
        _set_download(state="done", step=f"离线模型 whisper-{model} 已就绪", done_files=total, total_files=total, error="")
    except Exception as exc:  # noqa: BLE001
        logger.warning("下载离线 Whisper 失败：%s", exc)
        _set_download(state="failed", step="下载失败", error=str(exc))


def start_whisper_download(model: str = "small") -> dict[str, Any]:
    want = model if model in WHISPER_MODELS else "small"
    with _dl_lock:
        if _download["state"] == "downloading":
            return dict(_download)
        _download.update(
            state="downloading",
            model=want,
            step="准备开始下载…",
            done_files=0,
            total_files=1 + len(WHISPER_FILES),
            error="",
        )
    threading.Thread(
        target=_download_whisper_worker,
        args=(want,),
        name=f"asr-download-{want}",
        daemon=True,
    ).start()
    return download_state()


def status() -> dict[str, Any]:
    cfg = load_config()
    sv_ready = available()
    sv_running = port_open()
    cloud_ready = cloud_configured(cfg)
    wh = whisper_status(cfg["whisper_model"])
    backend = cfg["backend"]
    if backend == "cloud":
        active = "cloud" if cloud_ready else "none"
    elif backend == "sensevoice":
        active = "sensevoice" if (sv_ready or sv_running) else "none"
    elif backend == "local":
        active = "whisper" if wh["ready"] else "none"
    else:
        if sv_ready or sv_running:
            active = "sensevoice"
        elif cloud_ready:
            active = "cloud"
        elif wh["ready"]:
            active = "whisper"
        else:
            active = "none"
    return {
        "available": sv_ready,
        "running": sv_running,
        "model": model_file().name if model_file().is_file() else "",
        "dir": str(model_dir()),
        "backend": backend,
        "active": active,
        "sensevoice": {"available": sv_ready, "running": sv_running},
        "cloud": {
            "configured": cloud_ready,
            "base_url": cfg["cloud_base_url"],
            "model": cfg["cloud_model"],
        },
        "whisper": wh,
        "download": download_state(),
    }
