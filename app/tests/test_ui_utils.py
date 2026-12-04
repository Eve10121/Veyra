"""前端纯函数（`app\\web\\static\\ui-utils.js`）的验收闸门。

真正跑在 node 里（`app\\tests\\ui_utils.test.js`），这里只负责把它拉进 Python 那套
`tests\\run_tests.py`，这样"验收线"仍然只有一处数字。

为什么值得有这层：这些函数坏掉**不会抛异常**，只会让界面悄悄变样
（译文失效、时间显示错、转义漏一个字符被当标签执行），靠肉眼看很难撞见。

没有 node 时**跳过并明确打印**，不假装通过。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
SCRIPT = APP / "tests" / "ui_utils.test.js"

# 便携环境里 node 不一定在 PATH 上，兜一下常见安装位置
FALLBACKS = (
    Path(r"C:\Program Files\nodejs\node.exe"),
    Path(r"C:\Program Files (x86)\nodejs\node.exe"),
)


def _node() -> str:
    for name in ("node", "node.exe"):
        found = shutil.which(name)
        if found:
            return found
    for candidate in FALLBACKS:
        if candidate.is_file():
            return str(candidate)
    return ""


def test_ui_utils_assertions_pass():
    """node 侧断言必须全过（含 exit 0）。"""
    node = _node()
    if not node:
        print("      （跳过：这台机器上没有 node，ui-utils 的断言没跑）")
        return
    result = subprocess.run(
        [node, str(SCRIPT)],
        capture_output=True,
        encoding="utf-8",      # node 输出是 UTF-8；用系统 GBK 解会 UnicodeDecodeError
        errors="replace",
        timeout=120,
        cwd=str(APP),
    )
    output = (result.stdout or "") + (result.stderr or "")
    assert result.returncode == 0, "ui-utils 的 node 断言没过：\n" + output[-3000:]
    assert "ok" in output, "node 没按预期输出：\n" + output[-1000:]
