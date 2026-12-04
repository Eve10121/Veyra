"""文档里的「验收线数字」必须和真实用例数一致（2026-11-22）。

为什么要这条：
- 验收线数字被抄在了好几个地方（README、NEW-SESSION-PROMPT、交接单）。
- 2026-11-22 用户发现 README 还写着「684 个用例」，实际已经 766 ——
  每次加测试只改了 NEW-SESSION-PROMPT 那一处，另一处就一直漂着。
- 所以：**数字只留 NEW-SESSION-PROMPT 铁律 2 一处**，这个测试负责盯着它对不对，
  同时盯着 README 别再把数字抄回去。

收集规则和 `tests/run_tests.py` 对齐：只看 `app/tests/test_*.py` 里**模块顶层**的
`def test_*` / `async def test_*`（导入进来的、类里的不算）。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
TESTS_DIR = APP / "tests"
SESSION_PROMPT = APP.parent / "docs" / "NEW-SESSION-PROMPT.md"
README = APP.parent / "README.md"

COUNT_LINE = re.compile(r"现有\s*(\d+)\s*个测试是验收线")
BARE_COUNT = re.compile(r"\d+\s*个用例")


def count_test_cases() -> int:
    total = 0
    for path in sorted(TESTS_DIR.glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        total += sum(
            1
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name.startswith("test_")
        )
    return total


def test_session_prompt_count_matches_real_test_count():
    text = SESSION_PROMPT.read_text(encoding="utf-8")
    found = COUNT_LINE.search(text)
    assert found, "docs/NEW-SESSION-PROMPT.md 里找不到「现有 N 个测试是验收线」那一句"
    declared = int(found.group(1))
    actual = count_test_cases()
    assert declared == actual, (
        f"验收线数字过期：NEW-SESSION-PROMPT 写 {declared}，实际 {actual}。"
        "改完测试要把铁律 2 的数字一起改。"
    )


def test_readme_does_not_duplicate_the_count():
    """README 别再抄一份数字 —— 抄两份就一定会漂（684 vs 766 就是这么来的）。"""
    text = README.read_text(encoding="utf-8")
    stale = BARE_COUNT.search(text)
    assert stale is None, (
        f"README 里又出现了「{stale.group(0) if stale else ''}」这样的硬数字；"
        "改成指向 run_tests 的输出 / NEW-SESSION-PROMPT 铁律 2。"
    )
