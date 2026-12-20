"""运行时轮次守卫与兜底补丁：预搜索闸门、工具标记守卫、身体/桌面/开机/日常兜底。"""

from __future__ import annotations

import logging

from services import session_mode

logger = logging.getLogger("agent_setup")

# —— 扩大"要不要搜"的判定 ——
EXTRA_SEARCH_HINTS = (
    "天气",
    "气温",
    "几度",
    "多少度",
    "带伞",
    "下雨",
    "汇率",
    "股价",
    "比分",
    "油价",
    "新闻",
    "比特币",
    "多少",
)
_HINTS_PATCHED = False
_AUTO_SEARCH_DISABLED = False
_PRE_ACTIONS_GATED = False


def disable_auto_search() -> None:
    """关掉 `agent\\pre_actions.py` 的自动预搜索（幂等，改的是内存里的方法）。"""
    global _AUTO_SEARCH_DISABLED
    if _AUTO_SEARCH_DISABLED:
        return
    try:
        from agent_core.engine.pre_actions import PreActions

        async def _never(self, stim, text, conversation, actions):  # noqa: ANN001
            return ""

        PreActions.auto_search = _never
        _AUTO_SEARCH_DISABLED = True
        logger.info("自动预搜索已关闭（改用 nudge + 模型自己调 web_search）")
    except Exception:  # noqa: BLE001 - 关不掉也不能影响启动
        logger.warning("关闭自动预搜索失败", exc_info=True)


def gate_pre_actions() -> None:
    """给「系统替她先动手」的预动作加一道模式闸门（幂等）。"""
    global _PRE_ACTIONS_GATED
    if _PRE_ACTIONS_GATED:
        return
    try:
        from agent_core.engine.pre_actions import PreActions

        def _wrap(name: str, empty):
            real = getattr(PreActions, name)

            async def guarded(self, *args, **kwargs):  # noqa: ANN001
                if session_mode.is_chat():
                    return empty
                return await real(self, *args, **kwargs)

            setattr(PreActions, name, guarded)

        _wrap("auto_power", "")
        _wrap("auto_app", ("", None))
        _wrap("auto_screen", ("", None))
        _PRE_ACTIONS_GATED = True
        logger.info("预动作已加模式闸门（对话模式不自动开机/开应用/截图）")
    except Exception:  # noqa: BLE001 - 装不上也不能影响启动
        logger.warning("预动作模式闸门装配失败", exc_info=True)


def widen_search_hints() -> None:
    """把"要不要搜"的词表扩开（幂等；改的是内存里的模块属性，不动文件）。"""
    global _HINTS_PATCHED
    if _HINTS_PATCHED:
        return
    try:
        from agent_core.engine import agent as agent_module

        current = tuple(getattr(agent_module, "SEARCH_HINTS", None) or ())
        agent_module.SEARCH_HINTS = current + tuple(
            word for word in EXTRA_SEARCH_HINTS if word not in current
        )
        _HINTS_PATCHED = True
        logger.info("搜索判定词已扩：%d → %d 个", len(current), len(agent_module.SEARCH_HINTS))
    except Exception:  # noqa: BLE001 - 扩不进去也不能影响启动
        logger.warning("扩大搜索判定词失败", exc_info=True)


# —— 身体动作（Phase 3）：她说"坐好了"却没调 pet_act 时，补一句再让她做一次 ——
BODY_ACT_HINTS = (
    "坐下", "坐着", "坐会", "坐一会", "坐一会儿", "趴下", "趴着",
    "躺下", "躺着", "躺会", "躺一会", "躺一会儿",
    "睡会", "睡一会儿", "睡一会", "睡一下", "去睡", "先睡", "睡觉去",
    "眯会", "眯一会", "眯一会儿", "打盹", "打个盹", "打瞌睡",
    "站起来", "站着", "起身", "开心点", "高兴点",
    "别生气", "不要生气", "害羞",
)
BODY_MOVE_HINTS = (
    "过来", "过去", "去左边", "去右边", "去中间", "到左边", "到右边", "靠过来",
    "屏幕左边", "屏幕右边", "屏幕中间", "屏幕边上", "屏幕角",
)
_BODY_NEGATIONS = ("不想", "不要", "不用", "别", "没", "不")
_NOT_STAND_PREFIX = ("说", "看", "听", "想", "做", "用", "算")
_BODY_NUDGE_PATCHED = False


