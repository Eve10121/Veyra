"""给模型用的工具定义。

阶段一只有 look_at_screen（只看）。
阶段二加上 tap / swipe / open_app / press_key，让她真的能动手。
"""

from __future__ import annotations

from typing import Any

LOOK_AT_SCREEN = {
    "type": "function",
    "function": {
        "name": "look_at_screen",
        "description": (
            "看一眼你手上这台手机的当前屏幕。**这张图只有你自己能看到，不会发给对方**。"
            "在你不确定当前界面、或者做完一步想确认结果、需要控件坐标时调用。"
        ),
        "parameters": {"type": "object", "properties": {}},
    },
}

SEND_SCREENSHOT = {
    "type": "function",
    "function": {
        "name": "send_screenshot",
        "description": (
            "把当前手机屏幕的截图发给对方。"
            "**只有在对方明确要求看截图时**（比如「发张截图给我」「截图看看」「给我看看屏幕」）才调用，"
            "不要主动发。"
        ),
        "parameters": {"type": "object", "properties": {}},
    },
}

TAP = {
    "type": "function",
    "function": {
        "name": "tap",
        "description": (
            "点击屏幕上的某个坐标。坐标要用 look_at_screen 返回的控件列表里的数值，不要自己估。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "x": {"type": "integer", "description": "横坐标"},
                "y": {"type": "integer", "description": "纵坐标"},
            },
            "required": ["x", "y"],
        },
    },
}

SWIPE = {
    "type": "function",
    "function": {
        "name": "swipe",
        "description": "在屏幕上滑动。纵向滑动用来滚动列表，横向滑动用来翻页。",
        "parameters": {
            "type": "object",
            "properties": {
                "x1": {"type": "integer"},
                "y1": {"type": "integer"},
                "x2": {"type": "integer"},
                "y2": {"type": "integer"},
                "duration": {
                    "type": "integer",
                    "description": "滑动时长（毫秒），推荐 150~250，太长会被当成按住不放",
                },
            },
            "required": ["x1", "y1", "x2", "y2"],
        },
    },
}

OPEN_APP = {
    "type": "function",
    "function": {
        "name": "open_app",
        "description": (
            "打开一个应用。参数填应用名（比如「哔哩哔哩」「微信」「设置」）或包名都行，"
            "不知道包名就直接填中文名。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "package": {"type": "string", "description": "应用名或包名"},
            },
            "required": ["package"],
        },
    },
}

PRESS_KEY = {
    "type": "function",
    "function": {
        "name": "press_key",
        "description": "按手机上的实体键：home 回桌面、back 返回上一页、enter 确认。",
        "parameters": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "enum": ["home", "back", "enter"]},
            },
            "required": ["key"],
        },
    },
}

SEARCH_MEMORY = {
    "type": "function",
    "function": {
        "name": "search_memory",
        "description": (
            "在更早的聊天记录里翻找。当前对话里想不起某件事、"
            "对方提到「上次那个」「之前说过的」时，用它按关键词搜索。"
            "关键词用名词，比如「电影」「猫」「生日」，不要整句话。"
            "没找到就如实说没找到，不要编。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "要搜索的关键词"},
            },
            "required": ["query"],
        },
    },
}

# 2026-11-16：用户要求把「操控手机」的工具直接删掉（看屏幕/截图/点击/滑动/开应用/按键）。
# 她拿这些只会乱点（实测开好机后 open_app + look_at_screen 打转 115 秒），
# 游戏交给扩展（MAA 之类），手机只保留「开机关机」。
# 处理函数还留在 agent\tools.py（pre_actions 的确定性指令仍可用），只是不再下发给模型。
SCREEN_TOOLS: list[dict] = []

MEMORY_TOOLS: list[dict] = [SEARCH_MEMORY]

WEB_SEARCH = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": (
            "上网搜一次。遇到这些情况先搜，不要凭记忆答："
            "对方说「搜一下」「查一下」「帮我查」——这是明确命令，必须搜；"
            "今天发生的事、新闻、价格、天气、赛事比分、某个东西的最新版本、"
            "对方问「这是哪」「这是什么」，而图里的东西你不确定；"
            "任何你不确定的事实。"
            "搜到的结果和你的记忆冲突时，以搜索结果为准；找不到就说没找到，不要编。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "搜索词，像在搜索引擎里输入的那样，用名词和关键信息",
                }
            },
            "required": ["query"],
        },
    },
}

FETCH_PAGE = {
    "type": "function",
    "function": {
        "name": "fetch_page",
        "description": (
            "把一个网页的正文抓下来读。"
            "对方发来一个链接让你看看、或者搜索结果里某条需要细读时调用。"
            "只能读 HTTP/HTTPS 网页；视频、图片、需要登录的内容读不了。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "网页地址"},
            },
            "required": ["url"],
        },
    },
}

GET_TIME = {
    "type": "function",
    "function": {
        "name": "get_time",
        "description": (
            "看现在几点、今天几号、星期几。"
            "遇到这些情况先调用它，再决定怎么回：对方问你时间；"
            "对方说自己正在做什么（上课、上班、吃饭、睡觉、加班、刚起床、在通勤）；"
            "对方话里带着「这么晚」「这个点」「一大早」这类说法；"
            "或者你自己拿不准现在是什么时候。不要凭感觉猜。"
        ),
        "parameters": {"type": "object", "properties": {}},
    },
}

WATCH_VIDEO = {
    "type": "function",
    "function": {
        "name": "watch_video",
        "description": (
            "看一个 B 站视频：抓标题、简介、标签、热门评论和弹幕，理解它在讲什么。"
            "对方发来 b23.tv 短链、BV 号，或者说「你看这个视频」「这个视频讲了啥」时调用。"
            "看完用你自己的话聊，别把标题和简介原样念出来。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "视频链接或 BV 号",
                }
            },
            "required": ["url"],
        },
    },
}

POWER_ON = {
    "type": "function",
    "function": {
        "name": "power_on_emulator",
        "description": (
            "打开那台安卓手机（真正把虚拟机拉起来并连上 adb）。"
            "对方说「开机」「把手机打开」「把模拟器打开」时**必须调用它**，"
            "哪怕你记得刚开过也要调——设备可能被对方关掉了，只有它知道真实状态。"
            "只是打开某个 App 请用 open_app。"
        ),
        "parameters": {"type": "object", "properties": {}},
    },
}

POWER_OFF = {
    "type": "function",
    "function": {
        "name": "power_off_emulator",
        "description": (
            "关闭整台安卓模拟器（相当于把手机关机）。"
            "对方说「关机」「关掉模拟器」「把模拟器关了」「把手机关了」时，"
            "**必须调用它**去真的关，不要只回一句「已经关了」。"
            "关掉某个 App 不要用这个，用 press_key 的 back 或 home。"
        ),
        "parameters": {"type": "object", "properties": {}},
    },
}

ACTION_TOOLS: list[dict] = [
    POWER_ON,
    POWER_OFF,
]

# 这些工具名需要转换成 Action 能理解的形式
KEY_ACTIONS = {"home", "back"}


def all_calls(message: dict) -> list[dict[str, Any]]:
    return [call for call in (message.get("tool_calls") or []) if isinstance(call, dict)]


def look_calls(message: dict) -> list[dict[str, Any]]:
    result = []
    for call in all_calls(message):
        if str(((call.get("function") or {}).get("name"))) == "look_at_screen":
            result.append(call)
    return result


def tool_names(message: dict) -> list[str]:
    return [str(((call.get("function") or {}).get("name"))) for call in all_calls(message)]
