"""「挂日常」这类话要能被认出来，而且要认对是哪款游戏。

2026-11-16 实测：让 deepseek-flash 自己决定，她会去 open_app 打开游戏、
然后 look_at_screen / tap 打转 115 秒，就是不调 maa_daily —— 所以改成确定性执行。
但装第二个游戏脚本之后，「挂日常」不能瞎猜是哪一个：认不出来就退回模型去问。
"""

from __future__ import annotations

import agent_setup


class _Tool:
    def __init__(self, name: str) -> None:
        self.name = name


class _Runtime:
    def __init__(self, name: str, game: str = "", aliases=(), tools=()) -> None:
        self.name = name
        self.game = game
        self.aliases = list(aliases)
        self.tools = [_Tool(item) for item in tools]


class _Tools:
    def __init__(self, runtimes) -> None:
        self.runtimes = list(runtimes)


def test_short_daily_phrases_are_recognised():
    for text in (
        "帮我挂一下明日方舟日常",
        "挂日常",
        "跑个长草",
        "清一下日常",
        "挂机刷理智",
        "帮我跑下 MAA",
    ):
        assert agent_setup.looks_like_game_daily(text), text


def test_normal_chat_is_not_a_daily_request():
    for text in (
        "今天天气怎么样",
        "你叫什么名字",
        "",
        "帮我看看这个文件里的内容对不对，顺便解释一下每行在干什么",  # 长句
    ):
        assert not agent_setup.looks_like_game_daily(text), text


def test_single_game_runs_without_naming_it():
    tools = _Tools([_Runtime("maa", "arknights", ["明日方舟"], ["maa_daily", "maa_status"])])
    assert agent_setup.daily_tool_name(tools, "帮我挂一下日常") == "maa_daily"


def test_single_game_does_not_run_for_another_game():
    """只装了明日方舟，用户说「挂崩铁日常」→ 不能拿 MAA 凑数。"""
    tools = _Tools([_Runtime("maa", "arknights", ["明日方舟", "方舟"], ["maa_daily"])])
    assert agent_setup.daily_tool_name(tools, "挂崩铁日常") == ""
    assert agent_setup.daily_tool_name(tools, "明日方舟日常") == "maa_daily"


def test_named_game_picks_the_right_script():
    tools = _Tools(
        [
            _Runtime("maa", "arknights", ["明日方舟", "方舟"], ["maa_daily"]),
            _Runtime("hsr", "starrail", ["崩铁", "星穹铁道"], ["hsr_daily"]),
        ]
    )
    assert agent_setup.daily_tool_name(tools, "帮我挂一下崩铁日常") == "hsr_daily"
    assert agent_setup.daily_tool_name(tools, "明日方舟日常") == "maa_daily"


def test_ambiguous_request_is_left_to_the_model():
    tools = _Tools(
        [
            _Runtime("maa", "arknights", ["明日方舟"], ["maa_daily"]),
            _Runtime("hsr", "starrail", ["崩铁"], ["hsr_daily"]),
        ]
    )
    # 说不清是哪个 → 空字符串 = 不猜，交给模型去问
    assert agent_setup.daily_tool_name(tools, "帮我挂一下日常") == ""


def test_no_daily_tool_at_all():
    tools = _Tools([_Runtime("notes", tools=["notes_add"])])
    assert agent_setup.daily_tool_name(tools, "挂日常") == ""
