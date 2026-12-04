from __future__ import annotations

import json
from datetime import datetime, timedelta

from agent_core import recall
from agent_core.session import SessionStore

from tests.support_agent import AgentHarness, FakeLLM, make_stimulus
from tests.support_archive import write_archive


def test_search_finds_keyword():
    path = write_archive(
        "private_1",
        [
            [("user", "周末去看电影吧"), ("assistant", "好呀，看什么")],
            [("user", "今天吃了面条"), ("assistant", "好吃吗")],
        ],
    )
    results = recall.search(path, "电影")
    assert len(results) == 1
    assert "电影" in results[0]["content"]


def test_search_returns_empty_for_unknown():
    path = write_archive("private_1", [[("user", "今天天气不错"), ("assistant", "嗯")]])
    assert recall.search(path, "量子力学") == []


def test_search_missing_file_is_empty():
    assert recall.search(recall.archive_path(r"D:\nope", "private:1"), "电影") == []


def test_search_splits_chinese_query():
    path = write_archive("private_1", [[("user", "我养了一只橘猫叫豆豆"), ("assistant", "好可爱")]])
    assert recall.search(path, "橘猫豆豆")


def test_format_results_marks_speaker():
    path = write_archive("private_1", [[("user", "养了只猫"), ("assistant", "猫叫什么")]])
    text = recall.format_results(recall.search(path, "猫"))
    assert "对方：" in text and "她：" in text


def test_format_empty_is_honest():
    assert "没找到" in recall.format_results([])


def build(make_settings, **overrides):
    from tests.test_persistence import scratch

    overrides.setdefault("time_aware", False)
    overrides.setdefault("memory_recall", True)
    overrides.setdefault("session_dir", str(scratch() / "sessions"))
    settings = make_settings(rate_limit_seconds=0, **overrides)
    store = SessionStore()
    harness = AgentHarness(settings, FakeLLM("好"), sessions=store)
    return harness, settings, store


def test_memory_tool_is_offered(make_settings):
    harness, settings, _ = build(make_settings)
    stim = make_stimulus("上次说的那件事")

    names = [t["function"]["name"] for t in harness.tools.schemas(stim)]
    assert "search_memory" in names


def test_memory_tool_can_be_disabled(make_settings):
    harness, settings, _ = build(make_settings, memory_recall=False)
    stim = make_stimulus("上次说的那件事")

    names = [t["function"]["name"] for t in harness.tools.schemas(stim)]
    assert "search_memory" not in names


