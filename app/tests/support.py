"""测试辅助：让测试既能在 pytest 下跑，也能用 tests/run_tests.py 零依赖跑。"""

from __future__ import annotations

import dataclasses
import os
import shutil
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

from agent_core.config import Settings


class raises:  # noqa: N801 - 刻意模仿 pytest.raises 的用法
    """pytest.raises 的最小替代品，支持 `with raises(X) as info: info.value`。"""

    def __init__(self, exc_type: type[BaseException]) -> None:
        self.exc_type = exc_type
        self.value: BaseException | None = None

    def __enter__(self) -> "raises":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            raise AssertionError(f"期望抛出 {self.exc_type.__name__}，但没有抛出任何异常")
        if issubclass(exc_type, self.exc_type):
            self.value = exc
            return True
        return False


def default_settings() -> Settings:
    return Settings(api_key="sk-test-1234567890")


def make_settings(**overrides) -> Settings:
    return dataclasses.replace(default_settings(), **overrides)


def test_tmp_root() -> Path:
    """统一的测试临时根目录：优先 VEYRA_TEST_TMP，兜底兼容旧 QQBOT_TEST_TMP。"""
    raw = os.environ.get("VEYRA_TEST_TMP") or os.environ.get("QQBOT_TEST_TMP")
    return Path(raw).resolve() if raw else (Path(tempfile.gettempdir()) / "veyra-testtmp").resolve()


@contextmanager
def temp_dir(name: str = "case"):
    """临时目录：落在 test_tmp_root() 下，退出时清理。

    刻意不用 `tempfile.TemporaryDirectory`：它在 Windows 上创建的目录带受限 ACL，
    在 DSH 沙箱里子进程再往里写会被拒绝（WinError 5 / Errno 13）；
    普通的 `Path.mkdir` 会继承父目录权限，才是这里能用的写法。
    """
    root = test_tmp_root()
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"tmp_{name}_{uuid.uuid4().hex[:8]}"
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)

