"""零依赖测试运行器：没有 pytest 也能跑全部用例。

    python tests/run_tests.py            # 跑全部
    python tests/run_tests.py dispatcher # 只跑文件名包含 dispatcher 的

有 pytest 时仍然可以用 `pytest -q`，两套入口共用同一批用例。
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import os
import sys
import tempfile
import traceback
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 默认把测试临时目录隔离到系统 temp，避免在仓库根生成 *_test/ 残留目录
os.environ.setdefault(
    "VEYRA_TEST_TMP",
    os.environ.get("QQBOT_TEST_TMP") or str(Path(tempfile.gettempdir()) / "veyra-testtmp"),
)

from tests.support import default_settings, make_settings  # noqa: E402

FIXTURES = {
    "settings": default_settings,
    "make_settings": lambda: make_settings,
}


def run_case(func, kwargs):
    if inspect.iscoroutinefunction(func):
        return asyncio.run(func(**kwargs))
    result = func(**kwargs)
    if inspect.iscoroutine(result):
        return asyncio.run(result)
    return result


def main(argv: list[str]) -> int:
    keyword = argv[0] if argv else ""
    passed = 0
    skipped = 0
    failures: list[tuple[str, str]] = []

    for path in sorted((ROOT / "tests").glob("test_*.py")):
        if keyword and keyword not in path.name:
            continue
        module = importlib.import_module(f"tests.{path.stem}")
        for name, func in inspect.getmembers(module, inspect.isfunction):
            if not name.startswith("test_") or func.__module__ != module.__name__:
                continue
            params = inspect.signature(func).parameters
            try:
                kwargs = {param: FIXTURES[param]() for param in params}
            except KeyError as exc:
                failures.append((name, f"未知的 fixture：{exc}"))
                continue
            label = f"{path.stem}::{name}"
            try:
                run_case(func, kwargs)
            except unittest.SkipTest as exc:
                skipped += 1
                print(f"skip {label} ({exc})")
            except Exception:  # noqa: BLE001
                failures.append((label, traceback.format_exc()))
                print(f"FAIL {label}")
            else:
                passed += 1
                print(f"ok   {label}")

    print()
    for label, detail in failures:
        print(f"===== {label} =====")
        print(detail)

    total = passed + len(failures)
    skip_note = f"，{skipped} 跳过" if skipped else ""
    print(f"结果：{passed}/{total} 通过，{len(failures)} 失败{skip_note}")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
