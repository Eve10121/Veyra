"""多游戏管家单元测试：声明式目录、05:00 刷新线、已完成跳过、失败隔离、互斥锁、7 天战报清理与路由。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime
from io import BytesIO
from pathlib import Path
from unittest import mock

APP_DIR = Path(__file__).resolve().parents[1]
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from server import routes_games
from server.http import Router
from services import bg_tasks, game_lock, game_queue, game_reports, game_tools, turn_guards


def _write_manifest(folder: Path, gid: str, name: str, cli_exe: str = "run.cmd") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": gid,
        "name": name,
        "aliases": [gid, name],
        "gui_exe": "gui.exe",
        "cli_exe": cli_exe,
        "cli_args": [],
        "requires_admin": False,
        "extension_adapter": "",
    }
    (folder / f"{gid}.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_catalog_loads_builtin_eight_manifests():
    items = game_queue.load_catalog()
    ids = {item["id"] for item in items}
    expected = {"maa", "m7a", "okww", "bettergi", "zzz-od", "m9a", "alas", "ok-gf2"}
    assert expected.issubset(ids)
    assert game_queue.resolve_game_id("鸣潮", items) == "okww"
    assert game_queue.resolve_game_id("星铁", items) == "m7a"
    assert game_queue.resolve_game_id("1999", items) == "m9a"
    assert game_queue.resolve_game_id("bettergi", items) == "bettergi"


def test_business_date_reset_boundary():
    before_reset = datetime(2026, 12, 6, 4, 59, 59)
    at_reset = datetime(2026, 12, 6, 5, 0, 0)
    assert game_queue.business_date(before_reset, reset_hour=5) == "2026-12-05"
    assert game_queue.business_date(at_reset, reset_hour=5) == "2026-12-06"
    assert game_queue.business_date(datetime(2026, 12, 6, 3, 30, 0), reset_hour=4) == "2026-12-05"


def test_add_and_remove_linked_game_never_deletes_user_files():
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        cat_dir = tmp_path / "catalog"
        state_file = tmp_path / "games_state.json"
        user_dir = tmp_path / "my_okww"
        user_dir.mkdir()
        marker = user_dir / "user_config.yaml"
        marker.write_text("keep: true\n", encoding="utf-8")
        _write_manifest(cat_dir, "okww", "鸣潮")

        ok, _, entry = game_queue.add_game(
            "okww", mode="link", path=str(user_dir), state_file=state_file, catalog_dir=cat_dir
        )
        assert ok and entry is not None
        assert entry["mode"] == "link"

        ok_rm, msg = game_queue.remove_game(
            "okww", delete_files=True, state_file=state_file, catalog_dir=cat_dir
        )
        assert ok_rm
        assert "未删除本地文件" in msg
        assert marker.is_file()


def test_queue_skips_done_today_and_isolates_failure():
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        with mock.patch.object(game_lock, "LOCK_FILE", tmp_path / "game-auto.lock"):
            cat_dir = tmp_path / "catalog"
            state_file = tmp_path / "games_state.json"
            reports_dir = tmp_path / "reports"
            _write_manifest(cat_dir, "g_done", "已完成游戏")
            _write_manifest(cat_dir, "g_fail", "失败游戏")
            _write_manifest(cat_dir, "g_ok", "成功游戏")

            for gid in ("g_done", "g_fail", "g_ok"):
                d = tmp_path / gid
                d.mkdir()
                (d / "run.cmd").write_text("@echo off\n", encoding="utf-8")
                ok, _, _ = game_queue.add_game(
                    gid,
                    mode="link",
                    path=str(d),
                    in_queue=True,
                    state_file=state_file,
                    catalog_dir=cat_dir,
                )
                assert ok

            fixed_now = datetime(2026, 12, 6, 10, 0, 0)
            game_queue.mark_done_today(
                "g_done", now=fixed_now, state_file=state_file, catalog_dir=cat_dir
            )

            executed: list[str] = []

            class FakeRunner(game_queue.GenericGameRunner):
                def run(self, manifest, install_dir, *, cancel_event, on_log=None, timeout_s=None):
                    gid = manifest["id"]
                    executed.append(gid)
                    if gid == "g_fail":
                        return game_queue.RunResult(
                            ok=False,
                            exit_code=1,
                            summary="脚本报错",
                            tail_logs=["err line"],
                            error="exit_code_1",
                        )
                    return game_queue.RunResult(
                        ok=True, exit_code=0, summary="全部完成", tail_logs=["ok line"]
                    )

            notices: list[tuple[str, str]] = []

            class FakeProactive:
                def trigger(self, text: str, source: str = "") -> bool:
                    notices.append((source, text))
                    return True

                def set_tray_notice(self, text: str, source: str = "") -> None:
                    notices.append(("tray", text))

            mgr = game_queue.GameQueueManager(
                catalog_dir=cat_dir,
                state_file=state_file,
                reports_dir=reports_dir,
                runner=FakeRunner(),
                now_fn=lambda: fixed_now,
            )
            ok, summary = mgr.start(proactive=FakeProactive(), sync=True)
            assert ok
            assert executed == ["g_fail", "g_ok"]
            assert "成功 1，失败 1" in summary

            state = game_queue.load_state(state_file=state_file, catalog_dir=cat_dir)
            assert state["games"]["g_ok"]["last_done_date"] == "2026-12-06"
            assert state["games"]["g_fail"]["last_done_date"] == ""

            reps = game_reports.list_reports(now=fixed_now, base_dir=reports_dir)
            assert len(reps) == 2
            assert {r["game_id"] for r in reps} == {"g_fail", "g_ok"}
            assert notices and notices[0][0] == "游戏日常"

            executed.clear()
            ok2, _ = mgr.start(sync=True)
            assert ok2
            assert executed == ["g_fail"]


@contextmanager
def _background_queue():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        cat = tmp / "catalog"
        state = tmp / "games_state.json"
        for gid, name in (("g1", "游戏甲"), ("g2", "游戏乙")):
            _write_manifest(cat, gid, name)
            folder = tmp / gid
            folder.mkdir()
            ok, _, _ = game_queue.add_game(
                gid, mode="link", path=str(folder), in_queue=True, state_file=state, catalog_dir=cat
            )
            assert ok

        entered = threading.Event()
        release = threading.Event()
        events = []
        bridge = mock.Mock()
        bridge.emit.side_effect = events.append

        def run(manifest, install_dir, *, cancel_event, on_log):
            entered.set()
            release.wait(5)
            stopped = cancel_event.is_set()
            return game_queue.RunResult(not stopped, 1 if stopped else 0, "停止" if stopped else "完成", [])

        mgr = game_queue.GameQueueManager(
            catalog_dir=cat, state_file=state, reports_dir=tmp / "reports",
            runner=mock.Mock(run=run), cleanup_fn=lambda *a, **kw: [],
        )
        mgr.set_default_proactive(bridge.runner, bridge=bridge)
        with (
            mock.patch.object(game_queue, "QUEUE", mgr),
            mock.patch.object(game_lock, "LOCK_FILE", tmp / "game-auto.lock"),
            mock.patch.object(game_queue, "_collect_game_screenshot", return_value=b"shot"),
        ):
            try:
                yield mgr, bridge, events, entered
            finally:
                release.set()
                if mgr._worker is not None:
                    mgr._worker.join(5)
                    assert not mgr._worker.is_alive()


def test_game_queue_run_publishes_progress_without_duplicate_reports():
    with _background_queue() as (mgr, bridge, events, entered):
        work = next(rt for rt in game_tools.active_runtimes() if rt.name == "game_queue_work")
        tool = next(t for t in work.tools if t.name == "game_queue_run")
        assert "已开始" in tool.handler(games="g1,g2")
        assert entered.wait(3)
        task = events[0]["task"]
        assert task["kind"] == "game_queue" and task["title"] == "日常队列（游戏甲 / 游戏乙）"
        active = next(t for t in bg_tasks.list_active() if t["task_id"] == task["task_id"])
        assert active["stage"] == "正在执行 1/2：游戏甲"

    assert all(ev["type"] == "bg_task" and ev["task"]["task_id"] == task["task_id"] for ev in events)
    assert [ev["action"] for ev in events] == ["start", "update", "update", "finished"]
    assert events[2]["task"]["stage"] == "正在执行 2/2：游戏乙"
    assert events[-1]["ok"] and "成功 2" in events[-1]["summary"]
    assert not mgr.is_running() and bg_tasks.get(task["task_id"])["status"] == "done"
    assert bridge.runner.trigger.call_count == 2
    assert all(call.kwargs["post_images"] == [b"shot"] for call in bridge.runner.trigger.call_args_list)
    bridge.proactive.assert_not_called()


def test_single_game_bg_task_stop_cancels_queue_once():
    with _background_queue() as (mgr, bridge, events, entered):
        runner = mock.Mock()
        with mock.patch.object(mgr, "stop", wraps=mgr.stop) as stop:
            assert game_queue.QUEUE.run_single("g1", proactive=runner)[0]
            assert entered.wait(3)
            task = events[0]["task"]
            assert task["game"] == "g1" and events[1]["task"]["stage"] == "正在执行 1/1：游戏甲"
            ok, message = bg_tasks.stop(task["task_id"])
            assert ok and "停止队列" in message
            stop.assert_called_once_with()
            assert all(t["task_id"] != task["task_id"] for t in bg_tasks.list_active())

    assert not mgr.is_running() and "手动停止" in mgr._last_summary
    assert [ev["action"] for ev in events] == ["start", "update", "stopped"]
    assert bg_tasks.is_stopped(task["task_id"])
    runner.trigger.assert_called_once()
    bridge.proactive.assert_not_called()


def test_game_manager_stop_ends_bg_task_without_starting_next_game():
    with _background_queue() as (mgr, bridge, events, entered):
        assert mgr.start(proactive=bridge.runner)[0]
        assert entered.wait(3)
        assert mgr.stop()[0]

    assert [ev["action"] for ev in events] == ["start", "update", "stopped"]
    assert events[-1]["task"]["status"] == "stopped"
    assert "手动停止" in events[-1]["summary"]
    bridge.runner.trigger.assert_called_once()
    bridge.proactive.assert_not_called()


def test_game_queue_worker_start_failure_closes_bg_task():
    with _background_queue() as (mgr, bridge, events, _):
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("无法启动线程")):
            ok, message = mgr.start()
        assert not ok and not mgr.is_running()
        assert [ev["action"] for ev in events] == ["start", "finished"]
        assert events[-1]["task"]["status"] == "failed"
        assert events[-1]["summary"] == message and not events[-1]["ok"]
        bridge.proactive.assert_not_called()


def test_queue_respects_game_lock_exclusion():
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        lock_file = tmp_path / "game-auto.lock"
        with mock.patch.object(game_lock, "LOCK_FILE", lock_file):
            cat_dir = tmp_path / "catalog"
            state_file = tmp_path / "games_state.json"
            _write_manifest(cat_dir, "okww", "鸣潮")
            d = tmp_path / "okww"
            d.mkdir()
            game_queue.add_game(
                "okww", mode="link", path=str(d), state_file=state_file, catalog_dir=cat_dir
            )

            claimed, _ = game_lock.claim("arknights", "maa_daily")
            assert claimed
            game_lock.set_pid("arknights", os.getpid())
            try:
                mgr = game_queue.GameQueueManager(catalog_dir=cat_dir, state_file=state_file)
                ok, msg = mgr.start(sync=True)
                assert not ok
                assert "arknights" in msg
            finally:
                game_lock.release("arknights")


def test_reports_prune_older_than_7_days():
    with tempfile.TemporaryDirectory() as td:
        base = Path(td) / "reports"
        old_dir = base / "2026-11-20"
        keep_dir = base / "2026-12-02"
        old_dir.mkdir(parents=True)
        keep_dir.mkdir(parents=True)
        (old_dir / "okww-010000-000.json").write_text("{}", encoding="utf-8")
        (keep_dir / "okww-010000-000.json").write_text("{}", encoding="utf-8")

        now = datetime(2026, 12, 6, 12, 0, 0)
        long_logs = [f"line {i}" for i in range(120)]
        saved = game_reports.save_report(
            {
                "game_id": "okww",
                "name": "鸣潮",
                "ok": True,
                "summary": "完成",
                "tail_logs": long_logs,
            },
            now=now,
            base_dir=base,
        )
        assert saved.is_file()
        assert not old_dir.exists()
        assert keep_dir.exists()

        data = json.loads(saved.read_text(encoding="utf-8"))
        assert len(data["tail_logs"]) == game_reports.MAX_TAIL_LINES
        assert data["tail_logs"][-1] == "line 119"


def test_game_tools_split_and_turn_guard():
    runtimes = game_tools.active_runtimes()
    by_name = {rt.name: rt for rt in runtimes}
    assert by_name["game_queue_read"].chat_safe is True
    assert [t.name for t in by_name["game_queue_read"].tools] == ["game_queue_status"]
    assert by_name["game_queue_work"].chat_safe is False
    assert {t.name for t in by_name["game_queue_work"].tools} == {
        "game_queue_run",
        "game_queue_stop",
    }

    assert turn_guards.looks_like_game_daily("跑一下日常队列") is False
    assert turn_guards.looks_like_game_daily("帮我把全部日常清一下") is False
    assert turn_guards.looks_like_game_daily("帮我挂一下方舟日常") is True


def test_routes_games_http_endpoints():
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        cat_dir = tmp_path / "catalog"
        state_file = tmp_path / "games_state.json"
        reports_dir = tmp_path / "reports"
        _write_manifest(cat_dir, "okww", "鸣潮")
        user_dir = tmp_path / "okww_dir"
        user_dir.mkdir()

        fake_queue = game_queue.GameQueueManager(
            catalog_dir=cat_dir, state_file=state_file, reports_dir=reports_dir
        )
        with (
            mock.patch.object(game_queue, "CATALOG_DIR", cat_dir),
            mock.patch.object(game_queue, "STATE_FILE", state_file),
            mock.patch.object(game_reports, "REPORTS_DIR", reports_dir),
            mock.patch.object(game_queue, "QUEUE", fake_queue),
        ):
            router = Router()
            routes_games.register(router)

            class FakeHandler:
                def __init__(self, method: str, path: str, body: dict | None = None):
                    self.command = method
                    self.path = path
                    raw = json.dumps(body or {}).encode("utf-8") if body is not None else b""
                    self.headers = {"Content-Length": str(len(raw))}
                    self.rfile = BytesIO(raw)
                    self.wfile = BytesIO()
                    self.status = 0

                def send_response(self, status: int) -> None:
                    self.status = status

                def send_header(self, _k: str, _v: str) -> None:
                    pass

                def end_headers(self) -> None:
                    pass

                def send_error(self, code: int, _msg: str = "") -> None:
                    self.status = code

                def json(self) -> dict:
                    return json.loads(self.wfile.getvalue().decode("utf-8"))

            h_cat = FakeHandler("GET", "/api/games/catalog")
            router.dispatch(h_cat, "GET")
            assert h_cat.status == 200
            assert h_cat.json()["items"][0]["id"] == "okww"

            h_add = FakeHandler(
                "POST", "/api/games/add", {"id": "okww", "mode": "link", "path": str(user_dir)}
            )
            router.dispatch(h_add, "POST")
            assert h_add.status == 200
            assert h_add.json()["ok"] is True

            h_del = FakeHandler("DELETE", "/api/games/okww")
            router.dispatch(h_del, "DELETE")
            assert h_del.status == 200
            assert h_del.json()["ok"] is True
            assert user_dir.is_dir()


def test_installer_zip_slip_blocked():
    import zipfile
    from services import game_installer

    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        bad_zip = tmp_path / "evil.zip"
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("../escape.txt", "pwned")

        dest = tmp_path / "target"
        raised = False
        try:
            game_installer.safe_extract_zip(bad_zip, dest)
        except RuntimeError as exc:
            raised = "Zip-Slip" in str(exc)
        assert raised
        assert not (tmp_path / "escape.txt").exists()


def test_installer_extract_strip_top_dir_and_preserve_config():
    import zipfile
    from services import game_installer

    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        target = tmp_path / "installed" / "okww"
        (target / "config").mkdir(parents=True)
        (target / "config" / "user.yaml").write_text("my_custom: 1\n", encoding="utf-8")
        (target / "ok-ww.exe").write_text("old-binary", encoding="utf-8")

        pkg = tmp_path / "okww-v2.zip"
        with zipfile.ZipFile(pkg, "w") as zf:
            zf.writestr("okww-v2/ok-ww.exe", "new-binary")
            zf.writestr("okww-v2/config/user.yaml", "default: 0\n")

        game_installer.extract_archive_to_target(pkg, target, strip_top_dir=True)
        assert (target / "ok-ww.exe").read_text(encoding="utf-8") == "new-binary"
        assert (target / "config" / "user.yaml").read_text(encoding="utf-8") == "my_custom: 1\n"


def test_installer_github_asset_pattern_and_version_compare():
    from services import game_installer

    assets = [
        {"name": "ok-ww-linux.tar.gz", "browser_download_url": "https://example/linux", "size": 10},
        {"name": "ok-ww-win32-China-v2.1.0.7z", "browser_download_url": "https://example/7z", "size": 20},
    ]
    picked = game_installer.match_github_asset(assets, "ok-ww-win32-China-*.7z|*.zip")
    assert picked is not None and picked["name"] == "ok-ww-win32-China-v2.1.0.7z"

    assert game_installer.is_newer_version("v1.2.3", "v1.2.10") is True
    assert game_installer.is_newer_version("1.2.3", "v1.2.3") is False
    assert game_installer.is_newer_version("v2.0.0", "v1.9.9") is False


def test_installer_mirrorchyan_cdk_secret_and_check_updates():
    import config_overlay
    from services import game_installer
    from tests.support import default_settings

    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        data_dir = tmp_path / "data"
        info = game_installer.set_mirrorchyan_cdk("MC-SECRET-12345678", data_dir=data_dir)
        assert info["configured"] is True
        assert "1234" not in info["masked"] or "****" in info["masked"]
        assert (data_dir / "config" / "secret.json").is_file()

        # 确保 secret.json 带 mirrorchyan_cdk 时，config_overlay.apply 不会对 Settings 抛 TypeError
        applied = config_overlay.apply(default_settings(), {}, config_overlay.load_secret(data_dir))
        assert applied is not None

        cat_dir = tmp_path / "catalog"
        state_file = tmp_path / "games_state.json"
        cat_dir.mkdir(parents=True)
        (cat_dir / "okww.json").write_text(
            json.dumps(
                {
                    "id": "okww",
                    "name": "鸣潮",
                    "sources": [{"type": "github_release", "repo": "ok/ww", "asset_pattern": "*.zip"}],
                    "cli_exe": "ok-ww.cmd",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        ok, _, _ = game_queue.add_game(
            "okww", mode="managed", version="v1.0.0", state_file=state_file, catalog_dir=cat_dir
        )
        assert ok

        with mock.patch.object(
            game_installer,
            "resolve_download",
            return_value={
                "source": "github_release",
                "version": "v1.1.0",
                "name": "okww.zip",
                "url": "https://example/okww.zip",
                "size": 100,
                "strip_top_dir": True,
            },
        ):
            res = game_installer.check_updates(
                state_file=state_file, catalog_dir=cat_dir, data_dir=data_dir
            )
            assert res["okww"]["has_update"] is True
            assert res["okww"]["latest_version"] == "v1.1.0"


def test_catalog_contains_expanded_fifteen_games():
    items = game_queue.load_catalog()
    ids = {item["id"] for item in items}
    expected = {
        "maa",
        "m7a",
        "okww",
        "bettergi",
        "zzz-od",
        "m9a",
        "alas",
        "ok-gf2",
        "mpa",
        "maaend",
        "maayys",
        "maalysk",
        "nkas",
        "src",
        "maagf2",
    }
    assert expected.issubset(ids)
    assert game_queue.resolve_game_id("战双", items) == "mpa"
    assert game_queue.resolve_game_id("终末地", items) == "maaend"
    assert game_queue.resolve_game_id("阴阳师", items) == "maayys"
    assert game_queue.resolve_game_id("恋与深空", items) == "maalysk"
    assert game_queue.resolve_game_id("nikke", items) == "nkas"


def test_custom_script_add_run_and_remove_preserves_files():
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        with mock.patch.object(game_lock, "LOCK_FILE", tmp_path / "game-auto.lock"):
            cat_dir = tmp_path / "catalog"
            cat_dir.mkdir()
            state_file = tmp_path / "games_state.json"
            reports_dir = tmp_path / "reports"
            script_dir = tmp_path / "my_baas"
            script_dir.mkdir()
            cli = script_dir / "baas.cmd"
            cli.write_text("@echo off\n", encoding="utf-8")

            ok, _, entry = game_queue.add_custom_game(
                "蔚蓝档案（BAAS）",
                path=str(script_dir),
                cli_exe="baas.cmd",
                cli_args="--daily --silent",
                gui_exe="baas.cmd",
                state_file=state_file,
                catalog_dir=cat_dir,
            )
            assert ok and entry is not None
            gid = entry["id"]
            assert entry["mode"] == "custom"
            assert entry["cli_args"] == ["--daily", "--silent"]

            executed: list[tuple[str, list[str]]] = []

            class FakeRunner(game_queue.GenericGameRunner):
                def run(self, manifest, install_dir, *, cancel_event, on_log=None, timeout_s=None):
                    executed.append((manifest["id"], list(manifest["cli_args"])))
                    return game_queue.RunResult(ok=True, exit_code=0, summary="自定义脚本完成", tail_logs=[])

            mgr = game_queue.GameQueueManager(
                catalog_dir=cat_dir,
                state_file=state_file,
                reports_dir=reports_dir,
                runner=FakeRunner(),
            )
            items = mgr.manager_items()
            assert any(it["id"] == gid and it["mode"] == "custom" and it["installed"] for it in items)

            ok_run, _ = mgr.start(["蔚蓝档案（BAAS）"], sync=True)
            assert ok_run
            assert executed == [(gid, ["--daily", "--silent"])]

            ok_rm, msg = game_queue.remove_game(
                gid, delete_files=True, state_file=state_file, catalog_dir=cat_dir
            )
            assert ok_rm
            assert "未删除本地文件" in msg
            assert cli.is_file()


def test_infer_adapter_ok_rejects_errors_and_accepts_real_success():
    bad_samples = [
        "缺少 DEEPSEEK_API_KEY，请在 .env 里配置",
        "模拟器没起来：开机超时",
        "星铁日常被你在「游戏」面板里关掉了；要跑先打开「允许跑星铁日常」。",
        "三月七小助手还没完成首次确认：打开 March7th Launcher.exe 读一下免责声明再说。",
        "它自己已经有一轮在跑了（运行编号 1），等它结束或先说「停」。",
        "跑了一半就停了，用时 3.2 分钟。已加上：开始唤醒；最后状态：未知。",
        "某些未预料的提示文案，没有明确完成信号",
    ]
    for sample in bad_samples:
        assert game_queue._infer_adapter_ok(sample) is False, f"不应判为成功：{sample}"

    good_samples = [
        "日常跑完了，用时 4.5 分钟。执行的步骤：开始唤醒、刷理智、基建换班，刷了 6 场。要更细的日志我可以去 core 目录翻。",
        "星铁日常跑完了，用时 3.2 分钟（退出码 0）。任务：每日实训。",
    ]
    for sample in good_samples:
        assert game_queue._infer_adapter_ok(sample) is True, f"应判为成功：{sample}"

    # 端到端验证：扩展返回拦截/报错文案时，队列绝不能将其标记为今日已完成
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        with mock.patch.object(game_lock, "LOCK_FILE", tmp_path / "game-auto.lock"):
            cat_dir = tmp_path / "catalog"
            cat_dir.mkdir()
            (cat_dir / "m7a.json").write_text(
                json.dumps(
                    {
                        "id": "m7a",
                        "name": "崩坏：星穹铁道（M7A）",
                        "extension_adapter": "m7a",
                        "daily_tool": "m7a_daily",
                        "lock_game": "starrail",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            state_file = tmp_path / "games_state.json"
            reports_dir = tmp_path / "reports"
            state_file.write_text(
                json.dumps(
                    {
                        "reset_hour": 5,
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

            fixed_now = datetime(2026, 12, 7, 11, 0, 0)
            for sample in bad_samples[:5]:
                def _fake_adapter(_manifest, msg=sample):
                    ok = game_queue._infer_adapter_ok(msg)
                    return game_queue.RunResult(
                        ok=ok,
                        exit_code=0 if ok else 1,
                        summary=msg,
                        tail_logs=[msg],
                        error="" if ok else msg,
                    )

                mgr = game_queue.GameQueueManager(
                    catalog_dir=cat_dir,
                    state_file=state_file,
                    reports_dir=reports_dir,
                    adapter_runner=_fake_adapter,
                    now_fn=lambda: fixed_now,
                )
                ok_start, _ = mgr.start(["m7a"], force=True, sync=True)
                assert ok_start
                st = game_queue.load_state(state_file=state_file, catalog_dir=cat_dir)
                assert st["games"]["m7a"]["last_done_date"] == "", f"不应标记已完成：{sample}"


def test_scan_local_games_detects_and_binds_without_false_positives():
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        state_file = tmp_path / "games_state.json"
        managed_dir = tmp_path / "managed"

        # 模拟用户本机已装好的 ok-gf2 与 M9A，以及一个空的 BetterGI 干扰目录
        okgf2_dir = tmp_path / "Games" / "ok-gf2-win32"
        okgf2_dir.mkdir(parents=True)
        (okgf2_dir / "ok-gf2.exe").write_text("exe", encoding="utf-8")

        m9a_dir = tmp_path / "M9A-v4.15"
        m9a_dir.mkdir(parents=True)
        (m9a_dir / "MFAAvalonia.exe").write_text("exe", encoding="utf-8")

        empty_bgi = tmp_path / "BetterGI"
        empty_bgi.mkdir(parents=True)

        res = game_queue.scan_local_games(
            auto_bind=True,
            search_roots=[tmp_path],
            state_file=state_file,
            managed_dir=managed_dir,
        )
        added_ids = {item["id"] for item in res["added"]}
        assert "ok-gf2" in added_ids
        assert "m9a" in added_ids
        # M9A 目录不应被误认成其它共用 MFAAvalonia.exe 的游戏，空目录也不应入队
        assert "mpa" not in added_ids
        assert "maaend" not in added_ids
        assert "bettergi" not in added_ids

        state = game_queue.load_state(state_file=state_file)
        assert state["auto_scanned"] is True
        assert state["games"]["ok-gf2"]["mode"] == "link"
        assert state["games"]["ok-gf2"]["in_queue"] is True
        assert Path(state["games"]["ok-gf2"]["path"]) == okgf2_dir.resolve()

        # 二次扫描不应重复添加已绑定的游戏
        res2 = game_queue.scan_local_games(
            auto_bind=True,
            search_roots=[tmp_path],
            state_file=state_file,
            managed_dir=managed_dir,
        )
        assert res2["added"] == []


def test_catalog_emulator_declarations_match_expected_games():
    cat = game_queue.catalog_map()
    for gid in ("m9a", "maaend", "maagf2", "maalysk", "maayys", "mpa"):
        assert cat[gid]["emulator"] == "mumu", f"{gid} 应声明 emulator=mumu"
    for gid in ("alas", "nkas", "src", "bettergi", "okww", "ok-gf2", "zzz-od", "m7a"):
        assert cat[gid]["emulator"] == "", f"{gid} 不应声明 emulator"


def _write_test_script(folder: Path, stem: str, win_body: str, sh_body: str) -> str:
    if os.name == "nt":
        name = f"{stem}.cmd"
        (folder / name).write_text(win_body, encoding="utf-8")
        return name
    name = f"{stem}.sh"
    script = folder / name
    script.write_text(sh_body, encoding="utf-8")
    script.chmod(0o755)
    return name


def test_generic_runner_calls_emulator_boot_and_skips_for_pc_games():
    import threading
    from unittest import mock

    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        script_name = _write_test_script(
            tmp_path,
            "run",
            "@echo off\necho done\n",
            "#!/bin/sh\necho done\n",
        )

        runner = game_queue.GenericGameRunner()
        lock_file = tmp_path / "game-auto.lock"

        with mock.patch.object(game_lock, "LOCK_FILE", lock_file):
            # 1) 带 emulator=mumu 的游戏：先调 emulator_boot.ensure，放行后正常执行子进程
            boot_calls: list[tuple] = []

            def fake_ensure_ok(ext_name, *args, **kwargs):
                boot_calls.append((ext_name, kwargs.get("emulator")))
                return ""

            mumu_manifest = {
                "id": "m9a",
                "name": "M9A",
                "cli_exe": script_name,
                "cli_args": [],
                "emulator": "mumu",
                "lock_game": "test-m9a-ok",
            }
            with mock.patch.object(game_queue.emulator_boot, "ensure", side_effect=fake_ensure_ok):
                res_ok = runner.run(mumu_manifest, tmp_path, cancel_event=threading.Event(), timeout_s=10)
            assert boot_calls == [("m9a", "mumu")]
            assert res_ok.ok is True

            # 2) emulator_boot 返回错误时直接失败，不启动子进程（新一轮回合允许再次尝试）
            with (
                mock.patch.object(game_queue.emulator_boot, "ensure", return_value="模拟器没起来：测试失败"),
                mock.patch.object(game_queue.subprocess, "Popen") as mock_popen,
                game_lock.turn_scope("emu-boot-fail"),
            ):
                res_fail = runner.run(mumu_manifest, tmp_path, cancel_event=threading.Event(), timeout_s=10)
            assert res_fail.ok is False
            assert res_fail.error == "emulator_boot_failed"
            assert "模拟器没起来" in res_fail.summary
            mock_popen.assert_not_called()

            # 3) PC 端游（无 emulator 字段）：绝不调用 emulator_boot.ensure
            pc_manifest = {
                "id": "bettergi",
                "name": "BetterGI",
                "cli_exe": script_name,
                "cli_args": [],
                "emulator": "",
                "lock_game": "test-bgi-pc",
            }
            with mock.patch.object(game_queue.emulator_boot, "ensure") as mock_ensure:
                res_pc = runner.run(pc_manifest, tmp_path, cancel_event=threading.Event(), timeout_s=10)
            mock_ensure.assert_not_called()
            assert res_pc.ok is True


def test_okww_okgf2_cli_and_gui_exe_fallback():
    import threading

    cat = game_queue.catalog_map()
    assert cat["okww"]["cli_exe"] == "data/apps/ok-ww/python/python.exe"
    assert cat["okww"]["cli_cwd"] == "data/apps/ok-ww/working"
    assert cat["okww"]["cli_args"] == ["-m", "ok.cli", "run_task", "DailyTask", "-e"]
    assert cat["okww"]["extension_adapter"] == "okww"
    assert cat["ok-gf2"]["cli_exe"] == "data/apps/ok-gf2/python/python.exe"
    assert cat["ok-gf2"]["cli_cwd"] == "data/apps/ok-gf2/working"
    assert cat["ok-gf2"]["cli_args"] == ["main.py", "-t", "1", "-e"]

    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        lock_file = tmp_path / "game-auto.lock"
        with mock.patch.object(game_lock, "LOCK_FILE", lock_file):
            # 1) cli_cwd 生效测试
            sub = tmp_path / "work"
            sub.mkdir()
            (sub / "marker.txt").write_text("ok", encoding="utf-8")
            cli_name = _write_test_script(
                tmp_path,
                "run_cwd",
                "@echo off\nif exist marker.txt echo cwd_ok\n",
                "#!/bin/sh\nif [ -f marker.txt ]; then echo cwd_ok; fi\n",
            )
            res_cwd = game_queue.GenericGameRunner().run(
                {
                    "id": "demo-cwd",
                    "name": "DemoCwd",
                    "cli_exe": cli_name,
                    "cli_cwd": "work",
                    "cli_args": [],
                    "emulator": "",
                    "lock_game": "test-demo-cwd",
                },
                tmp_path,
                cancel_event=threading.Event(),
                timeout_s=10,
            )
            assert res_cwd.ok is True
            assert any("cwd_ok" in line for line in res_cwd.tail_logs)

            # 2) cli_exe 缺失时回退 gui_exe
            gui_name = _write_test_script(
                tmp_path,
                "fallback",
                "@echo off\necho fallback ok\n",
                "#!/bin/sh\necho fallback ok\n",
            )
            manifest = {
                "id": "demo-fb",
                "name": "Demo",
                "cli_exe": "missing.cmd",
                "gui_exe": gui_name,
                "cli_args": ["main.py", "-t", "1"],
                "emulator": "",
                "lock_game": "test-demo-fb",
            }
            res = game_queue.GenericGameRunner().run(
                manifest, tmp_path, cancel_event=threading.Event(), timeout_s=10
            )
            assert res.ok is True
            assert any("fallback ok" in line for line in res.tail_logs)


def test_queue_completion_attaches_game_screenshot_via_default_proactive():
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        cat_dir = tmp_path / "catalog"
        state_file = tmp_path / "games_state.json"
        reports_dir = tmp_path / "reports"
        game_dir = tmp_path / "okww"
        shots_dir = game_dir / "work" / "screenshots"
        shots_dir.mkdir(parents=True)
        _write_manifest(cat_dir, "okww", "鸣潮")
        # 写入带 cli_cwd 的清单
        mf = json.loads((cat_dir / "okww.json").read_text(encoding="utf-8"))
        mf["cli_cwd"] = "work"
        (cat_dir / "okww.json").write_text(json.dumps(mf, ensure_ascii=False), encoding="utf-8")

        game_queue.add_game("okww", mode="link", path=str(game_dir), state_file=state_file, catalog_dir=cat_dir)

        fake_png = b"\x89PNG\r\n\x1a\nfake-game-shot"

        class ShotRunner(game_queue.GenericGameRunner):
            def run(self, manifest, install_dir, *, cancel_event, on_log=None, timeout_s=None):
                (shots_dir / "daily_done.png").write_bytes(fake_png)
                return game_queue.RunResult(ok=True, exit_code=0, summary="执行成功", tail_logs=["ok"])

        received: list[tuple[str, str, list[bytes] | None]] = []
        events: list[tuple[str, str]] = []

        class FakeProactive:
            def emit_event(self, text, source="扩展"):
                events.append((source, text))

            def trigger(self, text, source="扩展", *, post_images=None):
                received.append((text, source, post_images))
                return True

            def set_tray_notice(self, text, source=""):
                pass

        mgr = game_queue.GameQueueManager(
            catalog_dir=cat_dir,
            state_file=state_file,
            reports_dir=reports_dir,
            runner=ShotRunner(),
        )
        mgr.set_default_proactive(FakeProactive())
        ok, _ = mgr.start(["okww"], force=True, sync=True)
        assert ok is True
        assert len(events) == 1
        assert events[0][0] == "okww"
        assert "开始跑" in events[0][1]
        assert len(received) == 1
        assert received[0][1] == "游戏日常"
        assert "用时" in received[0][0]
        assert received[0][2] == [fake_png]


def test_pick_meaningful_line_extracts_error_and_skips_separators():
    err = game_queue._pick_meaningful_line(
        [
            "starting task",
            "RuntimeError: ADB connection refused",
            "========================",
            "   ",
        ],
        ok=False,
    )
    assert "ADB connection refused" in err

    ok_line = game_queue._pick_meaningful_line(
        ["step 1", "All daily tasks done", "--------"],
        ok=True,
    )
    assert ok_line == "All daily tasks done"


def test_installer_download_candidates_mirror_order():
    from services import game_installer

    gh_url = "https://github.com/org/repo/releases/download/v1.0/pkg.zip"
    with_proxy = game_installer._build_download_candidates(gh_url, has_proxy=True)
    assert with_proxy[0][1] == gh_url
    assert len(with_proxy) == 1 + len(game_installer.GITHUB_MIRRORS)

    no_proxy = game_installer._build_download_candidates(gh_url, has_proxy=False)
    assert no_proxy[-1][1] == gh_url
    assert no_proxy[0][1].endswith(gh_url) and no_proxy[0][1] != gh_url

    mc_url = "https://cdn.mirrorchyan.com/pkg.zip"
    assert game_installer._build_download_candidates(mc_url, has_proxy=False) == [("直连", mc_url)]


def test_installer_multipart_range_download_and_extract_progress():
    import hashlib
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    import zipfile
    from services import game_installer

    payload = (b"VeyraChunkTest-0123456789ABCDEF" * 160_000)  # ~5 MB
    expected_sha = hashlib.sha256(payload).hexdigest()

    class RangeHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            rng = self.headers.get("Range")
            if rng and rng.startswith("bytes="):
                start_s, end_s = rng[6:].split("-", 1)
                start = int(start_s)
                end = int(end_s) if end_s else len(payload) - 1
                chunk = payload[start : end + 1]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, _fmt, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            dest = tmp_path / "pkg.bin"
            game_installer._cancel_event.clear()
            game_installer._download_file(f"http://127.0.0.1:{port}/pkg.bin", dest, len(payload))
            assert dest.is_file()
            assert dest.stat().st_size == len(payload)
            assert hashlib.sha256(dest.read_bytes()).hexdigest() == expected_sha
            st = game_installer.status()
            assert st["percent"] == 100
            assert "MB" in st["message"]

            # 验证同盘快速解压与进度回调
            pkg = tmp_path / "fast.zip"
            with zipfile.ZipFile(pkg, "w") as zf:
                for i in range(60):
                    zf.writestr(f"top/sub/file_{i}.txt", f"data-{i}")
            seen_progress: list[tuple[int, int]] = []
            target = tmp_path / "installed" / "demo"
            game_installer.extract_archive_to_target(
                pkg,
                target,
                strip_top_dir=True,
                on_progress=lambda d, tot: seen_progress.append((d, tot)),
            )
            assert (target / "sub" / "file_59.txt").read_text(encoding="utf-8") == "data-59"
            assert seen_progress and seen_progress[-1] == (60, 60)
    finally:
        server.shutdown()
        server.server_close()


def test_prepare_child_env_isolates_temp_inside_game_dir():
    with tempfile.TemporaryDirectory() as td:
        game_dir = Path(td) / "zzz-od"
        game_dir.mkdir()
        env = game_queue._prepare_child_env(game_dir, game_dir / "OneDragon-Launcher.exe")
        expected_tmp = str(game_dir / ".veyra_tmp")
        assert (game_dir / ".veyra_tmp").is_dir()
        assert env["TEMP"] == expected_tmp
        assert env["TMP"] == expected_tmp

        with mock.patch.dict(os.environ, {"PYTHONPATH": "C:\\fake"}):
            py_env = game_queue._prepare_child_env(game_dir, game_dir / "python.exe")
            assert "PYTHONPATH" not in py_env
            assert py_env["TEMP"] == expected_tmp
            assert py_env["PYTHONNOUSERSITE"] == "1"


def test_needs_setup_blocks_run_and_diagnoses_common_errors():
    import threading

    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        cat_dir = tmp_path / "catalog"
        state_file = tmp_path / "games_state.json"
        game_dir = tmp_path / "zzz-od"
        game_dir.mkdir()
        (game_dir / "OneDragon-Launcher.exe").write_text("fake", encoding="utf-8")
        (game_dir / "OneDragon-Installer.exe").write_text("fake", encoding="utf-8")

        cat_dir.mkdir(parents=True)
        manifest = {
            "id": "zzz-od",
            "name": "绝区零（一条龙）",
            "cli_exe": "OneDragon-Launcher.exe",
            "gui_exe": "OneDragon-Launcher.exe",
            "setup_exe": "OneDragon-Installer.exe",
            "setup_ready_check": ".venv",
            "setup_hint": "请先初始化环境",
        }
        (cat_dir / "zzz-od.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

        ok, _, _ = game_queue.add_game(
            "zzz-od", mode="link", path=str(game_dir), state_file=state_file, catalog_dir=cat_dir
        )
        assert ok

        assert game_queue.needs_setup(manifest, game_dir) is True

        # 未初始化时直接跑日常会被清晰拦截
        res = game_queue.GenericGameRunner().run(manifest, game_dir, cancel_event=threading.Event())
        assert res.ok is False
        assert res.error == "needs_setup"
        assert "初始化环境" in res.summary

        # 面板条目应显示待初始化状态
        mgr = game_queue.GameQueueManager(catalog_dir=cat_dir, state_file=state_file)
        items = mgr.manager_items()
        zzz_item = next(it for it in items if it["id"] == "zzz-od")
        assert zzz_item["status"] == "needs_setup"
        assert zzz_item["needs_setup"] is True
        assert zzz_item["has_setup"] is True

        # launch_setup 应以独立 TEMP 拉起安装器
        with mock.patch.object(game_queue.subprocess, "Popen") as mock_popen:
            ok_s, msg_s = game_queue.launch_setup("zzz-od", state_file=state_file, catalog_dir=cat_dir)
            assert ok_s is True
            assert "初始化安装器" in msg_s
            assert mock_popen.call_count == 1
            called_env = mock_popen.call_args.kwargs["env"]
            assert Path(called_env["TEMP"]).resolve() == (game_dir / ".veyra_tmp").resolve()

        # 创建 .venv 后不再需要初始化
        (game_dir / ".venv").mkdir()
        assert game_queue.needs_setup(manifest, game_dir) is False

        # 常见错误翻译
        d1 = game_queue._diagnose_failure(
            ["[PYI-11960:ERROR] Could not create temporary directory!"], 4294967295, manifest, game_dir
        )
        assert d1 is not None and "安全中心排除项" in d1

        d2 = game_queue._diagnose_failure(
            ["ERROR | 获取 UV 路径失败，请运行安装程序。"], 1, manifest, game_dir
        )
        assert d2 is not None and "初始化环境" in d2


def test_game_queue_run_force_param_and_skip_hint():
    runtimes = game_tools.active_runtimes()
    work_rt = next(rt for rt in runtimes if rt.name == "game_queue_work")
    run_tool = next(t for t in work_rt.tools if t.name == "game_queue_run")
    assert "force" in run_tool.parameters

    calls: list[tuple[list[str] | None, bool]] = []

    def fake_start(wanted=None, *, force=False, **_kw):
        calls.append((wanted, force))
        if not force:
            return False, "以下游戏今日已完成，已跳过：绝区零（一条龙）。"
        return True, "已启动 绝区零（一条龙）。"

    with mock.patch.object(game_queue.QUEUE, "start", side_effect=fake_start):
        r_skip = run_tool.handler(games="zzz-od", force=False)
        assert "force=true" in r_skip
        assert calls[-1] == (["zzz-od"], False)

        r_bool = run_tool.handler(games="zzz-od", force=True)
        assert "已启动" in r_bool
        assert calls[-1] == (["zzz-od"], True)

        r_str = run_tool.handler(games="zzz-od", force="true")
        assert "已启动" in r_str
        assert calls[-1] == (["zzz-od"], True)

        r_one = run_tool.handler(games="zzz-od", force="1")
        assert "已启动" in r_one
        assert calls[-1] == (["zzz-od"], True)


def test_generic_runner_rejects_fast_empty_exit_zero():
    import threading

    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        with mock.patch.object(game_lock, "LOCK_FILE", tmp_path / "game-auto.lock"):
            game_dir = tmp_path / "silent_game"
            game_dir.mkdir()
            if os.name == "nt":
                cli_name = "silent.cmd"
                (game_dir / cli_name).write_text("@echo off\nexit /b 0\n", encoding="utf-8")
            else:
                cli_name = "silent.sh"
                p = game_dir / cli_name
                p.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                p.chmod(0o755)

            manifest = {
                "id": "silent_game",
                "name": "闪退测试",
                "cli_exe": cli_name,
                "cli_args": [],
            }
            res = game_queue.GenericGameRunner().run(
                manifest, game_dir, cancel_event=threading.Event()
            )
            assert res.ok is False
            assert res.exit_code == 0
            assert res.error == "exited_too_fast"
            assert "未标记为已完成" in res.summary


def test_launch_setup_uac_elevation_fallback():
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        cat_dir = tmp_path / "catalog"
        cat_dir.mkdir()
        state_file = tmp_path / "games_state.json"
        game_dir = tmp_path / "zzz-od"
        game_dir.mkdir()
        (game_dir / "OneDragon-Launcher.exe").write_text("fake", encoding="utf-8")
        (game_dir / "OneDragon-Installer.exe").write_text("fake", encoding="utf-8")

        manifest = {
            "id": "zzz-od",
            "name": "绝区零（一条龙）",
            "cli_exe": "OneDragon-Launcher.exe",
            "setup_exe": "OneDragon-Installer.exe",
            "requires_admin": True,
        }
        (cat_dir / "zzz-od.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        ok, _, _ = game_queue.add_game(
            "zzz-od", mode="link", path=str(game_dir), state_file=state_file, catalog_dir=cat_dir
        )
        assert ok

        if os.name != "nt":
            with mock.patch.object(game_queue.subprocess, "Popen") as mock_popen:
                ok_s, _ = game_queue.launch_setup("zzz-od", state_file=state_file, catalog_dir=cat_dir)
                assert ok_s is True and mock_popen.call_count == 1
            return

        import ctypes

        shell_calls: list[tuple] = []

        def fake_shell_ok(*args):
            shell_calls.append(args)
            return 42

        with mock.patch.object(ctypes.windll.shell32, "ShellExecuteW", side_effect=fake_shell_ok):
            ok_adm, msg_adm = game_queue.launch_setup("zzz-od", state_file=state_file, catalog_dir=cat_dir)
            assert ok_adm is True and "初始化安装器" in msg_adm
            assert len(shell_calls) == 1 and shell_calls[0][1] == "runas"

        # requires_admin=False 但 Popen 抛 winerror=740 时回退提权
        manifest["requires_admin"] = False
        (cat_dir / "zzz-od.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        err_740 = OSError("elevation required")
        err_740.winerror = 740
        shell_calls.clear()
        with (
            mock.patch.object(game_queue.subprocess, "Popen", side_effect=err_740),
            mock.patch.object(ctypes.windll.shell32, "ShellExecuteW", side_effect=fake_shell_ok),
        ):
            ok_fb, _ = game_queue.launch_setup("zzz-od", state_file=state_file, catalog_dir=cat_dir)
            assert ok_fb is True
            assert len(shell_calls) == 1 and shell_calls[0][1] == "runas"

        # ShellExecuteW 返回 <= 32 时判失败
        with (
            mock.patch.object(game_queue.subprocess, "Popen", side_effect=err_740),
            mock.patch.object(ctypes.windll.shell32, "ShellExecuteW", return_value=5),
        ):
            ok_fail, msg_fail = game_queue.launch_setup("zzz-od", state_file=state_file, catalog_dir=cat_dir)
            assert ok_fail is False and "提权" in msg_fail


def test_link_mode_auto_detects_game_from_directory():
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        cat_dir = tmp_path / "catalog"
        cat_dir.mkdir()
        state_file = tmp_path / "games_state.json"
        _write_manifest(cat_dir, "okww", "鸣潮", cli_exe="ok-ww.exe")

        game_dir = tmp_path / "ok-ww"
        game_dir.mkdir()
        (game_dir / "ok-ww.exe").write_text("fake", encoding="utf-8")

        ok, _, entry = game_queue.add_game(
            "", mode="link", path=str(game_dir), state_file=state_file, catalog_dir=cat_dir
        )
        assert ok is True and entry is not None
        assert entry["id"] == "okww"

        empty_dir = tmp_path / "unknown"
        empty_dir.mkdir()
        ok_bad, msg_bad, _ = game_queue.add_game(
            "", mode="link", path=str(empty_dir), state_file=state_file, catalog_dir=cat_dir
        )
        assert ok_bad is False and "自定义本地脚本" in msg_bad


def test_installer_7z_supports_winrar_and_tar_fallback():
    from services import game_installer

    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        archive = tmp_path / "pkg.7z"
        archive.write_bytes(b"7z")
        dest = tmp_path / "out"
        fake_rar = tmp_path / "WinRAR.exe"
        fake_tar = tmp_path / "tar.exe"
        fake_rar.write_text("x", encoding="utf-8")
        fake_tar.write_text("x", encoding="utf-8")

        rar_cmd = game_installer._build_7z_command("winrar", fake_rar, archive, dest)
        assert rar_cmd[:4] == [str(fake_rar), "x", "-ibck", "-y"]
        assert rar_cmd[-1].endswith(os.sep)

        tar_cmd = game_installer._build_7z_command("tar", fake_tar, archive, dest)
        assert tar_cmd == [str(fake_tar), "-xf", str(archive), "-C", str(dest)]

        called: list[list[str]] = []
        progress_seen: list[tuple[int, int]] = []

        class FakeProc:
            def __init__(self, cmd):
                self._cmd = cmd
                self._polls = 0
                self.returncode = 1 if cmd[0] == str(fake_rar) else 0

            def poll(self):
                self._polls += 1
                if self._polls == 1 and self.returncode == 0:
                    (dest / "hello.txt").write_text("extracted", encoding="utf-8")
                    return None
                return self.returncode

            def communicate(self, timeout=None):
                return ("", "rar err" if self.returncode else "")

            def terminate(self):
                pass

            def kill(self):
                pass

        def fake_popen(cmd, **_kw):
            called.append(cmd)
            return FakeProc(cmd)

        game_installer._cancel_event.clear()
        with (
            mock.patch.object(
                game_installer,
                "find_7z_extractors",
                return_value=[("winrar", fake_rar), ("tar", fake_tar)],
            ),
            mock.patch.object(game_installer.subprocess, "Popen", side_effect=fake_popen),
        ):
            game_installer.safe_extract_7z(
                archive,
                dest,
                on_7z_progress=lambda f, b: progress_seen.append((f, b)),
            )
            assert len(called) == 2
            assert called[0][0] == str(fake_rar)
            assert called[1][0] == str(fake_tar)
            assert progress_seen and progress_seen[-1][0] == 1 and progress_seen[-1][1] == 9


def test_select_cleanup_pids_protects_self_and_external_python():
    import os

    manifest = {
        "id": "okww",
        "cli_exe": "data/apps/ok-ww/python/python.exe",
        "gui_exe": "ok-ww.exe",
        "game_processes": ["Client-Win64-Shipping.exe"],
    }
    entry = {"id": "okww", "mode": "link", "path": r"D:\ok-ww"}
    procs = [
        (os.getpid(), "python.exe", r"D:\Veyra\.python\python.exe"),
        (1001, "python.exe", r"D:\Veyra\.python\python.exe"),
        (1002, "python.exe", r"D:\ok-ww\data\apps\ok-ww\python\python.exe"),
        (1003, "ok-ww.exe", r"D:\ok-ww\ok-ww.exe"),
        (1004, "Client-Win64-Shipping.exe", r"E:\Wuthering Waves\Client-Win64-Shipping.exe"),
        (1005, "notepad.exe", r"C:\Windows\notepad.exe"),
    ]
    picked = game_queue._select_cleanup_pids(manifest, entry, procs)
    pids = [pid for pid, _ in picked]
    assert 1002 in pids
    assert 1003 in pids
    assert 1004 in pids
    assert os.getpid() not in pids
    assert 1001 not in pids
    assert 1005 not in pids


def test_auto_cleanup_toggle_persists_via_save_queue_order():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        state_file = tmp / "games_state.json"
        st0 = game_queue.load_state(state_file=state_file)
        assert st0["auto_cleanup"] is True

        ok, _ = game_queue.save_queue_order(
            [], auto_cleanup=False, state_file=state_file
        )
        assert ok is True
        st1 = game_queue.load_state(state_file=state_file)
        assert st1["auto_cleanup"] is False

        ok, _ = game_queue.save_queue_order(
            [], auto_cleanup=True, state_file=state_file
        )
        assert ok is True
        st2 = game_queue.load_state(state_file=state_file)
        assert st2["auto_cleanup"] is True


def test_queue_runs_screenshot_before_cleanup_and_respects_toggle():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        state_file = tmp / "games_state.json"
        reports_dir = tmp / "reports"
        okgf2_dir = tmp / "ok-gf2"
        okgf2_dir.mkdir()
        (okgf2_dir / "ok-gf2.exe").write_text("", encoding="utf-8")
        game_queue.add_game(
            "ok-gf2", mode="link", path=str(okgf2_dir), in_queue=True, state_file=state_file
        )

        trace: list[str] = []

        class _FailRunner(game_queue.GenericGameRunner):
            def run(self, manifest, install_dir, *, cancel_event, on_log=None, timeout_s=None):
                trace.append("run")
                return game_queue.RunResult(
                    ok=False, exit_code=1, summary="模拟超时失败", tail_logs=["timeout"], error="timeout"
                )

        def fake_shot(manifest, entry, started_epoch):
            trace.append("screenshot")
            return b"\x89PNG\r\n\x1a\n"

        def fake_cleanup(manifest, entry, *, shutdown_emulator=False):
            trace.append(f"cleanup:{manifest['id']}:emu={shutdown_emulator}")
            return ["ok-gf2.exe", "GF2_Exilium.exe"]

        class _FakeProactive:
            def trigger(self, text, source="", images=None):
                pass

        mgr = game_queue.GameQueueManager(
            state_file=state_file,
            reports_dir=reports_dir,
            runner=_FailRunner(),
            cleanup_fn=fake_cleanup,
        )
        with mock.patch.object(game_queue, "_collect_game_screenshot", side_effect=fake_shot):
            ok, _ = mgr.start(["ok-gf2"], force=True, proactive=_FakeProactive(), sync=True)
            assert ok is True
            assert trace == ["run", "screenshot", "cleanup:ok-gf2:emu=False"]

            # 关闭开关后再跑一次，不应触发收尾
            trace.clear()
            game_queue.save_queue_order(
                [], auto_cleanup=False, state_file=state_file
            )
            ok, _ = mgr.start(["ok-gf2"], force=True, proactive=_FakeProactive(), sync=True)
            assert ok is True
            assert trace == ["run", "screenshot"]


def test_queue_keeps_emulator_alive_between_consecutive_emulator_games():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        state_file = tmp / "games_state.json"
        reports_dir = tmp / "reports"
        cat_dir = tmp / "catalog"
        cat_dir.mkdir()
        for gid, name in (("emu1", "模拟器游戏1"), ("emu2", "模拟器游戏2")):
            (cat_dir / f"{gid}.json").write_text(
                json.dumps(
                    {
                        "id": gid,
                        "name": name,
                        "aliases": [gid],
                        "cli_exe": f"{gid}.exe",
                        "gui_exe": f"{gid}.exe",
                        "emulator": "mumu",
                        "game_processes": [],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            d = tmp / gid
            d.mkdir()
            (d / f"{gid}.exe").write_text("", encoding="utf-8")
            game_queue.add_game(
                gid, mode="link", path=str(d), in_queue=True, state_file=state_file, catalog_dir=cat_dir
            )

        calls: list[tuple[str, bool]] = []

        class _OkRunner(game_queue.GenericGameRunner):
            def run(self, manifest, install_dir, *, cancel_event, on_log=None, timeout_s=None):
                return game_queue.RunResult(ok=True, exit_code=0, summary="ok", tail_logs=[])

        def fake_cleanup(manifest, entry, *, shutdown_emulator=False):
            calls.append((manifest["id"], shutdown_emulator))
            return []

        mgr = game_queue.GameQueueManager(
            catalog_dir=cat_dir,
            state_file=state_file,
            reports_dir=reports_dir,
            runner=_OkRunner(),
            cleanup_fn=fake_cleanup,
        )
        ok, _ = mgr.start(["emu1", "emu2"], force=True, sync=True)
        assert ok is True
        assert calls == [("emu1", False), ("emu2", True)]


def test_capture_live_screenshot_uses_cua_engine():
    from services import cua_win32

    fake_png = b"\x89PNG\r\n\x1a\nfake"
    seen = {}

    class _FakeEngine:
        def screenshot(self, max_width=1024, max_height=640, *, show_cursor=True):
            seen["args"] = (max_width, max_height, show_cursor)
            return {"png": fake_png, "dark": False}

    with mock.patch.object(cua_win32, "CuaEngine", _FakeEngine):
        got = game_queue._capture_live_screenshot()
        if game_queue.os.name == "nt":
            assert got == fake_png
            assert seen["args"] == (1280, 720, False)


def test_game_queue_status_separates_unchecked_games_from_active_queue():
    from services import game_tools

    fake_status = {
        "business_date": "2026-12-09",
        "reset_hour": 5,
        "done_today": 1,
        "total_in_queue": 1,
        "running": False,
        "current_id": "",
        "current_name": "",
    }
    fake_items = [
        {"id": "m7a", "name": "崩坏：星穹铁道（M7A）", "status": "done", "in_queue": True},
        {"id": "okww", "name": "鸣潮（OK-WW）", "status": "pending", "in_queue": False},
        {"id": "zzz-od", "name": "绝区零（一条龙）", "status": "failed", "in_queue": False},
    ]
    fake_reports = [
        {
            "game_id": "m7a",
            "name": "崩坏：星穹铁道（M7A）",
            "business_date": "2026-12-09",
            "started_at": "2026-12-09 20:31:09",
            "duration_s": 189.9,
            "ok": True,
            "summary": "星铁日常跑完了",
        },
        {
            "game_id": "zzz-od",
            "name": "绝区零（一条龙）",
            "business_date": "2026-12-07",
            "started_at": "2026-12-07 13:00:00",
            "duration_s": 2.0,
            "ok": False,
            "summary": "临时目录创建失败",
        },
    ]
    runtimes = game_tools.active_runtimes()
    status_tool = runtimes[0].tools[0]
    with (
        mock.patch.object(game_queue.QUEUE, "status", return_value=fake_status),
        mock.patch.object(game_queue.QUEUE, "manager_items", return_value=fake_items),
        mock.patch.object(game_reports, "list_reports", return_value=fake_reports),
    ):
        text = status_tool.handler()

    assert "队列内游戏（主人已开启，共 1 款）" in text
    assert "崩坏：星穹铁道（M7A）（m7a）：今日已完成" in text
    assert "已关闭队列开关（主人未勾选，不参与今日队列" in text
    assert "鸣潮（OK-WW）（okww）：未加入队列（已关开关）" in text
    assert "绝区零（一条龙）（zzz-od）：未加入队列（已关开关）" in text
    assert "临时目录创建失败" not in text


def test_linked_maa_still_uses_extension_adapter_instead_of_gui():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        maa_dir = tmp / "MAA"
        maa_dir.mkdir()
        (maa_dir / "MAA.exe").write_text("", encoding="utf-8")
        state_file = tmp / "games_state.json"
        reports_dir = tmp / "reports"
        state_file.write_text(
            json.dumps(
                {
                    "reset_hour": 5,
                    "games": {
                        "maa": {
                            "id": "maa",
                            "mode": "link",
                            "path": str(maa_dir),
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

        adapter_called: list[str] = []
        runner_called: list[str] = []

        class _BoomRunner(game_queue.GenericGameRunner):
            def run(self, manifest, install_dir, *, cancel_event, on_log=None, timeout_s=None):
                runner_called.append(manifest["id"])
                return game_queue.RunResult(ok=False, exit_code=1, summary="不应走通用执行器", tail_logs=[])

        def _fake_adapter(manifest):
            adapter_called.append(manifest["id"])
            return game_queue.RunResult(
                ok=True,
                exit_code=0,
                summary="日常跑完了，用时 1.0 分钟。执行的步骤：基建换班。",
                tail_logs=["日常跑完了"],
            )

        from types import SimpleNamespace

        fake_ext = SimpleNamespace(name="maa", game=True, enabled=True, version="1")
        with mock.patch.object(game_queue.ext_assets, "discover", return_value=[fake_ext]):
            mgr = game_queue.GameQueueManager(
                state_file=state_file,
                reports_dir=reports_dir,
                runner=_BoomRunner(),
                adapter_runner=_fake_adapter,
                cleanup_fn=lambda *a, **kw: [],
            )
            ok, _ = mgr.start(["maa"], force=True, sync=True)

        assert ok is True
        assert adapter_called == ["maa"]
        assert runner_called == []


def test_collect_game_screenshot_prefers_adb_for_emulator_games():
    fake_png = b"\x89PNG\r\n\x1a\nfake-adb-shot"
    manifest = {
        "id": "m9a",
        "emulator": "mumu",
        "extension_adapter": "",
        "game_processes": [],
    }
    entry = {"id": "m9a", "mode": "link", "path": ""}
    with (
        mock.patch.object(game_queue.emulator_boot, "capture_adb_screenshot", return_value=fake_png) as m_adb,
        mock.patch.object(game_queue, "_capture_window_screenshot", side_effect=AssertionError("不应走窗口截图")),
        mock.patch.object(game_queue, "_capture_live_screenshot", side_effect=AssertionError("不应走桌面截图")),
    ):
        got = game_queue._collect_game_screenshot(manifest, entry, 0.0)
    assert got == fake_png
    m_adb.assert_called_once()


def test_collect_game_screenshot_prefers_process_window_for_pc_games():
    fake_png = b"\x89PNG\r\n\x1a\nfake-win-shot"
    manifest = {
        "id": "m7a",
        "emulator": "",
        "extension_adapter": "m7a",
        "game_processes": ["StarRail.exe"],
    }
    entry = {"id": "m7a", "mode": "extension", "path": ""}
    with (
        mock.patch.object(game_queue, "_effective_emulator", return_value=("", "")),
        mock.patch.object(
            game_queue,
            "_list_running_processes",
            return_value=[(100, "explorer.exe", r"C:\Windows\explorer.exe"), (4321, "StarRail.exe", r"D:\Games\StarRail.exe")],
        ),
        mock.patch.object(game_queue, "_capture_window_screenshot", return_value=fake_png) as m_win,
        mock.patch.object(game_queue, "_capture_live_screenshot", side_effect=AssertionError("不应走桌面截图")),
    ):
        got = game_queue._collect_game_screenshot(manifest, entry, 0.0)
    assert got == fake_png
    m_win.assert_called_once_with([4321])


def test_queue_notifies_and_sends_screenshot_immediately_after_each_game():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        cat_dir = tmp / "catalog"
        cat_dir.mkdir()
        state_file = tmp / "games_state.json"
        reports_dir = tmp / "reports"
        for gid, name in (("g1", "游戏甲"), ("g2", "游戏乙")):
            _write_manifest(cat_dir, gid, name)
            d = tmp / gid
            d.mkdir()
            (d / "run.cmd").write_text("", encoding="utf-8")
            game_queue.add_game(
                gid, mode="link", path=str(d), in_queue=True, state_file=state_file, catalog_dir=cat_dir
            )

        timeline: list[tuple] = []
        shots = {"g1": b"\x89PNG\r\n\x1a\ng1", "g2": b"\x89PNG\r\n\x1a\ng2"}

        class _SeqRunner(game_queue.GenericGameRunner):
            def run(self, manifest, install_dir, *, cancel_event, on_log=None, timeout_s=None):
                timeline.append(("run", manifest["id"]))
                return game_queue.RunResult(ok=True, exit_code=0, summary="ok", tail_logs=[])

        class _FakeProactive:
            def emit_event(self, text, source="扩展"):
                timeline.append(("event", source, text))

            def trigger(self, text, source="扩展", *, post_images=None):
                timeline.append(("notify", source, text, post_images))
                return True

            def set_tray_notice(self, text, source=""):
                pass

        mgr = game_queue.GameQueueManager(
            catalog_dir=cat_dir,
            state_file=state_file,
            reports_dir=reports_dir,
            runner=_SeqRunner(),
            cleanup_fn=lambda *a, **kw: [],
        )
        with mock.patch.object(
            game_queue,
            "_collect_game_screenshot",
            side_effect=lambda mf, entry, ts: shots[mf["id"]],
        ):
            ok, _ = mgr.start(["g1", "g2"], force=True, proactive=_FakeProactive(), sync=True)

        assert ok is True
        run_g1 = timeline.index(("run", "g1"))
        run_g2 = timeline.index(("run", "g2"))
        notify_indices = [i for i, item in enumerate(timeline) if item[0] == "notify"]
        assert len(notify_indices) == 2
        # 游戏甲的通知与截图必须在游戏乙开始前就发出去
        assert run_g1 < notify_indices[0] < run_g2 < notify_indices[1]
        assert timeline[notify_indices[0]][3] == [shots["g1"]]
        assert "队列还剩 1 款" in timeline[notify_indices[0]][2]
        assert timeline[notify_indices[1]][3] == [shots["g2"]]
        # 多款游戏收尾后还会有一条汇总事件条
        assert timeline[-1][0] == "event"
        assert "日常队列已跑完" in timeline[-1][2]
