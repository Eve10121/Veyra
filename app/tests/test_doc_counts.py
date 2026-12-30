"""公开文档只在索引维护一次测试基线，且不能依赖本地计划和交接记录。

收集规则和 `tests/run_tests.py` 对齐：只看 `app/tests/test_*.py` 里**模块顶层**的
`def test_*` / `async def test_*`（导入进来的、类里的不算）。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
TESTS_DIR = APP / "tests"
DOCS = APP.parent / "docs"
INDEX = DOCS / "README.md"
README = APP.parent / "README.md"

COUNT_LINE = re.compile(r"Python 测试基线为\s*(\d+)\s*项")
BARE_COUNT = re.compile(r"\d+\s*个用例|Python 测试基线为\s*\d+")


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


def test_index_count_matches_real_test_count():
    counts = COUNT_LINE.findall(INDEX.read_text(encoding="utf-8"))
    assert counts == [str(count_test_cases())], "请更新 docs/README.md 的 Python 测试基线"


def test_readme_does_not_duplicate_the_count():
    """README 别再抄一份数字 —— 抄两份就一定会漂（684 vs 766 就是这么来的）。"""
    text = README.read_text(encoding="utf-8")
    stale = BARE_COUNT.search(text)
    assert stale is None, (
        f"README 里又出现了「{stale.group(0) if stale else ''}」这样的硬数字；"
        "改成指向 run_tests 的输出或 docs/README.md。"
    )


def test_public_document_links():
    ignore = (APP.parent / ".gitignore").read_text(encoding="utf-8")
    public = {DOCS / name for name in re.findall(r"^!/docs/([^/\n]+\.md)$", ignore, re.M)}
    assert INDEX in public
    index = INDEX.read_text(encoding="utf-8")
    for page in public | {README}:
        if page not in (INDEX, README):
            assert f"]({page.name})" in index, f"文档索引缺少 {page.name}"
        for link in re.findall(r"\]\(([^)#\s]+\.md)(?:#[^)]*)?\)", page.read_text(encoding="utf-8")):
            if "://" in link:
                continue
            target = (page.parent / link).resolve()
            assert target.is_file(), f"{page.name} 的链接失效：{link}"
            if DOCS in target.parents:
                assert target in public, f"{page.name} 引用了未公开的文档：{link}"
