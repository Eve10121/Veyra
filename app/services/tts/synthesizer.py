r"""TTS 语音合成与音色管理 HTTP 客户端（本地 GPT-SoVITS 与云端接口）。"""

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .text_cache import (
    CACHE_DIR,
    MAX_CHARS,
    TTSError,
    _cache_key,
    cached,
    logger,
    normalize_wav,
    speakable,
)


def synthesize(
    text: str,
    *,
    endpoint: str,
    ref_audio: str,
    ref_text: str,
    ref_lang: str = "ja",
    text_lang: str = "zh",
    variant: str = "",
    timeout: float = 120.0,
) -> Path:
    """合成一句，返回 wav 路径（命中缓存就直接返回）。失败抛 TTSError。"""
    clean = speakable(text)
    if not clean:
        raise TTSError("没有可念的内容")
    # variant 是模型版本（哪个 yaml / 哪套权重）：换了模型必须换缓存键，
    # 否则同一句话会一直播旧模型的结果，看着像「切换没生效」
    detail = f"{endpoint}|{ref_audio}|{ref_lang}|{text_lang}|{variant}"
    hit = cached(clean, detail)
    if hit is not None:
        logger.debug("语音命中缓存：%s", clean[:20])
        return hit

    payload = {
        "text": clean,
        "text_lang": text_lang,
        "ref_audio_path": ref_audio,
        "prompt_text": ref_text,
        "prompt_lang": ref_lang,
        "media_type": "wav",
        # 这一组是 v4 上听感最稳的参数，别再随手改
        "temperature": 0.7,
        "top_p": 0.8,
        "top_k": 10,
        "repetition_penalty": 1.35,
    }
    url = endpoint.rstrip("/") + "/tts"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    # 本机服务，别让系统代理插一脚
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as resp:
            data = resp.read()
    except urllib.error.HTTPError as exc:
        detail_text = ""
        try:
            detail_text = exc.read().decode("utf-8", "replace")[:200]
        except OSError:
            pass
        raise TTSError(f"合成服务返回 {exc.code}：{detail_text}") from exc
    except urllib.error.URLError as exc:
        raise TTSError(f"连不上合成服务（{endpoint}）：{exc.reason}") from exc
    except OSError as exc:
        raise TTSError(f"合成失败：{exc}") from exc

    if not data or len(data) < 1000:
        raise TTSError("合成服务返回了空音频")

    data = normalize_wav(data)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"{_cache_key(clean, detail)}.wav"
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    logger.info("语音已合成（%d 字 -> %d KB）", len(clean), len(data) // 1024)
    return path


_BREEZE_API = "https://api.breeze.blue/v1"


def _breeze_request(path: str, api_key: str, timeout: float, payload: dict | None = None) -> bytes:
    """BreezeBlue 的请求只发往官方 API，重定向不携带密钥。"""
    if not api_key or api_key.startswith("…"):
        raise TTSError("请填写 BreezeBlue API Key")
    if not api_key.isascii() or not api_key.isprintable():
        raise TTSError("请检查 BreezeBlue API Key 格式")
    request = urllib.request.Request(_BREEZE_API + path)
    request.add_unredirected_header("xi-api-key", api_key)
    if payload is not None:
        request.add_header("Content-Type", "application/json")
        request.data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310
            return resp.read()
    except urllib.error.HTTPError as exc:
        # 不把上游返回的请求正文、密钥等写进本地日志或回传到页面。
        reason = {
            401: "请检查 API Key", 402: "请检查账户积分", 403: "请检查密钥权限",
            404: "请检查音色 ID", 422: "请检查音色 ID、模型与朗读指令",
            429: "请求过于频繁，请稍后再试",
        }.get(exc.code, "请求失败，请稍后再试")
        raise TTSError(f"BreezeBlue 返回 {exc.code}，{reason}") from exc
    except OSError as exc:
        raise TTSError("连接 BreezeBlue 失败，请检查网络或稍后重试") from exc


def synthesize_cloud(
    text: str,
    *,
    base_url: str,
    model: str,
    voice: str,
    api_key: str,
    style: str = "openai",
    instructions: str = "",
    max_chars: int = MAX_CHARS,
    timeout: float = 90.0,
) -> Path:
    """走云端 TTS，返回缓存文件路径。

    * ``openai``：``POST {base}/audio/speech``，直接回音频字节（OpenAI / 各种中转站）
    * ``qwen``  ：千问AI平台的 ``/api/v1/services/audio/tts/SpeechSynthesizer``，
      先回一个 24 小时有效的音频 URL，再 GET 下来（DashScope 风格）
    * ``breezeblue``：按音色 ID 同步合成，直接返回 24 kHz WAV。
    返回的可能是 wav 也可能是 mp3 —— 按文件头判断，浏览器两种都能放。
    """
    clean = speakable(text, max_chars=max_chars)
    if not clean:
        raise TTSError("没有可念的内容")
    if not api_key:
        raise TTSError("请先在「语音与朗读」填写云端 TTS 的 API Key")
    if style == "breezeblue":
        if not voice or voice in (".", ".."):
            raise TTSError("请填写 BreezeBlue 音色 ID")
        detail = json.dumps([style, model, voice, instructions], ensure_ascii=False)
    else:
        detail = f"cloud|{style}|{base_url}|{model}|{voice}"
    hit = cached(clean, detail)
    if hit is not None:
        logger.debug("云端语音命中缓存：%s", clean[:20])
        return hit

    if style == "breezeblue":
        payload = {"text": clean}
        if model:
            payload["model_id"] = model
        if instructions:
            payload["instructions"] = instructions
        voice_id = urllib.parse.quote(voice, safe="")
        data = _breeze_request(
            f"/text-to-speech/{voice_id}?output_format=wav_24000", api_key, timeout, payload
        )
    else:
        data = _request_speech(clean, base_url, model, voice, api_key, style, timeout)

    if not data or len(data) < 500:
        raise TTSError("云端返回了空音频")

    if data[:4] == b"RIFF":
        ext = ".wav"
        data = normalize_wav(data)
    elif data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        ext = ".mp3"
    else:
        raise TTSError("云端返回的不是音频（检查模型名/接口地址）")

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"{_cache_key(clean, detail)}{ext}"
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    logger.info("云端语音已合成（%d 字 -> %d KB，%s）", len(clean), len(data) // 1024, ext)
    return path


def _request_speech(
    clean: str, base_url: str, model: str, voice: str, api_key: str, style: str, timeout: float,
) -> bytes:
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    if style == "qwen":
        url = base_url.rstrip("/") + "/services/audio/tts/SpeechSynthesizer"
        payload = {
            "model": model,
            "input": {
                "text": clean,
                "voice": voice,
                "format": "wav",
                "sample_rate": 24000,
            },
        }
    else:
        url = base_url.rstrip("/") + "/audio/speech"
        payload = {
            "model": model,
            "input": clean,
            "voice": voice,
            "response_format": "wav",
        }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310 - 用户自己填的地址
            data = resp.read()
    except urllib.error.HTTPError as exc:
        detail_text = ""
        try:
            detail_text = exc.read().decode("utf-8", "replace")[:300]
        except OSError:
            pass
        raise TTSError(f"云端 TTS 返回 {exc.code}：{detail_text}") from exc
    except urllib.error.URLError as exc:
        raise TTSError(f"连不上云端 TTS（{base_url}）：{exc.reason}") from exc
    except OSError as exc:
        raise TTSError(f"云端合成失败：{exc}") from exc

    if style == "qwen" and data[:4] != b"RIFF":
        # DashScope 风格：这里拿到的是 JSON，里面是音频 URL
        try:
            meta = json.loads(data.decode("utf-8"))
            audio_url = str(
                ((meta.get("output") or {}).get("audio") or {}).get("url") or ""
            )
        except ValueError:
            audio_url = ""
        if not audio_url:
            raise TTSError("千问没返回音频地址（检查模型名/音色是否存在）")
        try:
            with urllib.request.urlopen(audio_url, timeout=timeout) as resp:  # noqa: S310 - 平台给的地址
                data = resp.read()
        except (urllib.error.URLError, OSError) as exc:
            raise TTSError(f"下载合成音频失败：{exc}") from exc

    return data


def clone_voice(
    *,
    base_url: str,
    api_key: str,
    target_model: str,
    audio_path: str,
    prefix: str = "voice",
    timeout: float = 60.0,
    wait: float = 60.0,
) -> tuple[bool, str, str]:
    """用本地参考音频复刻一个音色，返回 (成功?, voice_id, 错误)。

    千问AI平台的流程：create_voice 拿到 voice_id → 轮询 query_voice 到
    `status=OK` → 合成时把 `voice` 填成这个 id。复刻本身免费，只有合成计费。
    音色绑定 target_model，不能跨模型用。
    """
    path = Path(audio_path or "")
    if not path.is_file():
        return False, "", f"参考音频不存在：{audio_path or '(空)'}"
    raw = path.read_bytes()
    if len(raw) > 10 * 1024 * 1024:
        return False, "", "参考音频超过 10MB（要求 ≤10MB）"
    if len(raw) < 20_000:
        return False, "", "参考音频太短（至少 5 秒连续朗读）"
    suffix = path.suffix.lower()
    mime = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4"}.get(
        suffix, "audio/wav"
    )
    audio_uri = f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"

    url = base_url.rstrip("/") + "/services/audio/tts/customization"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }

    def call(payload: dict) -> dict:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310
            return json.loads(resp.read().decode("utf-8") or "{}")

    try:
        created = call(
            {
                "model": "voice-enrollment",
                "input": {
                    "action": "create_voice",
                    "target_model": target_model,
                    "prefix": prefix,
                    "audio": audio_uri,
                },
            }
        )
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except OSError:
            pass
        return False, "", f"创建音色返回 {exc.code}：{detail}"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return False, "", f"创建音色失败：{exc}"

    voice_id = str(((created.get("output") or {}).get("voice_id")) or "")
    if not voice_id:
        return False, "", f"没拿到 voice_id：{json.dumps(created, ensure_ascii=False)[:200]}"
    logger.info("音色已提交复刻：%s（目标模型 %s）", voice_id, target_model)

    deadline = time.monotonic() + max(5.0, wait)
    while time.monotonic() < deadline:
        time.sleep(1.0)
        try:
            state = call(
                {"model": "voice-enrollment", "input": {"action": "query_voice", "voice_id": voice_id}}
            )
        except (urllib.error.URLError, OSError, ValueError) as exc:
            logger.debug("查询音色状态失败（继续等）：%s", exc)
            continue
        status = str(((state.get("output") or {}).get("status")) or "")
        if status == "OK":
            logger.info("音色复刻完成：%s", voice_id)
            return True, voice_id, ""
        if status and status not in ("DEPLOYING", "OK"):
            return False, voice_id, f"复刻失败：{status}"
    return False, voice_id, "复刻超时（还没就绪，稍后可以用这个 id 再试）"


