r"""入口脚本共用的启动装配。

三个入口以前各自抄一份「Settings.load → 叠 data\config → 建 SessionStore」，
下面把它们收成一处。**行为与之前完全一致**，另外多做了两件「资产化」的事：

- 记忆统一放 `data\memory\sessions`（会话）与 `data\memory\archive`（归档），
  不再随启动目录漂移，也不会写进 `app\`；
- 人设优先用 `data\persona\persona.txt`（可在界面里编辑），没有才用 `.env` 里的
  `SYSTEM_PROMPT` / `PERSONA_FILE`。

`load_settings_pair()` 返回 (基线, 叠加后)：基线是 `.env` 的值，
桌面端「恢复默认」需要它；叠加后才是真正用的配置。
"""

from __future__ import annotations

import logging
import os
from dataclasses import replace
from pathlib import Path

from agent_core.config import Settings, load_env
from agent_core.session import SessionStore

import config_overlay
from paths import PERSONA_DIR, SESSION_DIR, WORKSPACE

logger = logging.getLogger("bootstrap")

# 这些条目里有 httpx 0.28 解析不了的写法（例如 "[::1]"），会让第一次模型调用
# 直接抛 InvalidURL: Invalid port: ':1]'。只清理进程内的环境变量，不写系统设置。
_BAD_PROXY_CHARS = "[]"


def sanitize_proxy_env() -> list[str]:
    """去掉 NO_PROXY 里会让 httpx 崩掉的条目，返回清理过的变量名。"""
    cleaned_names: list[str] = []
    for name in ("NO_PROXY", "no_proxy"):
        raw = os.environ.get(name)
        if not raw:
            continue
        parts = [part.strip() for part in raw.split(",") if part.strip()]
        keep = [part for part in parts if not any(ch in part for ch in _BAD_PROXY_CHARS)]
        cleaned = ",".join(keep)
        if cleaned != raw:
            os.environ[name] = cleaned
            cleaned_names.append(name)
    if cleaned_names:
        logger.warning(
            "NO_PROXY 里有 httpx 解析不了的条目，已在本次进程内清理：%s",
            "、".join(cleaned_names),
        )
    return cleaned_names


def load_persona() -> str | None:
    """`data\\persona\\persona.txt` 的内容；没有/为空就返回 None（回落到 .env）。"""
    path = Path(PERSONA_DIR) / "persona.txt"
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text or None


def drop_owner_marker(settings: Settings) -> Settings:
    """关掉 QQ 时代的「主人 / 群友」标记（2026-11-29）。

    桌面端是**单用户**：没有第二个人、也没有群。可这段遗留还开着 ——
    `.env` 里的 `OWNER_QQ` 一直在，界面把「称呼」清成空串之后，系统提示里就变成
    「的 QQ 号是…，你平时管他叫「」」「我的主人是呀」，每条用户消息还会被加上 `【】` 前缀。

    `owner_qqs` 是这两处的唯一开关：
    `agent/persona.py` 的【关于…】段、`agent/context.py` 的 `【名字】` 前缀都只看它。
    清空它，两处都不再出现；`agent/` 是只读的，所以只能从配置这边关。
    """
    if not settings.owner_qqs:
        return settings
    return replace(settings, owner_qqs=())


def load_settings_pair(
    env_path: str | Path = ".env",
    *,
    session_dir: Path | None = SESSION_DIR,
) -> tuple[Settings, Settings]:
    """读 `.env` 并叠加 `data\\config`，返回 (基线, 实际使用)。

    `session_dir`：默认把会话固定到 `data\\memory\\sessions`（传 None 则保留配置里的值）。
    """
    sanitize_proxy_env()
    env = load_env(env_path)
    if not str(env.get("DEEPSEEK_API_KEY") or "").strip():
        # 全新安装 / Docker 首次启动还没有 .env 或 API Key 时允许冷启动，
        # 服务拉起后由网页「设置 → 开始」引导用户填写 Key（写入 data/config/secret.json）。
        patched_env = dict(env)
        patched_env["DEEPSEEK_API_KEY"] = "__onboarding__"
        base = replace(Settings.from_env(patched_env), api_key="")
        logger.info("未检测到 DEEPSEEK_API_KEY，将以引导模式冷启动（可在「设置 → 开始」填入）")
    else:
        base = Settings.from_env(env)
    if session_dir is not None and not Path(base.session_dir).is_absolute():
        base = replace(base, session_dir=str(session_dir))
    persona = load_persona()
    if persona:
        base = replace(base, system_prompt=persona)
        logger.info("人设来自 %s", Path(PERSONA_DIR) / "persona.txt")
    effective = drop_owner_marker(config_overlay.apply_for_workspace(base, WORKSPACE))
    return base, effective


def load_settings(env_path: str | Path = ".env", **kwargs) -> Settings:
    """只要实际使用的那一份配置。"""
    return load_settings_pair(env_path, **kwargs)[1]


def build_session_store(settings: Settings) -> SessionStore:
    # 导入的旧记忆常驻：被 TTL 清掉的话，启动时从 imported/ 补回来
    from services import memory_assets

    memory_assets.restore_imported()
    return SessionStore(
        persist_dir=settings.session_dir if settings.session_persist else None,
        ttl_seconds=settings.session_ttl_hours * 3600,
        max_turns=settings.max_history_turns,
    )


__all__ = [
    "SESSION_DIR",
    "build_session_store",
    "load_persona",
    "load_settings",
    "load_settings_pair",
]
