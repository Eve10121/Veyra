r"""语音识别（ASR）与语音合成（TTS）路由：静态模型资源、转写、朗读、复刻与配置。"""

from __future__ import annotations

import logging
import threading
from urllib.parse import parse_qs, urlparse

from paths import WORKSPACE
from services import asr as asr_service
from services import tts as tts_service

from .http import json_reply, read_json, send_bytes

logger = logging.getLogger("routes.tts")

ASR_DIR = WORKSPACE / "runtime" / "asr"
ASR_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".wasm": "application/wasm",
    ".onnx": "application/octet-stream",
}


def register(router) -> None:
    router.prefix("/asr/")(asr_asset)
    router.post("/api/asr")(asr_transcribe)
    router.get("/api/asr/status")(asr_status)
    router.get("/api/asr/config")(asr_config)
    router.post("/api/asr/config")(asr_config)
    router.post("/api/asr/download")(asr_download)
    router.get("/api/tts")(_tts_file)
    router.post("/api/tts")(tts_speak)
    router.get("/api/tts/status")(tts_status)
    router.post("/api/tts/clone")(tts_clone)
    router.get("/api/tts/voices")(tts_voices)
    router.post("/api/tts/voices")(tts_voices)
    router.post("/api/tts/server")(tts_server)
    router.get("/api/tts/config")(tts_config)
    router.post("/api/tts/config")(tts_config)


def asr_asset(handler) -> None:
    """runtime\\asr 下的语音识别资源；同样做目录穿越检查。"""
    name = handler.path.split("?", 1)[0][len("/asr/") :]
    root = ASR_DIR.resolve()
    target = (root / name).resolve()
    if root != target and root not in target.parents:
        handler.send_error(404)
        return
    if not target.is_file():
        handler.send_error(404)
        return
    try:
        data = target.read_bytes()
    except OSError:
        handler.send_error(404)
        return
    send_bytes(
        handler,
        data,
        ASR_TYPES.get(target.suffix.lower(), "application/octet-stream"),
        cache="max-age=86400",
    )


def asr_transcribe(handler) -> None:
    """本地 SenseVoice 转写：请求体是 16k 单声道 16bit PCM（裸字节或 WAV）。"""
    length = int(handler.headers.get("Content-Length") or 0)
    if length <= 0:
        json_reply(handler, {"error": "空音频"}, 400)
        return
    if length > 8 * 1024 * 1024:
        json_reply(handler, {"error": "音频太大（上限 8MB）"}, 413)
        return
    body = handler.rfile.read(length)
    ok, text, error = asr_service.transcribe(body)
    if not ok:
        json_reply(handler, {"error": error}, 503)
        return
    json_reply(handler, {"ok": True, "text": text})


def asr_status(handler) -> None:
    json_reply(handler, asr_service.status())


def asr_config(handler) -> None:
    if handler.command == "GET":
        json_reply(handler, _masked_asr_config(asr_service.load_config()))
        return
    ok, error, cfg = asr_service.save_config(read_json(handler))
    if ok:
        json_reply(handler, {"ok": True, "config": _masked_asr_config(cfg)})
    else:
        json_reply(handler, {"error": error}, 400)


def asr_download(handler) -> None:
    payload = read_json(handler) or {}
    model = str(payload.get("model") or "small").strip()
    if model not in asr_service.WHISPER_MODELS:
        json_reply(handler, {"error": f"不支持的离线模型规格：{model}"}, 400)
        return
    json_reply(handler, {"ok": True, "download": asr_service.start_whisper_download(model)})


def _masked_asr_config(cfg: dict) -> dict:
    view = dict(cfg)
    key = str(view.get("cloud_api_key") or "")
    if key:
        view["cloud_api_key"] = ("…" + key[-4:]) if len(key) > 8 else "…"
        view["cloud_api_key_set"] = True
    else:
        view["cloud_api_key_set"] = False
    return view


def _tts_file(handler) -> None:
    """把缓存好的语音发回页面。hash 是 32 位十六进制，不带路径，天然防穿越。"""
    query = parse_qs(urlparse(handler.path).query)
    name = (query.get("file") or [""])[0]
    if not name or not all(c in "0123456789abcdef" for c in name):
        json_reply(handler, {"error": "没有这个语音"}, 404)
        return
    path = None
    mime = "audio/wav"
    for ext, kind in ((".wav", "audio/wav"), (".mp3", "audio/mpeg")):
        candidate = tts_service.CACHE_DIR / f"{name}{ext}"
        if candidate.is_file():
            path, mime = candidate, kind
            break
    if path is None:
        json_reply(handler, {"error": "语音已经过期"}, 404)
        return
    send_bytes(handler, path.read_bytes(), mime, cache="public, max-age=604800")


def tts_speak(handler) -> None:
    logger.debug("tts 请求：referer=%s", handler.headers.get("Referer"))
    payload = read_json(handler)
    text = str(payload.get("text") or "")
    cfg = tts_service.load_config()
    backend = cfg["backend"]
    max_chars = cfg["max_chars"] if backend == "cloud" else tts_service.MAX_CHARS
    if backend not in ("gpt_sovits", "cloud"):
        json_reply(handler, {"error": "语音没开（或者用的系统声音）"}, 400)
        return
    try:
        if backend == "cloud":
            style = str(cfg.get("cloud_style") or "openai")
            prefix = "breezeblue" if style == "breezeblue" else "cloud"
            path = tts_service.synthesize_cloud(
                text,
                base_url=str(cfg.get("cloud_base_url") or ""),
                model=str(cfg.get(f"{prefix}_model") or ""),
                voice=tts_service.voice_for(str(payload.get("emotion") or ""), cfg),
                api_key=str(cfg.get(f"{prefix}_api_key") or ""),
                instructions=str(cfg.get("breezeblue_instructions") or "") if style == "breezeblue" else "",
                max_chars=max_chars,
                style=style,
            )
        else:
            path = tts_service.synthesize(
                text,
                endpoint=str(cfg["endpoint"]),
                ref_audio=str(cfg["ref_audio"]),
                ref_text=str(cfg["ref_text"]),
                ref_lang=str(cfg["ref_lang"]),
                text_lang=str(cfg["text_lang"]),
                variant=str(cfg.get("server_config") or ""),
            )
    except tts_service.TTSError as exc:
        logger.warning("语音合成失败：%s", exc)
        json_reply(handler, {"error": str(exc)}, 502)
        return
    try:
        handler.bridge.pet_mouth_for_text(tts_service.speakable(text, max_chars=max_chars), source="tts")
    except Exception:  # noqa: BLE001 - 口型没发出去也绝不能影响语音本身
        logger.warning("口型命令没发出去", exc_info=True)
    json_reply(handler, {"ok": True, "url": tts_service.to_url(path)})


