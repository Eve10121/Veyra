"""情绪 → 音色路由（2026-11-30）。

规则：只认模型明确带的情绪标签（`[[emotion:…]]`），关键词猜出来的情绪不参与；
没配、配空、配坏一律回落到主音色 —— 宁可不变声，也不要「语气和音色对不上」。
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from services import tts
from tests.support import test_tmp_root


def _cfg(**over) -> dict:
    base = {"cloud_voice": "main-voice", "emotion_voices": {"sad": "sad-voice"}}
    base.update(over)
    return base


def test_mapped_emotion_uses_its_own_voice():
    assert tts.voice_for("sad", _cfg()) == "sad-voice"
    assert tts.voice_for("SAD", _cfg()) == "sad-voice"   # 大小写不敏感


def test_unmapped_emotion_falls_back_to_main_voice():
    assert tts.voice_for("happy", _cfg()) == "main-voice"
    assert tts.voice_for("", _cfg()) == "main-voice"
    assert tts.voice_for(None, _cfg()) == "main-voice"


def test_broken_mapping_falls_back_to_main_voice():
    assert tts.voice_for("sad", _cfg(emotion_voices=None)) == "main-voice"
    assert tts.voice_for("sad", _cfg(emotion_voices={"sad": ""})) == "main-voice"
    assert tts.voice_for("sad", _cfg(emotion_voices={"sad": "   "})) == "main-voice"


def test_load_config_sanitizes_emotion_voices():
    """坏配置（空键、空值、大小写）读进来要收拾干净，别让一条坏数据拖垮朗读。"""
    base = test_tmp_root() / "tts_emotion_cfg"
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True, exist_ok=True)
    path = base / "tts.json"
    path.write_text(
        json.dumps({"emotion_voices": {" Sad ": " sad-voice ", "": "x", "happy": ""}}),
        encoding="utf-8",
    )
    real = tts.CONFIG_FILE
    tts.CONFIG_FILE = path
    try:
        cfg = tts.load_config()
        assert cfg["emotion_voices"] == {"sad": "sad-voice"}
    finally:
        tts.CONFIG_FILE = real
        shutil.rmtree(base, ignore_errors=True)