def _stand_hint(text: str) -> bool:
    """「可以起来了」「起来了」「起来吧」这类短句 = 让她站起来（长句里的"起来"不算）。"""
    tail = str(text or "").strip().rstrip("。！!~～ ")
    if not tail or len(tail) > 10:
        return False
    if tail.startswith(_NOT_STAND_PREFIX):
        return False
    return tail.endswith(("起来", "起来了", "起来吧", "起床了"))


def _body_hit(hints: tuple[str, ...], text: str) -> bool:
    """这句话里有没有"让她用身体做"的指令（带否定/反问/自指的排除掉）。"""
    for word in hints:
        start = 0
        while True:
            index = text.find(word, start)
            if index < 0:
                break
            start = index + 1
            if word == "别生气":
                return True
            if text[max(0, index - 1): index] == "我":
                continue
            head = text[max(0, index - 2): index]
            if not any(neg in head for neg in _BODY_NEGATIONS):
                return True
    return False


def body_wants(text: str) -> tuple[bool, bool]:
    """(要不要做姿势, 要不要走位)。纯函数，好测。"""
    line = str(text or "").strip()
    if not line:
        return (False, False)
    if line.endswith(("？", "?", "吗", "呢")):
        return (False, False)
    act = _body_hit(BODY_ACT_HINTS, line) or _stand_hint(line)
    return (act, _body_hit(BODY_MOVE_HINTS, line))


def _body_nudge_text(text: str) -> str:
    act, move = body_wants(text)
    if act and move:
        return (
            "（你刚才只是在嘴上说，身体还没动。现在调用 pet_act 或 pet_move_to 真的做出来，"
            "不要只回一句「好了」）"
        )
    if move:
        return (
            "（你刚才只是在嘴上说，身体还没动。现在调用 pet_move_to 走过去："
            "left 左边 / center 中间 / right 右边 / cursor 鼠标旁边。不要只回一句话）"
        )
    return (
        "（你刚才只是在嘴上答应，身体还没动。现在真的调用 pet_act：坐下 sit、趴着睡 sleep、"
        "开心 happy、害羞 shy、生气 angry、站起来 stand。不要只回一句「坐好了」）"
    )


_BODY_ACT_PATTERNS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("睡", "趴", "躺", "眯", "打盹", "打瞌睡"), "sleep"),
    (("坐",), "sit"),
    (("站", "起身", "起来"), "stand"),
)
_BODY_MOVE_PATTERNS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("屏幕左边", "去左边", "到左边", "左边"), "left"),
    (("屏幕右边", "去右边", "到右边", "右边"), "right"),
    (("屏幕中间", "去中间", "中间"), "center"),
    (("过来", "靠过来"), "cursor"),
)


def body_action_for(text: str) -> tuple[str, str] | None:
    """这句话想让她做的具体动作：('act', 'sleep') / ('move_to', 'left') / None。"""
    act, move = body_wants(text)
    if act:
        for words, action in _BODY_ACT_PATTERNS:
            if any(word in text for word in words):
                return ("act", action)
    if move:
        for words, where in _BODY_MOVE_PATTERNS:
            if any(word in text for word in words):
                return ("move_to", where)
        return ("move_to", "center")
    return None


def _has_pet_tools(tools) -> bool:
    """扩展没开时别催她调一个不存在的工具。"""
    return any(
        str(name).startswith("pet_") for name in getattr(tools, "_by_name", {}) or {}
    )


