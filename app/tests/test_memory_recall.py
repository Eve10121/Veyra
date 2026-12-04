r"""「该想起来时替她翻旧账」（memory_recall）：确定性触发 + 查询改写 + 按人格隔离。

规则：
1. 只有出现「上次 / 之前 / 还记得…」这类线索才翻；
2. 摘要里已经写了这些词就不翻（她本来就知道大意）；
3. **只翻这个人格自己的文件**；
4. 查询改写失败/没配模型 → 退回原话检索，绝不阻断这一轮。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from services import memory_profile, memory_recall
from tests.support import test_tmp_root


def _env() -> tuple[Path, Path, Path]:
    base = test_tmp_root() / "recall_test"
    sessions = base / "sessions"
    archive = base / "archive"
    imported = base / "imported"
    for folder in (sessions, archive, imported):
        folder.mkdir(parents=True, exist_ok=True)
        for path in folder.glob("*"):
            if path.is_file():
                path.unlink()
    # 档案也要隔离，否则会读到真实 data\memory\profiles 里的 web:main
    profiles = base / "profiles"
    profiles.mkdir(parents=True, exist_ok=True)
    for path in profiles.glob("*"):
        if path.is_file():
            path.unlink()
    memory_profile.PROFILE_DIR = profiles
    return sessions, archive, imported


def _archive(folder: Path, key: str, turns: list[dict], digest: str = "") -> None:
    safe = key.replace(":", "_")
    entry = {"archived_at": "2026-11-04 12:33:39", "turns": turns}
    if digest:
        entry["digest"] = digest
    (folder / f"{safe}.json").write_text(
        json.dumps([entry], ensure_ascii=False), encoding="utf-8"
    )


def test_cues():
    assert memory_recall.wants_recall("上次说的那家火锅店叫什么")
    assert memory_recall.wants_recall("你还记得我生日吗")
    assert not memory_recall.wants_recall("今天吃什么好")


def test_cue_grams_are_not_topic_words():
    """「你还记得上次…」里的「记得」「上次」是提问用语，不能当成摘要已覆盖的证据。

    2026-11-20 实测：这句话被摘要里的「去吃/记得」两个词误判成"已经知道"，
    于是根本没去翻归档。
    """
    kw = memory_recall._keywords("你还记得上次说的那家吗")
    assert "记得" not in kw
    assert "上次" not in kw
    # 真正的主题词还在
    assert "那家" in kw


def test_function_grams_are_noise():
    """「在哪」「的那」这种虚词片段不能算话题词，否则几乎每句都会命中摘要。"""
    kw = memory_recall._keywords("你还记得我老家在哪吗")
    assert "在哪" not in kw
    assert "老家" in kw


async def test_detail_question_still_recalls_when_summary_knows_topic():
    """摘要里有"火锅/老家"这种大意，但问的是**具体名字** → 仍要翻原文。"""
    sessions, archive, imported = _env()
    _archive(archive, "web:main", [{"role": "user", "content": "那家火锅店叫老码头，在淮安"}])
    conv = Conv()
    conv.summary = "对方老家在淮安，常去吃火锅，很爱吃辣。"
    await memory_recall.prepare(
        conv,
        "上次说的那家火锅店叫什么名字",
        session_dir=sessions,
        imported_dir=imported,
        llm=FakeLLM('["火锅店"]'),
    )
    assert "老码头" in conv._recall_note


def test_prefetch_finds_archive_hit():
    sessions, archive, imported = _env()
    _archive(archive, "web:main", [{"role": "user", "content": "那家火锅店在盐城很出名"}])
    note = memory_recall.prefetch(
        key="web:main",
        text="上次说的那家火锅店叫什么",
        summary="",
        session_dir=sessions,
        imported_dir=imported,
    )
    assert "火锅店" in note
    assert "翻到 1 条" in note


def test_prefetch_skips_when_summary_already_knows():
    sessions, archive, imported = _env()
    _archive(archive, "web:main", [{"role": "user", "content": "那家火锅店在盐城很出名"}])
    note = memory_recall.prefetch(
        key="web:main",
        text="上次说的那家火锅店叫什么",
        summary="对方常提那家火锅店，在盐城很出名。",
        session_dir=sessions,
        imported_dir=imported,
    )
    assert note == "", "摘要里有就不用翻原文"


def test_prefetch_is_persona_scoped():
    sessions, archive, imported = _env()
    _archive(archive, "web:dafeiyu", [{"role": "user", "content": "那家火锅店在盐城很出名"}])
    note = memory_recall.prefetch(
        key="web:main",
        text="上次说的那家火锅店叫什么",
        summary="",
        session_dir=sessions,
        imported_dir=imported,
    )
    assert note == "", "别人格的归档绝不能出现"


def test_prefetch_quiet_when_nothing_found():
    sessions, _, imported = _env()
    note = memory_recall.prefetch(
        key="web:main",
        text="上次说的那家火锅店叫什么",
        summary="",
        session_dir=sessions,
        imported_dir=imported,
    )
    assert note == "", "没找到就什么都不说，不要每轮都说没找到"


# —— 查询改写 ——


class FakeLLM:
    def __init__(self, reply: str = "[]", *, boom: bool = False) -> None:
        self.reply = reply
        self.boom = boom
        self.calls: list[list[dict]] = []

    async def chat(self, messages, **_kwargs) -> str:
        self.calls.append(messages)
        if self.boom:
            raise RuntimeError("模型炸了")
        return self.reply


class BoomLLM(FakeLLM):
    def __init__(self) -> None:
        super().__init__(boom=True)


class Conv:
    key = "web:main"
    summary = ""

    def __init__(self, live: list[dict] | None = None) -> None:
        self.live_turns = list(live or [])


def test_parse_queries_handles_fences_and_junk():
    assert memory_recall._parse_queries('["火锅店", "吃火锅"]') == ["火锅店", "吃火锅"]
    assert memory_recall._parse_queries('```json\n["火锅", 123, "烧烤"]\n```') == ["火锅", "烧烤"]
    assert memory_recall._parse_queries("没有数组") == []
    assert memory_recall._parse_queries("") == []


async def test_rewrite_queries_uses_model_and_falls_back():
    llm = FakeLLM('["涮锅", "火锅"]')
    assert await memory_recall.rewrite_queries(llm, "上次那家涮锅的叫什么") == ["涮锅", "火锅"]
    assert await memory_recall.rewrite_queries(None, "x") == []
    assert await memory_recall.rewrite_queries(BoomLLM(), "x") == []


def test_usable_drops_generic_queries():
    assert memory_recall._usable("涮锅")
    assert not memory_recall._usable("上次聊天")
    assert not memory_recall._usable("聊天")
    assert not memory_recall._usable("")


def test_search_rotates_between_queries():
    """泛词不能把名额占满：第二条 query 的结果也要进得来。"""
    sessions, archive, imported = _env()
    _archive(
        archive,
        "web:main",
        [
            {"role": "user", "content": "你说过要早点睡"},
            {"role": "user", "content": "那家火锅店在淮安很出名"},
        ],
    )
    # 第一条 query 只命中文档 A，第二条只命中文档 B；顺序反过来也要都能拿到
    hits = memory_recall._search(
        ["早点睡", "火锅店"], key="web:main", session_dir=sessions, imported_dir=imported, limit=2
    )
    bodies = " ".join(hit["content"] for hit in hits)
    assert "早点睡" in bodies and "火锅店" in bodies


async def test_prepare_uses_rewritten_queries():
    sessions, archive, imported = _env()
    _archive(archive, "web:main", [{"role": "user", "content": "那家火锅店在淮安很出名"}])
    conv = Conv()
    # 原话里没有「火锅」，照字面搜不到；改写成「火锅」才命中
    await memory_recall.prepare(
        conv,
        "上次那家涮锅的叫什么",
        session_dir=sessions,
        imported_dir=imported,
        llm=FakeLLM('["火锅"]'),
    )
    assert "火锅店" in conv._recall_note


async def test_prepare_falls_back_when_rewrite_fails():
    sessions, archive, imported = _env()
    _archive(archive, "web:main", [{"role": "user", "content": "那家火锅店在淮安很出名"}])
    conv = Conv()
    await memory_recall.prepare(
        conv, "上次说的那家火锅店叫什么", session_dir=sessions, imported_dir=imported, llm=BoomLLM()
    )
    assert "火锅店" in conv._recall_note, "短问句改写失败要退回原话检索"


async def test_prepare_skips_long_sentence_when_rewrite_fails():
    """长句子整句检索只会撞上一堆无关闲聊，宁可不翻。"""
    sessions, archive, imported = _env()
    _archive(archive, "web:main", [{"role": "user", "content": "昨天跟你说了哪些事你还记得吗"}])
    conv = Conv()
    await memory_recall.prepare(
        conv,
        "我上次跟你说我去吃涮锅了你还记得吗",
        session_dir=sessions,
        imported_dir=imported,
        llm=BoomLLM(),
    )
    assert conv._recall_note == ""


async def test_prepare_skips_when_summary_knows():
    sessions, archive, imported = _env()
    _archive(archive, "web:main", [{"role": "user", "content": "那家火锅店在淮安很出名"}])
    conv = Conv()
    conv.summary = "对方常提那家火锅店，在淮安很出名。"
    # 注意：这里不能问「叫什么」——问具体细节时按设计要去翻原文（见下一条测试）
    await memory_recall.prepare(
        conv,
        "上次说的那家火锅店怎么样",
        session_dir=sessions,
        imported_dir=imported,
        llm=FakeLLM('["火锅"]'),
    )
    assert conv._recall_note == ""


async def test_prepare_excludes_what_is_already_in_window():
    sessions, archive, imported = _env()
    hit = {"role": "user", "content": "那家火锅店在淮安很出名"}
    _archive(archive, "web:main", [hit])
    conv = Conv(live=[hit])  # 同一条已经在活跃窗口里
    await memory_recall.prepare(
        conv,
        "上次说的那家火锅店叫什么",
        session_dir=sessions,
        imported_dir=imported,
        llm=FakeLLM('["火锅"]'),
    )
    assert conv._recall_note == "", "已经在上下文里的不重复注入"


# —— 注入点 ——


async def test_prepare_includes_batch_digest():
    """历史靠归档里的「批次一句话」，不必都塞进常驻摘要。"""
    sessions, archive, imported = _env()
    _archive(
        archive,
        "web:main",
        [{"role": "user", "content": "随便一句不相关的话"}],
        digest="他周六去吃了烤肉火锅自助，回来说吃撑了",
    )
    conv = Conv()
    conv.summary = "现在在准备考试。"  # 常驻摘要只写当前状态，历史不在里面
    await memory_recall.prepare(
        conv,
        "上次吃烤肉火锅那回",
        session_dir=sessions,
        imported_dir=imported,
        llm=FakeLLM('["烤肉火锅"]'),
    )
    assert "烤肉火锅自助" in conv._recall_note, "批次摘要要被取到"


def test_install_merges_recall_and_profile():
    sessions, archive, imported = _env()
    _archive(archive, "web:main", [{"role": "user", "content": "那家火锅店在淮安很出名"}])
    memory_profile.save(
        "web:main", [{"slot": "关系", "text": "对方叫 master", "at": 1}]
    )

    class C:
        key = "web:main"
        summary = ""
        live_turns: list = []

        def recall_note(self, text: str) -> str:
            return "（钩子原名：资料本，现已换成 recall_note）"

    conv = C()
    memory_recall.install(conv, session_dir=sessions, imported_dir=imported)
    note = conv.recall_note("上次那家火锅店叫什么")
    assert "recall_note" in note, "原来的钩子内容要保留"
    assert "master" in note, "档案（常驻的关系）要拼进来"

    memory_recall.install(conv, session_dir=sessions, imported_dir=imported)
    assert conv.recall_note is not None


# —— 实体观测（2026-11-27）：没有 cue 词但提到她认得的专名 ——
# 现在只记日志不注入：实体触发会不会变成噪音还没数据，先观察几天再说。


class _Conv:
    def __init__(self, key: str, summary: str = "") -> None:
        self.key = key
        self.summary = summary


def test_match_entity_is_case_insensitive():
    assert memory_recall._match_entity("今天 tailscale 又断了", ["Tailscale"]) == "Tailscale"
    assert memory_recall._match_entity("今天好累", ["Tailscale"]) == ""


def test_entities_include_summary_anchors_and_relationship_names():
    _env()
    memory_profile.merge("web:main", [{"slot": "关系", "text": "对方叫 Veyra 的主人"}])
    conv = _Conv("web:main", "他在用 Tailscale 远程连 Veyra")
    names = memory_recall._entities(conv)
    assert "Tailscale" in names
    assert any("Veyra" in name for name in names)


async def test_prepare_does_not_inject_on_entity_only():
    sessions, _archive_dir, imported = _env()
    conv = _Conv("web:main", "他在用 Tailscale 连 Veyra")
    conv._recall_note = "上一轮残留"

    await memory_recall.prepare(
        conv, "Tailscale 今天又断了", session_dir=sessions, imported_dir=imported
    )

    assert conv._recall_note == ""


async def test_prepare_local_entity_recall_injects_without_llm_call():
    """没有旧事暗号但提到专名且有历史归档时，零延迟本地直出注入（不调 LLM）。"""
    sessions, archive, imported = _env()
    _archive(
        archive,
        "web:main",
        [
            {"role": "user", "content": "用 Tailscale 连回家端口总是超时"},
            {"role": "assistant", "content": "把子网路由开了就行"},
        ],
    )
    conv = _Conv("web:main", "他在用 Tailscale 连 Veyra")
    llm = FakeLLM('["不该调用"]')
    await memory_recall.prepare(
        conv, "Tailscale 今天又连不上了", session_dir=sessions, imported_dir=imported, llm=llm
    )
    assert llm.calls == [], "实体快路径不能阻塞调 LLM 改写"
    assert "子网路由" in conv._recall_note


async def test_prepare_local_fast_path_skips_llm_rewrite_when_hit():
    """句子里带旧事暗号且直接含关键词时，走本地快路径命中后不再调小模型改写。"""
    sessions, archive, imported = _env()
    _archive(archive, "web:main", [{"role": "user", "content": "那家火锅店叫老码头，在淮安"}])
    conv = Conv()
    llm = FakeLLM('["不该调用"]')
    await memory_recall.prepare(
        conv,
        "上次说的那家火锅店叫什么",
        session_dir=sessions,
        imported_dir=imported,
        llm=llm,
    )
    assert "老码头" in conv._recall_note
    assert llm.calls == []


async def test_prepare_formats_paired_qa_context():
    """单条命中带上邻接一问一答上下文，便于模型直接理解完整前因后果。"""
    sessions, archive, imported = _env()
    _archive(
        archive,
        "web:main",
        [
            {"role": "user", "content": "周六去哪家咖啡馆见"},
            {"role": "assistant", "content": "就去街角那家叫蓝山的小馆吧"},
        ],
    )
    conv = Conv()
    await memory_recall.prepare(
        conv,
        "上次约的咖啡馆叫什么",
        session_dir=sessions,
        imported_dir=imported,
        llm=FakeLLM('["咖啡馆"]'),
    )
    assert "周六去哪家咖啡馆见" in conv._recall_note
    assert "蓝山" in conv._recall_note
    assert "→ 你：" in conv._recall_note
