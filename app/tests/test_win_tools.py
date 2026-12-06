r"""Windows-MCP 扩展：启动命令的查找优先级与缺失提示。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from tests.support import temp_dir

MODULE = (
    Path(__file__).resolve().parents[2]
    / "data" / "extensions" / "windows_mcp" / "win_tools.py"
)


def _load():
    spec = importlib.util.spec_from_file_location("win_tools_under_test", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Ctx:
    def __init__(self, config: dict | None = None) -> None:
        self.config = dict(config or {})


def _patch(module, *, bundled: Path, local: Path, module_ok: bool, which: str | None,
           bundled_python: Path | None = None, runtime_ok: bool = False):
    old = (
        module.BUNDLED_EXE,
        module.BUNDLED_PYTHON,
        module.LOCAL_EXE,
        module._module_available,
        module._runtime_python_ready,
        module.shutil.which,
    )
    module.BUNDLED_EXE = bundled
    module.BUNDLED_PYTHON = bundled_python or (bundled.with_name("no-python.exe"))
    module.LOCAL_EXE = local
    module._module_available = lambda: module_ok
    module._runtime_python_ready = lambda: runtime_ok
    module.shutil.which = lambda name: which if str(name) == "windows-mcp" else None
    return old


def _restore(module, old):
    (
        module.BUNDLED_EXE,
        module.BUNDLED_PYTHON,
        module.LOCAL_EXE,
        module._module_available,
        module._runtime_python_ready,
        module.shutil.which,
    ) = old


def test_resolve_prefers_configured_existing_path():
    module = _load()
    with temp_dir("wmcp_configured") as base:
        exe = base / "windows-mcp.exe"
        exe.write_text("", encoding="utf-8")
        old = _patch(module, bundled=base / "no-bundled.exe", local=base / "no-local.exe",
                     module_ok=True, which="C:/which/windows-mcp.exe")
        try:
            assert module._resolve_command(str(exe)) == (str(exe), [])
        finally:
            _restore(module, old)


def test_resolve_prefers_bundled_exe_over_module_and_which():
    module = _load()
    with temp_dir("wmcp_bundled") as base:
        exe = base / "runtime" / "windows-mcp" / "windows-mcp.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("", encoding="utf-8")
        old = _patch(module, bundled=exe, local=base / "no-local.exe",
                     module_ok=True, which="C:/which/windows-mcp.exe")
        try:
            # 配置的是个不存在的路径：继续往内置找
            assert module._resolve_command("C:/missing/windows-mcp.exe") == (str(exe), [])
        finally:
            _restore(module, old)


def test_resolve_prefers_bundled_python_runtime():
    module = _load()
    with temp_dir("wmcp_runtime") as base:
        py = base / "runtime" / "windows-mcp" / "python" / "python.exe"
        py.parent.mkdir(parents=True)
        py.write_text("", encoding="utf-8")
        old = _patch(
            module,
            bundled=base / "no-bundled.exe",
            local=base / "no-local.exe",
            module_ok=True,
            which="C:/which/windows-mcp.exe",
            bundled_python=py,
            runtime_ok=True,
        )
        try:
            # 独立 Python 3.14 优先于 .python 里可能残留的 3.12 版本
            assert module._resolve_command("") == (str(py), ["-m", "windows_mcp"])
        finally:
            _restore(module, old)


def test_resolve_uses_bundled_python_module():
    module = _load()
    with temp_dir("wmcp_module") as base:
        old = _patch(module, bundled=base / "no-bundled.exe", local=base / "no-local.exe",
                     module_ok=True, which=None, runtime_ok=False)
        try:
            assert module._resolve_command("") == (sys.executable, ["-m", "windows_mcp"])
        finally:
            _restore(module, old)


def test_resolve_falls_back_to_which_then_local_bin():
    module = _load()
    with temp_dir("wmcp_fallback") as base:
        local = base / "windows-mcp.exe"
        local.write_text("", encoding="utf-8")
        old = _patch(module, bundled=base / "no-bundled.exe", local=local,
                     module_ok=False, which="C:/which/windows-mcp.exe")
        try:
            assert module._resolve_command("") == ("C:/which/windows-mcp.exe", [])
        finally:
            _restore(module, old)

        old = _patch(module, bundled=base / "no-bundled.exe", local=local,
                     module_ok=False, which=None)
        try:
            assert module._resolve_command("") == (str(local), [])
        finally:
            _restore(module, old)


def test_missing_command_raises_readable_message():
    module = _load()
    with temp_dir("wmcp_missing") as base:
        old = _patch(module, bundled=base / "no-bundled.exe", local=base / "no-local.exe",
                     module_ok=False, which=None)
        try:
            assert module._resolve_command("") == ("", [])
            try:
                module._server(_Ctx({"command": ""}))
            except module.McpUnavailable as exc:
                text = str(exc)
            else:
                raise AssertionError("没有命令时应该抛 McpUnavailable")
        finally:
            _restore(module, old)
    assert "找不到 Windows-MCP" in text, text
    assert "扩展" in text and "windows_mcp" in text, text


def test_status_degrades_gracefully_without_control_tool():
    module = _load()
    old = module._call
    module._call = lambda *args, **kwargs: "Windows-MCP 报错：Unknown tool: 'ControlStatus'"
    try:
        text = module.win_status()
    finally:
        module._call = old
    assert "ControlStatus" in text and "0.8.5" in text, text
