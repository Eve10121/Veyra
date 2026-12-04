"""前端 12 个功能面板（`app/web/static/panels/*.js`）的 DOM 交互回归测试。

真正跑在 Node + MiniDOM 里（`app/tests/panels_dom.test.js`），这里把它纳进
`tests/run_tests.py` 的统一验收线；没有 node 时跳过并明确打印。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
SCRIPT = APP / "tests" / "panels_dom.test.js"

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


def test_frontend_panels_dom_interactions_pass():
    """12 个前端面板 DOM 渲染与交互断言必须全部通过。"""
    node = _node()
    if not node:
        print("      （跳过：这台机器上没有 node，panels_dom 的断言没跑）")
        return
    result = subprocess.run(
        [node, str(SCRIPT)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        cwd=str(APP),
    )
    output = (result.stdout or "") + (result.stderr or "")
    assert result.returncode == 0, "panels_dom.test.js 没通过：\n" + output[-3000:]
    assert "ok panels_dom:" in output, "node 没按预期输出：\n" + output[-1000:]
