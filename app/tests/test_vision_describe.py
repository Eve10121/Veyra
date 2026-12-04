from __future__ import annotations

from tests.support_agent import AgentHarness, FakeLLM

IMAGE_BLOCK = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}}


class VisionLLM:
    def __init__(self, description: str = "一只橘猫趴在键盘上") -> None:
        self.description = description
        self.calls: list = []

    async def chat(self, messages, **kwargs):
        self.calls.append(messages)
        return self.description

    async def aclose(self):
        return None


def build(make_settings, *, vision=None, **overrides):
    overrides.setdefault("time_aware", False)
    overrides.setdefault("vision_describe", True)
    settings = make_settings(rate_limit_seconds=0, **overrides)
    llm = FakeLLM("这是她说的")
    harness = AgentHarness(settings, llm, vision_llm=vision)
    return harness, llm


async def test_系统提示里也有不要复述的规则(make_settings):
    harness, llm = build(make_settings, vision=None)

    await harness.send("这个", images=[IMAGE_BLOCK])

    system = llm.seen[-1][0]["content"]
    assert "不要复述画面里有什么" in system


async def test_关闭看图时不加这段规则(make_settings):
    harness, llm = build(make_settings, vision=None, vision_enabled=False)

    await harness.send("这个", images=[IMAGE_BLOCK])

    system = llm.seen[-1][0]["content"]
    assert "不要复述画面里有什么" not in system


async def test_图片消息会要求不要复述画面(make_settings):
    vision = VisionLLM()
    harness, llm = build(make_settings, vision=vision)

    await harness.send("这个", images=[IMAGE_BLOCK])

    reply_prompt = llm.seen[-1][-1]["content"]
    assert "不用复述图里有什么" in reply_prompt


async def test_描述先过一遍聊天模型(make_settings):
    vision = VisionLLM()
    harness, llm = build(make_settings, vision=vision)

    await harness.send("你看这个", images=[IMAGE_BLOCK])

    # 视觉模型被问的是"把图转述出来"
    assert "如实转述" in vision.calls[0][0]["content"][0]["text"]
    # 聊天模型收到的消息里带着描述
    user_text = llm.seen[0][-1]["content"]
    assert "对方发来一张图片" in user_text
    assert "一只橘猫趴在键盘上" in user_text
    # 图片块没有直接丢给聊天模型
    assert isinstance(user_text, str)


async def test_description_prompt_asks_for_full_transcription(make_settings):
    vision = VisionLLM("1+1=2")
    harness, llm = build(make_settings, vision=vision)

    await harness.send("这题怎么做", images=[IMAGE_BLOCK])

    prompt = vision.calls[0][0]["content"][0]["text"]
    assert "逐字完整抄下来" in prompt
    assert "不要概括" in prompt
    assert "不要解题" in prompt


async def test_system_prompt_tells_her_to_answer_questions(make_settings):
    harness, llm = build(make_settings, vision=None)

    await harness.send("这题怎么做", images=[IMAGE_BLOCK])

    system = llm.seen[-1][0]["content"]
    assert "题目" in system
    assert "直接把答案说出来" in system


async def test_关闭描述时退回老路子(make_settings):
    vision = VisionLLM()
    harness, llm = build(make_settings, vision=vision, vision_describe=False)

    await harness.send("你看这个", images=[IMAGE_BLOCK])

    # 老做法：整段交给视觉模型，聊天模型不参与
    assert vision.calls
    assert llm.seen == []


async def test_没有独立视觉模型也先描述(make_settings):
    """只有聊天模型时，也要先描述再回复，否则它只会看图说话、接不上上下文。"""
    harness, llm = build(make_settings, vision=None)

    await harness.send("你看这个", images=[IMAGE_BLOCK])

    # 第一次调用是"转述"，第二次才是正常回复
    assert len(llm.seen) == 2
    assert "如实转述" in llm.seen[0][-1]["content"][0]["text"]
    reply_prompt = llm.seen[1][-1]["content"]
    assert "对方发来一张图片" in reply_prompt


async def test_描述失败时仍然能回话(make_settings):
    class Broken:
        async def chat(self, messages, **kwargs):
            from agent_core.llm import LLMError

            raise LLMError("视觉挂了")

        async def aclose(self):
            return None

    harness, llm = build(make_settings, vision=Broken())

    await harness.send("你看这个", images=[IMAGE_BLOCK])

    # 图片块丢掉，交给聊天模型接着聊，而不是再失败一次
    user_text = llm.seen[0][-1]["content"]
    assert "图片没看清" in user_text
