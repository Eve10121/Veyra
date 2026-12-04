"""时间技能：看现在几点。

这里演示了技能的完整写法——只要这个文件在 skills/ 里，
机器人就有 get_time 这个工具，dispatcher 一行都不用改。
"""

from __future__ import annotations

from agent_core.skill import tool


@tool(
    "get_time",
    description=(
        "看现在几点、今天几号、星期几。"
        "对方问你时间、聊到几点、早上晚上、饭点、熬夜，"
        "或者你自己拿不准现在是什么时候，就先调用它，别凭感觉猜。"
    ),
    requires=lambda settings: settings.time_tool,
)
async def get_time(ctx) -> str:
    return f"现在是 {ctx.dispatcher._time_text()}"
