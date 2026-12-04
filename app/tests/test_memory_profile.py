r"""事实档案（profile.json）：按人格存的稳定事实 —— 合并、去重、上限、渲染、抽取。

重点不是"能存"，而是：
- 同槽位相似的事实要**覆盖**而不是越堆越多（摘要每次融合重写会挤掉偏好，这里不能重犯）；
- `pinned` 的条目永远不被自动覆盖（用户钉住的，模型说了不算）；
- 渲染有上限，且**一个人格一份**，`web:main` 看不到 `web:dafeiyu` 的。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from services import memory_profile
from tests.support import test_tmp_root


def _tmp() -> Path:
    base = test_tmp_root() / "profile_test"
    base.mkdir(parents=True, exist_ok=True)
    for path in base.rglob("*"):
        if path.is_file():
            path.unlink()
    memory_profile.PROFILE_DIR = base
    return base


def test_merge_adds_and_dedupes_similar():
    _tmp()
    key = "web:main"
    memory_profile.merge(key, [{"slot": "偏好", "text": "怕冷，喜欢热水泡脚"}])
    # 同一件事补了个词 → 覆盖，不新增
    touched = memory_profile.merge(key, [{"slot": "偏好", "text": "怕冷，喜欢用热水泡脚"}])
    rows = memory_profile.items(key)
    assert len(rows) == 1
    assert "热水泡脚" in rows[0]["text"]
    assert touched, "覆盖也算发生了变更"


def test_same_text_in_different_slot_is_kept():
    _tmp()
    memory_profile.merge("web:main", [{"slot": "偏好", "text": "在赶论文"}])
    memory_profile.merge("web:main", [{"slot": "进行中", "text": "在赶论文"}])
    assert len(memory_profile.items("web:main")) == 2


def test_pinned_item_is_not_overwritten():
    _tmp()
    key = "web:main"
    memory_profile.save(
        key,
        [{"slot": "关系", "text": "对方在读大学", "at": 1.0, "pinned": True}],
    )
    memory_profile.merge(key, [{"slot": "关系", "text": "对方在读大学吧"}])
    rows = memory_profile.items(key)
    assert len(rows) == 1
    assert rows[0]["pinned"] is True
    assert rows[0]["text"] == "对方在读大学"


def test_per_slot_cap_drops_oldest():
    _tmp()
    key = "web:main"
    facts = [
        "怕冷", "爱喝冰美式", "讨厌香菜", "不吃辣", "早起困难",
        "喜欢猫", "不爱运动", "怕打雷", "喜欢下雨",
    ]
    for text in facts:
        memory_profile.merge(key, [{"slot": "偏好", "text": text}])
    rows = [r for r in memory_profile.items(key) if r["slot"] == "偏好"]
    assert len(rows) == memory_profile.PER_SLOT_MAX
    texts = " ".join(r["text"] for r in rows)
    assert "怕冷" not in texts, "最老的应该被淘汰"
    assert "喜欢下雨" in texts, "最新的要留着"


def test_render_groups_and_limits():
    _tmp()
    key = "web:main"
    memory_profile.merge(
        key,
        [
            {"slot": "偏好", "text": "怕冷"},
            {"slot": "关系", "text": "对方叫我老板"},
        ],
    )
    text = memory_profile.render(key)
    assert "【关于对方，你记得的" in text
    assert "· 关系：" in text and "· 偏好：" in text
    assert text.index("关系") < text.index("偏好"), "按固定槽位顺序渲染"
    long_text = memory_profile.render(key, limit=30)
    assert len(long_text) < 200


def test_render_empty_when_no_items():
    _tmp()
    assert memory_profile.render("web:nobody") == ""


def test_panel_save_applies_caps_and_drops_bad_slots():
    _tmp()
    items = [{"slot": "偏好", "text": f"面板事实{i}"} for i in range(10)]
    items.append({"slot": "乱七八糟", "text": "不该进来"})
    items.append({"slot": "关系", "text": "   "})
    saved = memory_profile.save("web:main", items)
    assert len(saved["items"]) == memory_profile.PER_SLOT_MAX, "面板给多了也不能超上限"
    assert all(it["slot"] == "偏好" for it in saved["items"]), "非法槽位/空文本要被丢掉"


def test_panel_save_can_clear_everything():
    _tmp()
    memory_profile.merge("web:main", [{"slot": "偏好", "text": "怕冷"}])
    assert memory_profile.items("web:main")
    memory_profile.save("web:main", [])
    assert memory_profile.items("web:main") == []
    assert memory_profile.render("web:main") == ""


def test_personas_are_isolated():
    _tmp()
    memory_profile.merge("web:main", [{"slot": "偏好", "text": "主人是盐城人"}])
    memory_profile.merge("web:dafeiyu", [{"slot": "偏好", "text": "大肥鱼喜欢烤生蚝"}])
    main_text = memory_profile.render("web:main")
    other_text = memory_profile.render("web:dafeiyu")
    assert "盐城" in main_text and "大肥鱼" not in main_text
    assert "生蚝" in other_text and "盐城" not in other_text


class FakeLLM:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls: list[list[dict]] = []

    async def chat(self, messages, **_kwargs) -> str:
        self.calls.append(messages)
        return self.reply


class BoomLLM:
    async def chat(self, *_a, **_k):
        raise RuntimeError("接口炸了")


async def test_extract_parses_json_array():
    llm = FakeLLM('[{"slot": "偏好", "text": "对方喜欢喝无糖乌龙茶"}]')
    items = await memory_profile.extract(llm, "", [{"role": "user", "content": "我平时喝无糖乌龙茶"}])
    assert items == [{"slot": "偏好", "text": "对方喜欢喝无糖乌龙茶"}]
    assert "只输出 JSON" in llm.calls[0][-1]["content"]


async def test_extract_tolerates_code_fence():
    llm = FakeLLM('```json\n[{"slot": "约定", "text": "周末看电影"}]\n```')
    items = await memory_profile.extract(llm, "", [{"role": "user", "content": "说好周末看电影"}])
    assert items == [{"slot": "约定", "text": "周末看电影"}]


async def test_extract_rejects_bad_slot_and_keeps_empty():
    llm = FakeLLM('[{"slot": "乱七八糟", "text": "不该进来"}]')
    assert await memory_profile.extract(llm, "", [{"role": "user", "content": "x"}]) == []


async def test_extract_drops_symmetric_relationship():
    """「对方称呼她 master，她叫对方 master」这种把双方写成同一个称呼的要丢掉。"""
    bad = json.dumps(
        [{"slot": "关系", "text": "对方称呼她 master，她叫对方 master"}], ensure_ascii=False
    )
    items = await memory_profile.extract(
        FakeLLM(bad), "", [{"role": "user", "content": "master你叫什么"}]
    )
    assert items == []

    good = json.dumps(
        [
            {"slot": "关系", "text": "对方自称 master，她叫大肥鱼"},
            {"slot": "偏好", "text": "喜欢烤肉火锅自助"},
        ],
        ensure_ascii=False,
    )
    items = await memory_profile.extract(
        FakeLLM(good), "", [{"role": "user", "content": "大肥鱼"}]
    )
    assert len(items) == 2, "正常的关系条目不能一起被误杀（master 只出现一次）"


async def test_extract_drops_owner_name_as_her_name():
    """对方自称 master，模型却说「对方称呼她为 master」—— 这是把她叫成对方的名字。"""
    bad = json.dumps([{"slot": "关系", "text": "对方称呼她为 master"}], ensure_ascii=False)
    items = await memory_profile.extract(
        FakeLLM(bad),
        "",
        [{"role": "user", "content": "master在吗"}],
        bot_name="veyra",
        owner_name="master",
    )
    assert items == []

    # 反过来，真的是她的名字就留着
    ok = json.dumps([{"slot": "关系", "text": "对方称呼她为 yami"}], ensure_ascii=False)
    items = await memory_profile.extract(
        FakeLLM(ok),
        "",
        [{"role": "user", "content": "yami在吗"}],
        bot_name="yami",
        owner_name="master",
    )
    assert len(items) == 1


async def test_extract_tells_the_model_her_own_name():
    llm = FakeLLM("[]")
    await memory_profile.extract(
        llm, [], [{"role": "user", "content": "x"}], bot_name="大肥鱼"
    )
    assert "她的名字：大肥鱼" in llm.calls[0][-1]["content"]


async def test_extract_never_raises():
    assert await memory_profile.extract(BoomLLM(), "", [{"role": "user", "content": "x"}]) == []
    assert await memory_profile.extract(None, "", [{"role": "user", "content": "x"}]) == []
    assert await memory_profile.extract(FakeLLM("[]"), "", []) == []


async def test_extract_feeds_merge():
    _tmp()
    llm = FakeLLM(json.dumps([{"slot": "进行中", "text": "在赶论文"}], ensure_ascii=False))
    fresh = await memory_profile.extract(llm, "", [{"role": "user", "content": "我在赶论文"}])
    memory_profile.merge("web:main", fresh)
    assert "赶论文" in memory_profile.render("web:main")


def test_render_for_injects_full_compact_profile():
    """收紧上限后默认全量注入未过期条目，不再因字面没重合把长期事实挡在门外。"""
    _tmp()
    key = "web:main"
    memory_profile.save(
        key,
        [
            {"slot": "关系", "text": "对方叫 master", "at": 1},
            {"slot": "偏好", "text": "喜欢吃烤肉火锅自助", "at": 2},
            {"slot": "偏好", "text": "怕冷，喜欢热水泡脚", "at": 3},
            {"slot": "约定", "text": "说好周末看电影", "pinned": True, "at": 4},
            {"slot": "进行中", "text": "在赶论文", "at": 5},
        ],
    )

    text = memory_profile.render_for(key, "今天天气怎么样")
    assert "master" in text and "电影" in text
    assert "火锅" in text and "论文" in text and "热水泡脚" in text


def test_render_for_caps_items():
    _tmp()
    key = "web:main"
    facts = [f"喜欢第{i}样东西" for i in range(10)]
    memory_profile.save(key, [{"slot": "偏好", "text": t, "at": i} for i, t in enumerate(facts)])
    text = memory_profile.render_for(key, "喜欢第9样东西", max_items=2)
    assert text.count("·") <= 2  # 槽位分组行
    assert "第9样" in text  # 命中当前句子的条目优先保留


def test_render_for_topic_cluster_prioritizes_under_cap():
    """同领域词簇在截断时优先保送：问「今晚吃什么」把「对海鲜过敏」顶进限额。"""
    _tmp()
    key = "web:main"
    memory_profile.save(
        key,
        [
            {"slot": "关系", "text": "对方叫 master", "at": 1},
            {"slot": "偏好", "text": "对海鲜过敏", "at": 2},
            {"slot": "进行中", "text": "周末去郊游", "at": 30},
        ],
    )
    dinner = memory_profile.render_for(key, "今晚吃什么好呢", max_items=1)
    assert "海鲜过敏" in dinner


def test_render_for_pinned_does_not_starve_contextual_match():
    """pinned 占满上限时，仍要保留情境命中条目而不是全部饿死。"""
    _tmp()
    key = "web:main"
    cap = memory_profile.PER_SLOT_MAX
    rows = [{"slot": "约定", "text": f"钉住约定{i}", "pinned": True, "at": i} for i in range(1, cap + 1)]
    rows.append({"slot": "偏好", "text": "喜欢吃火锅", "at": 99})
    memory_profile.save(key, rows)
    rendered = memory_profile.render_for(key, "晚上想吃火锅", max_items=cap)
    assert "喜欢吃火锅" in rendered
    assert f"钉住约定{cap}" in rendered


def test_accept_rejects_transient_scenes_and_role_self_reactions():
    """拦截瞬时场景动作、当场短期约定和角色自身反应，保留真正的跨周慢变量。"""
    items = memory_profile.accept(
        [
            {"slot": "进行中", "text": "两人正回旅馆休息"},
            {"slot": "进行中", "text": "他今天一整天都在vibe coding"},
            {"slot": "约定", "text": "两人说好去晚市走走并挑瓶好酒"},
            {"slot": "约定", "text": "这次同住一间房，他睡地铺"},
            {"slot": "偏好", "text": "被盯着看脸红时会嘴硬说是太阳晒的"},
            {"slot": "偏好", "text": "对方喜欢喝无糖乌龙茶"},
            {"slot": "约定", "text": "两人说好下周六去水族馆"},
            {"slot": "进行中", "text": "对方在准备答辩，月底交"},
        ]
    )
    assert items == [
        {"slot": "偏好", "text": "对方喜欢喝无糖乌龙茶"},
        {"slot": "约定", "text": "两人说好下周六去水族馆"},
        {"slot": "进行中", "text": "对方在准备答辩，月底交"},
    ]
    assert not memory_profile.wants_quick_extract("我们说好了去晚市走走")
    assert memory_profile.wants_quick_extract("我们说好了周六去水族馆")


def test_accept_drops_prompt_example_echoes():
    """模型把提示词示例当事实抄回来时要丢弃；只是相近的真实事实仍保留。"""
    items = memory_profile.accept(
        [
            {"slot": "偏好", "text": "对方怕冷"},
            {"slot": "偏好", "text": "对方怕冷，喜欢热水泡脚"},
            {"slot": "约定", "text": "两人说好周末一起看电影"},
            {"slot": "偏好", "text": "对方怕冷，冬天手脚冰凉"},
        ]
    )
    assert items == [{"slot": "偏好", "text": "对方怕冷，冬天手脚冰凉"}]


def test_accept_rejects_chinese_symmetric_relationship():
    """中文对称称呼（「对方称呼她宝宝，她叫对方宝宝」）必须拦截，不同称呼保留。"""
    items = memory_profile.accept(
        [
            {"slot": "关系", "text": "对方称呼她宝宝，她叫对方宝宝"},
            {"slot": "关系", "text": "对方称呼她小鱼，她叫对方林哥"},
        ]
    )
    assert items == [{"slot": "关系", "text": "对方称呼她小鱼，她叫对方林哥"}]


def test_accept_rejects_transient_preference_complaints():
    """带「刚才/刚刚/差点没/这杯/这一顿」的单次偏好抱怨应被拦截。"""
    items = memory_profile.accept(
        [
            {"slot": "偏好", "text": "对方怕苦，刚才那杯美式差点没喝完"},
            {"slot": "偏好", "text": "这杯奶茶太甜了"},
            {"slot": "偏好", "text": "对方平时喜欢喝无糖乌龙茶"},
        ]
    )
    assert items == [{"slot": "偏好", "text": "对方平时喜欢喝无糖乌龙茶"}]
