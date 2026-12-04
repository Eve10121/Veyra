from __future__ import annotations

import asyncio
import json
from pathlib import Path

from agent_core.session import SessionStore

from tests.support_agent import AgentHarness, FakeLLM
from tests.test_persistence import scratch


def build(make_settings, **overrides):
    overrides.setdefault("time_aware", False)
    overrides.setdefault("session_dir", str(scratch() / "sessions"))
    settings = make_settings(rate_limit_seconds=0, **overrides)
    llm = FakeLLM(*(["她很在意这件事。"] * 20))
    store = SessionStore(persist_dir=settings.session_dir, max_turns=settings.max_history_turns)
    harness = AgentHarness(settings, llm, sessions=store)
    return harness, store, llm


def fill(conversation, pairs: int):
    for i in range(pairs):
        conversation.add_user(f"第{i}句用户说的")
        conversation.add_assistant(f"第{i}句她回的")


def test_over_token_budget_true_above_ratio(make_settings):
    harness, store, llm = build(make_settings, context_window=1000, memory_archive_ratio=0.8)
    harness.memory.prompt_tokens["private:1"] = 850
    assert harness.memory.over_token_budget("private:1") is True


def test_over_token_budget_false_below_ratio(make_settings):
    harness, store, llm = build(make_settings, context_window=1000, memory_archive_ratio=0.8)
    harness.memory.prompt_tokens["private:1"] = 500
    assert harness.memory.over_token_budget("private:1") is False


def test_ratio_zero_disables_token_trigger(make_settings):
    harness, store, llm = build(make_settings, context_window=1000, memory_archive_ratio=0)
    harness.memory.prompt_tokens["private:1"] = 999
    assert harness.memory.over_token_budget("private:1") is False


def test_archive_writes_old_turns_to_disk(make_settings):
    harness, store, _ = build(make_settings)
    conv = store.get("private:1")
    fill(conv, 3)

    harness.memory.archive_turns(conv, list(conv.turns)[:2])

    path = Path(harness.settings.session_dir).parent / "archive" / "private_1.json"
    assert path.is_file()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert len(data) == 1
    assert len(data[0]["turns"]) == 2
    assert "archived_at" in data[0]


def test_token_archive_cuts_twelve_messages(make_settings):
    harness, store, _ = build(
        make_settings, context_window=1000, memory_archive_ratio=0.8
    )
    conv = store.get("private:1")
    fill(conv, 10)  # 20 条
    harness.memory.prompt_tokens["private:1"] = 900

    asyncio.run(harness.memory.summarize(conv))

    assert len(conv.turns) == 8  # 一次归档 12 条
    assert conv.summary == "她很在意这件事。"


def test_archive_keeps_at_least_two_turns(make_settings):
    harness, store, _ = build(
        make_settings, context_window=1000, memory_archive_ratio=0.8
    )
    conv = store.get("private:1")
    fill(conv, 2)  # 4 条
    harness.memory.prompt_tokens["private:1"] = 900

    asyncio.run(harness.memory.summarize(conv))

    assert len(conv.turns) == 4


async def test_chat_updates_prompt_tokens(make_settings):
    harness, store, llm = build(make_settings)
    llm.last_usage = {"prompt_tokens": 4321}

    await harness.send("在吗")

    assert harness.memory.prompt_tokens.get("private:20001") == 4321
