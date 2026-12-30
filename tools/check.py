"""统一质量门禁脚本：本地一键跑静态检查 + JS 检查 + 全部单测，GitHub Actions CI 共用同一入口。

用法：
    python tools/check.py            # 全量检查（Python 编译/AST + ruff(若可用) + JS 检查 + run_tests.py）
    python tools/check.py --fast     # 只跑静态检查 + Node 前端测试（跳过全量 Python 单测）
    python tools/check.py --audit-root  # 额外输出根目录残留目录与体积审计
"""

from __future__ import annotations

import argparse
import ast
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "app"

PY_SCAN_DIRS = ("app", "tools")
JS_SCAN_DIR = APP_DIR / "web" / "static"
JS_TESTS = (
    APP_DIR / "tests" / "ui_utils.test.js",
    APP_DIR / "tests" / "panels_dom.test.js",
    APP_DIR / "tests" / "mobile_back.test.js",
)
NODE_FALLBACKS = (
    Path(r"C:\Program Files\nodejs\node.exe"),
    Path(r"C:\Program Files (x86)\nodejs\node.exe"),
)

RESIDUAL_TEST_DIRS = (
    "cache_media_test",
    "cache_sessions_test",
    "memory_turns_test",
    "summary_api_test",
)
HEAVY_IGNORED_DIRS = (
    ".testtmp",
    "_removed",
    ".acl-recovery",
    ".preview",
    ".memsearch",
)


def _find_node() -> str:
    for name in ("node", "node.exe"):
        found = shutil.which(name)
        if found:
            return found
    for candidate in NODE_FALLBACKS:
        if candidate.is_file():
            return str(candidate)
    return ""


def _iter_py_files() -> list[Path]:
    files: list[Path] = []
    for rel in PY_SCAN_DIRS:
        base = ROOT / rel
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            files.append(path)
    return files


def check_python_syntax() -> tuple[bool, str]:
    t0 = time.perf_counter()
    files = _iter_py_files()
    errors: list[str] = []
    for path in files:
        try:
            src = path.read_text(encoding="utf-8-sig")
            ast.parse(src, filename=str(path))
            compile(src, str(path), "exec")
        except (OSError, SyntaxError, ValueError) as exc:
            errors.append(f"{path.relative_to(ROOT)}: {exc}")
    dt = time.perf_counter() - t0
    if errors:
        return False, f"Python AST/编译检查失败 ({len(errors)} 个错误, {dt:.2f}s):\n" + "\n".join(errors[:20])
    return True, f"Python AST/编译检查通过 ({len(files)} 个文件, {dt:.2f}s)"


