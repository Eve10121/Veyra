r"""L0 摘要防漂移锚点（2026-11-27）。

每压一次摘要都是一次有损重写，模型会把具体专名抽象掉（「用 Tailscale 连 Veyra」→
「远程控制桌面」），压几轮细节就全没了。这里钉住三件事：

1. `extract_anchors` 只挑**像专名**的：含大写或数字的 ASCII 词、书名号标题；
   工具名（startup/recruit）、视频号（BV1ZXsn69E14）不算。
2. 锚点进的是 **user 消息**，系统提示保持不变（前缀缓存要靠它稳定）。
3. 模型照样会丢 —— 所以 `_keep_anchors` 会**确定性地补回末尾**，并且不超过字数上限。
"""

from __future__ import annotations

from agent_core import memory


class _FakeLLM:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.messages = None

    async def chat(self, messages, **kwargs):
        self.messages = messages
        return self.reply


def test_extract_anchors_picks_proper_nouns():
    text = (
        "用 Tailscale 连 Veyra，装了 MAA 和 m7a；startup、recruit 这种工具名不算；"
        "BV1ZXsn69E14 这种视频号也不算；书《阴阳路2：我在你左右》要留。"
    )
    anchors = memory.extract_anchors(text)
    assert {"Tailscale", "Veyra", "MAA", "m7a"} <= set(anchors)
    assert "《阴阳路2：我在你左右》" in anchors
    assert "startup" not in anchors and "recruit" not in anchors
    assert not any(token.startswith("BV1") for token in anchors)


def test_extract_anchors_dedupes_and_caps():
    text = " ".join(f"Name{i}" for i in range(20)) + " name0 NAME0"
    anchors = memory.extract_anchors(text)
    assert len(anchors) == memory.ANCHOR_MAX
    assert len({token.lower() for token in anchors}) == len(anchors)


async def test_compress_prompt_lists_anchors(make_settings):
    llm = _FakeLLM("【这一批】聊了远程\n【摘要】他周末要重构前端。\n【事实】\n")
    summarizer = memory.Summarizer(llm, make_settings(summary_max_chars=600))

    await summarizer.compress_with_facts(
        "他在用 Tailscale 远程连 Veyra，周末要重构前端。",
        [{"role": "user", "content": "今天又连不上了"}],
    )

    user_prompt = llm.messages[1]["content"]
    assert "必须原样保留" in user_prompt
    assert "Tailscale" in user_prompt and "Veyra" in user_prompt
    # 系统提示必须保持稳定（前缀缓存），锚点只能进 user 消息
    assert "必须原样保留" not in llm.messages[0]["content"]


async def test_compress_with_facts_keeps_dropped_anchors(make_settings):
    """模型把专名写丢了（这里故意只写「重构前端」），结果里必须补回来。"""
    llm = _FakeLLM("【这一批】他调了下远程连接\n【摘要】他周末要重构前端。\n【事实】\n")
    summarizer = memory.Summarizer(llm, make_settings(summary_max_chars=600))

    summary, facts, digest = await summarizer.compress_with_facts(
        "他在用 Tailscale 远程连 Veyra，周末要重构前端。",
        [{"role": "user", "content": "又连不上了"}],
    )

    assert "Tailscale" in summary and "Veyra" in summary
    assert len(summary) <= 600
    assert digest == "他调了下远程连接"
    assert facts == []


async def test_compress_without_anchors_leaves_prompt_alone(make_settings):
    """第一版摘要（还没有上一版）不该凭空多出一段锚点要求。"""
    llm = _FakeLLM("【摘要】他在赶论文。\n【事实】\n")
    summarizer = memory.Summarizer(llm, make_settings(summary_max_chars=600))

    await summarizer.compress_with_facts("", [{"role": "user", "content": "论文写不完了"}])

    assert "必须原样保留" not in llm.messages[1]["content"]


def test_keep_anchors_respects_limit():
    summary = memory._keep_anchors("他在赶论文" * 200, ["Tailscale", "Veyra"], 60)
    assert "Tailscale" in summary and "Veyra" in summary
    assert len(summary) <= 60
