"""会话服务：会话切换/新建/重命名/删除、历史格式化、元数据、人设与模式切换。"""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import replace
from typing import Callable

import agent_setup
from agent_core.engine.persona import Persona
from agent_core.config import Settings
from agent_core.session import SessionStore
from media import avatar_for, user_avatar_file
from services import chat_media
from services import doc_turn
from services import memory_assets
from services import memory_profile
from services import persona as persona_asset
from services import session_mode
from services import session_repair
from services import ui_prefs

logger = logging.getLogger("chat_web")

SESSION_KEY = "web:main"
# 桌面操控的一次性上下文：每条桌面指令前清空，不写进她的人格对话记忆（§27.17）
DESKTOP_KEY = "desk:scratch"

# —— 会话模式（§75）——
# 对话模式（纯聊天）往人设末尾加的一段。工具表在 ext_tools 里已经收窄，
# 这里再明确说一遍"这轮只聊天"，免得她照着扩展的环境说明去操作电脑。
CHAT_MODE_PROMPT = """【现在是「对话」模式】
这一轮只是聊天：不要操作电脑、不要跑游戏脚本、不要做身体动作，也不要假装做了。
能用的只有：查资料（web_search / fetch_page）、看时间（get_time）、
记笔记（remember / search_notes）、设提醒（add_reminder / add_alarm）、
看待办（list_todos）、查天气（get_weather）。
他让你动手（开程序、点屏幕、跑脚本、截图、看窗口）时，就说现在是对话模式，
让他切到「工作任务」再动手——不要含糊答应，也不要描述「我打开了」。
（有的扩展在能力说明里写着「看屏幕用 win_look」「跑日常用 maa_daily」，那些只在
「工作任务」模式生效；对话模式下你调了也会被拒绝，别白试。）"""


def bot_name(settings: Settings) -> str:
    """人设里的名字，给窗口/顶栏当默认值。

    老格式是第一段写 `【角色名字】<名字>`；markdown 那种档案写的是 `- 姓名：Veyra`，
    也认 `* 代号 / 姓名：Veyra（…）`。都读不到就回落产品名「Veyra」。
    """
    text = settings.system_prompt or ""
    match = re.search(r"【角色名字】\s*([^\n【]+)", text)
    if not match:
        # markdown 档案：`- 姓名：Veyra`，也认 `* 代号 / 姓名：Veyra（叫…都行）`
        match = re.search(
            r"(?m)^[\s>*\-+]*(?:[^\n：:]{0,24}?[/、]\s*)?姓名\s*[:：]\s*([^\n（(，,、/]+)",
            text,
        )
    if match:
        return match.group(1).strip()[:12]
    return "Veyra"


def format_history(conversation) -> list[dict]:
    """把会话对象格式化成前端聊天历史列表（纯格式化，便于单测和兼容包装）。"""
    items = []
    for index, turn in enumerate(conversation.turns):
        content = turn.get("content")
        if not isinstance(content, str):
            continue
        role = turn.get("role", "assistant")
        entry = {"id": index, "role": role}
        if turn.get("at"):
            entry["at"] = turn["at"]
        if role == "user" and content.startswith("（事件·"):
            source = content[4:].split("）", 1)[0]
            items.append({**entry, "role": "event", "source": source, "text": content})
            continue
        entry["text"] = session_repair.strip_emotion(
            turn.get("display") or doc_turn.display_for(content)
        )
        if turn.get("display_only"):
            entry["display_only"] = True
        if turn.get("emotion"):
            entry["emotion"] = str(turn["emotion"])
        if turn.get("archived"):
            entry["archived"] = True
        steps = turn.get("steps")
        if isinstance(steps, list) and steps:
            entry["steps"] = steps
        if turn.get("elapsed"):
            entry["elapsed"] = turn["elapsed"]
        media = turn.get("images")
        if isinstance(media, list) and media:
            urls = [
                chat_media.url(ref)
                for ref in media
                if isinstance(ref, dict) and ref.get("id")
            ]
            if urls:
                entry["images"] = urls
        items.append(entry)
    return items


