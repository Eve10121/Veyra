"""跨平台适配回归测试：audioop 替代、扩展平台过滤与系统状态探测。"""

from __future__ import annotations

import array
import io
import json
import sys
import wave
from pathlib import Path

from services import extensions as ext_svc
from services import tts
from tests.support import test_tmp_root


def _make_wav(samples: list[int], rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    arr = array.array("h", samples)
    if sys.byteorder != "little":
        arr.byteswap()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(arr.tobytes())
    return buf.getvalue()


def _read_samples(data: bytes) -> list[int]:
    with wave.open(io.BytesIO(data), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    arr = array.array("h")
    arr.frombytes(raw)
    if sys.byteorder != "little":
        arr.byteswap()
    return list(arr)


def test_normalize_wav_boosts_quiet_pcm_without_audioop():
    quiet = _make_wav([0, 1000, -2000, 1500, 0])
    out = tts.normalize_wav(quiet)
    samples = _read_samples(out)
    peak = max(abs(min(samples)), abs(max(samples)))
    expected = int(tts.TARGET_PEAK * 32767)
    assert abs(peak - expected) <= 2


def test_normalize_wav_keeps_loud_pcm_unchanged():
    loud = _make_wav([0, 29000, -29000, 0])
    assert tts.normalize_wav(loud) == loud


def test_extension_platform_filter_blocks_unsupported_os():
    base = test_tmp_root() / "ext_platforms"
    ext_dir = base / "extensions"
    state_file = base / "extensions.json"
    bad = ext_dir / "only_other_os"
    good = ext_dir / "this_os"
    bad.mkdir(parents=True, exist_ok=True)
    good.mkdir(parents=True, exist_ok=True)
    (bad / "manifest.json").write_text(
        json.dumps({"api": 1, "platforms": ["nonexistent_os"], "tools": []}),
        encoding="utf-8",
    )
    (good / "manifest.json").write_text(
        json.dumps(
            {
                "api": 1,
                "platforms": [sys.platform],
                "tools": [{"name": "ok_tool", "handler": "m:f", "description": "ok"}],
            }
        ),
        encoding="utf-8",
    )
    state_file.write_text(
        json.dumps({"only_other_os": {"enabled": True}, "this_os": {"enabled": True}}),
        encoding="utf-8",
    )

    old_dir, old_state = ext_svc.EXT_DIR, ext_svc.STATE_FILE
    ext_svc.EXT_DIR, ext_svc.STATE_FILE = ext_dir, state_file
    try:
        by_name = {item.name: item for item in ext_svc.discover()}
    finally:
        ext_svc.EXT_DIR, ext_svc.STATE_FILE = old_dir, old_state

    assert by_name["only_other_os"].enabled is False
    assert "不支持此扩展" in by_name["only_other_os"].error
    assert by_name["this_os"].enabled is True
    assert by_name["this_os"].error == ""


def test_windows_only_extension_manifests_declare_win32():
    root = Path(__file__).resolve().parents[2] / "data" / "extensions"
    for name in ("maa", "m7a", "windows_mcp", "app_control", "desktop_pet"):
        manifest = json.loads((root / name / "manifest.json").read_text(encoding="utf-8-sig"))
        assert manifest.get("platforms") == ["win32"], f"{name} 应声明 win32 平台"
