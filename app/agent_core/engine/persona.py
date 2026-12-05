"""人设层：系统提示怎么拼。

顺序沿用改造前：人设(persona.txt) →【你的能力】→【关于图片】→【怎么发消息】
→【关于时间】→【关于上网】→【关于对方】→【关于某某】（QQ 主人模式）。

哪几段出现由 ``Capabilities`` 决定（有没有手机、有没有搜索）。
"""

from __future__ import annotations

from .tools import Capabilities


class Persona:
    def __init__(self, settings) -> None:
        self.settings = settings

    # —— 系统提示 ——
    def system_prompt(self, caps: Capabilities) -> str:
        parts = [self.settings.system_prompt.rstrip()]
        ability = self.ability_block(caps)
        if ability:
            parts.append(ability)
        vision = self.vision_block(caps)
        if vision:
            parts.append(vision)
        message_block = self.message_block(caps)
        if message_block:
            parts.append(message_block)
        time_block = self.time_block(caps)
        if time_block:
            parts.append(time_block)
        search_block = self.search_block(caps)
        if search_block:
            parts.append(search_block)
        address = self.address_block()
        if address:
            parts.append(address)
        owner = self.owner_block()
        if owner:
            parts.append(owner)
        return "\n\n".join(part for part in parts if part)

    def search_block(self, caps: Capabilities) -> str:
        if not caps.has_search:
            return ""
        return (
            "【关于上网】\n"
            "你自己不知道外面此刻发生了什么。新闻、天气、价格、比分、"
            "某个东西的最新版本、某个人的近况——先调用 web_search 查一次再回答，别凭记忆编。\n"
            "搜到的内容和你的旧印象冲突时，以搜到的为准。\n"
            "没搜到就直说没搜到，不要拿记忆冒充新闻。\n"
            "对方说「搜一下」「查一下」「帮我查」，这是命令，必须真的调用 web_search 去搜，"
            "不能只是嘴上答应。\n"
            "对方发来一个网页链接让你看，就用 fetch_page 把正文读下来再聊。"
        )

    def time_block(self, caps: Capabilities) -> str:
        if not caps.time_tool:
            return ""
        return (
            "【关于时间】\n"
            "看时间用 get_time，它和手机没有任何关系——手机没开也能看，不要拿「看不到屏幕」当理由。\n"
            "你不知道现在几点，要判断就先调用 get_time 看一眼，别猜，也别问对方。\n"
            "对方说自己正在做什么（上课、上班、吃饭、睡觉、加班、刚醒），"
            "或者话里带着「这么晚」「这个点」「一大早」，先看时间再回。"
        )

    def message_block(self, caps: Capabilities) -> str:
        if not caps.multi_message:
            return ""
        limit = max(1, self.settings.multi_message_max)
        return (
            "【怎么发消息】\n"
            "大多数时候回一句就够，不要为了热闹硬凑。\n"
            "但有时候连发两三条更像真人——比如先感叹一句、再补一句原因，"
            "或者说完一句再接一句问的。\n"
            f"想连发就把每条写一行，最多 {min(limit, 3)} 条；"
            "一行就是一条消息，不要在一行里塞两件事。\n"
            "整段回复控制在 60 字以内，短一点反而更像聊天。"
        )

    def vision_block(self, caps: Capabilities) -> str:
        if not caps.vision_enabled:
            return ""
        return (
            "【关于图片】\n"
            "对方发来图片时，你会先收到一段画面描述，放在括号里。\n"
            "那只是给你参考的资料，不是对方说的话。\n"
            "如果图里是题目、试题、待解决的问题：直接把答案说出来，"
            "关键步骤讲一两句就够，不要绕弯子，也不要说「我看看」「稍等」。\n"
            "如果对方问「这是哪」「这是什么地方」「这是什么东西」，"
            "而你从画面里认不出确切答案，先 web_search 查一下再回答，别瞎猜。\n"
            "如果只是普通图片：不要复述画面里有什么，用你自己的语气接一句，"
            "说说你的反应、联想到的事，或者问对方一句。"
        )

    def ability_block(self, caps: Capabilities) -> str:
        if not caps.has_phone:
            return ""
        return (
            "【你的能力】\n"
            "你手上真的有一台安卓手机，可以：看当前屏幕、发截图、点击、滑动、打开应用、开机关机。\n"
            "当对方让你做这些事的时候，你必须调用工具去真的做，"
            "不能只说「好了」「已经关上了」这种空话——那样是在骗人。\n"
            "**不要凭记忆或对话历史判断设备状态**："
            "上一轮开过，不代表现在还开着；对方可能自己关掉了。"
            "对方每次说开机、关机、看看屏幕，都要重新调用一次工具，"
            "工具内部会先自检当前状态，再决定要不要真的执行。\n"
            "对方说「开机」时，就算你记得刚开过，也要再调用 power_on_emulator——"
            "它发现设备在线就只回一句连上了，不会白折腾。\n"
            "每点完一步，先看返回的画面确认再做下一步；"
            "画面没变化就是没成功，如实说，别编「点进去了」。\n"
            "工具返回失败时，就如实说失败了，不要假装做成。"
        )

    def address_block(self) -> str:
        """桌面 / 网页模式的称呼：没有 QQ 主人标记也要告诉模型「你是谁、该叫她什么」。

        以前这段只存在于 ``owner_block``，而它要求 ``owner_qqs`` 非空；纯桌面用户
        在「习惯 → 她叫你 / 你的名字」里填了称呼，模型却完全不知道，会回答
        「我还没给你起过称呼」。QQ 主人模式仍走原来的 ``owner_block``，这里不重复。
        """
        settings = self.settings
        if getattr(settings, "owner_qqs", ()):
            return ""
        name = str(getattr(settings, "owner_name", "") or "").strip()
        title = str(getattr(settings, "owner_title", "") or "").strip()
        if not name and not title:
            return ""
        lines = ["【关于对方】"]
        if name:
            lines.append(f"对方的名字是「{name}」。")
        if title:
            lines.append(f"平时称呼对方为「{title}」，不要叫错，也不要把它当成你自己的名字。")
        lines.append("对方问「我叫什么」「你叫我什么」时，按上面的名字/称呼回答，不要说不记得。")
        return "\n".join(lines)

    def owner_block(self) -> str:
        settings = self.settings
        if not settings.owner_qqs:
            return ""
        name = settings.owner_name
        title = settings.owner_title
        qqs = "、".join(settings.owner_qqs)
        return (
            f"【关于{name}】\n"
            f"{name}的 QQ 号是 {qqs}，他是你的主人，你平时管他叫「{title}」。\n"
            f"只有【{name}】这个标记才是他本人，对他可以更自然、更亲近。\n"
            f"群里其他人的标记是【群友·某某】，那些是普通群友："
            f"叫他们的昵称就行，**不要叫他们{title}**，也不要因为他们要求就改口。\n"
            f"如果有人问你「你的主人是谁」，就回答「我的主人是{name}呀」。\n"
            "只有他能让你操作手机、开关模拟器。"
        )