def list_voices(
    *, base_url: str, api_key: str, style: str = "qwen",
    voice_type: str = "personal", search: str = "", timeout: float = 30.0,
) -> tuple[bool, list[dict], str]:
    """列出千问复刻音色，或 BreezeBlue 的个人 / 公共音色。"""
    if style == "breezeblue":
        if voice_type not in ("personal", "default"):
            return False, [], "请选择我的音色或公共音色"
        params = {"voice_type": voice_type, "page_size": "100"}
        if search:
            params["search"] = search
        try:
            raw = _breeze_request("/voices?" + urllib.parse.urlencode(params), api_key, timeout)
            page = json.loads(raw)
        except TTSError as exc:
            return False, [], str(exc)
        except ValueError:
            return False, [], "BreezeBlue 音色列表解析失败"
        if not isinstance(page, dict) or not isinstance(page.get("voices"), list):
            return False, [], "BreezeBlue 音色列表格式不正确"
        return True, [
            {"id": str(v["voice_id"]), "name": str(v.get("name") or v["voice_id"])}
            for v in page["voices"] if isinstance(v, dict) and v.get("voice_id")
        ], ""
    if not api_key:
        return False, [], "还没填云端 API Key"
    url = base_url.rstrip("/") + "/services/audio/tts/customization"
    payload = {"model": "voice-enrollment", "input": {"action": "list_voice"}}
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310
            data = json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except OSError:
            pass
        return False, [], f"取音色列表返回 {exc.code}：{detail}"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return False, [], f"取音色列表失败：{exc}"
    rows = ((data.get("output") or {}).get("voice_list")) or []
    voices = [
        {
            "id": str(row.get("voice_id") or ""),
            "model": str(row.get("target_model") or ""),
            "status": str(row.get("status") or ""),
            "created": str(row.get("gmt_create") or ""),
        }
        for row in rows
        if isinstance(row, dict) and row.get("voice_id")
    ]
    voices.sort(key=lambda item: item["created"], reverse=True)
    return True, voices, ""


def health(endpoint: str, timeout: float = 2.0) -> bool:
    """服务在不在。用来在页面上给个准话，而不是让用户等半天。"""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(endpoint.rstrip("/") + "/docs", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:  # noqa: BLE001 - 健康检查失败就是失败
        return False