def _cua_actually_enabled(runtimes) -> bool:
    """扩展装上了**并且**权限不是 off（否则工具会被 schemas 藏起来，谈不上用轮数）。"""
    has_tools = any(
        str(tool.name).startswith("win_")
        for runtime in runtimes
        for tool in runtime.tools
    )
    if not has_tools:
        return False
    try:
        from services import cua_win32

        return cua_win32.ENGINE.enabled()
    except Exception:  # noqa: BLE001
        return False


def _has_desktop_tools(tools) -> bool:
    """电脑操作没开（权限 off）时工具根本不暴露，别催她。"""
    return any(
        str(name).startswith("win_")
        for name in getattr(tools, "_by_name", {}) or {}
    )


# —— 电脑操作（Phase 4）：她"嘴上说屏幕上的事"却没调工具时，推她一把 ——
DESKTOP_NOUNS = (
    "浏览器", "页面", "网页", "窗口", "标签页", "标签", "屏幕", "桌面",
    "搜索框", "地址栏", "按钮", "导航栏", "输入框", "任务栏", "图标",
    "画面", "界面",
    "B站", "b站", "bilibili", "视频", "直播", "弹幕",
)
CUA_HINTS = (
    "看屏幕", "看一眼", "瞄一眼", "看下屏幕", "看看屏幕", "看一下屏幕",
    "点进去", "点一下", "点那个", "点它", "帮我点", "点开",
    "滚一下", "往下滚", "往上滚", "滚到底",
    "在浏览器里", "在网页里", "搜索框", "地址栏",
    "搜视频", "搜一下", "搜个", "搜点", "搜索", "帮我搜", "在B站", "在b站", "在站内",
)
_CUA_NUDGE_PATCHED = False
_CUA_LOOK_ONLY = ("win_look", "win_shot", "win_displays", "win_status")
_CUA_ONE_SHOT = ("win_app",)
_CUA_FAILED_MARKS = (
    "没同意", "没做成", "已停手", "失败", "没找到", "没收录",
    "不是能打开的网址", "关键词是空的", "读不到窗口列表",
)


def _cua_looks_ok(note: str) -> bool:
    """这条工具结果是不是"做成了"（空 = 没有结果，按没做成算）。"""
    line = str(note or "").strip()
    return bool(line) and not any(mark in line for mark in _CUA_FAILED_MARKS)


def _cua_continue_text(said: str = "") -> str:
    """她已经看了一眼却没动手时的补话：点明"看完要动"，并给出页面不对时怎么走。"""
    return (
        "（你刚看了一眼就停下来了。**看完就要动手**："
        "① 页面/应用不对 → 换成正确的网址，或者切到对的那个应用；"
        "② 要搜东西 → 先看清搜索框在哪 → 点它 → 打关键词 → 回车 → 再看一眼确认。"
        "不要停在「页面不对 / 搜的地方不对」这句话上，说完就得接着做。）"
    )


def _cua_shot_text(said: str = "") -> str:
    """只要求截图、她却只答应了没真截时的补话。"""
    return (
        "（你只是答应了，还没真的截。现在**调用截图工具**截一张"
        "（只要画面用 `win_shot`，要连界面元素一起看用 `win_look`），把图发给他。"
        "截完就停，别自己再去找别的事做。）"
    )


def cua_wants(text: str) -> bool:
    """主人这句话是不是"让她看/点/滚/在页面里搜"（纯函数，好测）。"""
    line = str(text or "").strip()
    if not line:
        return False
    return any(word in line for word in CUA_HINTS)


CUA_VIEW_HINTS = (
    "截图", "截个图", "截一张", "拍张", "拍一张", "给我看", "让我看",
    "看看屏幕", "看下屏幕", "看一眼", "什么样子", "长什么样", "什么样",
)
CUA_ACTION_HINTS = (
    "点", "打开", "开一下", "搜", "输入", "打字", "按", "拖", "滚",
    "关掉", "关一下", "切到", "切过去", "移动", "保存", "填",
)


