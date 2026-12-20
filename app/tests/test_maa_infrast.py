"""Veyra 跑 MAA 的「基建换班」要跟 MAA App 里配的一致。

2026-11-16 的坑：扩展里把 `drones` 写死成 SyntheticJade（合成玉）、也没传 `mode`，
而用户 MAA 里配的是「贸易站-龙门币 + 队列轮换」——两边根本不是一套配置。
现在改成读 MAA 自己的 `config/gui.new.json`（读不到才退回内置默认）。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from services import game_lock
from tests.test_persistence import scratch

RUNNER = Path(__file__).resolve().parents[2] / "data" / "extensions" / "maa" / "maa_runner.py"


def _load():
    spec = importlib.util.spec_from_file_location("maa_runner_under_test", RUNNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_gui(tmp: Path, task: dict) -> Path:
    (tmp / "config").mkdir(parents=True, exist_ok=True)
    payload = {
        "Configurations": {"Default": {"TaskQueue": [{"$type": "StartUpTask"}, task]}},
        "Current": "Default",
    }
    (tmp / "config" / "gui.new.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    return tmp


class _Args:
    def __init__(self, maa_dir: str) -> None:
        self.maa_dir = maa_dir


def test_reads_infrast_task_from_gui_config():
    module = _load()
    tmp = _write_gui(scratch(), {"$type": "InfrastTask", "Mode": "Rotation", "UsesOfDrones": "Money"})
    task = module.maa_gui_infrast(str(tmp))
    assert task.get("Mode") == "Rotation"
    assert task.get("UsesOfDrones") == "Money"


def test_missing_config_falls_back_to_defaults():
    module = _load()
    empty = scratch()
    assert module.maa_gui_infrast(str(empty)) == {}
    params = module.infrast_params(_Args(str(empty)), {"drones": "SyntheticJade"})
    assert params["drones"] == "SyntheticJade"
    assert "mode" not in params


def test_gui_values_override_defaults():
    module = _load()
    tmp = _write_gui(
        scratch(),
        {
            "$type": "InfrastTask",
            "Mode": "Rotation",
            "UsesOfDrones": "Money",
            "DormThreshold": 30,
            "DormTrustEnabled": False,
            "SendClue": True,
            "FiammettaTarget1": "清流",
            "FiammettaTarget2": "可露希尔",
            "FiammettaTarget3": "",
            "FiammettaRecoveryEnabled": True,
            "UsePinusSylvestris": True,
            "UsePerceptionInformation": False,
            "UseWorldlyPlight": True,
            "UseAbyssalHunter": False,
            "RoomList": [
                {"Room": "Mfg"},
                {"Room": "Trade"},
                {"Room": "Dorm", "IsEnabled": False},
                {"Room": "Reception"},
                {"Room": "Processing"},
            ],
        },
    )
    params = module.infrast_params(
        _Args(str(tmp)), {"drones": "SyntheticJade", "threshold": 0.5}
    )
    assert params["drones"] == "Money"
    # MAA 核心要的是枚举数字：0=常规、10000=自定义、20000=队列轮换（官方集成文档）
    assert params["mode"] == 20000
    assert params["facility"] == ["Mfg", "Trade", "Reception", "Processing"], (
        "队列轮换仍需保留 GUI 启用的设施列表（否则会跳过制造/贸易/会客室/加工站）"
    )
    assert params["threshold"] == 0.3
    assert params["reception_send_clue"] is True
    assert params["dorm_trust_enabled"] is False
    assert params["fiammetta_targets"] == ["清流", "可露希尔"]
    assert params["fiammetta_recovery_enabled"] is True
    assert params["use_pinus_sylvestris"] is True
    assert params["use_perception_information"] is False
    assert params["use_worldly_plight"] is True
    assert params["use_abyssal_hunter"] is False


def test_broken_json_is_ignored():
    module = _load()
    tmp = scratch()
    (tmp / "config").mkdir(parents=True, exist_ok=True)
    (tmp / "config" / "gui.new.json").write_text("{ broken", encoding="utf-8")
    assert module.maa_gui_infrast(str(tmp)) == {}


def test_as_list_handles_arrays_and_semicolon_strings():
    module = _load()
    assert module._as_list(["TL-9"]) == ["TL-9"]
    assert module._as_list("碳;家具;加急许可") == ["碳", "家具", "加急许可"]
    assert module._as_list("招聘许可") == ["招聘许可"]
    assert module._as_list("") == []


def test_fight_follows_gui():
    module = _load()
    tmp = _write_gui(
        scratch(),
        {
            "$type": "FightTask",
            "StagePlan": ["TL-9"],
            "UseMedicine": False,
            "MedicineCount": 999,
            "EnableTimesLimit": True,
            "TimesLimit": 9,
            "Series": 2,
        },
    )
    params = module.fight_params(_Args(str(tmp)), {"stage": "", "times": 2147483647})
    assert params["stage"] == "TL-9"
    assert params["times"] == 9
    assert params["medicine"] == 0  # UseMedicine=False 就不吃药
    assert params["series"] == 2


def test_mall_follows_gui():
    module = _load()
    tmp = _write_gui(
        scratch(),
        {
            "$type": "MallTask",
            "Shopping": True,
            "VisitFriends": True,
            "FirstList": "招聘许可",
            "BlackList": "碳;家具;加急许可",
        },
    )
    params = module.mall_params(_Args(str(tmp)), {})
    assert params["buy_first"] == ["招聘许可"]
    # GUI 里只写了 3 项；MAA App 发核心时还会并上它硬编码的默认值（见 §101.1）
    assert params["blacklist"][:3] == ["碳", "家具", "加急许可"]
    assert params["blacklist"][3:] == list(module._MALL_DEFAULT_BLACKLIST)
    assert params["force_shopping_if_credit_full"] is True, "App 实际发 True"


def test_award_follows_gui():
    module = _load()
    tmp = _write_gui(
        scratch(), {"$type": "AwardTask", "Award": True, "Mail": True, "Orundum": False}
    )
    params = module.award_params(_Args(str(tmp)), {"award": True, "mail": False})
    assert params["award"] is True
    assert params["mail"] is True
    assert params["orundum"] is False


# —— 「游戏」面板里的覆盖值（留空 = 跟 MAA App）——

TOOLS = Path(__file__).resolve().parents[2] / "data" / "extensions" / "maa" / "maa_tools.py"


def _load_tools():
    spec = importlib.util.spec_from_file_location("maa_tools_under_test", TOOLS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_overrides_json_skips_empty_values():
    module = _load_tools()
    assert module.overrides_json({}) == ""
    assert module.overrides_json({"stage": "", "fight_times": 0}) == ""


def test_overrides_json_maps_stage_and_numbers():
    module = _load_tools()
    payload = json.loads(
        module.overrides_json({"stage": "CE-5", "fight_times": 3, "mall_first": "龙门币"})
    )
    assert payload["fight_stage"] == "CE-5"
    assert payload["fight_times"] == 3
    assert payload["mall_first"] == "龙门币"


class _ArgsWithOverrides(_Args):
    def __init__(self, maa_dir: str, overrides: str) -> None:
        super().__init__(maa_dir)
        self.overrides = overrides


def test_fight_uses_lizhi_zuozhan_not_shengyu_lizhi():
    """「刷理智」对应 MAA 的「理智作战」；MAA 里还有一条「剩余理智」，别拿错。"""
    module = _load()
    tmp = scratch()
    (tmp / "config").mkdir(parents=True, exist_ok=True)
    payload = {
        "Configurations": {
            "Default": {
                "TaskQueue": [
                    {"$type": "StartUpTask", "Name": "开始唤醒"},
                    {
                        "$type": "FightTask",
                        "Name": "理智作战",
                        "StagePlan": ["TL-9"],
                        "EnableTimesLimit": True,
                        "TimesLimit": 9,
                    },
                    {
                        "$type": "FightTask",
                        "Name": "剩余理智",
                        "StagePlan": [""],
                        "EnableTimesLimit": False,
                        "TimesLimit": 2147483647,
                    },
                ]
            }
        },
        "Current": "Default",
    }
    (tmp / "config" / "gui.new.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    params = module.fight_params(_Args(str(tmp)), {"stage": "", "times": 2147483647})
    assert params["stage"] == "TL-9"
    assert params["times"] == 9


def test_panel_overrides_beat_maa_app():
    module = _load()
    tmp = _write_gui(
        scratch(),
        {"$type": "FightTask", "StagePlan": ["TL-9"], "EnableTimesLimit": True, "TimesLimit": 9},
    )
    args = _ArgsWithOverrides(str(tmp), json.dumps({"fight_stage": "CE-5", "fight_times": 3}))
    params = module.fight_params(args, {"stage": "", "times": 2147483647})
    assert params["stage"] == "CE-5"
    assert params["times"] == 3


def test_maa_daily_reports_panel_disabled_steps_when_tasks_omitted():
    import io
    from unittest import mock

    module = _load_tools()
    fake_dir = scratch()
    (fake_dir / "MaaCore.dll").write_bytes(b"")

    class _Ctx:
        config = {
            "maa_dir": str(fake_dir),
            "mode": "pc",
            "feat_daily": True,
            "feat_startup": False,
            "feat_fight": False,
            "feat_recruit": False,
            "feat_infrast": True,
            "feat_mall": False,
            "feat_award": True,
            "shot_after_run": False,
        }

        def path(self, name):
            p = fake_dir / name
            p.mkdir(parents=True, exist_ok=True)
            return p

    class _FakeProc:
        pid = 99999
        returncode = 0

        def __init__(self):
            self.stdout = io.StringIO(
                '{"t":"task_added","name":"infrast"}\n'
                '{"t":"task_added","name":"award"}\n'
                '{"t":"done","completed":true}\n'
            )
            self.stderr = io.StringIO("")

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    with (
        mock.patch.object(game_lock, "LOCK_FILE", fake_dir / "game-auto.lock"),
        mock.patch.object(module, "_run", return_value=([], False, 0, "")),
        mock.patch.object(module, "claim", return_value=(True, "")),
        mock.patch.object(module, "set_pid"),
        mock.patch.object(module, "release"),
        mock.patch.object(module.subprocess, "Popen", return_value=_FakeProc()),
        mock.patch("services.game_queue.record_external_run"),
    ):
        with game_lock.turn_scope("maa-1"):
            text = module.maa_daily("", ctx=_Ctx())

    assert "基建换班、领取奖励" in text
    assert "主人在「游戏」面板里关掉未执行的步骤" in text
    assert "刷理智" in text
    assert "自动公招" in text
