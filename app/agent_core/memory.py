"""长期记忆：把挤出窗口的旧对话压成一段摘要。

思路很朴素——10 轮的窗口滑动时，被挤出去的内容不是直接丢掉，
而是先让模型总结成「备忘」，挂在会话上一起存盘。
下次对话时把它拼在系统提示后面，于是几百轮前的事也还记得，代价只有几百个 token。
"""

from __future__ import annotations

import logging
import re
from typing import Sequence

from .config import Settings
from .llm import DeepSeekClient, LLMError

logger = logging.getLogger("agent_core.memory")

# 一次请求产出三样：这一批的一句话 + 常驻大意（只写当前状态）+ 几条长期事实
# （2026-11-20：固定字数的滚动摘要两头不讨好，改成「常驻小 + 批次只追加」）
COMBINED_SYSTEM = """把聊天记录压成三样东西。她要长期记住这些，但**常驻的那部分必须很小**。

【这一批】：这一批对话（约 20 条）发生了什么——**一句话**，30~60 字，
带具体的人/事/结果（"他周六去吃了烤肉火锅自助，回来说吃撑了"）。

【摘要】：**当前状态**，不是历史。只写现在还成立的：正在进行的事、未了结的事、
最近几天的走向、情绪基调。历史事件不要写（它们已经按批次存下来了）。
不要写对方的身份与喜好（称呼/老家/学校/作息/吃喝偏好都有单独档案）；
已有摘要里如果有这些，一并删掉。第三人称、像备忘录，不超过 {limit} 字。
已有摘要要**融合重写**：做完的删掉、变了的改写，不要照抄再往后接。

【事实】：只记录**一周后仍成立的慢变量**，没有明确长期变化就留空。只能用这四类——
关系（身份/称呼，称呼只在原文出现过才写）、偏好（对方长期稳定的口味/习惯/作息，绝不写角色自己的害羞/嘴硬/脸红等反应）、
约定（明确跨天或未来节点的长期安排；今晚、晚市、等会儿、这次住哪等当场或下一个场景动作一律留给【摘要】，绝不进【事实】）、进行中（跨多天的长期计划；此刻去哪、吃什么、住几间房、今天一整天干嘛等瞬时画面全部留给【摘要】，绝不进【事实】）。
每条 ≤30 字、第三人称、**必须写清主语**（对方/两人）；已有档案里有的不要重复；没有就留空。
新对话**推翻了**已有档案里的某条（或已有档案里出现矛盾/过时旧条）时，写成「更新」——左边抄档案原话，右边是新说法：
- [更新] 偏好：爱喝可乐 → 对方不爱喝可乐了
某条**明确不再成立**（做完了、取消了、被新安排取代）时，写成「删除」：
- [删除] 进行中：周末重构前端
其余是新增，直接写「- 槽位：文本」。

只输出这三段，不要解释（以下只是格式，禁止把占位内容当作事实；这一批没有就留空）：
【这一批】
（一句话）
【摘要】
（当前状态）
【事实】
（没有就留空；有就按「- 槽位：文本」写）"""

_FACT_SLOTS = ("关系", "偏好", "约定", "进行中")


# —— L0 摘要防漂移锚点（2026-11-27）——
# 每压一次摘要都是一次有损重写：模型为了凑字数/抽象化，会把「用 Tailscale 连 Veyra」
# 写成「远程控制桌面」，压几轮细节就全没了。这里把上一版摘要里的**专名**抽出来，
# 写进提示词要求保留，并在模型漏掉时**确定性地补回末尾**（只靠提示词是不够的，
# 实测模型照样会丢）。上限 8 个：摘要只有 600 字，锚点太多会把当前状态挤掉。
ANCHOR_MAX = 8

# ASCII 专名：首字母开头，3~24 字符；必须含大写或数字，否则 "startup/recruit" 这类
# 工具名全会被当成专名。数字超过 3 个的当视频号/哈希（BV1ZXsn69E14）排除。
_ANCHOR_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.\-]{2,23}")
_TITLE_RE = re.compile(r"《[^》]{1,24}》")
_ANCHOR_STOP = {
    "api", "cpu", "gpu", "usb", "pdf", "url", "http", "https", "json",
    "html", "css", "app", "exe", "ok", "todo", "ps",
}


def extract_anchors(text: str) -> list[str]:
    """从上一版摘要里挑「必须原样保留」的专名（按出现顺序、去重、封顶）。"""
    raw = str(text or "")
    found: list[str] = []
    for match in _ANCHOR_RE.finditer(raw):
        token = match.group(0)
        if not (any(ch.isupper() for ch in token) or any(ch.isdigit() for ch in token)):
            continue
        if token.lower() in _ANCHOR_STOP:
            continue
        if sum(ch.isdigit() for ch in token) >= 4:
            continue
        found.append(token)
    found.extend(_TITLE_RE.findall(raw))

    out: list[str] = []
    seen: set[str] = set()
    for token in found:
        key = token.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(token)
    return out[:ANCHOR_MAX]