_EVENT_PREFIX = "（事件·"


def _is_event_text(text: str) -> bool:
    """系统/扩展事件播报不是主人发出的桌面操作指令。"""
    return str(text or "").lstrip().startswith(_EVENT_PREFIX)


def _has_auto_shot_note(stim) -> bool:
    """渠道已随消息自动附带截图时，本轮自带提示，别再催她截图。"""
    note = str(getattr(stim, "extra_note", "") or "")
    return "自动附带" in note and "截图" in note


def cua_view_only(text: str) -> bool:
    """这句话是不是"只要看一眼"（截图/给我看），没有动作要求。"""
    line = str(text or "").strip()
    if not line or line.startswith(_EVENT_PREFIX):
        return False
    if not any(word in line for word in CUA_VIEW_HINTS):
        return False
    return not any(word in line for word in CUA_ACTION_HINTS)


def cua_talks_desktop(spoken: str) -> bool:
    """她这句回复是不是在**讲屏幕上的东西**（纯函数，好测）。"""
    line = str(spoken or "").strip()
    if not line:
        return False
    return any(word in line for word in DESKTOP_NOUNS)


def _cua_nudge_text(said: str = "") -> str:
    line = str(said or "")
    inside_page = any(word in line for word in ("搜视频", "搜一下", "搜个", "搜点", "搜索", "网页", "浏览器", "站内"))
    tail = (
        "**这是在浏览器页面里操作，不是在查资料**：先看清页面 → 点搜索框 → "
        "打关键词 → 回车 → 再确认结果。**不要用 web_search 代替**。"
        if inside_page
        else ""
    )
    return (
        "（你刚才只是嘴上说了，这一轮一个桌面操作工具都没调用。现在真的做："
        "要开应用/切窗口就调用「打开应用」那个工具（已经开着它会切到前台）；"
        "要看清楚就先截一张图（返回里会带界面元素和坐标缩放系数），再按**截图坐标**点击；"
        "**不要只回一句「我先看一眼」或者「已经开着了」** —— 那是猜的，不是做的。）" + tail
    )


def _cua_nudge_plan(actions, said: str, spoken: str) -> tuple[bool, str]:
    """这一轮要不要"补一句"。返回 (要不要补, 补什么)。"""
    view_only = cua_view_only(said)
    if not (view_only or cua_wants(said) or cua_talks_desktop(spoken)):
        return False, ""

    calls = [(str(name), str(note or "")) for name, note in (actions or [])]
    desk_calls = [(name, note) for name, note in calls if name.startswith("win_")]

    if view_only:
        return (False, "") if desk_calls else (True, "shot")

    other_calls = [
        name for name, _note in calls if not name.startswith("win_")
    ]
    if other_calls and not desk_calls:
        return False, ""
    done_upstream = any(
        name in _CUA_ONE_SHOT and _cua_looks_ok(note) for name, note in desk_calls
    )
    desk_names = [name for name, _note in desk_calls]
    observing_only = bool(desk_names) and desk_names[-1] in _CUA_LOOK_ONLY and not done_upstream
    if desk_names and not observing_only:
        return False, ""
    return True, ("observe" if observing_only else "act")


