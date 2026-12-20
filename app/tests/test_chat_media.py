"""聊天图片缓存：落盘、引用、历史字段不污染模型上下文。"""

from __future__ import annotations

import base64
import os
from pathlib import Path

from agent_core.session import Conversation
from services import chat_media
from tests.support import test_tmp_root

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAFgwJ/lK3Q6wAAAABJRU5ErkJggg=="
)


def _test_media_dir():
    base = test_tmp_root()
    folder = base / "chat_media_test"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def test_chat_media_save_resolve_and_url():
    old = chat_media.MEDIA_DIR
    base = test_tmp_root()
    folder = base / "chat_media_test"
    folder.mkdir(parents=True, exist_ok=True)
    chat_media.MEDIA_DIR = folder
    saved = None
    try:
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
        ref = chat_media.save(png, "image/png")
        saved = chat_media.resolve(ref["id"])
        assert ref["id"].endswith(".png")
        assert ref["bytes"] == len(png)
        assert saved is not None
        assert saved.read_bytes() == png
        assert chat_media.url(ref) == f"/api/media/{ref['id']}"
        assert chat_media.resolve("../x.png") is None
        assert chat_media.resolve("nope.png") is None
    finally:
        chat_media.MEDIA_DIR = old
        if saved is not None:
            try:
                saved.unlink()
            except OSError:
                pass


def test_decode_images_saves_refs():
    from server.routes_chat import _decode_images

    old = chat_media.MEDIA_DIR
    folder = _test_media_dir()
    chat_media.MEDIA_DIR = folder
    refs = []
    try:
        data_url = "data:image/png;base64," + base64.b64encode(PNG).decode("ascii")
        blocks, refs = _decode_images([data_url])
        assert len(blocks) == 1
        assert blocks[0]["image_url"]["detail"] == "high"
        assert len(refs) == 1
        path = chat_media.resolve(refs[0]["id"])
        assert path is not None
        assert path.read_bytes() == PNG

        low_blocks, low_refs = _decode_images([data_url], detail="low")
        assert low_blocks[0]["image_url"]["detail"] == "low"
        refs.extend(low_refs)
    finally:
        chat_media.MEDIA_DIR = old
        for ref in refs:
            path = chat_media.resolve(ref["id"])
            if path is not None:
                try:
                    path.unlink()
                except OSError:
                    pass


def test_settings_vision_detail_defaults_high_and_env_overrides():
    from agent_core.config import Settings

    assert Settings(api_key="sk-test-1234567890").vision_detail == "high"
    assert Settings.from_env({"DEEPSEEK_API_KEY": "sk-test-1234567890"}).vision_detail == "high"
    assert (
        Settings.from_env(
            {"DEEPSEEK_API_KEY": "sk-test-1234567890", "VISION_DETAIL": "low"}
        ).vision_detail
        == "low"
    )


def test_history_includes_media_urls():
    from chat_web import Bridge

    conv = Conversation(key="k")
    conv.turns.append(
        {
            "role": "user",
            "content": "[图片]",
            "images": [{"id": "abc12345.png", "mime": "image/png"}],
        }
    )

    class Sessions:
        def get(self, key):
            return conv

    class FakeBridge:
        active_key = "k"
        sessions = Sessions()

    items = Bridge.history(FakeBridge())
    assert items[0]["images"] == ["/api/media/abc12345.png"]


def test_conversation_keeps_image_refs_but_not_in_messages():
    conv = Conversation(key="test")
    conv.turns.append(
        {
            "role": "user",
            "content": "[图片]",
            "images": [{"id": "abc12345.png", "mime": "image/png"}],
        }
    )
    conv.turns.append(
        {
            "role": "assistant",
            "content": "好看",
            "images": [{"id": "def67890.png", "mime": "image/png"}],
        }
    )
    restored = Conversation.from_dict(conv.to_dict())
    assert restored.turns[0]["images"][0]["id"] == "abc12345.png"
    assert restored.turns[1]["images"][0]["id"] == "def67890.png"

    messages = restored.build_messages("系统", max_turns=10)
    assert all("images" not in item for item in messages)
    assert messages[1]["content"] == "[图片]"
    assert messages[2]["content"] == "好看"
