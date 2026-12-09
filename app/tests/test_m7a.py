"""m7a（星铁 / 三月七小助手）扩展的约定。

它和 MAA 最大的不同：**判定成败靠退出码**（0 成功 / 1 失败 / 2 参数错 / 3 首次未确认 /
4 已有任务在跑 / 5 没拿到管理员 / 6 被停止），不是从日志里猜。

这些用例只碰参数校验那几层：**不会真的跑任务、不会动游戏锁、不会弹 UAC**。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from tests.test_persistence import scratch

M7A_DIR = Path(__file__).resolve().parents[2] / "data" / "extensions" / "m7a"
M7A = M7A_DIR / "m7a_tools.py"
MANIFEST = M7A_DIR / "manifest.json"


def _manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def test_manifest_is_valid_json_and_declares_the_tools():
    """manifest 坏了扩展会**静默消失**（2026-11-21：envPrompt 里混进一个 ASCII 引号就整份失效）。"""
    m = _manifest()
    assert m["api"] == 1
    assert m["game"] == "starrail"
    assert {t["name"] for t in m["tools"]} == {
        "m7a_status",
        "m7a_panel",
        "m7a_config",
        "m7a_set",
        "m7a_daily",
        "m7a_stop",
    }
    assert {t["handler"].split(":")[0] for t in m["tools"]} == {"m7a_tools.py"}


def test_manifest_features_cover_all_three_switches():
    keys = {f["key"] for f in _manifest()["features"]}
    assert {"feat_daily", "feat_weekly", "feat_update"} <= keys


def test_task_parameter_documents_the_update_gate():
    desc = next(t for t in _manifest()["tools"] if t["name"] == "m7a_daily")["parameters"]["tasks"]
    assert "允许做更新类操作" in desc, "任务说明里要写清更新类需要单独开关"
    for task in UPDATE_IDS:
        assert task in desc, f"任务说明里少了 {task}"


def _load():
    spec = importlib.util.spec_from_file_location("m7a_tools_under_test", M7A)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Ctx:
    """够用的 ctx 替身（扩展只用到 config / bridge）。"""

    def __init__(self, config: dict | None = None) -> None:
        self.config = dict(config or {})
        self.bridge = None


def _fake_install() -> Path:
    """造一个「看起来装了」的目录：有 m7a.exe 这个文件（不执行它）。"""
    folder = scratch()
    (folder / "m7a.exe").write_bytes(b"MZ")
    return folder


def test_exit_codes_match_the_official_doc():
    """它的 SKILL.md / --help 写死了 0~6；少一个就会把真实原因说错。"""
    module = _load()
    for code in range(0, 7):
        assert code in module.EXIT_TEXT, f"退出码 {code} 没有对应文案"


def test_weekly_tasks_are_known_tasks():
    module = _load()
    unknown = module.WEEKLY - set(module.TASK_NAMES)
    assert not unknown, f"周常里混进了不认识的任务：{unknown}"


def test_core_task_ids_exist():
    module = _load()
    for task in ("daily", "main", "power", "divergent", "character_export"):
        assert task in module.TASK_NAMES, f"少了任务 {task}"


def test_config_defaults_and_override():
    module = _load()
    assert module._cfg(None)["timeout_min"] == module.DEFAULTS["timeout_min"]
    ctx = _Ctx({"timeout_min": 15, "m7a_dir": r"X:\nowhere"})
    conf = module._cfg(ctx)
    assert conf["timeout_min"] == 15
    assert conf["m7a_dir"] == r"X:\nowhere"
    assert conf["shot_after_run"] is True  # 没覆盖的仍然用默认


def test_status_reports_missing_executable():
    module = _load()
    text = module.m7a_status(_Ctx({"m7a_dir": str(scratch())}))
    assert "找不到 m7a.exe" in text, text


def test_daily_rejects_unknown_task():
    module = _load()
    text = module.m7a_daily(tasks="不存在", ctx=_Ctx({"m7a_dir": str(_fake_install())}))
    assert "不认识这些任务" in text, text


def test_daily_gates_weekly_tasks():
    """周常默认关着：别让一句话就跑去打一两个小时的差分宇宙。"""
    module = _load()
    text = module.m7a_daily(tasks="divergent", ctx=_Ctx({"m7a_dir": str(_fake_install())}))
    assert "周常" in text and "允许跑周常" in text, text


def test_daily_refuses_when_feature_off():
    module = _load()
    ctx = _Ctx({"m7a_dir": str(_fake_install()), "feat_daily": False})
    text = module.m7a_daily(tasks="daily", ctx=ctx)
    assert "关掉了" in text, text


# —— 更新类任务（2026-11-21 加）——
# 校验逻辑在 _check_tasks 里，测它不碰游戏锁、不弹 UAC。

UPDATE_IDS = (
    "app_update",
    "game_update",
    "game_pre_download",
    "universe_update",
    "fight_update",
    "mobileui_update",
)


def test_update_tasks_are_known_and_not_weekly():
    module = _load()
    for task in UPDATE_IDS:
        assert task in module.TASK_NAMES, f"少了更新任务 {task}"
        assert task not in module.WEEKLY, f"{task} 是更新，不该算周常"


def test_update_tasks_need_their_own_switch():
    module = _load()
    text = module._check_tasks({}, ["app_update"])
    assert "更新类操作" in text and "允许做更新类操作" in text, text


def test_update_tasks_pass_when_switch_on():
    module = _load()
    assert module._check_tasks({"feat_update": True}, ["app_update"]) == ""


def test_updates_do_not_require_daily_switch():
    """关掉「允许跑日常」不该连带禁止更新 —— 这是两条独立的开关。"""
    module = _load()
    assert module._check_tasks({"feat_update": True, "feat_daily": False}, ["game_update"]) == ""


def test_weekly_still_needs_its_switch():
    module = _load()
    assert "周常" in module._check_tasks({}, ["divergent"])
    assert module._check_tasks({"feat_weekly": True}, ["divergent"]) == ""


def test_unknown_task_is_rejected():
    module = _load()
    assert "不认识这些任务" in module._check_tasks({}, ["nope"])


# —— 角色面板（配队分析用）——
# 形状照 **2026-11-21 第一次真导出** 的 characters.json 抄：
# stats 是嵌套的（base/advanced/damage），relics.sets 是 [{name, pieces}]，
# failed 是 [{name, path}]（不是字符串数组）。

PANEL = {
    "schema_version": 1,
    "exported_at": "2026-11-21T19:23:48+08:00",
    "complete": False,
    "failed": [{"name": "黄泉", "path": "虚无"}],
    "characters": [
        {
            "name": "花火",
            "is_trailblazer": False,
            "path_switchable": False,
            "path": "同谐",
            "element": "量子",
            "level": 80,
            "max_level": 80,
            "eidolon": 1,
            "stats": {
                "base": {
                    "hp": {"total": 4000, "base": 1000, "extra": 3000},
                    "atk": {"total": 3200, "base": 700, "extra": 2500},
                    "def": {"total": 900, "base": 500, "extra": 400},
                    "spd": {"total": 160, "base": 101, "extra": 59},
                },
                "advanced": {
                    "crit_rate": 65.5,
                    "crit_dmg": 150.0,
                    "break_effect": 0.0,
                    "energy_regen": 100.0,
                    "effect_hit_rate": 0.0,
                },
                "damage": {"quantum_dmg": 0.0},
                "other": {},
            },
            "light_cone": {"name": "与物为春", "superimposition": 1},
            "relics": {"sets": [{"name": "信使", "pieces": 4}], "pieces": []},
            "warnings": [],
        },
        {
            "name": "希儿",
            "path": "巡猎",
            "element": "量子",
            "level": 70,
            "max_level": 80,
            "eidolon": 0,
            "stats": {"base": {"atk": {"total": 2800}}},
            "light_cone": "于夜色中",
            "relics": {"sets": [{"name": "繁星", "pieces": 2}, {"name": "萨尔索图", "pieces": 2}]},
            "warnings": [],
        },
        {
            "name": "澄明",
            "path": "虚无",
            "element": "雷",
            "level": 80,
            "eidolon": 2,
            "stats": {},
            "light_cone": {},
            "relics": {},
            "warnings": ["遗器词条读取失败：攻击力 数值未识别"],
        },
    ],
}


def _panel_dir(payload=None, *, partial_only=False):
    folder = _fake_install()
    if payload is not None:
        name = "characters.partial.json" if partial_only else "characters.json"
        (folder / name).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return folder


def _panel(payload, **kwargs):
    module = _load()
    ctx = _Ctx({"m7a_dir": str(_panel_dir(payload))})
    return module.m7a_panel(ctx=ctx, **kwargs)


def test_panel_missing_tells_you_to_export():
    module = _load()
    ctx = _Ctx({"m7a_dir": str(_panel_dir())})
    text = module.m7a_panel(ctx=ctx)
    assert "还没有角色面板" in text and "character_export" in text, text


def test_panel_partial_file_is_mentioned():
    module = _load()
    ctx = _Ctx({"m7a_dir": str(_panel_dir(PANEL, partial_only=True))})
    text = module.m7a_panel(ctx=ctx)
    assert "characters.partial.json" in text, text


def test_panel_overview_counts_paths_and_levels():
    text = _panel(PANEL)
    assert "3 个角色" in text, text
    assert "complete=False" in text, "没导全时要标出来"
    assert "没导全（1 个）：黄泉" in text, f"failed 是对象数组，要取出 name：{text}"
    assert "命途：" in text and "属性：" in text, text
    assert "80 级及以上：2 个" in text, text


def test_panel_filters_by_element():
    text = _panel(PANEL, query="量子")
    assert "花火" in text and "希儿" in text, text
    assert "澄明" not in text, "按属性筛时不该混进雷属性"


def test_panel_filters_by_min_level():
    text = _panel(PANEL, min_level="80")
    assert "花火" in text and "澄明" in text, text
    assert "希儿" not in text, "70 级不该出现在 80 级以上的筛选里"


def test_panel_limit_reports_the_rest():
    text = _panel(PANEL, limit="1")
    assert "还有 2 个没列" in text, text


def test_panel_no_match_is_honest():
    text = _panel(PANEL, query="不存在")
    assert "没筛到角色" in text, text


def test_panel_formats_light_cone_and_sets():
    text = _panel(PANEL, query="花火")
    assert "光锥 与物为春（叠 1）" in text, text
    assert "信使×4" in text, text
    assert "攻击 3200" in text, text


def test_m7a_daily_defaults_to_main_task():
    from types import SimpleNamespace
    from unittest import mock

    module = _load()
    folder = _fake_install()
    seen_cmd = []

    def fake_run(cmd, **_kw):
        seen_cmd.extend(cmd)
        return SimpleNamespace(timed_out=False, returncode=0, tail=[])

    with (
        mock.patch.object(module, "_status_json", return_value={"first_run_completed": True, "game_path_exists": True}),
        mock.patch.object(module, "claim", return_value=(True, "")),
        mock.patch.object(module, "set_pid"),
        mock.patch.object(module, "release"),
        mock.patch.object(module, "run_json_events", side_effect=fake_run),
    ):
        text = module.m7a_daily("", ctx=_Ctx({"m7a_dir": str(folder), "shot_after_run": False}))

    assert seen_cmd[1] == "main", seen_cmd
    assert "退出码 0" in text


def test_m7a_daily_reports_step_failure_from_frames():
    from types import SimpleNamespace
    from unittest import mock

    module = _load()
    folder = _fake_install()

    def fake_run(cmd, *, on_event=None, **_kw):
        if on_event:
            on_event(
                {
                    "status": "failed",
                    "run_id": "20261209-221454-1526",
                    "error": "日常准备未完成",
                    "frames": [{"step": "power", "error": "遗器背包已满"}],
                    "steps": [
                        {"id": "power", "status": "failed"},
                        {"id": "reward", "status": "success"},
                        {"id": "daily", "status": "success"},
                        {"id": "relic_cleanup", "status": "skipped"},
                    ],
                }
            )
        return SimpleNamespace(timed_out=False, returncode=1, tail=[])

    with (
        mock.patch.object(module, "_status_json", return_value={"first_run_completed": True, "game_path_exists": True}),
        mock.patch.object(module, "claim", return_value=(True, "")),
        mock.patch.object(module, "set_pid"),
        mock.patch.object(module, "release"),
        mock.patch.object(module, "run_json_events", side_effect=fake_run),
    ):
        text = module.m7a_daily("", ctx=_Ctx({"m7a_dir": str(folder), "shot_after_run": False}))

    assert "已完成步骤：领奖励、每日实训" in text
    assert "失败步骤：清体力（遗器背包已满）" in text