def enable_cua_nudge(*, force: bool = False) -> bool:
    """包一层 `_tool_loop`：**收尾补一句**（幂等）。"""
    global _CUA_NUDGE_PATCHED
    if not force and _CUA_NUDGE_PATCHED:
        return True
    try:
        from agent_core.engine import agent as agent_module

        original = agent_module.Agent._tool_loop
        if getattr(original, "_ma_cua_nudge", False):
            _CUA_NUDGE_PATCHED = True
            return True

        async def patched(self, stim, messages, image_blocks, **kwargs):  # noqa: ANN001
            said = str(getattr(stim, "text", "") or "")
            # 系统/扩展事件播报不是主人下的指令；渠道已自动附带截图时也别补话重跑
            if _is_event_text(said) or _has_auto_shot_note(stim):
                return await original(self, stim, messages, image_blocks, **kwargs)
            if session_mode.is_chat():
                return await original(self, stim, messages, image_blocks, **kwargs)
            text = await original(self, stim, messages, image_blocks, **kwargs)
            spoken = str(text or "").strip()
            if not spoken:
                return text
            actions = kwargs.get("actions") or []
            if not _has_desktop_tools(getattr(self, "tools", None)):
                return text
            needed, kind = _cua_nudge_plan(actions, said, spoken)
            if not needed:
                return text
            labels = {
                "observe": "看了一眼却没动手",
                "shot": "答应了截图却没真的截",
                "act": "说要动手却没调工具",
            }
            logger.info(
                "电脑操作：%s，补一句再让她做：%s",
                labels.get(kind, kind),
                said[:30],
            )
            if kind == "observe":
                nudge = _cua_continue_text(said)
            elif kind == "shot":
                nudge = _cua_shot_text(said)
            else:
                nudge = _cua_nudge_text(said)
            convo = list(messages) + [
                {"role": "assistant", "content": spoken},
                {"role": "user", "content": nudge},
            ]
            return await original(self, stim, convo, image_blocks, **kwargs)

        patched._ma_cua_nudge = True
        for attr in ("_ma_markup_guard", "_ma_body_nudge", "_ma_cua_nudge"):
            if getattr(original, attr, False):
                setattr(patched, attr, True)
        agent_module.Agent._tool_loop = patched
        _CUA_NUDGE_PATCHED = True
        logger.info("电脑操作兜底已启用（说了要看/要点却没调 win_* 时补一句）")
        return True
    except Exception:  # noqa: BLE001 - 兜底装不上也不能影响启动
        logger.warning("启用电脑操作兜底失败", exc_info=True)
        return False


_TOOL_MARKUP_PATCHED = False


def enable_tool_markup_guard() -> None:
    """模型把工具调用写成正文时，**重试一次**（幂等）。"""
    global _TOOL_MARKUP_PATCHED
    if _TOOL_MARKUP_PATCHED:
        return
    try:
        from agent_core.engine import agent as agent_module
        from services import session_repair

        original = agent_module.Agent._tool_loop
        if getattr(original, "_ma_markup_guard", False):
            _TOOL_MARKUP_PATCHED = True
            return

        async def patched(self, stim, messages, image_blocks, **kwargs):  # noqa: ANN001
            text = await original(self, stim, messages, image_blocks, **kwargs)
            if not session_repair.looks_like_tool_markup(text):
                return text
            actions = kwargs.get("actions") or []
            if actions:
                cleaned = session_repair.strip_tool_markup(text)
                if session_repair.looks_like_sentence(cleaned):
                    return cleaned
                done = session_repair.action_summary(actions)
                logger.warning("回复里混进了工具标记，已改成动作摘要（不重试，免得重复操作）")
                return (
                    f"（这轮做了：{done}。最后一句我没组织好，你看一眼屏幕确认结果。）"
                    if done
                    else session_repair.fallback_text()
                )
            logger.warning("模型把工具调用写成了正文（<｜…｜>），重试一次")
            convo = list(messages) + [
                {"role": "assistant", "content": str(text)},
                {
                    "role": "user",
                    "content": (
                        "（你上一条把工具调用的内部标记写进了正文，系统没有执行它。"
                        "请重新用真正的工具调用表达，不要输出任何 <｜…｜> 这种标记；"
                        "如果不需要工具，就直接说人话。）"
                    ),
                },
            ]
            retry = await original(self, stim, convo, image_blocks, **kwargs)
            if session_repair.looks_like_tool_markup(retry):
                cleaned = session_repair.strip_tool_markup(retry)
                logger.warning("重试后仍然输出工具标记，改成一句人话")
                if not session_repair.looks_like_sentence(cleaned):
                    done = session_repair.action_summary(kwargs.get("actions") or [])
                    if done:
                        return f"（这轮做了：{done}。最后一句我没组织好，你看一眼屏幕确认结果。）"
                    return session_repair.fallback_text()
                return cleaned
            return retry

        patched._ma_markup_guard = True
        agent_module.Agent._tool_loop = patched
        _TOOL_MARKUP_PATCHED = True
        logger.info("工具标记守卫已启用（模型把调用写成正文时重试一次）")
    except Exception:  # noqa: BLE001 - 装不上也不能影响启动
        logger.warning("启用工具标记守卫失败", exc_info=True)


