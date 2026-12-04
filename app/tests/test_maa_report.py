"""MAA 日常「跑完了没有」的判定（2026-11-21 的 bug 回归）。

背景：`maa_daily` 以前**每一轮**都报「跑了一半就停了」，`日常跑完了` 那条分支不可达。
根因是判据写成了 `what == "AllTasksCompleted"`：

- `AllTasksCompleted` 是 **msg code 3**（官方 AsstMsg：3=AllTasksCompleted，
  10000/10002 才是 TaskChain*）；
- 它的 JSON 只有 `{"finished_tasks":[...],"taskchain":...,"taskid":...,"uuid":...}`，
  **没有 `what` 字段**——`what` 只出现在 SubTask 消息里；
- 实证：24 MB、跨一个多月的核心日志里搜 `"what":"AllTasksCompleted"` 出现 **0 次**。

所以这里用当天日志里的真实 payload 当夹具，钉住「code 3 / finished_tasks 才算全部完成」。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

MAA = Path(__file__).resolve().parents[2] / "data" / "extensions" / "maa"


def _load(filename: str, name: str):
    spec = importlib.util.spec_from_file_location(name, MAA / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _runner():
    return _load("maa_runner.py", "maa_runner_report_under_test")


def _tools():
    return _load("maa_tools.py", "maa_tools_report_under_test")


# —— 真实 payload（2026-11-21 15:01:12，理智作战那一轮）——

ALL_DONE = {
    "finished_tasks": [1],
    "taskchain": "Fight",
    "taskid": 1,
    "uuid": "3863bf37427fec02",
}
CHAIN_DONE = {"taskchain": "Fight", "taskid": 1, "uuid": "3863bf37427fec02"}
FIGHT_TIMES_DONE = {
    "class": "asst::FightTimesTaskPlugin",
    "details": {"finished": True, "times_finished": 2},
    "subtask": "FightTimesTask",
    "taskchain": "Fight",
    "taskid": 1,
    "uuid": "3863bf37427fec02",
    "what": "FightTimes",
}
FIGHT_TIMES_START = {
    "class": "asst::FightTimesTaskPlugin",
    "details": {"sanity_cost": 42, "series": 2, "times_finished": 0},
    "subtask": "FightTimesTask",
    "taskchain": "Fight",
    "taskid": 1,
    "uuid": "3863bf37427fec02",
    "what": "FightTimes",
}
SCREENCAP = {"class": "asst::FightTask", "taskchain": "Fight", "what": "ScreencapCost"}


def _flags() -> dict:
    return {"all": False, "chains": [], "battles": 0}


# —— runner 侧 ——


def test_all_tasks_completed_payload_has_no_what_field():
    """这条消息里就是没有 what —— 旧判据不可能命中。"""
    assert "what" not in ALL_DONE


def test_runner_recognises_all_tasks_completed_by_code():
    module = _runner()
    flags = _flags()
    module.fold_callback(3, ALL_DONE, flags)
    assert flags["all"] is True


def test_runner_recognises_all_tasks_completed_by_structure():
    """码位万一变了，靠 finished_tasks 也认得出来。"""
    module = _runner()
    flags = _flags()
    module.fold_callback(99999, ALL_DONE, flags)
    assert flags["all"] is True


def test_runner_does_not_treat_chain_completed_as_all_done():
    """10002 = TaskChainCompleted：一条链完了，后面可能还有别的链。"""
    module = _runner()
    flags = _flags()
    module.fold_callback(10002, CHAIN_DONE, flags)
    assert flags["all"] is False
    assert flags["chains"] == ["Fight"]


def test_runner_counts_finished_battles():
    module = _runner()
    assert module.finished_battles(FIGHT_TIMES_DONE) == 2


def test_runner_ignores_battles_that_are_not_finished():
    module = _runner()
    assert module.finished_battles(FIGHT_TIMES_START) == 0
    assert module.finished_battles(SCREENCAP) == 0
    assert module.finished_battles({}) == 0


def test_runner_fight_times_does_not_end_the_run():
    """打到次数上限 ≠ 全部任务完成（后面还可能有基建/商店）。"""
    module = _runner()
    flags = _flags()
    module.fold_callback(20003, FIGHT_TIMES_DONE, flags)
    assert flags["all"] is False
    assert flags["battles"] == 2


def test_runner_fold_tolerates_garbage():
    module = _runner()
    flags = _flags()
    module.fold_callback("not-a-number", {"taskchain": 123}, flags)
    assert flags["all"] is False
    assert flags["chains"] == []


# —— tools 侧（同样的判据，工具自己还要兜一次底）——


def test_tools_recognises_all_tasks_completed():
    module = _tools()
    assert module._all_tasks_completed(3, ALL_DONE) is True
    assert module._all_tasks_completed("3", ALL_DONE) is True
    assert module._all_tasks_completed(3, {}) is True


def test_tools_old_what_check_would_have_missed():
    """旧写法 `what == "AllTasksCompleted"` 对真实 payload 恒为假。

    真实 payload 没有 `what`；而带上 `what` 的消息都是 SubTask（code 20003），
    不是「全部任务完成」—— 所以旧判据两头都落空。
    """
    module = _tools()
    assert "what" not in ALL_DONE
    assert module._all_tasks_completed(20003, {"what": "AllTasksCompleted"}) is False


def test_tools_does_not_treat_chain_completed_as_all_done():
    module = _tools()
    assert module._all_tasks_completed(10002, CHAIN_DONE) is False


def test_tools_counts_battles():
    module = _tools()
    assert module._finished_battles(FIGHT_TIMES_DONE) == 2
    assert module._finished_battles(FIGHT_TIMES_START) == 0
    assert module._finished_battles(SCREENCAP) == 0
    assert module._finished_battles(None) == 0


# —— 步骤名／任务链的中文映射（2026-11-22）——
# 用户实测：她把「startup、recruit、infrast、mall、award 都过了一遍」直接念了出来。
# 根因是工具返回里就是英文 ID —— 所以中文必须由工具给，别指望模型翻。


def test_step_names_translate_ids():
    module = _tools()
    assert module.step_names(["startup", "recruit"]) == "开始唤醒、自动公招"
    assert module.step_names(["fight", "infrast", "mall", "award"]) == "刷理智、基建换班、信用收支、领取奖励"


def test_step_names_handles_empty_and_unknown():
    module = _tools()
    assert module.step_names([]) == "无"
    assert module.step_names(None) == "无"
    assert module.step_names(["unknown_step"]) == "unknown_step", "认不出来的原样保留，别吞"


def test_event_text_translates_chain_only():
    module = _tools()
    assert module.event_text("Fight:FightTimes") == "刷理智:FightTimes"
    assert module.event_text("StartUp") == "开始唤醒"
    assert module.event_text("") == "无"
    assert module.event_text("Mystery:Thing") == "Mystery:Thing"


def test_step_labels_cover_every_task_step():
    """六个步骤一个都不能漏 —— 漏了就会出现半句英文。"""
    module = _tools()
    for step in ("startup", "fight", "recruit", "infrast", "mall", "award"):
        assert step in module.STEP_LABELS, f"{step} 没有中文名"
