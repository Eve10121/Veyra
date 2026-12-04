from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault(
    "VEYRA_TEST_TMP",
    os.environ.get("QQBOT_TEST_TMP") or str(Path(tempfile.gettempdir()) / "veyra-testtmp"),
)

from agent_core.config import Settings


@pytest.fixture()
def settings() -> Settings:
    return Settings(api_key="sk-test-1234567890")


@pytest.fixture()
def make_settings():
    def _make(**overrides) -> Settings:
        import dataclasses

        return dataclasses.replace(Settings(api_key="sk-test-1234567890"), **overrides)

    return _make