_POWER_NUDGE_PATCHED = False
_DAILY_WORDS = ("日常", "长草", "挂机", "刷理智", "maa")
_GAME_DAILY_PATCHED = False

_KNOWN_GAME_WORDS = (
    "明日方舟",
    "方舟",
    "崩铁",
    "星穹铁道",
    "原神",
    "绝区零",
    "鸣潮",
    "战双",
    "碧蓝",
    "公主连结",
    "蔚蓝档案",
    "arknights",
    "starrail",
    "genshin",
)


def looks_like_game_daily(text: str) -> bool:
    value = (text or "").strip()
    if not value or len(value) > 24:
        return False
    if any(word in value for word in ("队列", "全部", "所有")):
        return False
    return any(word in value.lower() for word in _DAILY_WORDS)


def game_daily_tools(tools) -> list[dict]:
    """所有「日常」类工具（`*_daily`），带上它属于哪款游戏。"""
    found: list[dict] = []
    for runtime in getattr(tools, "runtimes", None) or []:
        aliases = [str(item).lower() for item in (getattr(runtime, "aliases", None) or [])]
        for tool in getattr(runtime, "tools", None) or []:
            name = str(getattr(tool, "name", "") or "")
            if not name.endswith("_daily"):
                continue
            found.append(
                {
                    "tool": name,
                    "game": str(getattr(runtime, "game", "") or ""),
                    "name": str(getattr(runtime, "name", "") or ""),
                    "aliases": aliases,
                }
            )
    return found


def daily_tool_name(tools, text: str = "") -> str:
    """挑「日常」工具：说得具体就按游戏挑，说不清又有多个就返回空（交给模型去问）。"""
    found = game_daily_tools(tools)
    if not found:
        return ""
    lowered = (text or "").lower()
    if len(found) == 1:
        item = found[0]
        names = [item["game"].lower(), item["name"].lower(), *item["aliases"]]
        mentioned_other = any(
            word.lower() in lowered for word in _KNOWN_GAME_WORDS
        ) and not any(name and name in lowered for name in names)
        return "" if mentioned_other else str(item["tool"])
    hits = []
    for item in found:
        names = [item["game"].lower(), item["name"].lower(), *item["aliases"]]
        if any(name and name in lowered for name in names):
            hits.append(item)
    if len(hits) == 1:
        return str(hits[0]["tool"])
    return ""


def enable_game_daily_direct() -> None:
    """「挂日常」直接跑扩展的日常工具，别让模型自己去点屏幕（幂等）。"""
    global _GAME_DAILY_PATCHED
    if _GAME_DAILY_PATCHED:
        return
    try:
        from agent_core.engine.pre_actions import PreActions

        real = PreActions.auto_app

        async def auto_app(self, stim, text, conversation, actions, channel):  # noqa: ANN001
            if session_mode.is_chat():
                return await real(self, stim, text, conversation, actions, channel)
            if looks_like_game_daily(text):
                tool = daily_tool_name(self.tools, text)
                if tool:
                    logger.info("「%s」→ 直接跑 %s（不走模型）", text.strip()[:20], tool)
                    note, _, _ = await self.tools.run(
                        {"function": {"name": tool, "arguments": "{}"}},
                        stim,
                        conversation,
                    )
                    actions.append((tool, str(note)[:60]))
                    return (
                        "（你刚刚已经替她跑完一轮日常了。下面就是结果，"
                        "直接照这个跟她说，不要再自己截图或点游戏）\n" + str(note),
                        None,
                    )
            return await real(self, stim, text, conversation, actions, channel)

        PreActions.auto_app = auto_app
        _GAME_DAILY_PATCHED = True
        logger.info("「挂日常」已改为直接执行扩展的日常工具")
    except Exception:  # noqa: BLE001 - 装不上也不能影响启动
        logger.warning("启用「挂日常」直连失败", exc_info=True)