def tts_status(handler) -> None:
    json_reply(handler, tts_service.status())


def tts_voices(handler) -> None:
    """GET 用已保存的配置。POST 可用刚填写的 BreezeBlue 密钥选音色，不落盘。"""
    cfg = tts_service.load_config()
    style = cfg["cloud_style"]
    payload = {}
    if handler.command == "POST":
        payload = read_json(handler)
        if payload.get("cloud_style") != "breezeblue":
            json_reply(handler, {"error": "请选择 BreezeBlue 接口"}, 400)
            return
        style = "breezeblue"
    prefix = "breezeblue" if style == "breezeblue" else "cloud"
    key = str(payload.get("breezeblue_api_key") or "").strip()
    if not key or key.startswith("…"):
        key = str(cfg.get(f"{prefix}_api_key") or "")
    ok, voices, error = tts_service.list_voices(
        base_url=str(cfg.get("cloud_base_url") or ""),
        api_key=key,
        style=style,
        voice_type=str(payload.get("voice_type") or "personal"),
        search=str(payload.get("search") or "").strip(),
    )
    if not ok:
        json_reply(handler, {"error": error}, 502)
        return
    json_reply(handler, {"ok": True, "voices": voices, "model": cfg.get(f"{prefix}_model") or ""})


def tts_clone(handler) -> None:
    """用本地参考音频复刻一个云端音色，成功后把 voice_id 写进配置。"""
    cfg = tts_service.load_config()
    if cfg.get("cloud_style") == "breezeblue":
        json_reply(handler, {"error": "请在 BreezeBlue 保存音色，再回来获取音色 ID"}, 400)
        return
    if not str(cfg.get("cloud_api_key") or ""):
        json_reply(handler, {"error": "先填云端 TTS 的 API Key"}, 400)
        return
    target = str(cfg.get("cloud_model") or "")
    if not target:
        json_reply(handler, {"error": "先填云端模型名（比如 qwen-audio-3.1-tts-flash）"}, 400)
        return
    ref = str(cfg.get("ref_audio") or "")
    payload = read_json(handler) or {}
    override = str(payload.get("ref_audio") or "").strip()
    if override:
        ref = override
    if not ref:
        json_reply(handler, {"error": "先填参考音频路径（就是 GPT-SoVITS 用的那个）"}, 400)
        return
    ok, voice_id, error = tts_service.clone_voice(
        base_url=str(cfg.get("cloud_base_url") or ""),
        api_key=str(cfg.get("cloud_api_key") or ""),
        target_model=target,
        audio_path=ref,
        prefix="veyra",
    )
    if not ok:
        json_reply(handler, {"error": error, "voice_id": voice_id}, 502)
        return
    tts_service.save_config({"cloud_voice": voice_id, "cloud_style": "qwen"})
    logger.info("复刻音色已写入配置：%s", voice_id)
    json_reply(handler, {"ok": True, "voice_id": voice_id, "model": target})


def tts_server(handler) -> None:
    """拉起 / 关闭本地合成服务。启动要几十秒，所以只丢线程，页面轮询 status。"""
    action = str((read_json(handler) or {}).get("action") or "start")
    if action == "start":
        cfg = tts_service.load_config()
        if cfg["backend"] != "gpt_sovits":
            json_reply(handler, {"error": "后端不是 GPT-SoVITS，不用起服务"}, 400)
            return
        state = tts_service.server_state()
        if state["state"] == "starting":
            json_reply(handler, {"ok": True, "server": state})
            return
        tts_service.mark_starting()
        threading.Thread(
            target=tts_service.ensure_started,
            args=(cfg,),
            name="tts-start",
            daemon=True,
        ).start()
        json_reply(handler, {"ok": True, "server": tts_service.server_state()})
        return
    if action == "stop":
        json_reply(handler, {"ok": True, "server": tts_service.stop_server()})
        return
    json_reply(handler, {"error": f"不认识的动作：{action}"}, 400)


def tts_config(handler) -> None:
    if handler.command == "GET":
        json_reply(handler, _masked_tts_config(tts_service.load_config()))
        return
    ok, error, cfg = tts_service.save_config(read_json(handler))
    if ok:
        json_reply(handler, {"ok": True, "config": _masked_tts_config(cfg)})
    else:
        json_reply(handler, {"error": error}, 400)


def _masked_tts_config(cfg: dict) -> dict:
    """回给页面时把云端 key 打码（只露尾巴），和 /api/config 的做法一致。"""
    view = dict(cfg)
    for field in ("cloud_api_key", "breezeblue_api_key"):
        key = str(view.get(field) or "")
        view[field + "_set"] = bool(key)
        if key:
            view[field] = ("…" + key[-4:]) if len(key) > 8 else "…"
    return view