def check_ruff() -> tuple[bool, str]:
    ruff = shutil.which("ruff")
    if not ruff:
        return True, "Ruff 检查已跳过（未安装 ruff）"
    t0 = time.perf_counter()
    res = subprocess.run(
        [ruff, "check", *PY_SCAN_DIRS],
        cwd=str(ROOT),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    dt = time.perf_counter() - t0
    out = ((res.stdout or "") + (res.stderr or "")).strip()
    if res.returncode != 0:
        return False, f"Ruff 检查失败 ({dt:.2f}s):\n{out[-3000:]}"
    return True, f"Ruff 检查通过 ({dt:.2f}s)"


def check_js(fast_only: bool) -> tuple[bool, str]:
    node = _find_node()
    if not node:
        return True, "Node / JS 检查已跳过（未找到 node）"
    t0 = time.perf_counter()
    js_files = sorted(JS_SCAN_DIR.rglob("*.js")) if JS_SCAN_DIR.exists() else []
    theater_js_tests = sorted((APP_DIR / "tests").glob("theater_*.test.js"))
    for test_js in (*JS_TESTS, *theater_js_tests):
        if test_js.is_file():
            js_files.append(test_js)
    failures: list[str] = []
    for path in js_files:
        res = subprocess.run(
            [node, "--check", str(path)],
            cwd=str(ROOT),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
        if res.returncode != 0:
            msg = ((res.stdout or "") + (res.stderr or "")).strip()
            failures.append(f"{path.relative_to(ROOT)}: {msg}")
    if failures:
        dt = time.perf_counter() - t0
        return False, f"JS 语法检查失败 ({len(failures)} 个文件, {dt:.2f}s):\n" + "\n".join(failures)

    ran_suites: list[str] = []
    # 所有剧场前端测试（含多卡范式闭环）在全量与 --fast 模式下均强制执行
    if theater_js_tests:
        res = subprocess.run(
            [node, "--test", *[str(p) for p in theater_js_tests]],
            cwd=str(ROOT),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        if res.returncode != 0:
            out = ((res.stdout or "") + (res.stderr or "")).strip()
            dt = time.perf_counter() - t0
            return False, f"剧场 JS 测试失败 ({dt:.2f}s):\n{out[-3000:]}"
        ran_suites.append(f"theater_*.test.js({len(theater_js_tests)} 组)")

    if fast_only:
        for test_js in JS_TESTS:
            if not test_js.is_file():
                continue
            res = subprocess.run(
                [node, str(test_js)],
                cwd=str(APP_DIR),
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
            )
            if res.returncode != 0:
                out = ((res.stdout or "") + (res.stderr or "")).strip()
                dt = time.perf_counter() - t0
                return False, f"{test_js.name} 失败 ({dt:.2f}s):\n{out[-3000:]}"
            ran_suites.append(test_js.name)

    dt = time.perf_counter() - t0
    suffix = f" + {', '.join(ran_suites)}" if ran_suites else ""
    return True, f"JS 语法检查通过 ({len(js_files)} 个文件{suffix}, {dt:.2f}s)"


def _webview2_lib_dir() -> Path | None:
    candidates: list[Path] = []
    env_dir = os.environ.get("VEYRA_WEBVIEW2_LIB", "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.append(ROOT / "runtime" / "webview" / "lib")
    candidates.append(ROOT / "vendor" / "webview-host")
    needed = ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll")
    for candidate in candidates:
        if all((candidate / name).is_file() for name in needed):
            return candidate
    return None


def check_csharp_host() -> tuple[bool, str]:
    csc = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")
    if not csc.is_file():
        return True, "C# 宿主编译检查已跳过（未找到 csc.exe）"
    t0 = time.perf_counter()
    out_dir = Path(tempfile.gettempdir()) / "veyra-csc-check"
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    compiled: list[str] = []
    try:
        launcher_cs = ROOT / "launcher.cs"
        if launcher_cs.is_file():
            cmd = [
                str(csc),
                "/nologo",
                "/target:winexe",
                "/codepage:65001",
                f"/out:{out_dir / 'launcher-check.exe'}",
            ]
            icon = ROOT / "assets" / "app.ico"
            if icon.is_file():
                cmd.append(f"/win32icon:{icon}")
            cmd.append(str(launcher_cs))
            res = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, encoding="utf-8", errors="replace")
            if res.returncode != 0:
                out = ((res.stdout or "") + (res.stderr or "")).strip()
                return False, f"launcher.cs 编译失败:\n{out[-3000:]}"
            compiled.append("launcher.cs")

        fx_ref = Path(r"C:\Program Files (x86)\Reference Assemblies\Microsoft\Framework\.NETFramework\v4.8")
        wpf_refs = [fx_ref / name for name in ("PresentationCore.dll", "WindowsBase.dll", "System.Xaml.dll")]
        wv2_lib = _webview2_lib_dir()
        host_dir = ROOT / "tools" / "webview-host"
        host_sources = [
            host_dir / name
            for name in ("host.cs", "petwindow.cs", "petrig.cs", "rigrender.cs", "live2d.cs", "physics.cs")
        ]
        if all(p.is_file() for p in wpf_refs) and wv2_lib is not None and all(p.is_file() for p in host_sources):
            cmd = [
                str(csc),
                "/nologo",
                "/target:winexe",
                "/platform:x64",
                "/codepage:65001",
                f"/out:{out_dir / 'webview-host-check.exe'}",
                "/r:System.Windows.Forms.dll",
                "/r:System.Drawing.dll",
                "/r:System.Web.Extensions.dll",
                *[f"/r:{ref}" for ref in wpf_refs],
                f"/r:{wv2_lib / 'Microsoft.Web.WebView2.Core.dll'}",
                f"/r:{wv2_lib / 'Microsoft.Web.WebView2.WinForms.dll'}",
                *[str(src) for src in host_sources],
            ]
            res = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, encoding="utf-8", errors="replace")
            if res.returncode != 0:
                out = ((res.stdout or "") + (res.stderr or "")).strip()
                return False, f"webview-host 编译失败:\n{out[-3000:]}"
            compiled.extend(src.name for src in host_sources)
        dt = time.perf_counter() - t0
        if not compiled:
            return True, f"C# 宿主编译检查已跳过（缺少 WebView2 SDK 或引用程序集, {dt:.2f}s）"
        return True, f"C# 宿主编译检查通过 ({len(compiled)} 个源码, {dt:.2f}s)"
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)


def run_python_tests() -> tuple[bool, str]:
    t0 = time.perf_counter()
    env = os.environ.copy()
    env.setdefault(
        "VEYRA_TEST_TMP",
        env.get("QQBOT_TEST_TMP") or str(Path(tempfile.gettempdir()) / "veyra-testtmp"),
    )
    env["PYTHONIOENCODING"] = "utf-8"
    res = subprocess.run(
        [sys.executable, str(APP_DIR / "tests" / "run_tests.py")],
        cwd=str(APP_DIR),
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    dt = time.perf_counter() - t0
    out = res.stdout or ""
    summary_line = next((line for line in reversed(out.splitlines()) if line.startswith("结果：")), "")
    if res.returncode != 0:
        # run_tests 在 stdout 末尾汇总断言。模拟异常产生的 stderr 不应挤掉失败原因。
        failures = "\n".join(line for line in out.splitlines() if line.startswith("FAIL "))
        detail = out[out.index("===== "):] if "===== " in out else (res.stderr or out)
        return False, f"全量测试失败 ({dt:.2f}s):\n{failures}\n{detail[-6000:]}"
    return True, f"全量测试通过 ({summary_line or 'ok'}, {dt:.2f}s)"


def audit_root_dirs() -> list[str]:
    lines: list[str] = []
    leaked = [name for name in RESIDUAL_TEST_DIRS if (ROOT / name).exists()]
    lines.append(
        "根层测试残留目录：" + (", ".join(leaked) if leaked else "无（4 个旧临时目录已清理）")
    )
    for name in HEAVY_IGNORED_DIRS:
        target = ROOT / name
        if not target.exists():
            continue
        file_count = 0
        total_bytes = 0
        for item in target.rglob("*"):
            if item.is_file():
                file_count += 1
                try:
                    total_bytes += item.stat().st_size
                except OSError:
                    pass
        mb = total_bytes / (1024 * 1024)
        lines.append(f"  {name}: {file_count} 个文件, {mb:.2f} MB (gitignored)")
    return lines


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Veyra 本地与 CI 统一质量门禁")
    parser.add_argument("--fast", action="store_true", help="只跑静态检查与 Node 前端测试")
    parser.add_argument("--audit-root", action="store_true", help="输出根目录残留目录与体积审计")
    args = parser.parse_args(argv)

    stages = [
        ("Python AST/Compile", check_python_syntax),
        ("Ruff Lint", check_ruff),
        ("JS Syntax Check", lambda: check_js(args.fast)),
        ("C# Host Compile", check_csharp_host),
    ]
    if not args.fast:
        stages.append(("Full Test Suite", run_python_tests))

    all_ok = True
    for name, fn in stages:
        ok, msg = fn()
        tag = "PASS" if ok else "FAIL"
        print(f"[{tag}] {name}: {msg}")
        if not ok:
            all_ok = False
            break

    if args.audit_root:
        print("\n=== 根目录审计 ===")
        for line in audit_root_dirs():
            print(line)

    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
