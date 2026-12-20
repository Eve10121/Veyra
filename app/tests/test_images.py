from __future__ import annotations

from agent_core.images import sniff_mime, text_with_images, to_block

from tests.support_agent import AgentHarness, FakeLLM

PNG = b"\x89PNG\r\n\x1a\n" + b"fake-png-body"
GIF = b"GIF89a" + b"fake-gif-body"


def png_block() -> dict:
    return to_block(PNG, "image/png", "auto")


def test_sniff_mime():
    assert sniff_mime(PNG) == "image/png"
    assert sniff_mime(GIF) == "image/gif"
    assert sniff_mime(b"\xff\xd8\xff\xe0") == "image/jpeg"
    assert sniff_mime(b"unknown") == ""


def test_to_block_shape():
    block = to_block(PNG, "image/png", "low")
    assert block["type"] == "image_url"
    assert block["image_url"]["url"].startswith("data:image/png;base64,")
    assert block["image_url"]["detail"] == "low"


def test_text_with_images():
    blocks = [{"type": "image_url", "image_url": {"url": "data:x"}}]
    assert text_with_images("", []) == ""
    assert text_with_images("你好", []) == "你好"
    parts = text_with_images("看这个", blocks)
    assert parts[0] == {"type": "text", "text": "看这个"}
    assert len(parts) == 2
    only_image = text_with_images("   ", blocks)
    assert len(only_image) == 1


async def test_agent_sends_image_to_model(make_settings):
    settings = make_settings(rate_limit_seconds=0, vision_enabled=True, vision_describe=False)
    llm = FakeLLM("看到啦")
    harness = AgentHarness(settings, llm)

    await harness.send("", images=[png_block()])

    content = llm.seen[0][-1]["content"]
    assert isinstance(content, list)
    assert any(part.get("type") == "image_url" for part in content)


async def test_agent_switches_model_only_with_image(make_settings):
    settings = make_settings(
        rate_limit_seconds=0,
        vision_enabled=True,
        vision_describe=False,
        model="deepseek-chat",
        vision_model="deepseek-flash",
    )
    llm = FakeLLM("嗯", "看到啦")
    harness = AgentHarness(settings, llm)

    # 纯文字：不指定模型，走默认
    await harness.send("在干嘛")
    await harness.send("", images=[png_block()])

    assert llm.models[0] is None
    assert llm.models[1] == "deepseek-flash"


async def test_agent_uses_separate_vision_client(make_settings):
    """配了独立视觉模型/供应商时，带图的那一轮先转述，再由主模型回话。"""
    settings = make_settings(
        rate_limit_seconds=0, vision_model="vision-test-model"
    )
    main_llm = FakeLLM("普通回复", "哇好可爱的猫")
    vision_llm = FakeLLM("图里是一只猫")

    harness = AgentHarness(settings, main_llm, vision_llm=vision_llm)

    await harness.send("在干嘛")
    await harness.send("", images=[png_block()])

    # 图片先给视觉模型描述，再由聊天模型用自己的语气回话
    assert len(vision_llm.seen) == 1
    assert len(main_llm.seen) == 2
    vision_content = vision_llm.seen[0][-1]["content"]
    assert isinstance(vision_content, list)
    last_user = main_llm.seen[-1][-1]["content"]
    assert "图里是一只猫" in last_user  # 描述被带进了聊天模型


async def test_agent_without_images_sends_plain_text(make_settings):
    settings = make_settings(rate_limit_seconds=0, vision_enabled=False)
    llm = FakeLLM("嗯")
    harness = AgentHarness(settings, llm)

    await harness.send("普通消息")

    assert isinstance(llm.seen[0][-1]["content"], str)
    assert llm.models[0] is None