def _missing_anchors(summary: str, anchors: list[str]) -> list[str]:
    low = str(summary or "").lower()
    return [token for token in anchors if token.lower() not in low]


def _keep_anchors(summary: str, anchors: list[str], limit: int) -> str:
    """模型把专名写丢了 → 补在末尾（先给尾巴腾地方，再按 limit 截）。"""
    missing = _missing_anchors(summary, anchors)
    if not missing:
        return summary
    tail = "；" + "、".join(missing)
    room = max(0, int(limit) - len(tail))
    body = summary[:room].rstrip("，、；。 ")
    logger.info("摘要丢了 %d 个专名，补在末尾：%s", len(missing), "、".join(missing))
    return (body + tail)[: int(limit)]


def _split_combined(text: str, limit: int) -> tuple[str, list[dict], str]:
    """把输出拆成 (常驻摘要, 事实, 这一批的一句话)。

    三种情况都要活：三段齐全 / 只有摘要 / 模型压根没分段（退回整段当摘要）。
    """
    raw = str(text or "").strip()
    if not raw:
        return "", [], ""

    def mark(name: str):
        return re.search(r"【\s*" + name + r"\s*】", raw)

    marks = {name: mark(name) for name in ("这一批", "摘要", "事实")}

    def segment(name: str, stops: tuple[str, ...]) -> str:
        current = marks.get(name)
        if not current:
            return ""
        start = current.end()
        ends = [
            marks[stop].start()
            for stop in stops
            if marks.get(stop) and marks[stop].start() > start
        ]
        return raw[start : min(ends) if ends else len(raw)].strip()

    digest = " ".join(segment("这一批", ("摘要", "事实")).split())[:120]
    if marks["摘要"]:
        summary = segment("摘要", ("事实",))[:limit]
    else:  # 没有【摘要】标记：整段当摘要（兼容老格式/模型走样）
        summary = raw[:limit]
    summary = re.sub(r"^\s*【摘\s*要】\s*", "", summary).strip()

    facts: list[dict] = []
    for line in segment("事实", ()).splitlines():
        line = line.strip().lstrip("-·*•　 ")
        op = "add"
        marker = re.match(r"[\[【（(]\s*(删除|更新|新增|添加)\s*[\]】）)]\s*", line)
        if marker:
            word = marker.group(1)
            op = "delete" if word == "删除" else ("update" if word == "更新" else "add")
            line = line[marker.end():]
        parts = re.split(r"[：:]", line, maxsplit=1)
        if len(parts) != 2:
            continue
        slot, body = parts[0].strip(), parts[1].strip()
        if slot not in _FACT_SLOTS:
            continue
        if op == "delete":
            target = body.split("→")[0].strip()
            if len(target) >= 2:
                facts.append({"op": "delete", "slot": slot, "target": target[:60]})
            continue
        if op == "update":
            pieces = re.split(r"→|->", body, maxsplit=1)
            if len(pieces) == 2:
                target, text = pieces[0].strip(), pieces[1].strip()
                if len(target) >= 2 and len(text) >= 2:
                    facts.append(
                        {"op": "update", "slot": slot, "target": target[:60], "text": text[:60]}
                    )
                    continue
            op = "add"  # 没写「→」就退回新增
        if len(body) >= 2:
            facts.append({"slot": slot, "text": body[:60]})
    return summary, facts[:3], digest

SUMMARY_SYSTEM = """你负责把聊天记录压缩成一条长期记忆摘要。

只保留这些信息：
- 发生了什么：事件、约定、还没了结的事
- 人物关系里**新的**变化（旧的身份/称呼已经单独存在档案里，不要重复）

丢掉这些：
- 对方的身份与喜好（称呼、老家、学校、作息、吃喝偏好 —— 档案里有）
- 寒暄、客套、重复的话
- 一次性的琐碎细节

写法：第三人称陈述，像备忘录，不要写成对话，不要加标题或解释。
长度：最多 {limit} 字，**尽量写满** —— 这段摘要要顶替被归档删掉的原文，
细节丢了就找不回来；但绝不编造，也别把同一件事重复写来凑字数。

融合规则（有「已有摘要」时）：
- 输出是「已有摘要 + 新对话」**融合重写**后的一条新摘要，
  **不是把旧摘要抄一遍再往后接**（那样一超长就会被整段截掉，等于白压）。
- 旧摘要里被新对话更新、推翻、或者已经做完的事，改写或删掉；重复的合并成一句。
- 新对话里值得记的加进去；总长压不到 {limit} 字以内，就先丢最不重要的细节。"""


