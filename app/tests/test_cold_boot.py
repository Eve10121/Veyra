r"""无 .env / 无 API Key 冷启动测试（Windows 安装包首次运行与 Docker 首次启动）。"""

from __future__ import annotations

import os
from pathlib import Path

import bootstrap
from agent_setup import build_agent
from tests.support import temp_dir


def test_bootstrap_allows_keyless_cold_boot_for_onboarding():
    saved_key = os.environ.pop("DEEPSEEK_API_KEY", None)
    try:
        with temp_dir("cold_boot") as tmp:
            missing_env = Path(tmp) / "missing.env"
            base, effective = bootstrap.load_settings_pair(missing_env)
            assert base.api_key == ""
            agent = build_agent(effective)
            assert agent is not None
    finally:
        if saved_key is not None:
            os.environ["DEEPSEEK_API_KEY"] = saved_key


def test_bootstrap_preserves_env_key_when_present():
    saved_key = os.environ.pop("DEEPSEEK_API_KEY", None)
    try:
        with temp_dir("cold_boot") as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("DEEPSEEK_API_KEY=sk-coldboot-test\n", encoding="utf-8")
            base, _ = bootstrap.load_settings_pair(env_file)
            assert base.api_key == "sk-coldboot-test"
    finally:
        if saved_key is not None:
            os.environ["DEEPSEEK_API_KEY"] = saved_key
