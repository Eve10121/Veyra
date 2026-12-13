"""数据备份：打包范围、恢复、zip slip、轮转、自动备份。

这些用例会真的建目录写文件，所以统一走 `VEYRA_TEST_TMP`
（沙箱里 `data\\` 和 `.testtmp` 不一定可写，见 NEW-SESSION-PROMPT 环境事实）。
"""

from __future__ import annotations

import os
import shutil
import zipfile
from pathlib import Path

from services import backup
from tests.support import test_tmp_root


def _env(name: str):
    """准备一个假 data\\；返回 (data_dir, 还原函数)。"""
    base = test_tmp_root() / f"backup_{name}"
    shutil.rmtree(base, ignore_errors=True)
    data = base / "data"
    (data / "memory" / "sessions").mkdir(parents=True)
    (data / "persona").mkdir(parents=True)
    (data / "config").mkdir(parents=True)
    (data / "extensions" / "todo").mkdir(parents=True)
    (data / "memory" / "sessions" / "s1.json").write_text('{"turns": 1}', encoding="utf-8")
    (data / "memory" / "summary.txt").write_text("旧摘要", encoding="utf-8")
    (data / "persona" / "main.md").write_text("人设", encoding="utf-8")
    (data / "config" / "settings.json").write_text('{"model": "x"}', encoding="utf-8")
    (data / "config" / "secret.json").write_text('{"api_key": "sk-should-not-leak"}', encoding="utf-8")
    (data / "config" / "server.token").write_text("tok", encoding="utf-8")
    (data / "config" / "ui.json.bak-old").write_text("{}", encoding="utf-8")
    (data / "extensions" / "todo" / "state.json").write_text("{}", encoding="utf-8")
    # 以下都不该进备份
    (data / "extensions" / "maa" / "data" / "core" / "debug").mkdir(parents=True)
    (data / "extensions" / "maa" / "data" / "core" / "debug" / "asst.log").write_text("x" * 200, encoding="utf-8")
    (data / "logs").mkdir(parents=True)
    (data / "logs" / "desktop.log").write_text("log", encoding="utf-8")
    (data / "media" / "chat").mkdir(parents=True)
    (data / "media" / "chat" / "a.png").write_bytes(b"\x89PNG")
    (data / "cache" / "tmp").mkdir(parents=True)
    (data / "cache" / "tmp" / "x.bin").write_bytes(b"0" * 10)

    real_data, real_root = backup.DATA_DIR, backup.ROOT
    backup.DATA_DIR = data
    backup.ROOT = data / "backups"

    def undo():
        backup.DATA_DIR, backup.ROOT = real_data, real_root
        shutil.rmtree(base, ignore_errors=True)

    return data, undo


def test_packs_core_dirs_and_skips_junk():
    """记忆/人设/配置/扩展状态进包；密钥、令牌、MAA 调试、日志、图片、缓存都不进。"""
    data, undo = _env("范围")
    try:
        item = backup.create("manual")
        assert item and item["files"] > 0
        assert item["mb"] < 5, "核心数据应该很小，大的说明没过滤掉"
        names = set(zipfile.ZipFile(item["path"]).namelist())
        assert "memory/sessions/s1.json" in names
        assert "persona/main.md" in names
        assert "config/settings.json" in names
        assert "extensions/todo/state.json" in names
        for bad in (
            "config/secret.json",
            "config/server.token",
            "config/ui.json.bak-old",
            "extensions/maa/data/core/debug/asst.log",
            "logs/desktop.log",
            "media/chat/a.png",
            "cache/tmp/x.bin",
        ):
            assert bad not in names, f"{bad} 不该进备份"
        assert not any("__pycache__" in n for n in names)
    finally:
        undo()


def test_list_newest_first_and_prune():
    """列表按时间倒序；prune 只留最近 N 份。"""
    data, undo = _env("列表")
    try:
        made = []
        for i in range(4):
            item = backup.create(f"r{i}")
            assert item
            # 手动把 mtime 拉开，免得同一秒创建导致排序不稳定
            os.utime(item["path"], (1_700_000_000 + i * 10, 1_700_000_000 + i * 10))
            made.append(item["id"])
        items = backup.list_items(limit=10)
        assert [row["id"] for row in items] == list(reversed(made))
        assert backup.prune(keep=2) == 2
        assert len(backup.list_items(limit=10)) == 2
    finally:
        undo()


