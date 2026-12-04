r"""修补被"工具调用标记当正文"污染的会话历史。

2026-10-27 19:57 实测：模型偶尔会把工具调用的**内部标记**当正文吐出来 ——
`<｜…｜ calls><｜…｜ invoke name="win_look">…</｜…｜ invoke></｜…｜ calls>`。
这条内容既没被执行，又被存进了会话历史；之后每一轮它都会**模仿**这段坏格式
（紧接着的「打开bilibili」就复读了一遍），于是看起来"她突然不会操作了"。

这个模块只做四件事：
- `looks_like_tool_markup(text)`：判断有没有这种标记；
- `strip_tool_markup(text)`：展示/入库前把标记去掉，留下正文；
- `scrub_conversation(conv)`：把内存里已被污染的 assistant 轮删掉（下一轮就别再喂给模型）；
- `scrub_files(dir)`：启动时把落盘的会话文件也洗一遍（写前留 `.bak-toolmark`，文件不动就一个字节不改）。

`agent\` 只读，所以清理放在"数据"这一层：不改内核，只改它读到的历史。
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

logger = logging.getLogger("session_repair")

# 实测到的真实标记（2026-10-27 19:57 落盘原文，码点级看过）：
#   <｜｜DSML｜｜ calls> / <｜｜DSML｜｜ invoke name="win_look"> / </｜｜DSML｜｜ invoke>
# 也就是「< + 全角竖线 + DSML + 全角竖线 + 关键字 + >」。竖线后面不一定紧跟 '>'（" calls>"），
# 所以不能写成 <｜…｜> 那种"两端都得是竖线"的式样。
_MARKUP_SPAN = re.compile(r"</?[｜|][^<>]*>")
_DISTINCTIVE = re.compile(r"[｜|]{2}\s*DSML|[｜|]\s*tool[▁_ ]?calls", re.IGNORECASE)
_FALLBACK_LINE = "（我刚才把工具调用写成了文字、没执行成功，再说一次我重试。）"
# 洗历史时**替换**而不是删除：直接删会留下连续两条 user，模型会以为"前面都做过了"，
# 表现就是只回一句「我先看一眼」然后什么都不调（2026-10-27 20:09 实测）。
_REPLACED_LINE = "（上一条没执行成功，已作废，不用再管）"
# 占位话必须**中性**：早先写的是「（上一轮的执行没成功，我重来）」，"我重来"三个字等于给它
# 派了个积压任务 —— 2026-10-27 20:57 实测：用户只说「打开浏览器」，她却接着去做十几分钟前
# 那单「搜美食视频」（最后只回了个"美食"）。现在改成"已作废"，并把这个旧占位话一起迁移掉。
_LEGACY_REPLACED = "（上一轮的执行没成功，我重来）"


def looks_like_tool_markup(text: str) -> bool:
    """这段文字里有没有"工具调用标记"（出现一个完整标记或 DSML 特征就够）。"""
    raw = str(text or "")
    return bool(_MARKUP_SPAN.search(raw) or _DISTINCTIVE.search(raw))


def strip_tool_markup(text: str) -> str:
    """去掉标记，留下人话。只剩标记时返回空串（调用方自己决定怎么兜）。"""
    raw = str(text or "")
    if not raw:
        return ""
    lines = []
    for line in raw.replace("\r", "").split("\n"):
        cleaned = _MARKUP_SPAN.sub("", line)
        if _DISTINCTIVE.search(cleaned):
            cleaned = _DISTINCTIVE.sub("", cleaned)
        cleaned = cleaned.strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines).strip()


def fallback_text() -> str:
    return _FALLBACK_LINE


def _needs_fix(content) -> bool:
    """这一条要不要换成占位话：整条都是工具标记，或者是很早那版"我重来"的旧占位。"""
    if not isinstance(content, str):
        return False
    if content.strip() == _LEGACY_REPLACED:
        return True
    return looks_like_tool_markup(content) and not strip_tool_markup(content)


def scrub_conversation(conversation) -> int:
    """把会话里"整条都是工具标记"的 assistant 轮换成一句占位话，返回换了几轮。

    **不删除**：删掉会让前后两条 user 连在一起，模型会以为"这一轮已经做过了"，
    于是只回一句「我先看一眼」就结束（实测就是这个症状）。留一条中性占位，
    角色交替不变、标记也不会再被模仿。旧版的「我重来」占位也在这里一起迁移成中性的。
    """
    turns = getattr(conversation, "turns", None)
    if not isinstance(turns, list):
        return 0
    replaced = 0
    for turn in turns:
        if not isinstance(turn, dict) or turn.get("role") != "assistant":
            continue
        if _needs_fix(turn.get("content")):
            turn["content"] = _REPLACED_LINE
            replaced += 1
    if replaced:
        logger.warning("会话里有 %d 轮工具标记/旧占位，已换成中性占位话", replaced)
    return replaced


def scrub_files(session_dir: Path) -> dict:
    """启动时洗一遍落盘的会话文件。返回 {"files": 改了几个, "turns": 换了几轮}。"""
    folder = Path(session_dir)
    if not folder.is_dir():
        return {"files": 0, "turns": 0}
    files = 0
    turns_total = 0
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        turns = data.get("turns") if isinstance(data, dict) else None
        if not isinstance(turns, list):
            continue
        replaced = 0
        for turn in turns:
            if not isinstance(turn, dict) or turn.get("role") != "assistant":
                continue
            if _needs_fix(turn.get("content")):
                turn["content"] = _REPLACED_LINE
                replaced += 1
        if not replaced:
            continue
        backup = path.with_suffix(path.suffix + ".bak-toolmark")
        try:
            if not backup.exists():
                backup.write_bytes(path.read_bytes())
            path.write_text(
                json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
        except OSError:
            logger.warning("清洗会话文件失败：%s", path, exc_info=True)
            continue
        files += 1
        turns_total += replaced
        logger.warning("清洗会话文件 %s：换掉 %d 轮工具标记", path.name, replaced)
    return {"files": files, "turns": turns_total}


def has_words(text: str) -> bool:
    """这句话里到底有没有"字"（汉字或字母）。

    2026-10-27 21:28 实测：模型把工具调用写成标记，标记里夹着 `x=464`/`y=29` 两个参数，
    我剥掉标签后剩「464\\n29」—— 六个字符，长度检查放过了它，于是屏幕上只有两个数字。
    判据要按"有没有字"来，不能按长度。
    """
    for ch in str(text or ""):
        if ch.isalpha():          # 汉字/日文/字母都算
            return True
    return False


def looks_like_sentence(text: str) -> bool:
    """剥完标记后，剩下的是不是"一句人话"（而不是残渣）。

    2026-10-27 21:52 实测：标记里夹着 ``enter``，剥完剩 5 个字母，`has_words` 放过了它，
    屏幕上就出现一句"enter"。所以判据要像句子：汉字够多、或字母够多、或有句末标点。
    """
    body = str(text or "").strip()
    cjk = sum(1 for ch in body if "\u4e00" <= ch <= "\u9fff")
    latin = sum(1 for ch in body if ch.isalpha() and ord(ch) < 128)
    if cjk >= 4:
        return True
    if latin >= 8 or (latin >= 4 and " " in body):
        return True
    return body.endswith(("。", "！", "？", "!", ".", "?")) and (cjk >= 2 or latin >= 3)


def action_summary(actions, limit: int = 8) -> str:
    """把这一轮做过的动作翻成一句中文（她最后一句话崩了时至少能交代做了什么）。"""
    names = [str(name) for name, _note in (actions or [])]
    if not names:
        return ""
    label = {
        "win_look": "看屏", "win_shot": "截图", "win_status": "看状态", "win_displays": "列显示器",
        "win_app": "开应用", "win_click": "点击", "win_move": "拖动", "win_scroll": "滚动",
        "win_type": "打字", "win_keys": "按键", "win_clipboard": "剪贴板",
        "win_wait": "等待", "win_waitfor": "等界面", "win_open_url": "开网页", "win_search": "站内搜索",
    }
    steps = [label.get(name, name.replace("win_", "")) for name in names][:limit]
    return " → ".join(steps)


# —— 情绪标记（B 方案）——
# 提示词要求她在回话末尾带 `[[emotion:happy|shy|sad|angry|excited]]`；这里剥掉并交给桌宠做表情。
# 标记不该出现在界面、历史和 TTS 里，所以必须在"显示之前"剥。
_EMOTION_RE = re.compile(r"\[\[\s*emotion\s*[:：]\s*([A-Za-z_]+)\s*\]\]", re.IGNORECASE)
EMOTIONS = ("happy", "shy", "sad", "angry", "excited")
_STREAM_TAIL_RE = re.compile(r"(?:\[\[(?:[^\]]*)?|<[｜|][^\n>]*)$")


def strip_stream_tail(text: str) -> str:
    """去掉流式被截断时留在末尾的半截情绪或工具标记（[[… / <｜…）。"""
    cleaned = strip_tool_markup(strip_emotion(str(text or "")))
    return _STREAM_TAIL_RE.sub("", cleaned).strip()


def split_emotion(text: str) -> tuple[str, str]:
    """(情绪, 干净文本)。同一句里有多个就取最后一个有效值；不认识的标记也剥掉但不触发。"""
    raw = text or ""
    found = ""
    for match in _EMOTION_RE.finditer(raw):
        name = match.group(1).strip().lower()
        if name in EMOTIONS:
            found = name
    if not _EMOTION_RE.search(raw):
        return "", raw
    cleaned = _EMOTION_RE.sub("", raw)
    # 剥完可能留下多余空行/空格，收一下再走
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned).strip()
    return found, cleaned


def strip_emotion(text: str) -> str:
    """只剥标记、不关心情绪 —— 渲染历史消息时用（2026-11-29）。

    `add_assistant()` 存的是模型原文（带 `[[emotion:…]]`），页面刷新时
    `history()` 直接吐出来就会在气泡里看到标记；这里统一剥掉。
    """
    return split_emotion(text)[1]


_EMOTION_WORDS = {
    "angry": ("生气", "哼", "讨厌", "过分", "气死", "不理你", "烦"),
    "sad": ("难过", "失落", "沮丧", "委屈", "想哭", "低落", "没精神"),
    "shy": ("害羞", "脸红", "不好意思", "讨厌啦", "别说了", "唔", "羞涩"),
    "excited": ("兴奋", "激动", "好耶", "太棒了", "期待", "冲冲冲"),
    "happy": ("开心", "高兴", "太好了", "哈哈", "嘻嘻", "喜欢", "好呀", "超棒", "谢谢", "嘿嘿", "爱你"),
}


def guess_emotion(text: str) -> str:
    """没有情绪标记时的兜底：按关键词猜一个（宁可少触发，也不要每条都乱变脸）。

    规则：命中最多的那一类赢；打平按 angry > sad > shy > excited > happy
    （负面情绪更需要表现出来）。
    """
    body = text or ""
    if not body:
        return ""
    scores = {name: sum(body.count(word) for word in words) for name, words in _EMOTION_WORDS.items()}
    best = max(scores.values())
    if best <= 0:
        return ""
    for name in ("angry", "sad", "shy", "excited", "happy"):
        if scores[name] == best:
            return name
    return ""


__all__ = [
    "action_summary",
    "EMOTIONS",
    "fallback_text",
    "guess_emotion",
    "has_words",
    "looks_like_sentence",
    "looks_like_tool_markup",
    "scrub_conversation",
    "scrub_files",
    "split_emotion",
    "strip_emotion",
    "strip_stream_tail",
    "strip_tool_markup",
]
