"""Bridge 拆分后的核心服务单元测试（EventBus / PetController / ProactiveRunner / SessionService）。"""

from __future__ import annotations

import asyncio
import threading
from unittest.mock import patch

from agent_core.session import Conversation
from services.event_bus import EventBus
from services.pet_controller import (
    PET_CMD_QUEUE_MAX,
    PetController,
    compose_pet_event_text,
    decode_pet_cmd_arg,
    encode_pet_cmd_arg,
    mouth_ms_for,
    tool_status_for,
)
from services.proactive_runner import ProactiveRunner
from services.session_service import format_history


def _make_pet(emitted: list[dict] | None = None, submitted: list[str] | None = None) -> PetController:
    return PetController(
        emit=(lambda ev: emitted.append(ev)) if emitted is not None else (lambda _ev: None),
        submit=(lambda text: (submitted.append(text), (True, ""))[1]) if submitted is not None else (lambda _t: (True, "")),
        focus_main=lambda: True,
        request_shutdown=lambda: None,
    )


def test_event_bus_broadcast_and_unlisten():
    bus = EventBus()
    ch1 = bus.listen()
    ch2 = bus.listen()
    assert bus.listener_count() == 2

    bus.emit({"type": "ping", "v": 1})
    assert ch1.get_nowait() == {"type": "ping", "v": 1, "_seq": 1}
    assert ch2.get_nowait() == {"type": "ping", "v": 1, "_seq": 1}

    bus.unlisten(ch1)
    assert bus.listener_count() == 1
    bus.emit({"type": "ping", "v": 2})
    assert ch1.empty()
    assert ch2.get_nowait() == {"type": "ping", "v": 2, "_seq": 2}
    assert bus.replay_since(1)[0] == [{"type": "ping", "v": 2, "_seq": 2}]
    assert bus.replay_since(1)[1] is False


def test_pet_protocol_helpers():
    assert mouth_ms_for("") == 0
    assert mouth_ms_for("hi") == 500
    assert mouth_ms_for("你好世界！" * 20) == 5000

    encoded = encode_pet_cmd_arg({"q": "今天吃什么？", "o1": "拉面", "empty": ""})
    decoded = decode_pet_cmd_arg(encoded)
    assert decoded == {"q": "今天吃什么？", "o1": "拉面"}

    assert compose_pet_event_text({}) == ""
    assert compose_pet_event_text({"poke": 1}) == "（互动）主人刚戳了你一下。"
    assert compose_pet_event_text({"poke": 2, "pat": 1}) == "（互动）主人刚戳了你 2 下；温柔地摸了摸你的头。"
    assert compose_pet_event_text({"poke:head": 3}) == "（互动）主人连续戳了你 3 下（头顶）。"
    assert compose_pet_event_text({"poke:face": 1, "poke:body": 2}) == "（互动）主人刚戳了你一下（脸颊）；连续戳了你 2 下（身体）。"

    assert tool_status_for("web_search") == "search"
    assert tool_status_for("recall_fact") == "memory"
    assert tool_status_for("screenshot") == "look"
    assert tool_status_for("run_shell") == "work"


def test_pet_cmd_queue_order_and_clear():
    pet = _make_pet()
    for idx in range(PET_CMD_QUEUE_MAX + 3):
        pet.publish_cmd("act", action=f"a{idx}", ms=100)

    seen_actions = []
    seen_seqs = []
    for _ in range(PET_CMD_QUEUE_MAX):
        cmd, seq, arg = pet.cmd_view()
        assert cmd == "act"
        seen_seqs.append(seq)
        seen_actions.append(decode_pet_cmd_arg(arg)["action"])

    assert seen_actions == [f"a{i}" for i in range(3, PET_CMD_QUEUE_MAX + 3)]
    assert seen_seqs == list(range(1, PET_CMD_QUEUE_MAX + 1))

    pet.publish_cmd("input")
    pet.clear_cmd()
    cmd, seq, arg = pet.cmd_view()
    assert cmd == ""
    assert arg == ""
    assert seq == PET_CMD_QUEUE_MAX + 1


