"""任务过程（思考/工具/命令）的结构化事件。"""

from __future__ import annotations

from collections import deque

from agent_core.engine.context import Stimulus
from agent_core.session import Conversation
from services import chat_bridge
from services import session_service
from tests.support_agent import AgentHarness, FakeLLM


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


async def test_post_images_note_reaches_model_but_not_history(make_settings):
    note = chat_bridge.post_images_note(2)
    assert "自动附带 2 张任务截图" in note
    assert "不需要调用截图工具" in note
    assert chat_bridge.post_images_note(0) == ""
    llm = FakeLLM("结果和截图都发给你了")
    harness = AgentHarness(make_settings(), llm)
    stim = Stimulus(
        session_key="private:20001",
        text="（事件·明日方舟日常）日常跑完了",
        extra_note=note,
    )
    reply = await harness.agent.turn(stim, harness.channel, harness.conversation())
    assert reply.text == "结果和截图都发给你了"
    prompt = llm.seen[0][-1]["content"]
    assert isinstance(prompt, str) and "自动附带 2 张任务截图" in prompt
    # 历史里只保留干净的事件文本，不把内部系统提示露给用户
    assert "系统提示" not in harness.conversation().turns[0]["content"]
