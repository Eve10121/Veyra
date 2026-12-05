"""按条数触发的记忆归档与摘要客户端装配（含 skills 用的 LocalHost）。"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Callable

from agent_core import recall
from agent_core.embeddings import embedding_client
from agent_core.engine.context import time_text
from agent_core.engine.memory import Memory
from agent_core.llm import DeepSeekClient, LLMError
from services import memory_profile
from services import usage as usage_service
from services.prompt_rules import bot_display_name

logger = logging.getLogger("agent_setup")


def summary_client(settings):
    """摘要专用的客户端（副 API）；没配地址就返回 None = 用聊天那套。

    地址配了但 key 空着、且不是同一家 → 不拿聊天那个 key 去打别人家，
    退回聊天那套并记一条警告（否则会静默 401，摘要一直压不动）。
    """
    base = (getattr(settings, "summary_base_url", "") or "").strip().rstrip("/")
    if not base:
        return None
    model = (getattr(settings, "summary_model", "") or "").strip() or settings.model
    key = (getattr(settings, "summary_api_key", "") or "").strip()
    if not key:
        if base != (settings.base_url or "").strip().rstrip("/"):
            logger.warning("摘要接口配了地址但没填 key，先按聊天那套跑")
            return None
        key = settings.api_key
    return DeepSeekClient(settings, base_url=base, api_key=key, model=model)


class TurnSummaryMemory(Memory):
    """按「条数」触发归档：攒够 `memory_summary_every` 条**活跃**消息就压一次摘要。"""

    def __init__(self, settings, llm, *, prompt_tokens: dict[str, int] | None = None) -> None:
        super().__init__(settings, llm, prompt_tokens=prompt_tokens)
        self.every = max(2, int(getattr(settings, "memory_summary_every", 20) or 20))
        # 归档完成后回调（会话 key）：chat_web 用它推一条 session 事件让页面重画分隔线
        self.on_archived: Callable[[str], None] | None = None
        # 抽事实档案用的客户端（和摘要同一个，通常是副 API）；None = 不抽
        self.facts_llm = None
        # 即时轻量抽取中的会话 key，避免同一会话并发抽取
        self.extracting: set[str] = set()
        # 即时写入事实后的回调 (key, items)：chat_web 用来向前端推送「已记住」提示
        self.on_facts_added: Callable[[str, list[dict]], None] | None = None

    def over_token_budget(self, key: str) -> bool:
        return False  # 条数判据接管，不再看 token

    def schedule_summary(self, conversation) -> None:
        if self.summarizer is None:
            return
        if conversation.key in self.summarizing:
            return
        if len(conversation.live_turns) < self.every:
            return
        self.summarizing.add(conversation.key)
        task = asyncio.create_task(self.summarize(conversation))
        self.summary_tasks.add(task)
        task.add_done_callback(self.summary_tasks.discard)

    def schedule_quick_facts(
        self, conversation, user_text: str, assistant_text: str = ""
    ) -> bool:
        """用户说了明确记忆/偏好/约定线索时，不等 20 轮，当轮异步抽取写入档案。"""
        if not memory_profile.wants_quick_extract(user_text):
            return False
        llm = self.facts_llm or (
            getattr(self.summarizer, "llm", None) if self.summarizer else None
        )
        if llm is None:
            return False
        key = str(getattr(conversation, "key", "") or "")
        if not key or key in self.extracting or key in self.summarizing:
            return False
        self.extracting.add(key)
        task = asyncio.create_task(
            self._quick_extract(conversation, user_text, assistant_text, llm)
        )
        self.summary_tasks.add(task)
        task.add_done_callback(self.summary_tasks.discard)
        return True

    async def _quick_extract(
        self, conversation, user_text: str, assistant_text: str, llm
    ) -> list[str]:
        key = str(getattr(conversation, "key", "") or "")
        try:
            turns = [{"role": "user", "content": str(user_text)}]
            if str(assistant_text or "").strip():
                turns.append({"role": "assistant", "content": str(assistant_text)})
            known = memory_profile.items(key)
            display_name = (
                str(getattr(conversation, "title", "") or "").strip()
                or bot_display_name(self.settings)
            )
            owner_name = str(getattr(self.settings, "owner_name", "") or "")
            fresh = await memory_profile.extract(
                llm,
                known,
                turns,
                bot_name=display_name,
                owner_name=owner_name,
            )
            self._record_usage(llm)
            if not fresh:
                return []
            fresh = memory_profile.accept(
                fresh, bot_name=display_name, owner_name=owner_name
            )
            added = memory_profile.merge(key, fresh) if fresh else []
            if added:
                logger.info("即时事实档案 +%d 条：%s｜%s", len(added), "、".join(added[:3]), key)
                if self.on_facts_added is not None:
                    added_set = set(added)
                    payload = [
                        {"slot": it.get("slot", ""), "text": it.get("text", "")}
                        for it in fresh
                        if it.get("op", "add") != "delete" and it.get("text") in added_set
                    ]
                    if not payload:
                        payload = [
                            {"slot": "", "text": text}
                            for text in added
                            if not str(text).startswith("删除：")
                        ]
                    if payload:
                        try:
                            self.on_facts_added(key, payload)
                        except Exception:  # noqa: BLE001 - 通知失败不能影响记忆
                            logger.debug("即时事实通知回调失败", exc_info=True)
            return added
        except Exception:  # noqa: BLE001 - 即时抽取是增强项，绝不影响对话
            logger.debug("即时事实抽取失败", exc_info=True)
            return []
        finally:
            self.extracting.discard(key)

    def _archive(self, conversation, turns, digest: str = "") -> bool:
        r"""把要压的旧轮写进 `archive\<会话>.json`，返回是否真的落盘。"""
        root = Path(self.settings.session_dir).parent / "archive"
        try:
            root.mkdir(parents=True, exist_ok=True)
            safe = conversation.key.replace(":", "_").replace("/", "_").replace("\\", "_")
            path = root / f"{safe}.json"

            history: list = []
            if path.is_file():
                try:
                    history = json.loads(path.read_text(encoding="utf-8"))
                except ValueError:
                    history = []
            if not isinstance(history, list):
                history = []

            history.append(
                {
                    "archived_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "turns": list(turns),
                    "digest": str(digest or "")[:160],
                }
            )
            tmp = path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(history, ensure_ascii=False, indent=1), encoding="utf-8"
            )
            os.replace(tmp, path)
            return True
        except OSError as exc:
            logger.warning("归档旧对话失败（先不标记，下轮重试）：%s", exc)
            return False

    def _record_usage(self, llm=None) -> None:
        """把记忆链路的花费也记进 usage.jsonl（`source="memory"`）。"""
        try:
            target = (
                llm
                if llm is not None
                else (getattr(self.summarizer, "llm", None) if self.summarizer else None)
            )
            usage = getattr(target, "last_usage", None) or {}
            if usage:
                usage_service.record(
                    getattr(target, "model", "") or "?",
                    usage,
                    source="memory",
                    provider=usage_service.provider_of(getattr(target, "base_url", "")),
                )
        except Exception:  # noqa: BLE001 - 记账失败不影响记忆
            logger.debug("记忆用量记账失败", exc_info=True)

    async def summarize(self, conversation) -> None:
        try:
            async with conversation.lock:
                keep = max(4, self.every // 2)
                live = conversation.live_turns
                if len(live) < self.every:
                    return
                overflow = len(live) - keep
                overflow -= overflow % 2  # 成对，别把一问一答拆开
                if overflow <= 0:
                    return
                batch = live[:overflow]
                known = [it for it in memory_profile.items(conversation.key) if not it.get("retired")]
                facts_block = "\n".join(
                    f"- {item['slot']}：{item['text']}"
                    for item in known[: memory_profile.TOTAL_MAX]
                )
                display_name = (
                    str(getattr(conversation, "title", "") or "").strip()
                    or bot_display_name(self.settings)
                )
                owner_name = str(getattr(self.settings, "owner_name", "") or "")
                combined = getattr(self.summarizer, "compress_with_facts", None)
                fresh: list[dict] = []
                digest = ""
                try:
                    if combined is not None:
                        summary, fresh, digest = await combined(
                            conversation.summary, batch, facts_block=facts_block
                        )
                    else:  # 老实现（测试里的 FakeSummarizer）只有 compress
                        summary = await self.summarizer.compress(conversation.summary, batch)
                except LLMError:
                    return  # 压缩失败就保持原样，下轮再试
                self._record_usage()
                if not self._archive(conversation, batch, digest):
                    return
                conversation.summary = summary
                conversation.mark_archived(batch)
                embedder = embedding_client(self.settings)
                if embedder is not None:
                    try:
                        indexed = await recall.index_embeddings(
                            [recall.archive_path(self.settings.session_dir, conversation.key)],
                            embedder,
                            limit=max(64, len(batch) * 2),
                        )
                        if indexed:
                            logger.info("语义记忆向量 +%d 条｜%s", indexed, conversation.key)
                    except Exception:  # noqa: BLE001 - 向量索引失败不影响归档
                        logger.debug("归档后向量编码失败", exc_info=True)
                logger.info(
                    "已归档 %d 条（上下文剩 %d 条，聊天记录都还在），常驻摘要 %d 字，批次摘要 %d 字｜%s",
                    overflow,
                    len(conversation.live_turns),
                    len(summary),
                    len(digest),
                    conversation.key,
                )
                if not fresh and combined is None and self.facts_llm is not None:
                    try:
                        fresh = await memory_profile.extract(
                            self.facts_llm,
                            known,
                            batch,
                            bot_name=display_name,
                            owner_name=owner_name,
                        )
                        self._record_usage()
                    except Exception:  # noqa: BLE001 - 档案是锦上添花
                        logger.debug("事实档案抽取失败", exc_info=True)
                if fresh:
                    try:
                        fresh = memory_profile.accept(
                            fresh, bot_name=display_name, owner_name=owner_name
                        )
                        added = memory_profile.merge(conversation.key, fresh) if fresh else []
                        if added:
                            logger.info(
                                "事实档案 +%d 条：%s", len(added), "、".join(added[:3])
                            )
                    except Exception:  # noqa: BLE001
                        logger.debug("事实档案写入失败", exc_info=True)
                try:
                    batch_text = "\n".join(
                        str(turn.get("content") or "") for turn in batch
                    )
                    memory_profile.refresh_seen(conversation.key, batch_text)
                    memory_profile.retire_stale(conversation.key)
                except Exception:  # noqa: BLE001 - 老化失败不能影响记忆
                    logger.debug("事实档案老化失败", exc_info=True)
                try:
                    consolidate_llm = self.facts_llm or (
                        getattr(self.summarizer, "llm", None) if self.summarizer else None
                    )
                    if consolidate_llm is not None and memory_profile.should_consolidate(conversation.key):
                        notes = await memory_profile.consolidate(consolidate_llm, conversation.key)
                        if notes:
                            logger.info("事实档案整理：%s｜%s", notes[0], conversation.key)
                            self._record_usage(consolidate_llm)
                except Exception:  # noqa: BLE001 - 整理失败不能影响记忆
                    logger.debug("事实档案整理失败", exc_info=True)
                if self.on_archived is not None:
                    try:
                        self.on_archived(conversation.key)
                    except Exception:  # noqa: BLE001 - 通知页面失败不能影响记忆
                        logger.debug("归档回调失败", exc_info=True)
        finally:
            self.summarizing.discard(conversation.key)


class LocalHost:
    """skills/ 用的最小宿主：skills/time_skill.py 只用到 _time_text。"""

    def _time_text(self) -> str:
        return time_text()
