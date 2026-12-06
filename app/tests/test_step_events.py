"""任务过程（思考/工具/命令）的结构化事件。"""

from __future__ import annotations

from collections import deque

from agent_core.session import Conversation
from services import chat_bridge
from services import session_service


def test_step_kind_maps_known_tools():
    assert chat_bridge.step_kind("PowerShell") == "shell"
    assert chat_bridge.step_kind("FileSystem") == "file"
    assert chat_bridge.step_kind("Scrape") == "web"
    assert chat_bridge.step_kind("Snapshot") == "desktop"
    assert chat_bridge.step_kind("m7a_daily") == "game"
    assert chat_bridge.step_kind("maa_status") == "game"
    assert chat_bridge.step_kind("remember") == "memory"
    assert chat_bridge.step_kind("unknown_tool") == "tool"


def test_step_args_redacts_secrets_and_keeps_one_line():
    call = {
        "function": {
            "name": "PowerShell",
            "arguments": '{"command": "echo hi", "api_key": "sk-secret", "password": "pw"}',
        }
    }
    brief, full = chat_bridge.step_args(call)
    assert "echo hi" in brief
    assert "sk-secret" not in brief and "sk-secret" not in full
    assert "***" in brief
    assert "\n" in full  # 展开版是一行一个参数


def test_step_failure_and_summary():
    assert chat_bridge.step_failed("出错：找不到文件") is True
    assert chat_bridge.step_failed("失败") is True
    assert chat_bridge.step_failed("Unknown tool: 'X'") is True
    assert chat_bridge.step_failed("已完成") is False
    assert chat_bridge.step_summary("第一行\n第二行") == "第一行 第二行"


def test_format_history_keeps_step_records():
    steps = [{"id": 1, "kind": "desktop", "label": "桌面操作", "status": "done"}]

    class _Conversation:
        turns = deque([
            {"role": "user", "content": "打开浏览器"},
            {"role": "assistant", "content": "好了", "steps": steps},
        ])

    items = session_service.format_history(_Conversation())
    assert items[-1]["steps"] == steps


def test_conversation_roundtrip_keeps_steps():
    conv = Conversation.from_dict({
        "key": "web:test",
        "turns": [{
            "role": "assistant",
            "content": "好了",
            "steps": [{"id": 1, "kind": "shell", "label": "运行命令", "status": "done"}],
        }],
    })
    assert conv.turns[0]["steps"][0]["kind"] == "shell"
    assert conv.to_dict()["turns"][0]["steps"][0]["label"] == "运行命令"