def test_restore_puts_files_back_and_keeps_a_safety_copy():
    """恢复要真的回滚，而且先给自己留一份 before-restore。"""
    data, undo = _env("恢复")
    try:
        item = backup.create("before")
        assert item
        (data / "memory" / "summary.txt").write_text("被改坏了", encoding="utf-8")
        (data / "memory" / "later.txt").write_text("备份之后才有的", encoding="utf-8")

        result = backup.restore(item["id"])
        assert result["ok"] and result["restored"] > 0
        assert (data / "memory" / "summary.txt").read_text(encoding="utf-8") == "旧摘要"
        # 真恢复：备份之后新增的文件应该被清掉
        assert not (data / "memory" / "later.txt").exists()
        safety = result["safety"]
        assert safety and safety["reason"] == "before-restore"
        assert (data / "backups" / f"{safety['id']}.zip").is_file()
        assert result["need_restart"] is True
    finally:
        undo()


def test_restore_refuses_zip_slip():
    """带 ../ 或白名单外路径的备份包必须整份拒绝，且不动现有数据。"""
    data, undo = _env("越界")
    try:
        evil = data / "backups" / "backup-20260101-000000-evil.zip"
        evil.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(evil, "w") as zf:
            zf.writestr("../escape.txt", "pwned")
        for bad_id in ("backup-20260101-000000-evil",):
            try:
                backup.restore(bad_id)
            except ValueError as exc:
                assert "可疑路径" in str(exc) or "白名单" in str(exc) or "越界" in str(exc)
            else:
                raise AssertionError("越界路径应该被拒绝")

        outside = data.parent / "escape.txt"
        assert not outside.exists(), "不能往 data 外面写文件"
        assert (data / "memory" / "summary.txt").read_text(encoding="utf-8") == "旧摘要"
    finally:
        undo()


def test_ensure_recent_only_when_stale():
    """启动时的自动备份：没有就补一份，刚备份过就不重复打。"""
    data, undo = _env("自动")
    try:
        first = backup.ensure_recent(max_age_days=7)
        assert first and first["reason"] == "auto"
        second = backup.ensure_recent(max_age_days=7)
        assert second is None, "刚备份过不该再打一份"
        # 把 mtime 推老 8 天：要再打一份
        os.utime(first["path"], (1_600_000_000, 1_600_000_000))
        third = backup.ensure_recent(max_age_days=7)
        assert third and third["reason"] == "auto"
        assert third["id"] != first["id"]
    finally:
        undo()


def test_describe_for_ui():
    """页面要的概览字段别缺（前端直接照着渲染）。"""
    data, undo = _env("概览")
    try:
        empty = backup.describe()
        assert empty["count"] == 0 and empty["newest"] is None
        assert Path(empty["dir"]).name == "backups"
        backup.create("manual")
        filled = backup.describe()
        assert filled["count"] == 1
        assert filled["newest"]["mb"] >= 0
        assert set(filled["backup_dirs"]) == {"memory", "persona", "config", "extensions", "theater"}
    finally:
        undo()


def test_path_for_finds_only_real_backups():
    """下载路由靠它定位：真 id 给路径，不存在的给 None。"""
    data, undo = _env("下载")
    try:
        item = backup.create("manual")
        found = backup.path_for(item["id"])
        assert found is not None and found.name == f"{item['id']}.zip"
        assert backup.path_for("backup-20200101-000000-nope") is None
    finally:
        undo()


def test_path_for_rejects_traversal():
    """id 是用户能传的参数，不能让它拼出 data\\backups 之外的文件。"""
    data, undo = _env("下载越界")
    try:
        for bad in ("../secret", "..\\secret", "/etc/passwd", "backup-20260101-000000-../../x", "", None):
            assert backup.path_for(bad) is None, bad
    finally:
        undo()