def enable_power_nudge() -> None:
    """开机成功后补一句「要跑游戏日常就直接调日常工具，别自己截图点按」（幂等）。"""
    global _POWER_NUDGE_PATCHED
    if _POWER_NUDGE_PATCHED:
        return
    try:
        from agent_core.engine.tools import ToolRegistry

        real = ToolRegistry.run

        async def run(self, call, stim, conversation=None):  # noqa: ANN001
            if session_mode.is_chat():
                return await real(self, call, stim, conversation)
            result = await real(self, call, stim, conversation)
            name = str(((call or {}).get("function") or {}).get("name") or "")
            if name == "power_on_emulator" and isinstance(result, tuple) and result:
                note = str(result[0] or "")
                if "开机完成" in note or "本来就开着" in note:
                    hint = (
                        note
                        + "\n（设备已就绪。如果是要跑游戏日常，**现在就调对应的日常工具**"
                        "（明日方舟是 maa_daily），不要自己截图或点击游戏——"
                        "「开始唤醒」会自己进游戏。）"
                    )
                    return (hint,) + tuple(result[1:])
            return result

        ToolRegistry.run = run
        _POWER_NUDGE_PATCHED = True
        logger.info("开机提示已启用（开机完成 → 直接调日常工具）")
    except Exception:  # noqa: BLE001 - 推不动也不能影响启动
        logger.warning("启用开机提示失败", exc_info=True)


def enable_body_nudge() -> None:
    """包一层 `_tool_loop`：身体指令没调工具就补一句话、再给她一次机会（幂等）。"""
    global _BODY_NUDGE_PATCHED
    if _BODY_NUDGE_PATCHED:
        return
    try:
        from agent_core.engine import agent as agent_module

        original = agent_module.Agent._tool_loop
        if getattr(original, "_ma_body_nudge", False):
            _BODY_NUDGE_PATCHED = True
            return

        async def patched(self, stim, messages, image_blocks, **kwargs):  # noqa: ANN001
            if session_mode.is_chat():
                return await original(self, stim, messages, image_blocks, **kwargs)
            text = await original(self, stim, messages, image_blocks, **kwargs)
            spoken = str(text or "").strip()
            if not spoken:
                return text
            said = str(getattr(stim, "text", "") or "")
            if not any(body_wants(said)):
                return text
            actions = kwargs.get("actions") or []
            if any(str(name).startswith("pet_") for name, _note in actions):
                return text
            if not _has_pet_tools(getattr(self, "tools", None)):
                return text
            logger.info("身体动作没调工具，补一句再让她做：%s", said[:30])
            convo = list(messages) + [
                {"role": "assistant", "content": spoken},
                {"role": "user", "content": _body_nudge_text(said)},
            ]
            return await original(self, stim, convo, image_blocks, **kwargs)

        patched._ma_body_nudge = True
        for attr in ("_ma_markup_guard", "_ma_cua_nudge", "_ma_body_nudge"):
            if getattr(original, attr, False):
                setattr(patched, attr, True)
        agent_module.Agent._tool_loop = patched
        _BODY_NUDGE_PATCHED = True
        logger.info("身体动作兜底已启用（嘴上答应但没调 pet_act / pet_move_to 时补一句）")
    except Exception:  # noqa: BLE001 - 兜底装不上也不能影响启动
        logger.warning("启用身体动作兜底失败", exc_info=True)
