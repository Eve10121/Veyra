"""渠道无关的 Agent 测试辅助：替代旧 test_dispatcher 的 FakeApi / raw_event / Dispatcher。"""

from __future__ import annotations

import asyncio
from typing import Any

from agent_core.engine.agent import Agent
from agent_core.engine.context import Reply, Stimulus
from agent_core.engine.memory import Memory
from agent_core.engine.persona import Persona
from agent_core.engine.tools import ToolRegistry
from agent_core.session import Conversation, SessionStore


class FakeChannel:
    """实现 Channel 协议，记录发出的文本与图片。"""

    def __init__(self) -> None:
        self.texts: list[str] = []
        self.images: list[bytes] = []

    async def send_image(self, png: bytes, *, max_width: int = 800) -> bool:
        self.images.append(png)
        return True


class FakeLLM:
    def __init__(self, *replies: str | Exception) -> None:
        self.replies = list(replies)
        self.seen: list[list[dict[str, Any]]] = []
        self.models: list[str | None] = []
        self.last_usage: dict[str, Any] = {}

    async def chat(self, messages, **kwargs: Any) -> str:
        self.seen.append(list(messages))
        self.models.append(kwargs.get("model"))
        if not self.replies:
            return "默认回复"
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def chat_raw(self, messages, *, tools=None, **kwargs: Any) -> dict[str, Any]:
        self.seen.append(list(messages))
        self.models.append(kwargs.get("model"))
        if not self.replies:
            return {"role": "assistant", "content": "默认回复"}
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return {"role": "assistant", "content": item}

    async def aclose(self) -> None:
        return None


def make_stimulus(
    text: str = "你好",
    *,
    session_key: str = "private:20001",
    user_name: str = "小明",
    is_owner: bool = False,
    is_group: bool = False,
    images: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    reply_id: str | None = None,
    think: bool = False,
    raw: Any = None,
) -> Stimulus:
    return Stimulus(
        session_key=session_key,
        text=text,
        images=list(images),
        is_group=is_group,
        is_owner=is_owner,
        user_name=user_name,
        reply_id=reply_id,
        think=think,
        raw=raw,
    )


class AgentHarness:
    """轻量测试包装：把 Agent + SessionStore + FakeChannel 串起来，替代旧 Dispatcher。"""

    def __init__(
        self,
        settings,
        llm,
        *,
        channel: FakeChannel | None = None,
        sessions: SessionStore | None = None,
        vision_llm=None,
        phone=None,
        emulator=None,
        search=None,
        bili=None,
        summarizer=None,
        host=None,
    ) -> None:
        self.settings = settings
        self.llm = llm
        self.channel = channel or FakeChannel()
        self.sessions = sessions if sessions is not None else SessionStore()
        self.tools = ToolRegistry(
            settings,
            phone=phone,
            emulator=emulator,
            search=search,
            bili=bili,
            host=host or self,
        )
        self.persona = Persona(settings)
        self.memory = Memory(settings, llm)
        if summarizer is not None:
            self.memory.summarizer = summarizer
        self.agent = Agent(
            settings,
            llm,
            vision_llm=vision_llm,
            tools=self.tools,
            persona=self.persona,
            memory=self.memory,
        )

    def conversation(self, key: str = "private:20001") -> Conversation:
        return self.sessions.get(key)

    async def send(
        self,
        text: str = "你好",
        *,
        session_key: str = "private:20001",
        user_name: str = "小明",
        is_owner: bool | None = None,
        is_group: bool = False,
        images: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
        reply_id: str | None = None,
        think: bool = False,
        raw: Any = None,
    ) -> Reply:
        if is_owner is None:
            owner_qqs = tuple(getattr(self.settings, "owner_qqs", ()) or ())
            is_owner = not is_group and any(
                session_key == f"private:{q}" for q in owner_qqs
            )
        stim = make_stimulus(
            text=text,
            session_key=session_key,
            user_name=user_name,
            is_owner=is_owner,
            is_group=is_group,
            images=images,
            reply_id=reply_id,
            think=think,
            raw=raw,
        )
        conv = self.sessions.get(stim.session_key)
        reply = await self.agent.turn(stim, self.channel, conv)
        usage = getattr(self.llm, "last_usage", None) or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        if prompt_tokens > 0:
            self.memory.prompt_tokens[stim.session_key] = prompt_tokens
        self.memory.schedule_summary(conv)
        if reply.text:
            self.channel.texts.append(reply.text)
        return reply

    async def flush_summaries(self) -> None:
        while True:
            pending = [t for t in list(self.memory.summary_tasks) if not t.done()]
            if not pending:
                break
            await asyncio.gather(*pending, return_exceptions=True)
            await asyncio.sleep(0)
