r"""TTS 文本预处理、wav 响度归一化与本地缓存。"""

from __future__ import annotations

import array
import hashlib
import io
import logging
import re
import sys
import urllib.parse
import wave
from pathlib import Path

from paths import DATA_DIR

logger = logging.getLogger("tts")

CACHE_DIR = DATA_DIR / "cache" / "tts"
# 一次合成超过这个长度就截断：长文一口气念三十秒很烦，而且拖慢回复
MAX_CHARS = 160
# GPT-SoVITS 输出的峰值通常只有满量程的 15~20%，不归一化会明显偏小
TARGET_PEAK = 0.89

# 表情、markdown 符号、括号里的动作描述，念出来都是噪音
_STRIP = [
    (re.compile(r"```.*?```", re.S), ""),
    (re.compile(r"\*\*(.+?)\*\*"), r"\1"),
    (re.compile(r"[*_`#>]+"), ""),
    (re.compile(r"\[([^\]]+)\]\([^)]+\)"), r"\1"),
    (re.compile(r"（[^）]{0,20}）|\([^)]{0,20}\)"), ""),
    (re.compile(r"[\[\]【】]"), ""),
    (re.compile(r"\\p{Emoji}", re.UNICODE), ""),
]
_SENTENCE = re.compile(r"[^。！？!?…\n]+[。！？!?…]*")


class TTSError(RuntimeError):
    """合成失败（服务没起、模型没加载、超时……）。调用方应该退化到系统声音。"""


def _emoji_re() -> re.Pattern[str]:
    # 单独写出来是因为上面的正则表里写不出 \p{Emoji}
    return re.compile(
        "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F2FF]+",
        re.UNICODE,
    )


_EMOJI = _emoji_re()


def speakable(text: str, max_chars: int = MAX_CHARS) -> str:
    """把她的话变成适合念的短句：去表情、去 markdown，只留前几句。"""
    raw = (text or "").strip()
    if not raw:
        return ""
    for pattern, repl in _STRIP:
        raw = pattern.sub(repl, raw)
    raw = _EMOJI.sub("", raw)
    raw = re.sub(r"\s+", " ", raw).strip()

    pieces = [p.strip() for p in _SENTENCE.findall(raw) if p.strip()]
    picked: list[str] = []
    total = 0
    for piece in pieces:
        if total + len(piece) > max_chars and picked:
            break
        picked.append(piece)
        total += len(piece)
        if len(picked) >= 6:  # 最多六句（2026-12-01 从 3 放开：拆条后整段朗读常超过三句）
            break
    return "".join(picked)[:max_chars].strip()


def normalize_wav(data: bytes) -> bytes:
    """把峰值拉到 0.89 满量程。已经是正常音量或者格式不认识的，原样返回。"""
    try:
        with wave.open(io.BytesIO(data)) as src:
            params = src.getparams()
            frames = src.readframes(src.getnframes())
    except (wave.Error, EOFError):
        return data
    if params.sampwidth != 2 or not frames or len(frames) % 2 != 0:
        return data
    samples = array.array("h")
    samples.frombytes(frames)
    if sys.byteorder != "little":
        samples.byteswap()
    peak = max(abs(min(samples)), abs(max(samples)))
    if peak <= 0:
        return data
    target = int(TARGET_PEAK * 32767)
    if peak >= target * 0.97:  # 已经够响，别把底噪也放大
        return data
    gain = target / peak
    scaled = array.array(
        "h",
        (max(-32768, min(32767, int(round(s * gain)))) for s in samples),
    )
    if sys.byteorder != "little":
        scaled.byteswap()
    boosted = scaled.tobytes()
    out = io.BytesIO()
    with wave.open(out, "wb") as dst:
        dst.setparams(params)
        dst.writeframes(boosted)
    return out.getvalue()


def _cache_key(text: str, detail: str) -> str:
    return hashlib.sha256(f"{detail}\x00{text}".encode("utf-8")).hexdigest()[:32]


def cached(text: str, detail: str) -> Path | None:
    stem = _cache_key(text, detail)
    for ext in (".wav", ".mp3"):
        path = CACHE_DIR / f"{stem}{ext}"
        if path.is_file():
            return path
    return None


def to_url(path: Path) -> str:
    """给页面用的地址：/api/tts?file=<hash>，带指纹方便浏览器缓存。"""
    return "/api/tts?file=" + urllib.parse.quote(path.stem)
