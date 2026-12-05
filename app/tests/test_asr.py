"""云端 ASR 转写、配置持久化与离线 Whisper 状态检测测试。"""

from __future__ import annotations

import tempfile
import wave
from io import BytesIO
from pathlib import Path

import httpx
from server import routes_tts
from services import asr


def _with_temp_asr_paths(fn):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        old_cfg = asr.CONFIG_FILE
        old_lib = asr.LIB_DIR
        old_wh = asr.WHISPER_DIR
        old_venv = asr.VENV_PY
        old_model = asr.MODEL_ROOT
        try:
            asr.CONFIG_FILE = root / "config" / "asr.json"
            asr.LIB_DIR = root / "asr" / "lib"
            asr.WHISPER_DIR = root / "asr" / "models"
            asr.VENV_PY = root / "asr-venv" / "python.exe"
            asr.MODEL_ROOT = root / "asr" / "sensevoice"
            fn(root)
        finally:
            asr.CONFIG_FILE = old_cfg
            asr.LIB_DIR = old_lib
            asr.WHISPER_DIR = old_wh
            asr.VENV_PY = old_venv
            asr.MODEL_ROOT = old_model


def test_asr_config_save_and_key_retention():
    def run(_root: Path):
        ok, err, cfg = asr.save_config(
            {
                "backend": "cloud",
                "cloud_base_url": "https://api.example.com/v1",
                "cloud_model": "whisper-1",
                "cloud_language": "zh",
                "cloud_api_key": "sk-secret-12345678",
                "whisper_model": "base",
            }
        )
        assert ok and not err, err
        assert cfg["backend"] == "cloud"
        assert cfg["cloud_api_key"] == "sk-secret-12345678"
        assert cfg["whisper_model"] == "base"

        # 留空 api_key 不应覆盖已保存的密钥
        ok2, err2, cfg2 = asr.save_config({"cloud_api_key": "", "cloud_model": "whisper-2"})
        assert ok2 and not err2, err2
        assert cfg2["cloud_api_key"] == "sk-secret-12345678"
        assert cfg2["cloud_model"] == "whisper-2"

        # 非法后端与非法 URL 应拒绝
        bad_ok, _, _ = asr.save_config({"backend": "invalid"})
        assert not bad_ok
        bad_url, _, _ = asr.save_config({"cloud_base_url": "ftp://example.com"})
        assert not bad_url

        # 显式清空密钥
        ok3, _, cfg3 = asr.save_config({"clear_cloud_api_key": True})
        assert ok3 and cfg3["cloud_api_key"] == ""

    _with_temp_asr_paths(run)


def test_asr_pcm_to_wav_wraps_raw_and_keeps_wav():
    raw_pcm = b"\x00\x00" * 320
    wav_bytes = asr._pcm_to_wav(raw_pcm)
    assert wav_bytes[:4] == b"RIFF" and wav_bytes[8:12] == b"WAVE"
    with wave.open(BytesIO(wav_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 16000
        assert wf.readframes(320) == raw_pcm

    # 已经是 WAV 时直接透传
    assert asr._pcm_to_wav(wav_bytes) == wav_bytes


def test_asr_transcribe_cloud_success_and_error():
    captured: dict = {}

    def fake_post(url, *, headers=None, data=None, files=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["data"] = data
        captured["files"] = files
        return httpx.Response(200, json={"text": "你好世界"})

    old_post = httpx.post
    try:
        httpx.post = fake_post  # type: ignore[assignment]
        ok, text, err = asr.transcribe_cloud(
            b"\x01\x00" * 160,
            base_url="https://api.example.com/v1/",
            api_key="sk-test-9999",
            model="FunAudioLLM/SenseVoiceSmall",
            language="zh",
        )
        assert ok and not err, err
        assert text == "你好世界"
        assert captured["url"] == "https://api.example.com/v1/audio/transcriptions"
        assert captured["headers"]["Authorization"] == "Bearer sk-test-9999"
        assert captured["data"] == {"model": "FunAudioLLM/SenseVoiceSmall", "language": "zh"}
        assert captured["files"]["file"][0] == "audio.wav"
        assert captured["files"]["file"][1][:4] == b"RIFF"

        def fake_err(*_args, **_kwargs):
            return httpx.Response(401, json={"error": {"message": "invalid api key"}})

        httpx.post = fake_err  # type: ignore[assignment]
        ok2, text2, err2 = asr.transcribe_cloud(
            b"\x01\x00" * 160,
            base_url="https://api.example.com/v1",
            api_key="sk-bad",
            model="whisper-1",
        )
        assert not ok2 and text2 == ""
        assert "401" in err2 and "invalid api key" in err2
    finally:
        httpx.post = old_post  # type: ignore[assignment]


def test_asr_transcribe_auto_falls_back_to_cloud():
    def run(_root: Path):
        asr.save_config(
            {
                "backend": "auto",
                "cloud_base_url": "https://api.example.com/v1",
                "cloud_api_key": "sk-auto-key-1234",
                "cloud_model": "whisper-1",
            }
        )
        old_post = httpx.post
        old_port_open = asr.port_open
        try:
            asr.port_open = lambda timeout=0.3: False  # type: ignore[assignment]
            httpx.post = lambda *a, **kw: httpx.Response(200, json={"text": "云端识别成功"})  # type: ignore[assignment]
            ok, text, err = asr.transcribe(b"\x00\x00" * 160)
            assert ok and not err, err
            assert text == "云端识别成功"
        finally:
            httpx.post = old_post  # type: ignore[assignment]
            asr.port_open = old_port_open  # type: ignore[assignment]

    _with_temp_asr_paths(run)


def test_asr_whisper_status_and_overall_status():
    def run(_root: Path):
        old_port_open = asr.port_open
        try:
            asr.port_open = lambda timeout=0.3: False  # type: ignore[assignment]
            st0 = asr.status()
            assert st0["active"] == "none"
            assert not st0["whisper"]["ready"]
            assert len(st0["whisper"]["missing"]) > 0

            # 补齐 lib 与 whisper-small 必需文件
            asr.LIB_DIR.mkdir(parents=True, exist_ok=True)
            for name in asr.LIB_MEMBERS.values():
                (asr.LIB_DIR / name).write_bytes(b"ok")
            m_dir = asr.WHISPER_DIR / "whisper-small"
            for rel in asr.WHISPER_REQUIRED:
                target = m_dir / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"ok")

            st1 = asr.status()
            assert st1["whisper"]["ready"]
            assert st1["active"] == "whisper"
            assert "small" in st1["whisper"]["installed_models"]
        finally:
            asr.port_open = old_port_open  # type: ignore[assignment]

    _with_temp_asr_paths(run)


def test_asr_masked_config_hides_secret():
    masked = routes_tts._masked_asr_config({"cloud_api_key": "sk-abcdefgh1234", "backend": "cloud"})
    assert masked["cloud_api_key_set"] is True
    assert masked["cloud_api_key"] == "…1234"
    assert "abcdefgh" not in masked["cloud_api_key"]

    empty = routes_tts._masked_asr_config({"cloud_api_key": "", "backend": "auto"})
    assert empty["cloud_api_key_set"] is False
    assert empty["cloud_api_key"] == ""
