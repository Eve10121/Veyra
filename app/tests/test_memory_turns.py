r"""按条数压摘要（MEMORY_SUMMARY_EVERY）：攒够 N 条就归档一半、并进摘要。

`agent\memory.py` 是只读的，实际生效的是 `app\agent_setup.py` 里的 TurnSummaryMemory。

2026-11-19 起归档**不再删对话**：旧轮打 `archived` 标记退出上下文，
但 `turns` 一条不少（聊天记录要留在页面上）。所以断言从
`len(conv.turns)` 改成了 `len(conv.live_turns)`。
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from agent_setup import TurnSummaryMemory
from agent_core.llm import LLMError
from agent_core.session import Conversation
from tests.support import test_tmp_root


def _tmp() -> Path:
    base = test_tmp_root() / "memory_turns_test"
    base.mkdir(parents=True, exist_ok=True)
    for path in base.rglob("*"):
        if path.is_file():
            path.unlink()
    return base


class FakeSummarizer:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    async def compress(self, existing: str, turns) -> str:
        self.calls.append((existing, len(turns)))
        return f"摘要#{len(self.calls)}：并入 {len(turns)} 条"


class BoomSummarizer:
    async def compress(self, existing: str, turns) -> str:
        raise LLMError("压缩炸了", kind="http")


class CombinedSummarizer(FakeSummarizer):
    """新实现：一次请求同时给常驻摘要、事实、批次一句话。"""

    async def compress_with_facts(self, existing: str, turns, *, facts_block: str = ""):
        self.calls.append((existing, len(turns)))
        self.facts_block = facts_block
        return (
            "合并摘要#1：并入 %d 条" % len(turns),
            [{"slot": "偏好", "text": "怕冷"}],
            "这一批：他吃了烤肉火锅自助",
        )


def _conversation(turns: int, key: str = "test:turn") -> Conversation:
    conv = Conversation(key=key)
    for i in range(turns):
        conv.turns.append(
            {"role": "user" if i % 2 == 0 else "assistant", "content": f"第{i}条"}
        )
    return conv


def _memory(make_settings, *, every: int = 20, summarizer=None):
    data = _tmp()
    settings = make_settings(
        memory_summary=True,
        memory_summary_every=every,
        summary_max_chars=1200,
        session_dir=str(data / "sessions"),
    )
    mem = TurnSummaryMemory(settings, llm=None)
    mem.summarizer = summarizer or FakeSummarizer()
    return mem, data


async def _run(mem, conv) -> None:
    mem.schedule_summary(conv)
    tasks = list(mem.summary_tasks)
    if tasks:
        await asyncio.gather(*tasks)


async def test_below_threshold_does_nothing(make_settings):
    mem, _ = _memory(make_settings, every=20)
    conv = _conversation(turns=19)
    await _run(mem, conv)
    assert mem.summary_tasks == set()
    assert len(conv.turns) == 19
    assert conv.summary == ""


async def test_every_20_archives_half_and_merges_summary(make_settings):
    summarizer = FakeSummarizer()
    mem, data = _memory(make_settings, every=20, summarizer=summarizer)
    conv = _conversation(turns=20)
    await _run(mem, conv)

    # 上下文留最近一半，但**记录一条不少**
    assert len(conv.live_turns) == 10, "上下文里留最近一半"
    assert len(conv.turns) == 20, "已归档的旧轮要留在聊天记录里"
    assert conv.summary == "摘要#1：并入 10 条"
    assert summarizer.calls[0][1] == 10
    # 归档落盘：旧的那 10 条能翻回来
    archive = data / "archive" / "test_turn.json"
    assert archive.is_file()
    raw = archive.read_text(encoding="utf-8")
    assert "第0条" in raw and "第9条" in raw
    assert "第10条" not in raw


async def test_archived_turns_are_marked_not_dropped(make_settings):
    mem, _ = _memory(make_settings, every=20)
    conv = _conversation(turns=20)
    await _run(mem, conv)

    old, kept = list(conv.turns)[:10], list(conv.turns)[10:]
    assert all(turn.get("archived") is True for turn in old)
    assert all(turn.get("archived_at") for turn in old)
    # 归档的轮不是"只显示"的那种（display_only 是桌面任务补的记录）
    assert all(not turn.get("display_only") for turn in old)
    assert all(not turn.get("archived") for turn in kept)


async def test_archived_turns_leave_the_model_context(make_settings):
    mem, _ = _memory(make_settings, every=20)
    conv = _conversation(turns=20)
    await _run(mem, conv)

    messages = conv.build_messages("你是 Veyra", max_turns=10)
    joined = "\n".join(item["content"] for item in messages)
    assert "第0条" not in joined, "归档过的旧轮不能再发给模型"
    assert "第10条" in joined
    assert "第19条" in joined


async def test_odd_count_keeps_pairs(make_settings):
    mem, _ = _memory(make_settings, every=20)
    conv = _conversation(turns=21)
    await _run(mem, conv)
    # 21 - 11(奇数) → 归档 10，留 11
    assert len(conv.live_turns) == 11
    assert len(conv.turns) == 21


async def test_next_round_continues_from_summary(make_settings):
    summarizer = FakeSummarizer()
    mem, _ = _memory(make_settings, every=20, summarizer=summarizer)
    conv = _conversation(turns=20)
    await _run(mem, conv)
    for i in range(20, 40):
        conv.turns.append({"role": "user" if i % 2 == 0 else "assistant", "content": f"第{i}条"})
    await _run(mem, conv)
    assert len(summarizer.calls) == 2
    # 第二次把上一次的摘要带进去合并
    assert summarizer.calls[1][0] == "摘要#1：并入 10 条"
    assert len(conv.live_turns) == 10
    assert len(conv.turns) == 40


async def test_marked_turns_do_not_retrigger_summary(make_settings):
    """归档之后 turns 长度不会掉，触发判据必须看 live_turns，否则每轮都压一次。"""
    summarizer = FakeSummarizer()
    mem, _ = _memory(make_settings, every=20, summarizer=summarizer)
    conv = _conversation(turns=20)
    await _run(mem, conv)
    assert len(summarizer.calls) == 1

    # 不新增对话，只是再调度一次：活跃只剩 10 条，不该再压
    await _run(mem, conv)
    assert len(summarizer.calls) == 1
    assert len(conv.turns) == 20


async def test_second_run_does_not_duplicate_archive(make_settings):
    """同一批旧轮只能进归档一次（以前先写归档再压缩，失败会重复追加）。"""
    mem, data = _memory(make_settings, every=20)
    conv = _conversation(turns=20)
    await _run(mem, conv)
    await _run(mem, conv)

    import json

    data_raw = json.loads((data / "archive" / "test_turn.json").read_text(encoding="utf-8"))
    assert len(data_raw) == 1, "归档只该有一批"
    assert len(data_raw[0]["turns"]) == 10


async def test_summary_failure_keeps_everything(make_settings):
    mem, data = _memory(make_settings, every=20, summarizer=BoomSummarizer())
    conv = _conversation(turns=20)
    await _run(mem, conv)
    assert len(conv.turns) == 20, "压缩失败不能把对话吃掉"
    assert not any(turn.get("archived") for turn in conv.turns)
    assert conv.summary == ""
    assert mem.summarizing == set()
    # 压缩没成功就不该落归档，否则下次重试会把同一批再写一遍
    assert not (data / "archive" / "test_turn.json").exists()


async def test_token_budget_is_disabled(make_settings):
    mem, _ = _memory(make_settings, every=20)
    mem.prompt_tokens["test:turn"] = 999999
    assert mem.over_token_budget("test:turn") is False


async def test_combined_call_does_summary_and_facts_in_one_request(make_settings):
    """摘要 + 事实 + 批次一句话合并成**一次**调用（2026-11-20 扣钱快的优化）。"""
    import json as _json

    from services import memory_profile

    summarizer = CombinedSummarizer()
    mem, data = _memory(make_settings, every=20, summarizer=summarizer)
    memory_profile.PROFILE_DIR = data / "profiles"

    conv = _conversation(turns=20)
    await _run(mem, conv)

    assert len(summarizer.calls) == 1, "只能发一次请求（以前是摘要一次 + 抽事实一次）"
    assert conv.summary == "合并摘要#1：并入 10 条"
    assert memory_profile.items("test:turn")[0]["text"] == "怕冷", "事实要一起落进档案"
    # 已有档案要喂给模型，避免重复抽同一条
    assert summarizer.facts_block == ""
    # 批次一句话要写进归档（常驻摘要不再承担历史）
    batch = _json.loads((data / "archive" / "test_turn.json").read_text(encoding="utf-8"))[0]
    assert batch["digest"] == "这一批：他吃了烤肉火锅自助"


def test_split_combined_parses_sections():
    from agent_core.memory import _split_combined

    text = (
        "【这一批】\n他周六吃了烤肉火锅自助。\n"
        "【摘要】\n当前在准备考试。\n"
        "【事实】\n- 偏好：怕冷\n- 乱七八糟：忽略这条\n- 约定：周末一起看电影"
    )
    summary, facts, digest = _split_combined(text, 200)
    assert "准备考试" in summary
    assert digest == "他周六吃了烤肉火锅自助。"
    assert facts == [
        {"slot": "偏好", "text": "怕冷"},
        {"slot": "约定", "text": "周末一起看电影"},
    ]


def test_split_combined_plain_summary_still_works():
    """模型没按格式输出（没有分段标记）时，整段就是摘要，不能崩。"""
    from agent_core.memory import _split_combined

    summary, facts, digest = _split_combined("只有一段摘要", 200)
    assert summary == "只有一段摘要"
    assert facts == []
    assert digest == ""
