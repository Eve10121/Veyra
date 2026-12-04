"""第二批记忆优化测试：即时轻量事实抽取与 Markdown 记忆笔记检索注入。"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from agent_core.session import Conversation
from agent_setup import TurnSummaryMemory
from services import memory, memory_notes, memory_profile, memory_recall
from tests.support import test_tmp_root


def _tmp_dir(name: str = "memory_batch2_test") -> Path:
    base = test_tmp_root() / name
    base.mkdir(parents=True, exist_ok=True)
    for path in sorted(base.rglob("*"), reverse=True):
        if path.is_file():
            path.unlink()
    for folder in ("sessions", "imported", "archive", "notes", "profiles"):
        (base / folder).mkdir(parents=True, exist_ok=True)
    return base


class _FakeExtractLLM:
    def __init__(self, reply: str = "[]") -> None:
        self.reply = reply
        self.model = "fake-facts"
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 5}
        self.calls: list[list[dict]] = []

    async def chat(self, messages, **_kwargs) -> str:
        self.calls.append(messages)
        return self.reply


class _BoomExtractLLM:
    def __init__(self) -> None:
        self.model = "boom-facts"
        self.last_usage = {}

    async def chat(self, _messages, **_kwargs) -> str:
        raise RuntimeError("fake llm error")


def test_wants_quick_extract_filters_cues_and_recall_questions():
    assert memory_profile.wants_quick_extract("记住我对海鲜过敏，以后别点虾")
    assert memory_profile.wants_quick_extract("以后叫我阿哲就好")
    assert memory_profile.wants_quick_extract("我们说好了周六去水族馆")
    assert not memory_profile.wants_quick_extract("今天好")
    assert not memory_profile.wants_quick_extract("你好")
    assert not memory_profile.wants_quick_extract("今天天气真不错")
    assert not memory_profile.wants_quick_extract("（事件·timer）记住喝水")
    # 回忆提问不能当成新事实写入
    assert not memory_profile.wants_quick_extract("你还记得我对什么过敏吗？")
    assert not memory_profile.wants_quick_extract("我喜欢吃什么来着，记不记得")


async def test_turn_memory_quick_facts_saves_immediately_without_waiting_20_turns(make_settings):
    base = _tmp_dir()
    old_profile_dir = memory_profile.PROFILE_DIR
    memory_profile.PROFILE_DIR = base / "profiles"
    try:
        settings = make_settings(
            memory_summary=True,
            memory_summary_every=20,
            session_dir=str(base / "sessions"),
        )
        mem = TurnSummaryMemory(settings, llm=None)
        fake_llm = _FakeExtractLLM('[{"slot": "偏好", "text": "对海鲜过敏"}]')
        mem.facts_llm = fake_llm

        conv = Conversation(key="test:quick")
        conv.add_user("记住我对海鲜过敏，以后别推荐海鲜")
        conv.add_assistant("好的，我记住你不吃海鲜。")
        assert len(conv.live_turns) == 2

        scheduled = mem.schedule_quick_facts(
            conv, "记住我对海鲜过敏，以后别推荐海鲜", "好的，我记住你不吃海鲜。"
        )
        assert scheduled is True
        tasks = list(mem.summary_tasks)
        assert len(tasks) == 1
        await asyncio.gather(*tasks)

        saved = memory_profile.items("test:quick")
        assert len(saved) == 1
        assert saved[0]["slot"] == "偏好"
        assert "海鲜过敏" in saved[0]["text"]
        assert conv.summary == ""
        assert mem.extracting == set()
    finally:
        memory_profile.PROFILE_DIR = old_profile_dir


async def test_turn_memory_quick_facts_skips_plain_chitchat_and_never_raises(make_settings):
    base = _tmp_dir()
    old_profile_dir = memory_profile.PROFILE_DIR
    memory_profile.PROFILE_DIR = base / "profiles"
    try:
        settings = make_settings(
            memory_summary=True,
            memory_summary_every=20,
            session_dir=str(base / "sessions"),
        )
        mem = TurnSummaryMemory(settings, llm=None)
        fake_llm = _FakeExtractLLM('[{"slot": "偏好", "text": "误抽"}]')
        mem.facts_llm = fake_llm
        conv = Conversation(key="test:chitchat")

        assert mem.schedule_quick_facts(conv, "今天天气真好", "是呀") is False
        assert fake_llm.calls == []

        mem.facts_llm = _BoomExtractLLM()
        assert mem.schedule_quick_facts(conv, "记住我周三下午要开会", "好") is True
        await asyncio.gather(*list(mem.summary_tasks))
        assert mem.extracting == set()
        assert memory_profile.items("test:chitchat") == []
    finally:
        memory_profile.PROFILE_DIR = old_profile_dir


def test_search_notes_matches_title_and_body_and_respects_session_scope():
    base = _tmp_dir()
    notes_dir = base / "notes"
    (notes_dir / "咖啡清单.md").write_text(
        "# 常喝的豆子\n我最喜欢埃塞俄比亚耶加雪菲手冲黑咖啡。\n",
        encoding="utf-8",
    )
    (notes_dir / "大肥鱼会话.md").write_text(
        "# 对话记忆\n\n- 会话：web:dafeiyu\n- 导出：2026-12-01\n\n## 咖啡偏好\n只喝冰美式和耶加雪菲。\n",
        encoding="utf-8",
    )

    main_hits = memory_notes.search_notes(
        ["耶加雪菲"], notes_dir=notes_dir, session_key="web:main", limit=4
    )
    assert len(main_hits) == 1
    assert main_hits[0]["name"] == "咖啡清单"

    dafeiyu_hits = memory_notes.search_notes(
        ["耶加雪菲"], notes_dir=notes_dir, session_key="web:dafeiyu", limit=4
    )
    assert {item["name"] for item in dafeiyu_hits} == {"咖啡清单", "大肥鱼会话"}


async def test_prepare_injects_handwritten_note_without_cue_word():
    base = _tmp_dir()
    old_profile_dir = memory_profile.PROFILE_DIR
    memory_profile.PROFILE_DIR = base / "profiles"
    try:
        (base / "notes" / "路由器.md").write_text(
            "# 家庭网络\n客厅小米路由器 WiFi 密码：veyra-2026\n",
            encoding="utf-8",
        )
        conv = Conversation(key="web:main")
        await memory_recall.prepare(
            conv,
            "我家路由器密码是多少",
            session_dir=base / "sessions",
            imported_dir=base / "imported",
            llm=None,
        )
        assert "你在记忆笔记里记过这些" in conv._recall_note
        assert "veyra-2026" in conv._recall_note
    finally:
        memory_profile.PROFILE_DIR = old_profile_dir


async def test_prepare_combines_archive_and_note_hits_with_cue_word():
    base = _tmp_dir()
    old_profile_dir = memory_profile.PROFILE_DIR
    memory_profile.PROFILE_DIR = base / "profiles"
    try:
        (base / "archive" / "web_main.json").write_text(
            json.dumps(
                [
                    {
                        "archived_at": "2026-11-20 20:00:00",
                        "turns": [
                            {"role": "user", "content": "老码头火锅店在清江浦区淮海西路"},
                            {"role": "assistant", "content": "记下啦，下次再去吃"},
                        ],
                    }
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (base / "notes" / "老码头火锅店.md").write_text(
            "# 探店记录\n老码头火锅店必点鲜切吊龙和红糖糍粑。\n",
            encoding="utf-8",
        )
        conv = Conversation(key="web:main")
        await memory_recall.prepare(
            conv,
            "上次说的老码头火锅店地址在哪",
            session_dir=base / "sessions",
            imported_dir=base / "imported",
            llm=None,
        )
        assert "淮海西路" in conv._recall_note
        assert "鲜切吊龙" in conv._recall_note
    finally:
        memory_profile.PROFILE_DIR = old_profile_dir


def test_memory_search_includes_markdown_notes():
    base = _tmp_dir()
    (base / "notes" / "旅行清单.md").write_text(
        "# 出行证件\n\n记得带好护照、身份证和充电宝。\n",
        encoding="utf-8",
    )
    old = (memory.SESSION_DIR, memory.IMPORTED_DIR, memory.ARCHIVE_DIR)
    memory.SESSION_DIR = base / "sessions"
    memory.IMPORTED_DIR = base / "imported"
    memory.ARCHIVE_DIR = base / "archive"
    try:
        data = memory.search("护照")
        assert len(data["results"]) == 1
        assert data["results"][0]["source"] == "note"
        assert data["results"][0]["key"] == "旅行清单"
        assert "身份证" in data["results"][0]["text"]
    finally:
        memory.SESSION_DIR, memory.IMPORTED_DIR, memory.ARCHIVE_DIR = old
