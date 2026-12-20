from __future__ import annotations

from agent_core.engine.context import Stimulus
from tests.support_agent import AgentHarness, FakeLLM

IMAGE_BLOCK = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}}


class VisionLLM:
    def __init__(self, description: str = "一只橘猫趴在键盘上") -> None:
        self.description = description
        self.calls: list = []
        self.options: list[dict] = []

    async def chat(self, messages, **kwargs):
        self.calls.append(messages)
        self.options.append(dict(kwargs))
        return self.description

    async def aclose(self):
        return None


def build(make_settings, *, vision=None, **overrides):
    overrides.setdefault("time_aware", False)
    overrides.setdefault("vision_describe", True)
    # 默认让视觉模型与主模型（deepseek-flash）不同，走独立转述流程；
    # 测「同模型直接喂原图」的用例显式传 vision_model="deepseek-flash"。
    overrides.setdefault("vision_model", "vision-test-model")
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


async def test_带提问时图片附注要求结合问题作答(make_settings):
    vision = VisionLLM()
    harness, llm = build(make_settings, vision=vision)

    await harness.send("这个怎么用", images=[IMAGE_BLOCK])

    reply_prompt = llm.seen[-1][-1]["content"]
    assert "以上是图片内容的转述" in reply_prompt
    assert "严格以转述为准" in reply_prompt
    assert "不用复述图里有什么" not in reply_prompt
    assert "就像平时聊天那样接一句" not in reply_prompt


async def test_纯发图无文字保留自然闲聊附注(make_settings):
    vision = VisionLLM()
    harness, llm = build(make_settings, vision=vision)

    await harness.send("", images=[IMAGE_BLOCK])

    reply_prompt = llm.seen[-1][-1]["content"]
    assert "不用复述图里有什么" in reply_prompt
    assert "就像平时聊天那样接一句" in reply_prompt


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


async def test_主模型与视觉模型相同时直接喂原图不转述(make_settings):
    harness, llm = build(
        make_settings, vision=None, vision_model="deepseek-flash"
    )
    described: list = []

    async def spy(blocks, text):
        described.append((blocks, text))
        return "不应被调用"

    harness.agent.describe_images = spy

    await harness.send("图里是什么", images=[IMAGE_BLOCK])

    assert described == [], "同服务商同模型时不应调用 describe_images"
    assert len(llm.seen) == 1, "应只调用主模型一次"
    content = llm.seen[0][-1]["content"]
    assert isinstance(content, list)
    assert any(part.get("type") == "image_url" for part in content)


async def test_同服务商URL规范化相同且同模型也直接喂原图(make_settings):
    harness, llm = build(
        make_settings,
        vision=None,
        vision_model="deepseek-flash",
        model="deepseek-flash",
        base_url="https://api.deepseek.com",
        vision_base_url="https://api.deepseek.com/",
        vision_api_key="sk-separate-key",
    )
    described: list = []

    async def spy(blocks, text):
        described.append((blocks, text))
        return "不应被调用"

    harness.agent.describe_images = spy

    await harness.send("图里是什么", images=[IMAGE_BLOCK])

    assert described == []
    assert len(llm.seen) == 1
    content = llm.seen[0][-1]["content"]
    assert isinstance(content, list)
    assert any(part.get("type") == "image_url" for part in content)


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


async def test_提问导向的转述提示词与上限升级(make_settings):
    vision = VisionLLM("截图里的开关是关闭状态，数值 42，报错：连接超时")
    harness, llm = build(make_settings, vision=vision)
    question = "帮我看看这个界面哪里报错：" + "请仔细看每个按钮和数值。" * 20

    await harness.send(question, images=[IMAGE_BLOCK])

    prompt = vision.calls[0][0]["content"][0]["text"]
    assert "紧扣对方的问题重点观察" in prompt
    assert "不要笼统概括成三句话" in prompt
    for keyword in ("界面元素", "按钮/开关状态", "数值", "报错", "逐字完整抄下来", "布局位置", "多张图片", "差异"):
        assert keyword in prompt, keyword
    assert question[:500] in prompt, "用户配文不应再被截断到 100 字"
    assert vision.options[0]["max_tokens"] == 2048


async def test_图片转述升级截断上限(make_settings):
    vision = VisionLLM("字" * 5000)
    harness, lellm = build(make_settings, vision=vision)

    desc = await harness.agent.describe_images([IMAGE_BLOCK], "数一下图里有几个字")

    assert desc is not None and len(desc) == 4000
    assert vision.options[0]["max_tokens"] == 2048


async def test_图文提问不覆盖recall和extra_note(make_settings):
    vision = VisionLLM("开关状态：关闭；数值：42")
    harness, llm = build(make_settings, vision=vision)
    conversation = harness.conversation()
    conversation.recall_note = lambda text: "RECALL_MARKER"
    stim = Stimulus(
        session_key="private:20001",
        text="这个开关是开着还是关着？",
        images=[IMAGE_BLOCK],
        extra_note="EXTRA_NOTE_MARKER",
    )

    await harness.agent.turn(stim, harness.channel, conversation)

    prompt = llm.seen[-1][-1]["content"]
    assert isinstance(prompt, str)
    assert "开关状态：关闭；数值：42" in prompt
    assert "RECALL_MARKER" in prompt, "image_note 不应覆盖记忆召回"
    assert "EXTRA_NOTE_MARKER" in prompt, "image_note 不应覆盖 extra_note"
    assert "这个开关是开着还是关着？" in prompt
    assert "以上是图片内容的转述" in prompt
    assert "不用复述图里有什么" not in prompt
    assert "就像平时聊天那样接一句" not in prompt
