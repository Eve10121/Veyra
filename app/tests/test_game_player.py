r"""多游戏游玩框架 + 《杀戮尖塔》适配器与路由单元测试。"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from agent_core.decision import DecisionError, DecisionResult
from paths import DATA_DIR
from server import router
from services import game_play

_EXT_ROOT = str(DATA_DIR / "extensions")
if _EXT_ROOT not in sys.path:
    sys.path.insert(0, _EXT_ROOT)

from game_player.adapters.slay_the_spire import SlayTheSpireAdapter
from game_player.coach import GameCoach
from game_player.engine import GamePlayEngine
from game_player import tools as gp_tools


def _combat_sample(*, avail=None, block=0, monster0_hp=24, monster1_hp=11) -> dict:
    return {
        "in_game": True,
        "available_commands": avail if avail is not None else ["play", "potion", "end"],
        "game_state": {
            "screen_type": "NONE",
            "act": 1,
            "floor": 3,
            "current_hp": 58,
            "max_hp": 80,
            "gold": 99,
            "room_type": "MonsterRoom",
            "potions": [
                {"id": "Fire Potion", "name": "火焰药水", "can_use": True, "requires_target": True},
                {"id": "Potion Slot", "name": "空槽", "can_use": False, "requires_target": False},
            ],
            "combat_state": {
                "turn": 1,
                "player": {"current_hp": 58, "max_hp": 80, "block": block, "energy": 3},
                "monsters": [
                    {
                        "name": "Jaw Worm",
                        "current_hp": monster0_hp,
                        "max_hp": 44,
                        "block": 0,
                        "intent": "ATTACK",
                        "move_adjusted_damage": 12,
                        "move_hits": 1,
                        "is_gone": False,
                    },
                    {
                        "name": "Louse",
                        "current_hp": monster1_hp,
                        "max_hp": 12,
                        "block": 0,
                        "intent": "ATTACK",
                        "move_adjusted_damage": 3,
                        "move_hits": 2,
                        "is_gone": False,
                    },
                ],
                "hand": [
                    {"name": "Bash", "cost": 2, "type": "ATTACK", "damage": 8, "is_playable": True, "has_target": True},
                    {"name": "Defend", "cost": 1, "type": "SKILL", "is_playable": True, "has_target": False},
                    {"name": "Strike", "cost": 1, "type": "ATTACK", "damage": 6, "is_playable": False, "has_target": True},
                ],
            },
        },
    }


def test_sts_adapter_combat_indexing_and_precomputed_facts():
    adapter = SlayTheSpireAdapter()
    obs = adapter.parse_state(_combat_sample(block=5, monster0_hp=6, monster1_hp=2))
    assert obs.game_id == "slay_the_spire"
    assert obs.screen_type == "COMBAT"
    assert obs.milestone == "combat_start"

    cf = obs.facts["combat"]
    # 12*1 + 3*2 = 18; block=5 -> net=13
    assert cf["incoming_damage"] == 18
    assert cf["net_unblocked_damage"] == 13
    # Bash(8) >= 6+2 -> possible_lethal True
    assert cf["possible_lethal"] is True

    cmds = {spec.command for spec in obs.legal_actions.values()}
    # 1-based card_index (Bash=1, Defend=2; Strike unplayable), 0-based target_index (0, 1)
    assert "PLAY 1 0" in cmds
    assert "PLAY 1 1" in cmds
    assert "PLAY 2" in cmds
    assert not any(c.startswith("PLAY 3") for c in cmds)
    # 0-based potion slot 0 with 0-based targets
    assert "POTION USE 0 0" in cmds
    assert "POTION USE 0 1" in cmds
    # 有能量且有可出牌时不提供 END，避免多牌分摊概率后空过回合
    assert "END" not in cmds


def test_sts_adapter_respects_available_commands_hard_boundary():
    adapter = SlayTheSpireAdapter()
    obs = adapter.parse_state(_combat_sample(avail=["end"]))
    cmds = {spec.command for spec in obs.legal_actions.values()}
    assert cmds == {"END"}


def test_sts_adapter_non_combat_screens_map_reward_shop_rest_event_grid():
    adapter = SlayTheSpireAdapter()
    cases = [
        (
            "MAP",
            ["choose"],
            ["x=1", "x=3"],
            {"next_nodes": [{"symbol": "M", "x": 1, "y": 1}, {"symbol": "E", "x": 3, "y": 1}]},
            {"CHOOSE 0", "CHOOSE 1"},
        ),
        (
            "CARD_REWARD",
            ["choose", "skip"],
            ["Pommel Strike", "Shrug It Off"],
            {"cards": [{"name": "Pommel Strike", "cost": 1, "type": "ATTACK"}, {"name": "Shrug It Off", "cost": 1, "type": "SKILL"}]},
            {"CHOOSE 0", "CHOOSE 1", "SKIP"},
        ),
        (
            "COMBAT_REWARD",
            ["choose", "proceed"],
            ["gold", "card"],
            {"rewards": [{"reward_type": "GOLD", "gold": 25}, {"reward_type": "CARD"}]},
            {"CHOOSE 0", "CHOOSE 1"},
        ),
        (
            "SHOP_SCREEN",
            ["choose", "leave"],
            ["purge", "inflame"],
            {},
            {"CHOOSE 0", "CHOOSE 1", "LEAVE"},
        ),
        (
            "REST",
            ["choose", "proceed"],
            ["rest", "smith"],
            {"rest_options": ["rest", "smith"]},
            {"CHOOSE 0", "CHOOSE 1", "PROCEED"},
        ),
        (
            "EVENT",
            ["choose"],
            ["pray", "leave"],
            {"event_name": "Golden Idol", "options": [{"text": "Take", "disabled": False}, {"text": "Leave", "disabled": False}]},
            {"CHOOSE 0", "CHOOSE 1"},
        ),
        (
            "GRID",
            ["choose", "confirm", "cancel"],
            ["Strike"],
            {"cards": [{"name": "Strike", "cost": 1, "type": "ATTACK"}]},
            {"CHOOSE 0", "CONFIRM"},
        ),
        (
            "HAND_SELECT",
            ["choose", "confirm"],
            ["Defend"],
            {"cards": [{"name": "Defend", "cost": 1, "type": "SKILL"}]},
            {"CHOOSE 0", "CONFIRM"},
        ),
    ]
    for screen, avail, choices, sstate, expected_cmds in cases:
        obs = adapter.parse_state(
            {
                "in_game": True,
                "available_commands": avail,
                "game_state": {
                    "screen_type": screen,
                    "floor": 4,
                    "current_hp": 60,
                    "max_hp": 80,
                    "gold": 120,
                    "choice_list": choices,
                    "screen_state": sstate,
                },
            }
        )
        assert obs.screen_type == screen
        got = {spec.command for spec in obs.legal_actions.values()}
        assert got == expected_cmds, f"{screen}: {got} != {expected_cmds}"


def test_engine_manual_mode_returns_empty_command():
    engine = GamePlayEngine()
    engine.register(SlayTheSpireAdapter())
    assert engine.mode_of("slay_the_spire") == "manual"
    res = asyncio.run(engine.step("slay_the_spire", _combat_sample()))
    assert res["ok"] is True
    assert res["mode"] == "manual"
    assert res["command"] == ""


def test_engine_low_confidence_triggers_system2_then_fallback():
    class _LowConfClient:
        async def choice(self, state, instructions, criteria):
            first_key = next(iter(criteria))
            return DecisionResult(
                value=first_key,
                confidence=0.30,
                probabilities={first_key: 0.30},
                raw={},
            )

    s2_called = []

    def _s2(obs, state_payload, candidates):
        s2_called.append(state_payload)
        return "a2" if "a2" in candidates else next(iter(candidates))

    engine = GamePlayEngine(decision_client=_LowConfClient(), system2_chooser=_s2)
    engine.register(SlayTheSpireAdapter())
    ok, _ = engine.set_mode("slay_the_spire", "auto")
    assert ok
    res = asyncio.run(engine.step("slay_the_spire", _combat_sample()))
    assert res["source"] == "system2"
    assert res["command"] == "PLAY 2"
    assert len(s2_called) == 1

    # 无 system2 且 Jev 异常时自动走 adapter.fallback_action（有可出牌时优先出牌而不是空过）
    class _BoomClient:
        async def choice(self, state, instructions, criteria):
            raise DecisionError("timeout")

    engine2 = GamePlayEngine(decision_client=_BoomClient())
    engine2.register(SlayTheSpireAdapter())
    engine2.set_mode("slay_the_spire", "auto")
    res2 = asyncio.run(engine2.step("slay_the_spire", _combat_sample()))
    assert res2["source"] == "fallback"
    assert res2["command"] == "PLAY 1 0"


def test_engine_anti_loop_masks_after_three_repeats_and_pauses_when_exhausted():
    class _AlwaysFirst:
        async def choice(self, state, instructions, criteria):
            first = next(iter(criteria))
            return DecisionResult(value=first, confidence=0.95, probabilities={first: 0.95}, raw={})

    engine = GamePlayEngine(decision_client=_AlwaysFirst())
    engine.register(SlayTheSpireAdapter())
    engine.set_mode("slay_the_spire", "auto")

    sample = _combat_sample(avail=["play", "end"])
    # 前 3 次允许执行同一动作 PLAY 1 0
    cmds = [
        asyncio.run(engine.step("slay_the_spire", sample))["command"]
        for _ in range(3)
    ]
    assert cmds == ["PLAY 1 0", "PLAY 1 0", "PLAY 1 0"]
    # 第 4 次 PLAY 1 0 被屏蔽，改选其他合法动作
    fourth = asyncio.run(engine.step("slay_the_spire", sample))
    assert fourth["command"] != "PLAY 1 0"
    assert fourth["command"] != ""

    # 仅剩唯一动作且连续 3 次重复后自动切 paused
    only_end = _combat_sample(avail=["end"])
    engine2 = GamePlayEngine(decision_client=_AlwaysFirst())
    engine2.register(SlayTheSpireAdapter())
    engine2.set_mode("slay_the_spire", "auto")
    for _ in range(3):
        r = asyncio.run(engine2.step("slay_the_spire", only_end))
        assert r["command"] == "END"
    paused = asyncio.run(engine2.step("slay_the_spire", only_end))
    assert paused["mode"] == "paused"
    assert paused["command"] == ""
    assert paused["source"] == "loop_paused"


def test_engine_hint_injection_reaches_decision_state_and_tools():
    from services import game_lock
    from tests.support import test_tmp_root

    captured_states = []

    class _CaptureClient:
        async def choice(self, state, instructions, criteria):
            captured_states.append(state)
            first = next(iter(criteria))
            return DecisionResult(value=first, confidence=0.90, probabilities={first: 0.90}, raw={})

    orig_lock = game_lock.LOCK_FILE
    tmp_lock = test_tmp_root() / "gp_hint_test.lock"
    if tmp_lock.exists():
        tmp_lock.unlink()
    game_lock.LOCK_FILE = tmp_lock
    game_play.reset_engine()
    try:
        eng = game_play.get_engine()
        eng.set_decision_client(_CaptureClient())
        ctrl_msg = gp_tools.game_play_control(None, game_id="slay_the_spire", mode="auto")
        assert "auto" in ctrl_msg
        hint_msg = gp_tools.game_play_hint(None, hint="走力量战，别拿诅咒牌", game_id="slay_the_spire")
        assert "走力量战" in hint_msg

        res = game_play.step("slay_the_spire", _combat_sample())
        assert res["ok"] is True
        assert captured_states[-1]["user_hint"] == "走力量战，别拿诅咒牌"

        status_text = gp_tools.game_play_status(None, game_id="slay_the_spire")
        assert "slay_the_spire" in status_text
        assert "auto" in status_text
        assert "走力量战" in status_text
    finally:
        game_play.set_mode("slay_the_spire", "manual")
        game_play.reset_engine()
        game_lock.LOCK_FILE = orig_lock
        if tmp_lock.exists():
            tmp_lock.unlink()


def test_coach_milestone_bubble_respects_cooldown():
    bubbles: list[str] = []
    now = [100.0]
    coach = GameCoach(bubble_sink=bubbles.append, cooldown_seconds=15.0, clock=lambda: now[0])
    adapter = SlayTheSpireAdapter()

    obs = adapter.parse_state(_combat_sample())
    assert coach.maybe_announce(obs) is not None
    assert len(bubbles) == 1

    # 冷却期内不重复刷屏
    now[0] = 105.0
    assert coach.maybe_announce(obs) is None
    assert len(bubbles) == 1

    # 超过 15s 后允许再次播报
    now[0] = 120.0
    assert coach.maybe_announce(obs) is not None
    assert len(bubbles) == 2


def test_routes_game_play_status_mode_and_step():
    import io

    class _FakeHandler:
        def __init__(self, method: str, path: str, body: dict | None = None) -> None:
            self.command = method
            self.path = path
            raw = json.dumps(body or {}, ensure_ascii=False).encode("utf-8")
            self.headers = {"Content-Length": str(len(raw))}
            self.rfile = io.BytesIO(raw)
            self.wfile = io.BytesIO()
            self.status_code = 0
            self.bridge = None

        def send_response(self, code: int) -> None:
            self.status_code = code

        def send_header(self, k: str, v: str) -> None:
            pass

        def end_headers(self) -> None:
            pass

        def send_error(self, code: int) -> None:
            self.status_code = code

        def json(self) -> dict:
            return json.loads(self.wfile.getvalue().decode("utf-8"))

    game_play.reset_engine()
    try:
        h_status = _FakeHandler("GET", "/api/game-play/status")
        router.dispatch(h_status, "GET")
        assert h_status.status_code == 200
        assert "slay_the_spire" in h_status.json()["games"]

        h_mode = _FakeHandler(
            "POST", "/api/game-play/mode", {"game_id": "slay_the_spire", "mode": "manual"}
        )
        router.dispatch(h_mode, "POST")
        assert h_mode.status_code == 200
        assert h_mode.json()["mode"] == "manual"

        h_step = _FakeHandler("POST", "/api/game-play/slay_the_spire/step", _combat_sample())
        router.dispatch(h_step, "POST")
        assert h_step.status_code == 200
        assert h_step.json()["command"] == ""
    finally:
        game_play.reset_engine()


def test_coach_async_narrator_updates_bubble_memo_and_falls_back_on_error():
    import threading

    bubbles: list[str] = []
    done_ok = threading.Event()
    now = [100.0]

    def ok_narrator(payload: dict) -> dict:
        try:
            assert payload["milestone"] == "combat_start"
            return {
                "bubble": "对面要打18，先叠甲稳一手！",
                "strategy_memo": "铁甲战士，优先格挡与力量成长",
            }
        finally:
            done_ok.set()

    coach = GameCoach(
        bubble_sink=bubbles.append,
        narrator=ok_narrator,
        cooldown_seconds=15.0,
        clock=lambda: now[0],
    )
    adapter = SlayTheSpireAdapter()
    obs = adapter.parse_state(_combat_sample())

    coach.maybe_announce(obs, chosen_desc="PLAY Defend")
    assert done_ok.wait(timeout=3.0)
    # 等待工作线程把气泡推入 sink
    for _ in range(50):
        if bubbles:
            break
        import time as _t

        _t.sleep(0.01)
    assert bubbles[-1] == "对面要打18，先叠甲稳一手！"
    assert coach.strategy_memo("slay_the_spire") == "铁甲战士，优先格挡与力量成长"

    # game_over 跳过冷却；narrator 抛异常时自动回退到 MILESTONE_LINES
    done_err = threading.Event()

    def boom_narrator(payload: dict) -> dict:
        try:
            raise RuntimeError("narrator timeout")
        finally:
            done_err.set()

    coach.set_narrator(boom_narrator)
    now[0] = 102.0  # 仍在 15s 冷却内
    over_obs = adapter.parse_state(
        {
            "in_game": True,
            "available_commands": ["proceed"],
            "game_state": {"screen_type": "GAME_OVER", "floor": 10, "current_hp": 0, "max_hp": 80},
        }
    )
    before = len(bubbles)
    coach.maybe_announce(over_obs)
    assert done_err.wait(timeout=3.0)
    for _ in range(50):
        if len(bubbles) > before:
            break
        import time as _t

        _t.sleep(0.01)
    assert len(bubbles) == before + 1
    assert "结束" in bubbles[-1]


def test_game_play_rebuilds_decision_client_when_reused_main_key_changes(make_settings):
    game_play.reset_engine()
    try:
        s1 = make_settings(
            base_url="https://openrouter.ai/api/v1",
            api_key="sk-main-v1",
            decision_base_url="https://openrouter.ai/api/v1",
            decision_api_key="",
            decision_model="typesafe/jev-1.14",
        )
        eng = game_play.get_engine(settings=s1)
        first_client = eng._decision_client
        assert first_client is not None
        assert first_client.api_key == "sk-main-v1"

        s2 = make_settings(
            base_url="https://openrouter.ai/api/v1",
            api_key="sk-main-v2",
            decision_base_url="https://openrouter.ai/api/v1",
            decision_api_key="",
            decision_model="typesafe/jev-1.14",
        )
        eng2 = game_play.get_engine(settings=s2)
        assert eng2 is eng
        assert eng2._decision_client is not first_client
        assert eng2._decision_client is not None
        assert eng2._decision_client.api_key == "sk-main-v2"
    finally:
        game_play.reset_engine()


def test_sts_bridge_stall_recovery_sends_state_and_caps_retries():
    from game_player import sts_bridge

    box = {
        "last_frame_ts": 100.0,
        "in_flight": False,
        "last_had_command": False,
        "retry_count": 0,
    }
    # 空闲不足 20s 不补发
    cmd, _ = sts_bridge._maybe_wake_action("auto", "auto", box, 115.0)
    assert cmd is None

    # 空闲满 20s，触发第 1 次补发 STATE
    cmd1, reason1 = sts_bridge._maybe_wake_action("auto", "auto", box, 121.0)
    assert cmd1 == "STATE"
    assert "stall_retry#1" in reason1
    assert box["retry_count"] == 1

    # 再过 20s，触发第 2 次补发 STATE
    cmd2, reason2 = sts_bridge._maybe_wake_action("auto", "auto", box, 142.0)
    assert cmd2 == "STATE"
    assert "stall_retry#2" in reason2
    assert box["retry_count"] == 2

    # 达到上限（2 次）后不再无限重试
    cmd3, _ = sts_bridge._maybe_wake_action("auto", "auto", box, 200.0)
    assert cmd3 is None