def test_pet_quiet_and_bubble_and_status():
    pet = _make_pet()
    assert pet.quiet(-5)["minutes"] == 0.0
    assert pet.quiet_left() == 0.0

    capped = pet.quiet(99999)
    assert capped["minutes"] == 1440.0
    assert pet.quiet_left() > 1400.0
    pet.quiet(0)
    assert pet.quiet_left() == 0.0

    pet.note_status("search")
    pet.publish_bubble("早上好呀")
    seq, bubble, status = pet.state_view()
    assert seq == 1
    assert bubble == "早上好呀"
    assert status == "search"

    pet.note_status("invalid_status")
    assert pet.state_view()[2] == ""
    cmd, _, arg = pet.cmd_view()
    assert cmd == "mouth"
    assert int(decode_pet_cmd_arg(arg)["ms"]) >= 500


def test_pet_note_tool_emits_and_updates_status():
    emitted: list[dict] = []
    pet = _make_pet(emitted=emitted)
    pet.note_tool("web_search")
    assert pet.state_view()[2] == "search"
    assert emitted == [{"type": "tool", "name": "web_search"}]


def test_proactive_runner_tray_notice_and_unread():
    loop = asyncio.new_event_loop()
    try:
        runner = ProactiveRunner(
            sessions=None,
            loop=loop,
            busy=threading.Lock(),
            get_active_key=lambda: "web:main",
            get_settings=lambda: None,
            get_agent=lambda: None,
            get_mode=lambda _k: "chat",
            apply_persona=lambda _m, _k: None,
            make_channel=lambda: None,
            emit=lambda _ev: None,
            publish_pet_bubble=lambda _t: None,
            quiet_left=lambda: 0.0,
            run_extension_turn=lambda _t, _s: None,
        )
        assert runner.tray_notice(since=-1) == {"id": 0, "text": ""}
        with patch("services.proactive_runner.push_relay.notify_async"):
            runner.set_tray_notice("  你好\n世界  ", source="test")
        notice = runner.tray_notice(since=0)
        assert notice == {"id": 1, "text": "你好 世界", "source": "test"}
        assert runner.tray_notice(since=1) == {"id": 1, "text": ""}

        runner._unread["web:other"] = 2
        assert runner.unread_for("web:other") == 2
        runner.clear_unread("web:other")
        assert runner.unread_for("web:other") == 0
    finally:
        loop.close()


def test_session_service_format_history_events_and_emotions():
    conv = Conversation(key="web:test")
    conv.turns.extend(
        [
            {"role": "user", "content": "（事件·timer）到点了"},
            {
                "role": "assistant",
                "content": "知道啦[[emotion:happy]]",
                "emotion": "happy",
                "archived": True,
                "display_only": True,
                "images": [{"id": "pic1.png", "mime": "image/png"}],
            },
        ]
    )
    items = format_history(conv)
    assert items[0] == {"id": 0, "role": "event", "source": "timer", "text": "（事件·timer）到点了"}
    assert items[1] == {
        "id": 1,
        "role": "assistant",
        "text": "知道啦",
        "display_only": True,
        "emotion": "happy",
        "archived": True,
        "images": ["/api/media/pic1.png"],
    }

    conv.add_user("（事件·timer）第二次提醒", at=1700000000)
    conv.add_assistant("收到")
    conv.add_display("user", "打开浏览器", at=1700000300)
    restored = Conversation.from_dict(conv.to_dict())
    history = format_history(restored)
    assert all("at" not in item for item in history[:2])
    assert history[2]["role"] == "event" and history[2]["at"] == 1700000000
    assert history[3]["at"] == conv.turns[3]["at"] > 0
    assert history[4]["at"] == 1700000300
    assert all("at" not in message for message in restored.build_messages(""))


def test_chat_web_reexports_and_facade():
    import chat_web

    assert chat_web.SESSION_KEY == "web:main"
    assert chat_web.DESKTOP_KEY == "desk:scratch"
    assert "happy" in chat_web.PET_ACTIONS
    assert callable(chat_web.mouth_ms_for)
    assert callable(chat_web.bot_name)
    assert hasattr(chat_web.Bridge, "active_key")
    assert hasattr(chat_web.Bridge, "pet_url")
