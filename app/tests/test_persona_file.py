from __future__ import annotations

from pathlib import Path

from agent_core.config import Settings

from tests.test_persistence import scratch


def make_env(**extra) -> dict[str, str]:
    env = {"DEEPSEEK_API_KEY": "sk-test"}
    env.update({k: str(v) for k, v in extra.items()})
    return env


def test_persona_file_overrides_env():
    folder = scratch()
    persona = folder / "persona.txt"
    persona.write_text("【角色名字】小鱼\n第二行\n", encoding="utf-8")

    settings = Settings.from_env(make_env(SYSTEM_PROMPT="旧的", PERSONA_FILE=str(persona)))

    assert settings.system_prompt.startswith("【角色名字】小鱼")
    assert "第二行" in settings.system_prompt


def test_missing_persona_file_falls_back():
    settings = Settings.from_env(
        make_env(SYSTEM_PROMPT="后备人设", PERSONA_FILE="不存在的文件.txt")
    )
    assert settings.system_prompt == "后备人设"


def test_env_string_still_understands_backslash_n():
    settings = Settings.from_env(make_env(SYSTEM_PROMPT="第一行\\n第二行"))
    assert settings.system_prompt == "第一行\n第二行"


def test_empty_persona_file_keeps_env_value():
    folder = scratch()
    persona = folder / "persona.txt"
    persona.write_text("   \n\n", encoding="utf-8")

    settings = Settings.from_env(make_env(SYSTEM_PROMPT="保留我", PERSONA_FILE=str(persona)))

    assert settings.system_prompt == "保留我"