class Summarizer:
    def __init__(self, llm: DeepSeekClient, settings: Settings) -> None:
        self.llm = llm
        self.settings = settings

    async def compress(self, existing: str, turns: Sequence[dict[str, str]]) -> str:
        """把 existing 和新的 turns 合并成一条新摘要。失败时抛 LLMError。"""
        if not turns:
            return existing

        limit = max(80, self.settings.summary_max_chars)
        lines = []
        for turn in turns:
            speaker = "对方" if turn.get("role") == "user" else "她"
            content = str(turn.get("content", "")).strip()
            if content:
                lines.append(f"{speaker}：{content}")

        prompt = (
            f"已有摘要（{len(existing.strip())} 字，需要被重写而不是照抄）：\n"
            f"{existing.strip() or '（暂无）'}\n\n"
            f"需要并入的新对话：\n" + "\n".join(lines) + "\n\n"
            f"请把上面两部分**融合重写**成一条不超过 {limit} 字的新摘要。"
            "旧内容该改写就改写、该删就删，不要照抄一遍再往后接。"
        )

        messages = [
            {"role": "system", "content": SUMMARY_SYSTEM.format(limit=limit)},
            {"role": "user", "content": prompt},
        ]
        try:
            # thinking="disabled"：摘要不需要推理，开了只会把 token 烧在思考上
            # （2026-11-20 的日志里 4 次"没输出正文"就是这么来的）；
            # max_tokens 也别抠：现在要一次吐「一句话 + 摘要 + 事实」三段。
            text = await self.llm.chat(
                messages, temperature=0.3, max_tokens=max(1200, limit * 3),
                thinking="disabled",
            )
        except TypeError:  # 老客户端/测试假对象不认识 thinking
            text = await self.llm.chat(
                messages, temperature=0.3, max_tokens=max(1200, limit * 3)
            )
        except LLMError as exc:
            logger.warning("摘要生成失败（保留原对话，下轮再试）：%s", exc)
            raise

        summary = (text or "").strip()
        if not summary:
            raise LLMError("摘要为空", kind="empty")
        return summary[:limit]

    async def compress_with_facts(
        self,
        existing: str,
        turns: Sequence[dict[str, str]],
        *,
        facts_block: str = "",
    ) -> tuple[str, list[dict], str]:
        """一次请求同时产出「常驻摘要 + 事实 + 这一批的一句话」。

        返回 (summary, facts, digest)。digest 是这一批的**不可变**一句话，
        调用方把它写进归档批次里——历史靠它按需取，不再塞进常驻摘要。

        为什么合并成一次：原本是两次调用（摘要一次、抽事实一次），而两次都把**同一批
        对话**又发了一遍——输入 token 直接翻倍。（2026-11-20 用户反馈扣钱快。）

        失败照旧抛 LLMError：调用方不落归档、不打标记，下一轮自动重试。
        """
        if not turns:
            return existing, [], ""

        limit = max(80, self.settings.summary_max_chars)
        lines = []
        for turn in turns:
            speaker = "对方" if turn.get("role") == "user" else "她"
            content = str(turn.get("content", "")).strip()
            if content:
                lines.append(f"{speaker}：{content}")

        anchors = extract_anchors(existing)
        anchor_note = ""
        if anchors:
            anchor_note = (
                "上一版摘要里的这些专名必须原样保留（别的可以改写，这些词不能丢）："
                + "、".join(anchors)
                + "\n\n"
            )
        prompt = (
            anchor_note
            + f"已有摘要（当前状态，需要重写）：\n{existing.strip() or '（暂无）'}\n\n"
            f"已有档案（别重复）：\n{facts_block.strip() or '（暂无）'}\n\n"
            f"新对话：\n" + "\n".join(lines) + "\n\n"
            f"按三段格式输出：【这一批】一句话；【摘要】只写当前状态、不超过 {limit} 字。"
        )
        messages = [
            {"role": "system", "content": COMBINED_SYSTEM.format(limit=limit)},
            {"role": "user", "content": prompt},
        ]
        try:
            # 同 compress()：摘要不用推理，关掉思考省 token、也避免"全烧在思考上没正文"
            text = await self.llm.chat(
                messages, temperature=0.3, max_tokens=max(1200, limit * 3),
                thinking="disabled",
            )
        except TypeError:  # 老客户端/测试假对象不认识 thinking
            text = await self.llm.chat(
                messages, temperature=0.3, max_tokens=max(1200, limit * 3)
            )
        except LLMError as exc:
            logger.warning("摘要+事实生成失败（保留原对话，下轮再试）：%s", exc)
            raise

        summary, facts, digest = _split_combined(text, limit)
        if not summary:
            raise LLMError("摘要为空", kind="empty")
        # 模型漏了专名就补回来：光在提示词里要求，实测照样会丢（2026-11-27）
        return _keep_anchors(summary, anchors, limit), facts, digest
