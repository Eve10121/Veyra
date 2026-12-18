"""记忆透明可控与时效衰减：短期 TTL、衰减权重、忘掉/恢复、召回采集。"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from unittest import mock

from agent_core.session import Conversation
from services import kb_index, memory_profile, memory_recall
from agent_core.engine.context import Reply
from agent_core.session import SessionStore
from services.chat_bridge import Bridge
from tests.test_http_routes import _json, _live_server, _req
from tests.support import test_tmp_root

NOW = 1_800_000_000.0
DAY = 86400.0


def _tmp(name: str = "memory_decay_recall") -> Path:
    base = test_tmp_root() / name
    base.mkdir(parents=True, exist_ok=True)
    for path in sorted(base.rglob("*"), reverse=True):
        if path.is_file():
            path.unlink()
    for folder in ("sessions", "imported", "archive", "notes", "profiles"):
        (base / folder).mkdir(parents=True, exist_ok=True)
    memory_profile.PROFILE_DIR = base / "profiles"
    return base


def test_ephemeral_ttl_days_recency_weight_and_retire():
    base = _tmp("ephemeral_ttl")
    old_dir = memory_profile.PROFILE_DIR
    try:
        memory_profile.PROFILE_DIR = base / "profiles"
        assert memory_profile._ephemeral_ttl_days("进行中", "今天在修 Bug") == 3.0
        assert memory_profile._ephemeral_ttl_days("约定", "这周要出门") == 7.0
        assert memory_profile._ephemeral_ttl_days("关系", "今天在修 Bug") is None
        assert memory_profile._ephemeral_ttl_days("偏好", "今天在修 Bug") is None
        assert memory_profile._ephemeral_ttl_days("进行中", "在赶论文") is None

        assert memory_profile.recency_weight("关系", "今天在修 Bug", 100) == 1.0
        assert memory_profile.recency_weight("偏好", "今天在修 Bug", 30) == 1.0
        mid = memory_profile.recency_weight("进行中", "在赶论文", 15)
        assert abs(mid - (1.0 - 0.65 * (15 / 30))) < 1e-6
        assert memory_profile.recency_weight("进行中", "在赶论文", 99) == 0.35

        memory_profile.save(
            "web:main",
            [
                {"slot": "进行中", "text": "今天在修 Bug", "at": NOW},
                {"slot": "约定", "text": "这周要出门", "at": NOW},
                {"slot": "关系", "text": "对方叫 master", "at": NOW},
                {"slot": "偏好", "text": "喜欢喝乌龙茶", "at": NOW},
            ],
        )
        retired = memory_profile.retire_stale("web:main", now=NOW + 4 * DAY)
        assert retired == ["今天在修 Bug"]
        status = {it["text"]: it["retired"] for it in memory_profile.items("web:main")}
        assert status["今天在修 Bug"] is True
        assert status["这周要出门"] is False
        assert status["对方叫 master"] is False

        retired2 = memory_profile.retire_stale("web:main", now=NOW + 8 * DAY)
        assert retired2 == ["这周要出门"]
        status = {it["text"]: it["retired"] for it in memory_profile.items("web:main")}
        assert status["喜欢喝乌龙茶"] is False
    finally:
        memory_profile.PROFILE_DIR = old_dir


def test_render_for_with_items_metadata_and_decay_order():
    base = _tmp("render_for_items")
    old_dir = memory_profile.PROFILE_DIR
    try:
        memory_profile.PROFILE_DIR = base / "profiles"
        memory_profile.save(
            "web:main",
            [
                {"slot": "进行中", "text": "今天在修 Bug", "at": NOW - 0.2 * DAY},
                {"slot": "进行中", "text": "在赶论文", "at": NOW - 30 * DAY},
            ],
        )
        text, items = memory_profile.render_for_with_items("web:main", "", now=NOW)
        assert "今天在修 Bug" in text and "在赶论文" in text
        assert [it["text"] for it in items] == ["今天在修 Bug", "在赶论文"]
        fresh, stale = items
        assert fresh["source"] == "profile" and fresh["key"] == "web:main"
        assert fresh["slot"] == "进行中" and fresh["ephemeral"] is True
        assert abs(fresh["age_days"] - 0.2) < 0.05
        assert stale["ephemeral"] is False and stale["age_days"] == 30.0

        # 稳定事实不衰减，且 metadata 来自实际选中条目
        memory_profile.save(
            "web:main",
            [
                {"slot": "关系", "text": "对方叫 master", "at": NOW - 200 * DAY},
                {"slot": "偏好", "text": "喜欢喝乌龙茶", "at": NOW - 50 * DAY},
            ],
        )
        _, stable = memory_profile.render_for_with_items("web:main", "", now=NOW)
        assert {it["slot"] for it in stable} == {"关系", "偏好"}
        assert all(it["ephemeral"] is False for it in stable)
    finally:
        memory_profile.PROFILE_DIR = old_dir


def test_forget_item_delete_retire_undo_and_persona_isolation():
    base = _tmp("forget_profile")
    old_dir = memory_profile.PROFILE_DIR
    try:
        memory_profile.PROFILE_DIR = base / "profiles"
        memory_profile.save("web:main", [{"slot": "偏好", "text": "不吃香菜", "at": NOW}])
        memory_profile.save("web:alice", [{"slot": "偏好", "text": "不吃香菜", "at": NOW}])

        res = memory_profile.forget_item("web:main", "不吃香菜", "偏好", action="delete")
        assert res["removed"] is True
        assert memory_profile.items("web:main") == []
        assert [it["text"] for it in memory_profile.items("web:alice")] == ["不吃香菜"]

        undo = memory_profile.forget_item("web:main", "不吃香菜", "偏好", undo=True)
        assert undo["restored"] is True
        assert [it["text"] for it in memory_profile.items("web:main")] == ["不吃香菜"]

        again = memory_profile.forget_item("web:main", "不存在", "偏好")
        assert again["removed"] is False
        res_retire = memory_profile.forget_item("web:main", "不吃香菜", "偏好", action="retire")
        assert res_retire["removed"] is True
        assert memory_profile.items("web:main")[0]["retired"] is True
        assert memory_profile.render_for("web:main", "") == ""
    finally:
        memory_profile.PROFILE_DIR = old_dir


def test_http_profile_forget_route():
    base = _tmp("http_forget_profile")
    old_dir = memory_profile.PROFILE_DIR
    try:
        memory_profile.PROFILE_DIR = base / "profiles"
        memory_profile.save("web:main", [{"slot": "偏好", "text": "不吃香菜", "at": NOW}])
        with _live_server() as (port, tok, _bridge, _hb):
            status, _headers, body = _req(
                port,
                "POST",
                "/api/memory/profile/forget",
                body={"key": "web:main", "slot": "偏好", "text": "不吃香菜"},
                headers={"X-Auth-Token": tok},
            )
            assert status == 200
            data = _json(body)
            assert data["ok"] is True and data["removed"] is True
            assert memory_profile.items("web:main") == []
            status2, _headers2, body2 = _req(
                port,
                "POST",
                "/api/memory/profile/forget",
                body={"key": "web:main", "slot": "偏好", "text": "不吃香菜", "undo": True},
                headers={"X-Auth-Token": tok},
            )
            assert status2 == 200
            data2 = _json(body2)
            assert data2["ok"] is True and data2["restored"] is True
            assert [it["text"] for it in memory_profile.items("web:main")] == ["不吃香菜"]
    finally:
        memory_profile.PROFILE_DIR = old_dir


async def test_recall_prepare_collects_structured_recall_kb_and_profile_items():
    base = _tmp("recall_items")
    old_dir = memory_profile.PROFILE_DIR
    try:
        memory_profile.PROFILE_DIR = base / "profiles"
        (base / "archive" / "web_main.json").write_text(
            json.dumps(
                [
                    {
                        "archived_at": "2026-11-25 18:00:00",
                        "turns": [
                            {"role": "user", "content": "拙政园早上七点半开门"},
                        ],
                    }
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        memory_profile.save(
            "web:main",
            [{"slot": "偏好", "text": "对海鲜过敏", "at": NOW}],
        )
        conv = Conversation(key="web:main")
        with (
            mock.patch.object(kb_index, "has_enabled_kb", return_value=True),
            mock.patch.object(
                kb_index,
                "search_kb",
                return_value=[
                    {
                        "kb_name": "苏州手册",
                        "rel_path": "guide.md",
                        "content": "拙政园需要提前三天预约门票。",
                    }
                ],
            ),
        ):
            await memory_recall.prepare(
                conv,
                "上次说的拙政园攻略是什么",
                session_dir=base / "sessions",
                imported_dir=base / "imported",
                llm=None,
            )
        by_source = {}
        for item in conv._recall_items:
            by_source.setdefault(item["source"], []).append(item)
        assert "recall" in by_source and by_source["recall"][0]["snippet"]
        assert by_source["recall"][0]["date"] and by_source["recall"][0]["origin"]
        assert by_source["kb"][0]["title"] == "guide.md"
        assert "拙政园需要提前三天预约门票" in by_source["kb"][0]["snippet"]
        assert "本地知识库" in conv._recall_note

        memory_recall.install(
            conv,
            session_dir=base / "sessions",
            imported_dir=base / "imported",
        )
        conv.recall_note("上次说的拙政园攻略是什么")
        profile_items = [it for it in conv._recall_items if it.get("source") == "profile"]
        assert profile_items and profile_items[0]["slot"] == "偏好"
        assert profile_items[0]["text"] == "对海鲜过敏"
        assert "age_days" in profile_items[0] and profile_items[0]["ephemeral"] is False
    finally:
        memory_profile.PROFILE_DIR = old_dir


def test_bridge_emits_and_persists_memory_recall_step(make_settings):
    base = _tmp("bridge_recall_step")
    old_dir = memory_profile.PROFILE_DIR
    memory_profile.PROFILE_DIR = base / "profiles"

    class RecallAgent:
        class _Mem:
            summarizer = None
            prompt_tokens: dict[str, int] = {}

            def schedule_summary(self, _conversation):
                pass

            def schedule_quick_facts(self, *_args, **_kwargs):
                pass

        class _Tools:
            runtimes: list = []

        class _LLM:
            last_usage: dict = {}

        memory = _Mem()
        tools = _Tools()
        llm = _LLM()
        persona = None

        def __init__(self):
            self.notes: list[str] = []

        async def turn(self, stim, channel, conversation):
            self.notes.append(conversation.recall_note(stim.text))
            conversation.add_assistant("记得呀")
            return Reply(text="记得呀", elapsed=0.2)

    settings = make_settings()
    agent = RecallAgent()
    bridge = Bridge(settings, agent, SessionStore())
    bridge._apply_persona = lambda mode=None, key=None: None
    events = bridge.listen()
    try:
        memory_profile.save(
            "web:main",
            [{"slot": "偏好", "text": "对海鲜过敏", "at": NOW - 600}],
        )
        ok, err = bridge.submit("晚上想吃什么")
        assert ok and not err
        drained = []
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            try:
                ev = events.get(timeout=0.2)
            except Exception:
                continue
            drained.append(ev)
            if ev.get("type") == "reply":
                break
        steps = [ev["step"] for ev in drained if ev.get("type") == "step"]
        recall_steps = [st for st in steps if st.get("kind") == "memory"]
        assert recall_steps, f"应推送一条记忆召回过程步骤：{steps}"
        rs = recall_steps[-1]
        assert rs["label"] == "记忆与知识召回" and rs["status"] == "done"
        assert any(it.get("source") == "profile" and it.get("text") == "对海鲜过敏"
                   for it in rs["recalled"])
        reply_ev = next(ev for ev in drained if ev.get("type") == "reply")
        assert any(st.get("kind") == "memory" for st in reply_ev.get("steps", []))
        conv = bridge.sessions.get(bridge.active_key)
        saved = conv.turns[-1].get("steps") or []
        assert any(st.get("kind") == "memory" and st.get("recalled") for st in saved)
    finally:
        bridge.unlisten(events)
        bridge.shutdown(timeout=2.0)
        memory_profile.PROFILE_DIR = old_dir
