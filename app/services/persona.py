r"""人格资产：`data\persona\persona.txt` 优先，缺失时回落到 `app\persona.txt`。

- 保存只写 `data\`，程序目录保持只读；
- 「恢复默认」= 删掉 data 副本，自动回落到 `app\persona.txt`；
- 改完由 `AgentService.reload_persona()` 热替换系统提示，不用重启。
"""

from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

from paths import APP_DIR, PERSONA_DIR

from . import versions

FALLBACK = APP_DIR / "persona.txt"
MAX_CHARS = 20000
# 每个会话一份人设：data\persona\sessions\<sha1(key)[:16]>.txt
# 没有这份 = 跟随全局（data\persona\persona.txt → app\persona.txt）
SESSION_DIR = Path(PERSONA_DIR) / "sessions"


def data_path() -> Path:
    return Path(PERSONA_DIR) / "persona.txt"


def session_path(key: str) -> Path:
    digest = hashlib.sha1(str(key or "").encode("utf-8")).hexdigest()[:16]
    return SESSION_DIR / f"{digest}.txt"


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def load() -> tuple[str, str]:
    """返回 (人设文本, 来源)；来源是 data / app / default。"""
    text = _read(data_path())
    if text:
        return text, "data"
    fallback = _read(FALLBACK)
    if fallback:
        return fallback, "app"
    return "", "default"


def _write(path: Path, text: str) -> str:
    clean = (text or "").strip()
    if not clean:
        raise ValueError("人设不能为空；想恢复默认请用「恢复默认」")
    if len(clean) > MAX_CHARS:
        raise ValueError(f"人设太长了（{len(clean)} 字，上限 {MAX_CHARS}）")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(clean + "\n", encoding="utf-8")
    os.replace(tmp, path)
    versions.snapshot("persona")  # 改人设是大事，每次都留一份
    return clean


def save(text: str) -> str:
    """写全局 data 副本，返回清理后的文本。校验不通过抛 ValueError。"""
    return _write(data_path(), text)


def reset() -> str:
    r"""删掉全局 data 副本，回到 app\persona.txt。"""
    try:
        data_path().unlink()
    except OSError:
        pass
    versions.snapshot("persona:reset")
    return load()[0]


# —— 每个会话一份 ——


def load_session(key: str) -> str:
    """这个会话自己的人设；空串 = 没有（跟随全局）。"""
    return _read(session_path(key))


def text_for(key: str) -> str:
    """真正要用的那份：会话自己的 > 全局 data > app 默认。"""
    return load_session(key) or load()[0]


def save_session(key: str, text: str) -> str:
    return _write(session_path(key), text)


def reset_session(key: str) -> None:
    """删掉这个会话的人设文件 = 回到跟随全局。"""
    try:
        session_path(key).unlink()
    except OSError:
        pass
    versions.snapshot("persona:reset")


def ensure_session(key: str, text: str = "") -> str:
    """给新会话建一份人设文件（已有就不动）。

    text 为空 → 复制当前全局人设，这样新会话一开口就是她原本的样子，
    之后各改各的、互不影响。
    """
    path = session_path(key)
    if path.is_file():
        return load_session(key)
    body = (text or "").strip() or load()[0]
    if not body:
        return ""
    try:
        return save_session(key, body)
    except ValueError:
        return ""


def meta_for(key: str) -> dict:
    """给「人格」面板用：当前会话这份 + 全局回退的情况。"""
    path = session_path(key)
    own = load_session(key)
    global_text, global_source = load()
    try:
        updated = path.stat().st_mtime if path.is_file() else None
    except OSError:
        updated = None
    return {
        "session_key": key,
        "has_own": bool(own),
        "own_chars": len(own),
        "chars": len(own or global_text),
        "global_chars": len(global_text),
        "global_source": global_source,
        "path": str(path),
        "fallback": str(FALLBACK),
        "fallback_exists": FALLBACK.is_file(),
        "updated_at": updated,
        "checked_at": time.time(),
        "max_chars": MAX_CHARS,
    }


def meta() -> dict:
    """给页面看的元信息（不含正文）。"""
    path = data_path()
    text, source = load()
    updated = None
    try:
        if source == "data":
            updated = path.stat().st_mtime
    except OSError:
        updated = None
    return {
        "source": source,
        "chars": len(text),
        "path": str(path),
        "fallback": str(FALLBACK),
        "fallback_exists": FALLBACK.is_file(),
        "updated_at": updated,
        "checked_at": time.time(),
        "max_chars": MAX_CHARS,
    }
