"""提示词规矩、情绪标记包装与搜索查询词清洗。"""

from __future__ import annotations

import re

# 每轮都要生效的行为规矩（2026-11-29 修）。
# 2026-10-27 用户实测两个毛病：
#   1. 她"答应查却不调工具"——只回一句「我查一下，稍等」，这一轮就结束了；
#   2. 她把上一轮的工具结果当"现在"复述（14:42 查的盐城天气，14:53 直接当成实时）。
# `agent\` 是只读的，所以约束只能写在提示词里。
TURN_RULES = """【查东西的规矩】
- **问天气就直接调 `get_weather`（city 传地名），别先回话** —— 它比 web_search 快、也不要搜索费。新闻、价格、网页内容这类才用 `web_search`。
- 工具结果前面会带【查询于 月-日 时:分:秒】，那是取数时刻。用户问的是「现在/今天」，而你手里那条不是这一轮刚查的，就必须重新调用工具，别把旧结果当实时。
- 消息里出现「系统已经替你搜好了」时，那就是这一轮刚查回来的结果：直接用它回答，别再说「我没查」，也别重复调用 web_search。
- 本轮既没有亲自调用工具、消息里也没有「系统已经替你搜好了」，就不要给出具体的实时数值（温度、价格、比分、股价…）；不确定就说不确定。
- 工具失败或查不到，直说没查到，不要编。

【做完了怎么收尾】
- 你替他**动了手**（跑脚本、开程序、点东西、查东西、挂日常…）之后，先**一句话说清结果**：成了没有、哪一步没成。
- 然后**问一句**要不要接着做，比如「还要我干别的吗」「要不要把那步再试一次」。
  这一句不算客套，也不算「总用问句结尾」——只在收尾时用一次。
- 只有你真的动了手才这么问；纯聊天不要。
- 说结果时别带设备、屏幕、网络、加载这类词（人设里本来就禁止），说「那步没跑成」就够了。"""

# 情绪标记（2026-11-29 全局启用）：回话末尾带一个 `[[emotion:标签]]`。
EMOTION_RULES = """【情绪标记】
- 回话的最后带一个情绪标记，格式必须是 `[[emotion:标签]]`，标签只能是：happy（开心）、shy（害羞）、sad（难过）、angry（有点恼）、excited（兴奋）。
- 没有明显情绪就不带（默认平静）；一条回复最多一个，放在整句最末、标点之后。
- 标记由系统剥掉再显示和朗读，正文里不要解释它，也不要写别的方括号标记。"""

MAIN_SESSION_KEY = "web:main"

_NAME_RE = re.compile(r"【角色名字】\s*([^\n【]+)")
_LEAD_JUNK = "，,、。.：:；;!！?？ \t　"
_LEAD_WORDS = ("再", "还", "也", "就", "然后", "那个", "你", "你们")


def emotion_rules() -> str:
    """情绪标记规则：所有会话都带（2026-11-29 用户要求全局生效）。"""
    return EMOTION_RULES


def wrap_system_prompt(persona, rules: str):
    """把 `rules` 固定排在系统提示的**最后一段**。"""
    if not rules:
        return persona
    inner = persona.system_prompt

    def _wrapped(caps, _inner=inner, _rules=rules):
        return f"{_inner(caps)}\n\n{_rules}"

    persona.system_prompt = _wrapped  # type: ignore[method-assign]
    return persona


def turn_rules_for(key: str, main_key: str = MAIN_SESSION_KEY) -> str:
    """这一轮要不要带行为规矩：只给主对话；角色扮演会话返回空串。"""
    return TURN_RULES if str(key or "") == str(main_key or "") else ""


def compose_system_prompt(base: str, ext_prompt: str) -> str:
    """人设 + 扩展的环境说明 + 行为规矩。"""
    parts = [base or "", ext_prompt or "", TURN_RULES]
    return "\n\n".join(part.strip() for part in parts if part and part.strip())


def bot_display_name(settings) -> str:
    """从人设第一段的【角色名字】里取名字；取不到就空。"""
    match = _NAME_RE.search(getattr(settings, "system_prompt", "") or "")
    return match.group(1).strip() if match else ""


def clean_search_query(query: str, name: str = "") -> str:
    """洗掉查询词里的机器人名字、开头的口头语和多余标点。

    洗空了就退回原样——宁可搜一个脏词，也不能搜空字符串。
    """
    original = str(query or "").strip()
    text = original
    if name:
        text = text.replace(name, " ")
    text = text.strip(_LEAD_JUNK)
    changed = True
    while changed and text:
        changed = False
        text = text.lstrip(_LEAD_JUNK)
        for word in _LEAD_WORDS:
            if text.startswith(word) and len(text) > len(word):
                text = text[len(word):].lstrip(_LEAD_JUNK)
                changed = True
                break
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text or original