async def test_search_memory_tool_returns_archive_hits(make_settings):
    harness, settings, _ = build(make_settings)
    target = recall.archive_path(settings.session_dir, "private:20001")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            [
                {
                    "archived_at": "2026-09-12 20:00:00",
                    "turns": [
                        {"role": "user", "content": "我们约好周末去看海"},
                        {"role": "assistant", "content": "好啊"},
                    ],
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    stim = make_stimulus("上次说去哪来着", session_key="private:20001")
    note = harness.tools.search_memory(stim, "看海")
    assert "看海" in note


# —— 时间衰减（2026-11-27）：纯字面计数是时间盲，半年前的长段会永远压过昨天 ——


def _write_batches(name: str, batches: list[tuple[str, list[tuple[str, str]]]]):
    """按批次写归档：batches = [(archived_at, [(role, content), ...]), ...]。"""
    from tests.test_persistence import scratch

    root = recall.archive_root(scratch())
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{name}.json"
    data = [
        {
            "archived_at": at,
            "turns": [{"role": role, "content": content} for role, content in pairs],
        }
        for at, pairs in batches
    ]
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _stamp_days_ago(days: float) -> str:
    return (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def test_recency_weight_halves_at_90_days_and_stops_at_floor():
    now = 1_800_000_000.0

    def stamp(days: float) -> str:
        return datetime.fromtimestamp(now - days * 86400).strftime("%Y-%m-%d %H:%M:%S")

    assert abs(recall.recency_weight(stamp(0), now=now) - 1.0) < 1e-6
    assert abs(recall.recency_weight(stamp(90), now=now) - 0.5) < 1e-3
    # 再老也不会低于下限：旧但字面很强的旧账不该被埋掉
    assert abs(recall.recency_weight(stamp(365), now=now) - recall.DECAY_FLOOR) < 1e-6
    # 时间戳在未来（时钟漂移）不放大分数
    assert recall.recency_weight(stamp(-30), now=now) == 1.0


def test_recency_weight_is_neutral_without_timestamp():
    """导入副本的 archived_at 是空串 —— 不能被当成 1970 年、权重归零。"""
    assert recall.recency_weight("") == 1.0
    assert recall.recency_weight(None) == 1.0
    assert recall.recency_weight("不是时间") == 1.0


def test_search_paths_prefers_recent_when_scores_tie():
    path = _write_batches(
        "decay_tie",
        [
            (_stamp_days_ago(365), [("user", "方舟公招那次又维护了")]),
            (_stamp_days_ago(1), [("user", "方舟公招刷完了")]),
        ],
    )
    hits = recall.search_paths([path], "公招", limit=2)
    assert len(hits) == 2
    assert "刷完了" in hits[0]["content"]
    assert "维护" in hits[1]["content"]


def test_search_paths_keeps_strong_old_hit_above_weak_recent_one():
    """衰减只负责「字面分接近时优先最近」，命中 5 次的旧账仍压过命中 1 次的今天。"""
    path = _write_batches(
        "decay_floor",
        [
            (_stamp_days_ago(500), [("user", "公招公招公招公招公招")]),
            (_stamp_days_ago(0), [("user", "今天公招")]),
        ],
    )
    hits = recall.search_paths([path], "公招", limit=2)
    assert "公招公招" in hits[0]["content"]
    # count 是原始命中数，调用方拿它设门槛 —— 不能被衰减污染
    assert hits[0]["count"] == 5


def test_search_ties_prefer_newer_batch():
    """单文件路径（search_memory 工具用）同分时也要新的优先。"""
    path = _write_batches(
        "decay_search_tie",
        [
            (_stamp_days_ago(365), [("user", "以前公招")]),
            (_stamp_days_ago(1), [("user", "昨天公招")]),
        ],
    )
    hits = recall.search(path, "公招", limit=2)
    assert "昨天" in hits[0]["content"]


def test_path_penalty_never_produces_negative_weight():
    """路径惩罚可能把权重压到负数（order 越大越明显）—— 一律夹到 0。"""
    first = _write_batches("penalty_a", [(_stamp_days_ago(365), [("user", "公招")])])
    second = _write_batches("penalty_b", [(_stamp_days_ago(365), [("user", "公招")])])
    third = _write_batches("penalty_c", [(_stamp_days_ago(365), [("user", "公招")])])

    hits = recall.search_paths([first, second, third], "公招", limit=3)

    assert len(hits) == 3
    assert all(hit["score"] >= 0 for hit in hits)


def test_old_archive_hit_outranks_old_imported_hit():
    """同分同老：归档（order 0）必须排在导入副本（order 1）前面。"""
    archive = _write_batches("penalty_arch", [(_stamp_days_ago(365), [("user", "公招")])])
    imported = _write_batches("penalty_imp", [(_stamp_days_ago(365), [("user", "公招")])])

    hits = recall.search_paths([archive, imported], "公招", limit=2)

    assert hits[0]["source"].startswith("penalty_arch")


def test_search_paths_attaches_pair_and_dampens_long_rants():
    """命中附上邻接问答上下文，且超长灌水段不会凭字数碾压精简关键句。"""
    rant = "今天聊了很多闲话。" + ("公招 " * 3) + ("无关流水账。" * 280)
    crisp = "公招公招公招：只用这三个词tag就够了"
    path = _write_batches(
        "len_pair",
        [
            (
                _stamp_days_ago(1),
                [
                    ("user", rant),
                    ("assistant", "收到长段"),
                    ("user", crisp),
                    ("assistant", "高星干员优先选这三个词条"),
                ],
            )
        ],
    )
    hits = recall.search_paths([path], "公招", limit=2)
    assert len(hits) == 2
    assert "只用这三个词" in hits[0]["content"]
    assert hits[0]["pair_role"] == "assistant"
    assert "高星干员" in hits[0]["pair_content"]


def test_fts_incremental_append_indexes_only_new_batch():
    """归档追加新批次时走增量索引：旧行 ID 不变、无重复、新旧内容皆可命中。"""
    import sqlite3

    from agent_core import recall_index

    path = _write_batches(
        "inc_append",
        [(_stamp_days_ago(2), [("user", "第一批去吃烤肉"), ("assistant", "烤肉很香")])],
    )
    assert recall.search_paths([path], "烤肉", limit=2)

    db_path = recall_index.index_path_for([path])
    path_key = path.resolve().as_posix()
    con = sqlite3.connect(str(db_path))
    try:
        old_ids = [
            row[0]
            for row in con.execute(
                "SELECT id FROM turns_meta WHERE path = ? ORDER BY id", (path_key,)
            ).fetchall()
        ]
    finally:
        con.close()
    assert len(old_ids) == 2

    data = json.loads(path.read_text(encoding="utf-8"))
    data.append(
        {
            "archived_at": _stamp_days_ago(1),
            "turns": [
                {"role": "user", "content": "第二批去吃抹茶蛋糕"},
                {"role": "assistant", "content": "抹茶不错"},
            ],
        }
    )
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    assert recall.search_paths([path], "烤肉", limit=2)
    assert recall.search_paths([path], "抹茶蛋糕", limit=2)

    con = sqlite3.connect(str(db_path))
    try:
        new_ids = [
            row[0]
            for row in con.execute(
                "SELECT id FROM turns_meta WHERE path = ? ORDER BY id", (path_key,)
            ).fetchall()
        ]
    finally:
        con.close()
    assert len(new_ids) == 4
    assert new_ids[:2] == old_ids, "增量追加不应删除重建旧批次的行"


def test_fts_history_tamper_falls_back_to_full_rebuild():
    """历史批次被修改或删除时尾部指纹不匹配，自动回退全量重建且不留脏索引。"""
    import sqlite3

    from agent_core import recall_index

    path = _write_batches(
        "inc_tamper",
        [
            (_stamp_days_ago(3), [("user", "旧批次提到火山温泉")]),
            (_stamp_days_ago(2), [("user", "第二批提到滑雪场")]),
        ],
    )
    assert recall.search_paths([path], "火山温泉", limit=2)

    # 篡改第 2 批并顺手追加第 3 批：虽然批次数变多，但尾部指纹不符，必须全量重建
    data = json.loads(path.read_text(encoding="utf-8"))
    data[1]["turns"][0]["content"] = "第二批改成海边冲浪"
    data.append(
        {
            "archived_at": _stamp_days_ago(1),
            "turns": [{"role": "user", "content": "第三批提到露营"}],
        }
    )
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    assert recall.search_paths([path], "滑雪场", limit=2) == []
    assert recall.search_paths([path], "海边冲浪", limit=2)
    assert recall.search_paths([path], "露营", limit=2)

    db_path = recall_index.index_path_for([path])
    path_key = path.resolve().as_posix()
    con = sqlite3.connect(str(db_path))
    try:
        count = con.execute(
            "SELECT COUNT(*) FROM turns_meta WHERE path = ?", (path_key,)
        ).fetchone()[0]
    finally:
        con.close()
    assert count == 3


def test_fts_legacy_schema_auto_migrates():
    """不含 batch_count / tail_sig 的旧版索引库应自动 ALTER TABLE 升级并正常检索。"""
    import sqlite3

    from agent_core import recall_index
    from tests.test_persistence import scratch

    root = scratch() / "legacy_fts_test"
    arch_dir = root / "archive"
    arch_dir.mkdir(parents=True, exist_ok=True)
    path = arch_dir / "legacy_user.json"
    path.write_text(
        json.dumps(
            [{"archived_at": _stamp_days_ago(1), "turns": [{"role": "user", "content": "老库迁移验证蓝莓派"}]}],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    db_path = recall_index.index_path_for([path])
    if db_path.exists():
        db_path.unlink()
    con = sqlite3.connect(str(db_path))
    try:
        con.execute(
            "CREATE TABLE indexed_files (path TEXT PRIMARY KEY, mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL)"
        )
        con.commit()
    finally:
        con.close()

    hits = recall.search_paths([path], "蓝莓派", limit=2)
    assert len(hits) == 1 and "蓝莓派" in hits[0]["content"]

    con = sqlite3.connect(str(db_path))
    try:
        cols = {row[1] for row in con.execute("PRAGMA table_info(indexed_files)").fetchall()}
    finally:
        con.close()
    assert "batch_count" in cols and "tail_sig" in cols


def test_fts_imported_dict_overwrite_updates_index():
    """单字典格式的 imported/*.json 被覆盖后，索引应安全重建为最新内容。"""
    from tests.test_persistence import scratch

    imp_dir = scratch() / "imported_overwrite" / "imported"
    imp_dir.mkdir(parents=True, exist_ok=True)
    path = imp_dir / "web_main.json"
    path.write_text(
        json.dumps(
            {"key": "web:main", "turns": [{"role": "user", "content": "旧导入记忆里的焦糖布丁"}]},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    assert recall.search_paths([path], "焦糖布丁", limit=2)

    path.write_text(
        json.dumps(
            {
                "key": "web:main",
                "turns": [
                    {"role": "user", "content": "新导入记忆里的提拉米苏"},
                    {"role": "assistant", "content": "收到提拉米苏"},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    assert recall.search_paths([path], "焦糖布丁", limit=2) == []
    hits = recall.search_paths([path], "提拉米苏", limit=2)
    assert len(hits) == 2
