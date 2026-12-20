"""对话直接触发扩展日常后的统一收口（record_external_run）回归测试。

覆盖三件事：
1. 写战报、标记今日完成、卡片状态同步为 done；
2. 开启「跑完自动关脚本和游戏」时触发收尾，队列运行中或开关关闭时不触发；
3. 队列内部调用扩展日常时不会重复写第二条战报。
"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from services import game_lock, game_queue, game_reports
from tests.support import temp_dir


def _load_m7a():
    path = (
        Path(__file__).resolve().parents[2]
        / "data"
        / "extensions"
        / "m7a"
        / "m7a_tools.py"
    )
    spec = importlib.util.spec_from_file_location("m7a_external_run_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_manifest(folder: Path, gid: str, payload: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{gid}.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _setup_linked_queue(tmp: Path, *, fixed_now: datetime):
    cat_dir = tmp / "catalog"
    _write_manifest(
        cat_dir,
        "okww",
        {
            "id": "okww",
            "name": "鸣潮（OK-WW）",
            "aliases": ["鸣潮", "okww"],
            "gui_exe": "run.cmd",
            "cli_exe": "run.cmd",
            "cli_args": [],
            "requires_admin": False,
            "extension_adapter": "",
            "daily_tool": "okww_daily",
            "lock_game": "wuthering_waves",
        },
    )
    game_dir = tmp / "okww"
    game_dir.mkdir()
    (game_dir / "run.cmd").write_text("@echo off\n", encoding="utf-8")
    state_file = tmp / "games_state.json"
    reports_dir = tmp / "reports"
    ok, _, _ = game_queue.add_game(
        "okww",
        mode="link",
        path=str(game_dir),
        in_queue=True,
        state_file=state_file,
        catalog_dir=cat_dir,
    )
    assert ok
    cleanup_calls: list[tuple[str, bool]] = []

    def cleanup(manifest, entry, *, shutdown_emulator=False):
        cleanup_calls.append((manifest["id"], bool(shutdown_emulator)))
        return ["run.cmd"]

    mgr = game_queue.GameQueueManager(
        catalog_dir=cat_dir,
        state_file=state_file,
        reports_dir=reports_dir,
        cleanup_fn=cleanup,
        now_fn=lambda: fixed_now,
    )
    return cat_dir, state_file, reports_dir, cleanup_calls, mgr


def test_record_external_run_updates_status_report_and_cleanup():
    with temp_dir("game_external_run") as tmp:
        fixed_now = datetime(2026, 12, 20, 10, 0, 0)
        cat_dir, state_file, reports_dir, cleanup_calls, mgr = _setup_linked_queue(
            tmp, fixed_now=fixed_now
        )
        with (
            mock.patch.object(game_lock, "LOCK_FILE", tmp / "game-auto.lock"),
            mock.patch.object(game_queue, "CATALOG_DIR", cat_dir),
            mock.patch.object(game_queue, "STATE_FILE", state_file),
            mock.patch.object(game_reports, "REPORTS_DIR", reports_dir),
            mock.patch.object(game_queue, "QUEUE", mgr),
        ):
            # 扩展里的锁名 wuthering_waves 应归一到管家 game_id=okww
            game_queue.record_external_run(
                "wuthering_waves",
                ok=True,
                summary="鸣潮日常跑完了，用时 10.0 分钟。",
                started_at="2026-12-20 09:50:00",
                finished_at=fixed_now,
                duration_s=600.0,
                exit_code=0,
                tail_logs=["daily done"],
            )

            status = game_queue.QUEUE.status()
            assert status["done_today"] == 1
            assert status["total_in_queue"] == 1
            items = game_queue.QUEUE.manager_items()
            item = next(it for it in items if it["id"] == "okww")
            assert item["done_today"] is True
            assert item["status"] == "done", f"卡片状态应同步为 done：{item['status']}"

            reports = game_reports.list_reports(base_dir=reports_dir, now=fixed_now)
            assert len(reports) == 1
            report = reports[0]
            assert report["game_id"] == "okww"
            assert report["ok"] is True
            assert report["summary"].startswith("鸣潮日常跑完了")
            assert report["duration_s"] == 600.0
            assert report["tail_logs"] == ["daily done"]
            assert cleanup_calls == [("okww", False)]

            # 队列运行中：不触发收尾，避免抢正在跑的队列的清理
            with mgr._lock:
                mgr._running = True
            game_queue.record_external_run(
                "okww",
                ok=True,
                summary="第二条",
                finished_at=datetime(2026, 12, 20, 10, 5, 0),
            )
            assert cleanup_calls == [("okww", False)]
            with mgr._lock:
                mgr._running = False

            # 关闭「跑完自动关脚本和游戏」后也不触发收尾
            ok_saved, _ = game_queue.save_queue_order(
                [], auto_cleanup=False, state_file=state_file, catalog_dir=cat_dir
            )
            assert ok_saved
            game_queue.record_external_run(
                "okww",
                ok=True,
                summary="第三条",
                finished_at=datetime(2026, 12, 20, 10, 10, 0),
            )
            assert cleanup_calls == [("okww", False)]
            assert len(game_reports.list_reports(base_dir=reports_dir, now=fixed_now)) == 3


def test_queue_internal_extension_run_does_not_write_duplicate_report():
    with temp_dir("game_external_dup") as tmp:
        fixed_now = datetime(2026, 12, 20, 11, 0, 0)
        cat_dir = tmp / "catalog"
        _write_manifest(
            cat_dir,
            "m7a",
            {
                "id": "m7a",
                "name": "崩坏：星穹铁道（M7A）",
                "aliases": ["星铁", "m7a"],
                "extension_adapter": "m7a",
                "daily_tool": "m7a_daily",
                "lock_game": "starrail",
                "requires_admin": False,
            },
        )
        state_file = tmp / "games_state.json"
        reports_dir = tmp / "reports"
        state_file.write_text(
            json.dumps(
                {
                    "reset_hour": 5,
                    "auto_cleanup": True,
                    "games": {
                        "m7a": {
                            "id": "m7a",
                            "mode": "extension",
                            "path": "",
                            "version": "1",
                            "in_queue": True,
                            "order": 0,
                            "last_done_date": "",
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        def hidden_extension_side_effect(manifest):
            # 模拟扩展工具在队列内部也调用统一收口：不能写出第二条战报
            game_queue.record_external_run(
                manifest["id"], ok=True, summary="扩展内部重复回写", finished_at=fixed_now
            )
            return game_queue.RunResult(
                ok=True,
                exit_code=0,
                summary="日常跑完了，用时 1.0 分钟。",
                tail_logs=["ok"],
            )

        mgr = game_queue.GameQueueManager(
            catalog_dir=cat_dir,
            state_file=state_file,
            reports_dir=reports_dir,
            adapter_runner=hidden_extension_side_effect,
            cleanup_fn=lambda *a, **kw: [],
            now_fn=lambda: fixed_now,
        )
        with (
            mock.patch.object(game_lock, "LOCK_FILE", tmp / "game-auto.lock"),
            mock.patch.object(game_queue, "CATALOG_DIR", cat_dir),
            mock.patch.object(game_queue, "STATE_FILE", state_file),
            mock.patch.object(game_reports, "REPORTS_DIR", reports_dir),
            mock.patch.object(game_queue, "QUEUE", mgr),
        ):
            ok, _ = mgr.start(["m7a"], force=True, sync=True)
            assert ok is True
            reports = game_reports.list_reports(base_dir=reports_dir, now=fixed_now)
            state = game_queue.load_state(
                state_file=state_file, catalog_dir=cat_dir
            )

        assert len(reports) == 1, f"队列内部不应重复写两条战报：{reports}"
        assert reports[0]["summary"].startswith("日常跑完了")
        assert state["games"]["m7a"]["last_done_date"] == "2026-12-20"


def test_m7a_daily_records_external_run_only_outside_queue():
    module = _load_m7a()
    with temp_dir("game_external_m7a") as folder:
        (folder / "m7a.exe").write_bytes(b"MZ")

        def fake_run(cmd, **_kw):
            return SimpleNamespace(timed_out=False, returncode=0, tail=[])

        class _Ctx:
            def __init__(self, conf):
                self.config = dict(conf)
                self.bridge = None

        ctx = _Ctx({"m7a_dir": str(folder), "shot_after_run": False})
        common = (
            mock.patch.object(game_lock, "LOCK_FILE", folder / "game-auto.lock"),
            mock.patch.object(
                module,
                "_status_json",
                return_value={"first_run_completed": True, "game_path_exists": True},
            ),
            mock.patch.object(module, "_share_shot", return_value=""),
            mock.patch.object(module, "run_json_events", side_effect=fake_run),
            mock.patch.object(module, "claim", return_value=(True, "")),
            mock.patch.object(module, "set_pid"),
            mock.patch.object(module, "release"),
        )
        with (
            common[0],
            common[1],
            common[2],
            common[3],
            common[4],
            common[5],
            common[6],
            mock.patch.object(game_queue, "record_external_run") as rec,
        ):
            with game_lock.turn_scope("external-direct"):
                text = module.m7a_daily("", ctx=ctx)
        assert "星铁日常跑完了" in text
        rec.assert_called_once()
        called_id, = rec.call_args.args
        assert called_id == "m7a"
        assert rec.call_args.kwargs["ok"] is True
        assert rec.call_args.kwargs["exit_code"] == 0

        game_lock.reset_runs()
        with (
            common[0],
            common[1],
            common[2],
            common[3],
            common[4],
            common[5],
            common[6],
            mock.patch.object(game_queue, "record_external_run") as rec2,
        ):
            with game_queue.queue_internal_scope():
                with game_lock.turn_scope("external-internal"):
                    text2 = module.m7a_daily("", ctx=ctx)
        assert "星铁日常跑完了" in text2
        rec2.assert_not_called()


def test_env_prompt_work_prefers_queue_for_single_game_daily():
    from services import game_tools

    prompt = game_tools.ENV_PROMPT_WORK
    assert "game_queue_run" in prompt
    assert 'games="<game_id>"' in prompt
    assert "maa_daily" in prompt and "m7a_daily" in prompt
    assert "临时自定义单次参数" in prompt