class SessionService:
    """管理网页多会话状态、历史增删、头像与人设/模式切换。"""

    def __init__(
        self,
        *,
        sessions: SessionStore,
        busy: threading.Lock,
        get_settings: Callable[[], Settings],
        get_agent: Callable,
        emit: Callable[[dict], None],
        unread_for: Callable[[str], int],
        clear_unread: Callable[[str], None],
        active_key: str = SESSION_KEY,
    ) -> None:
        self._sessions = sessions
        self._busy = busy
        self._get_settings = get_settings
        self._get_agent = get_agent
        self._emit = emit
        self._unread_for = unread_for
        self._clear_unread = clear_unread
        self.active_key = active_key
        memory_profile.set_active_key(self.active_key)

    def history(self) -> list[dict]:
        return format_history(self._sessions.get(self.active_key))

    def delete_messages(self, ids) -> dict:
        """右键删除：把选中的消息从当前会话里删掉（id 就是 turns 下标）。"""
        if self._busy.locked():
            return {"ok": False, "error": "正在回复，等这一轮说完再删"}
        if not isinstance(ids, list) or not ids:
            return {"ok": False, "error": "没有选中消息"}
        if len(ids) > 500:
            return {"ok": False, "error": "一次最多删 500 条"}
        conversation = self._sessions.get(self.active_key)
        removed = conversation.remove_turns(ids)
        if not removed:
            return {"ok": False, "error": "这些消息已经不在了"}
        self._emit({"type": "session", "key": self.active_key})
        logger.info("删除消息：%d 条（剩 %d）", removed, len(conversation.turns))
        return {"ok": True, "removed": removed, "turns": len(conversation.turns)}

    def pop_last_exchange(self, edited_text: str | None = None) -> tuple[bool, str, dict, int]:
        """弹出最后一轮非归档的用户消息及其后的助手回复，供重新生成或编辑重发。"""
        if self._busy.locked():
            return False, "正在回复，等这一轮说完再重试", {}, 409
        conversation = self._sessions.get(self.active_key)
        indices: list[int] = []
        matched_user: dict | None = None
        for idx in range(len(conversation.turns) - 1, -1, -1):
            turn = conversation.turns[idx]
            if turn.get("archived"):
                break
            role = turn.get("role", "assistant")
            content = turn.get("content")
            if role == "user" and isinstance(content, str) and not content.startswith("（事件·"):
                indices.append(idx)
                matched_user = turn
                break
            if role == "assistant" or turn.get("display_only"):
                indices.append(idx)
                continue
            break
        if matched_user is None:
            return False, "没有可以重新生成的对话", {}, 400
        raw_edited = (edited_text or "").strip() if edited_text is not None else ""
        next_text = raw_edited or str(matched_user.get("content") or "").strip()
        next_display = raw_edited or str(matched_user.get("display") or next_text).strip()
        if not next_text:
            return False, "消息内容为空，不能重新生成", {}, 400
        removed = conversation.remove_turns(indices)
        return (
            True,
            "",
            {
                "text": next_text,
                "display": next_display,
                "history": format_history(conversation),
                "removed": removed,
            },
            200,
        )

    def set_summary(self, key: str = "", text: str = "") -> dict:
        """手改摘要（记忆面板）。"""
        if self._busy.locked():
            return {"ok": False, "error": "正在回复，等这一轮说完再改"}
        target = str(key or "").strip() or self.active_key
        known = {item["key"] for item in self.sessions_view()["items"]}
        if target not in known:
            return {"ok": False, "error": f"没有这个会话：{target}"}
        settings = self._get_settings()
        limit = max(200, int(getattr(settings, "summary_max_chars", 1200) or 1200))
        clean = str(text or "").replace("\r\n", "\n").strip()
        if len(clean) > limit:
            return {"ok": False, "error": f"摘要最多 {limit} 字（现在 {len(clean)} 字）"}
        conversation = self._sessions.get(target)
        conversation.summary = clean
        conversation.save()
        logger.info("手改摘要：%s → %d 字", conversation.key, len(clean))
        return {
            "ok": True,
            "key": conversation.key,
            "summary": clean,
            "chars": len(clean),
        }

    def meta(self) -> dict:
        conversation = self._sessions.get(self.active_key)
        settings = self._get_settings()
        default_bot = bot_name(settings)
        return {
            "bot": (ui_prefs.load().get("bot_nickname") or default_bot),
            "bot_default": default_bot,
            "title": str(getattr(conversation, "title", "") or ""),
            "me": settings.owner_name or "你",
            "model": settings.model,
            "session": self.active_key,
            "mode": self.mode_of(self.active_key),
            "turns": len(conversation.turns),
            "summary": len(conversation.summary),
            "avatar": avatar_for(self.active_key) is not None,
            "avatar_mtime": self._avatar_stamp(),
            "user_avatar": user_avatar_file() is not None,
            "user_avatar_mtime": self._user_avatar_stamp(),
        }

    def _avatar_stamp(self) -> int:
        path = avatar_for(self.active_key)
        try:
            return int(path.stat().st_mtime) if path is not None else 0
        except OSError:
            return 0

    def _user_avatar_stamp(self) -> int:
        path = user_avatar_file()
        try:
            return int(path.stat().st_mtime) if path is not None else 0
        except OSError:
            return 0

    # —— 多个会话 ——
    def sessions_view(self) -> dict:
        from services import memory as memory_service

        rows = memory_service.overview().get("sessions", [])
        items = [
            {
                "key": str(row.get("key")),
                "title": str(row.get("title") or ""),
                "turns": int(row.get("turns") or 0),
                "updated_at": float(row.get("updated_at") or 0),
                "imported": bool(row.get("imported")),
                "mode": session_mode.normalize(row.get("mode")),
                "active": str(row.get("key")) == self.active_key,
                "unread": self._unread_for(str(row.get("key"))),
            }
            for row in rows
            if str(row.get("key")) != DESKTOP_KEY
        ]
        if not any(item["active"] for item in items):
            conversation = self._sessions.get(self.active_key)
            items.insert(
                0,
                {
                    "key": self.active_key,
                    "title": str(getattr(conversation, "title", "") or ""),
                    "turns": len(conversation.turns),
                    "updated_at": time.time(),
                    "imported": False,
                    "mode": session_mode.normalize(
                        getattr(conversation, "mode", session_mode.DEFAULT)
                    ),
                    "active": True,
                },
            )
        items.sort(key=lambda item: (not item["active"], -item["updated_at"]))
        active_mode = self.mode_of(self.active_key)
        for item in items:
            if item["key"] == self.active_key:
                item["mode"] = active_mode
        return {
            "active": self.active_key,
            "mode": active_mode,
            "items": items,
            "busy": self._busy.locked(),
        }

    def switch_to(self, key: str) -> None:
        from services import desktop_policy

        if key != self.active_key:
            desktop_policy.revoke()
        self.active_key = key
        memory_profile.set_active_key(key)
        self._clear_unread(str(key))
        self._emit({"type": "session", "key": key})

    def switch_session(self, payload: dict) -> tuple[bool, str, dict, int]:
        if self._busy.locked():
            return False, "正在回复，等这一轮说完再切", {}, 409
        key = str(payload.get("key") or "").strip()
        if not key:
            return False, "缺少会话 key", {}, 400
        known = {item["key"] for item in self.sessions_view()["items"]}
        if key not in known:
            return False, f"没有这个会话：{key}", {}, 404
        self.switch_to(key)
        logger.info("切换会话：%s", key)
        return True, "", self.sessions_view(), 200

    def rename_session(self, payload: dict) -> tuple[bool, str, dict, int]:
        """给会话起个名字（只影响列表显示，不动 key / 记忆内容）。"""
        key = str(payload.get("key") or "").strip()
        title = " ".join(str(payload.get("title") or "").split())[:40]
        if not key:
            return False, "缺少会话 key", {}, 400
        known = {item["key"] for item in self.sessions_view()["items"]}
        if key not in known:
            return False, f"没有这个会话：{key}", {}, 404
        conversation = self._sessions.get(key)
        conversation.title = title
        conversation.save()
        logger.info("会话改名：%s -> %s", key, title or "（清空）")
        return True, "", self.sessions_view(), 200

    def delete_session(self, payload: dict) -> tuple[bool, str, dict, int]:
        """删掉一个会话：正文、摘要、归档、它自己那份人设、导入副本。"""
        key = str(payload.get("key") or "").strip()
        if not key:
            return False, "缺少会话 key", {}, 400
        if key == self.active_key:
            return False, "这是当前会话，先切到别的再删", {}, 409
        if self._busy.locked():
            return False, "正在回复，等这一轮说完再删", {}, 409
        known = {item["key"] for item in self.sessions_view()["items"]}
        if key not in known:
            return False, f"没有这个会话：{key}", {}, 404
        self._sessions.drop(key)
        try:
            persona_asset.session_path(key).unlink(missing_ok=True)
        except OSError:
            logger.warning("删不掉会话人设：%s", key, exc_info=True)
        removed = memory_assets.forget(key)
        self._get_agent().memory.prompt_tokens.pop(key, None)
        logger.info("会话已删除：%s（连带 %d 个记忆文件）", key, len(removed))
        return True, "", self.sessions_view(), 200

    def new_session(self, payload: dict | None = None) -> tuple[bool, str, dict, int]:
        if self._busy.locked():
            return False, "正在回复，等这一轮说完再开", {}, 409
        title = " ".join(str((payload or {}).get("title") or "").split())[:40]
        key = f"web:{int(time.time())}"
        index = 2
        known = {item["key"] for item in self.sessions_view()["items"]}
        while key in known:
            key = f"web:{int(time.time())}-{index}"
            index += 1
        conversation = self._sessions.get(key)
        conversation.title = title
        conversation.save()
        persona_asset.ensure_session(key, str((payload or {}).get("persona") or ""))
        self.switch_to(key)
        logger.info("新建会话：%s%s", key, f"（{title}）" if title else "")
        return True, "", self.sessions_view(), 200

    def reset(self) -> None:
        self._sessions.reset(self.active_key)
        if memory_assets.mark_cleared(self.active_key):
            logger.info("已标记清空，重启后不会自动恢复导入的记忆")
        self._emit({"type": "reset"})
        logger.info("已清空会话")

    # —— 人格（实现见 services/persona.py）：每个会话一份 ——
    def apply_persona(self, mode: str | None = None, key: str | None = None) -> None:
        """把「当前会话」的人设挂到 agent 上。"""
        target = key or self.active_key
        text = persona_asset.text_for(target)
        rules = agent_setup.turn_rules_for(target, SESSION_KEY)
        if rules:
            text = f"{text}\n\n{rules}" if text else rules
        if session_mode.normalize(mode if mode is not None else self.mode_of()) == session_mode.CHAT:
            text = f"{text}\n\n{CHAT_MODE_PROMPT}" if text else CHAT_MODE_PROMPT
        persona = Persona(replace(self._get_settings(), system_prompt=text))
        persona = agent_setup.wrap_system_prompt(persona, agent_setup.emotion_rules())
        self._get_agent().persona = persona

    def mode_of(self, key: str | None = None) -> str:
        """这个会话的模式；没设过就是默认（新会话对话 / 老会话工作任务）。"""
        conversation = self._sessions.get(key or self.active_key)
        return session_mode.normalize(
            getattr(conversation, "mode", session_mode.DEFAULT)
        )

    def set_session_mode(self, payload: dict) -> tuple[bool, str, dict, int]:
        """改会话模式：`{"mode": "chat"|"work", "key"?: "..."}`（key 不填 = 当前会话）。"""
        if self._busy.locked():
            return False, "正在回复，等这一轮说完再切", {}, 409
        raw = str((payload or {}).get("mode") or "").strip().lower()
        if raw not in session_mode.MODES:
            return False, "mode 只能是 chat 或 work", {}, 400
        key = str((payload or {}).get("key") or "").strip() or self.active_key
        known = {item["key"] for item in self.sessions_view()["items"]}
        if key not in known:
            return False, f"没有这个会话：{key}", {}, 404
        conversation = self._sessions.get(key)
        if conversation.mode != raw:
            from services import desktop_policy

            desktop_policy.revoke()
            conversation.mode = raw
            conversation.save()
            logger.info("会话模式：%s → %s", key, session_mode.LABELS.get(raw, raw))
        return True, "", self.sessions_view(), 200

    def persona_view(self) -> dict:
        view = persona_asset.meta_for(self.active_key)
        view["text"] = persona_asset.text_for(self.active_key)
        view["active_chars"] = len(view["text"] or "")
        view["busy"] = self._busy.locked()
        view["session_title"] = str(getattr(self._sessions.get(self.active_key), "title", "") or "")
        agent = self._get_agent()
        settings = self._get_settings()
        used = 0
        try:
            used = int(agent.memory.prompt_tokens.get(self.active_key, 0) or 0)
        except Exception:  # noqa: BLE001 - 读不到就当 0
            used = 0
        window = max(1, int(settings.context_window or 0))
        view["context"] = {
            "used_tokens": used,
            "window": window,
            "ratio": round(used / window, 4) if used else 0,
            "archive_at": int(window * float(settings.memory_archive_ratio or 0.8)),
        }
        return view

    def update_persona(self, payload: dict) -> tuple[bool, str, dict, int]:
        if self._busy.locked():
            return False, "正在回复，等这一轮说完再改", {}, 409
        try:
            if payload.get("reset"):
                persona_asset.reset_session(self.active_key)
            elif payload.get("global"):
                persona_asset.save(str(payload.get("text") or ""))
            else:
                persona_asset.save_session(self.active_key, str(payload.get("text") or ""))
        except ValueError as exc:
            return False, str(exc), {}, 400
        except OSError as exc:
            logger.exception("人设写入失败")
            return False, f"人设没写进 data\\persona：{exc}", {}, 500
        self.apply_persona()
        logger.info("会话人设已更新：%s", self.active_key)
        return True, "", self.persona_view(), 200
