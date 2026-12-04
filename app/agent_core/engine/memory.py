"""长期记忆：谁该被归档、怎么压成摘要、压完存哪儿。

原先这套逻辑长在 dispatcher 上（``_schedule_summary`` / ``_summarize`` /
``_over_token_budget`` / ``_archive_turns``），还带着几个实例级集合。
搬过来以后，token 占用表、后台任务集合、正在压缩的会话集合都归这里管；
``prompt_tokens`` 用外部传进来的同一个 dict，渠道层更新、这里读取。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime
from pathlib import Path

from agent_core.llm import LLMError
from agent_core.memory import Summarizer

logger = logging.getLogger("veyra.agent.memory")


class Memory:
    def __init__(self, settings, llm, *, prompt_tokens: dict[str, int] | None = None) -> None:
        self.settings = settings
        self.summarizer = Summarizer(llm, settings) if settings.memory_summary else None
        # 每个会话最近一次调用用了多少 prompt token，用来判断是否该归档
        self.prompt_tokens: dict[str, int] = (
            prompt_tokens if prompt_tokens is not None else {}
        )
        self.summary_tasks: set[asyncio.Task] = set()
        self.summarizing: set[str] = set()

    # —— 什么时候归档 ——
    def schedule_summary(self, conversation) -> None:
        """只按 token 占用触发：用到窗口的一定比例就归档。"""
        if self.summarizer is None:
            return
        if conversation.key in self.summarizing:
            return
        if not self.over_token_budget(conversation.key):
            return

        self.summarizing.add(conversation.key)
        task = asyncio.create_task(self.summarize(conversation))
        self.summary_tasks.add(task)
        task.add_done_callback(self.summary_tasks.discard)

    def over_token_budget(self, key: str) -> bool:
        ratio = self.settings.memory_archive_ratio
        if ratio <= 0 or not self.settings.memory_summary:
            return False
        used = self.prompt_tokens.get(key, 0)
        if not used:
            return False
        return used / max(1, self.settings.context_window) >= ratio

    # —— 归档 ——
    def archive_turns(self, conversation, turns) -> None:
        """把要压缩的旧对话先存一份到磁盘，事后还能翻。"""
        try:
            root = Path(self.settings.session_dir).parent / "archive"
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
                }
            )
            tmp = path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(history, ensure_ascii=False, indent=1), encoding="utf-8"
            )
            os.replace(tmp, path)
            logger.info("已归档 %d 条旧对话 -> %s", len(turns), path)
        except OSError as exc:
            logger.warning("归档旧对话失败（不影响聊天）：%s", exc)

    async def summarize(self, conversation) -> None:
        try:
            async with conversation.lock:
                window = max(1, self.settings.context_window)
                ratio = self.settings.memory_archive_ratio or 0.8
                # 一次归掉 12 条，并压到 60% 左右，免得下一条消息又触发
                batch = 12
                target = window * ratio * 0.75
                start_total = len(conversation.turns)
                used = self.prompt_tokens.get(conversation.key, 0)
                if start_total < 4 or used <= 0:
                    return

                for _ in range(10):
                    if used <= target:
                        break
                    remaining = len(conversation.turns)
                    if remaining <= 4:
                        break
                    overflow = min(batch, remaining - 4)
                    overflow -= overflow % 2  # 成对，别拆开一问一答
                    if overflow <= 0:
                        break

                    turns = list(conversation.turns)[:overflow]
                    self.archive_turns(conversation, turns)
                    try:
                        summary = await self.summarizer.compress(conversation.summary, turns)  # type: ignore[union-attr]
                    except LLMError:
                        return  # 压缩失败就保持原样，下轮再试

                    for _ in range(overflow):
                        conversation.turns.popleft()
                    conversation.summary = summary
                    conversation.save()
                    kept = max(1, len(conversation.turns))
                    used = used * kept / max(1, remaining)  # 按剩余比例粗估
                    logger.info(
                        "已归档 %d 条旧对话，压成摘要（%d 字）｜%s｜剩余 %d 条",
                        overflow,
                        len(summary),
                        conversation.key,
                        len(conversation.turns),
                    )
        finally:
            self.summarizing.discard(conversation.key)
