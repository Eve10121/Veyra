"""事实档案整理（2026-11-30）。

背景：抽取是增量的 —— 「下次去酒馆比试」和「今晚比试完了」会并排躺在档案里。
`consolidate()` 负责定期收口：合并重复说法、删掉已完成的旧约定；pinned 一律不碰。
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from services import memory_profile
from tests.support import test_tmp_root


class FakeLLM:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls = 0

    async def chat(self, messages, **kwargs):  # noqa: ANN001, ANN003
        self.calls += 1
        return self.reply


def _isolate(name: str):
    base = test_tmp_root() / f"profile_consolidate_{name}"
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True, exist_ok=True)
    real = memory_profile.PROFILE_DIR
    memory_profile.PROFILE_DIR = base
    memory_profile._LAST_CONSOLIDATE.clear()

    def undo():
        memory_profile.PROFILE_DIR = real
        memory_profile._LAST_CONSOLIDATE.clear()
        shutil.rmtree(base, ignore_errors=True)

    return undo


def _rows(n: int = 6) -> list[dict]:
    slots = ["约定", "约定", "约定", "约定", "进行中", "偏好"]
    return [
        {"slot": slots[i], "text": f"第 {i} 件事", "at": float(i + 1), "seen_at": float(i + 1)}
        for i in range(n)
    ]


async def test_consolidate_merges_duplicates_and_keeps_pinned():
    undo = _isolate("merge")
    try:
        rows = _rows(6) + [
            {"slot": "关系", "text": "叫他 master", "at": 9.0, "seen_at": 9.0, "pinned": True}
        ]
        memory_profile.save("web:test", rows)
        reply = json.dumps(
            [
                {"slot": "约定", "text": "今晚在酒馆比试酒量，赌约了结"},
                {"slot": "约定", "text": "她若输要陪对方约会一整天"},
                {"slot": "进行中", "text": "在赶实验报告"},
                {"slot": "偏好", "text": "喜欢冰美式"},
            ],
            ensure_ascii=False,
        )
        llm = FakeLLM(reply)
        notes = await memory_profile.consolidate(llm, "web:test")

        assert notes and llm.calls == 1
        items = memory_profile.items("web:test")
        texts = [it["text"] for it in items]
        assert "第 0 件事" not in texts           # 被合并掉了
        assert "今晚在酒馆比试酒量，赌约了结" in texts
        pinned = [it for it in items if it.get("pinned")]
        assert len(pinned) == 1 and pinned[0]["text"] == "叫他 master"
        assert len(items) == 5
    finally:
        undo()


async def test_small_profiles_are_left_alone():
    undo = _isolate("small")
    try:
        memory_profile.save("web:test", _rows(2))
        llm = FakeLLM("[]")
        assert await memory_profile.consolidate(llm, "web:test") == []
        assert llm.calls == 0
        assert len(memory_profile.items("web:test")) == 2
    finally:
        undo()


async def test_empty_model_answer_keeps_the_profile():
    undo = _isolate("empty")
    try:
        memory_profile.save("web:test", _rows(6))
        llm = FakeLLM("[]")
        assert await memory_profile.consolidate(llm, "web:test") == []
        assert len(memory_profile.items("web:test")) == 6
    finally:
        undo()
