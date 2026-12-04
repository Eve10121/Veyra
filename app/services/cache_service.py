r"""缓存统计与清理：图片缓存 + 会话文字缓存。

设置页只调这里和 `Bridge` 的包装方法；真正删会话/图片的逻辑分别由
`SessionStore.clear_all()` 和 `chat_media.clear()` 负责，免得两头各写一份。
"""

from __future__ import annotations

from pathlib import Path

from paths import DATA_DIR
from services import chat_media

SESSION_DIR = DATA_DIR / "memory" / "sessions"
ARCHIVE_DIR = DATA_DIR / "memory" / "archive"


def _files(folder: Path) -> list[Path]:
    try:
        return [path for path in folder.glob("*.json") if path.is_file()]
    except OSError:
        return []


def _size(files: list[Path]) -> int:
    total = 0
    for path in files:
        try:
            total += path.stat().st_size
        except OSError:
            pass
    return total


def image_stats() -> dict:
    return chat_media.stats()


def text_stats() -> dict:
    sessions = _files(SESSION_DIR)
    archive = _files(ARCHIVE_DIR)
    return {
        "count": len(sessions) + len(archive),
        "bytes": _size(sessions) + _size(archive),
        "sessions": len(sessions),
        "archive": len(archive),
        "paths": [str(SESSION_DIR), str(ARCHIVE_DIR)],
    }


def clear_archive() -> dict:
    files = _files(ARCHIVE_DIR)
    size = _size(files)
    removed = 0
    for path in files:
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return {"count": removed, "bytes": size}


TTS_DIR = DATA_DIR / "cache" / "tts"


def _tts_files() -> list[Path]:
    try:
        return [
            path
            for path in TTS_DIR.iterdir()
            if path.is_file() and path.suffix.lower() in (".wav", ".mp3")
        ]
    except OSError:
        return []


def tts_stats() -> dict:
    files = _tts_files()
    return {
        "count": len(files),
        "bytes": _size(files),
        "paths": [str(TTS_DIR)],
    }


def clear_tts() -> dict:
    """删掉合成过的语音缓存。删了不会坏，下次念同一句会重新合成。"""
    files = _tts_files()
    size = _size(files)
    removed = 0
    for path in files:
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return {"count": removed, "bytes": size}


__all__ = [
    "SESSION_DIR",
    "ARCHIVE_DIR",
    "TTS_DIR",
    "image_stats",
    "text_stats",
    "tts_stats",
    "clear_archive",
    "clear_tts",
]
