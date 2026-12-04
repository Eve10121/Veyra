r"""Vendor python-docx into Veyra's embedded Python.

Why this exists
---------------
`data/extensions/docgen` needs `python-docx` to write real .docx files, but
Veyra ships an embeddable Python with no pip. This script copies the pure
packages (`docx`) plus their binary dependency (`lxml`, built for cp312) and
`typing_extensions` from an existing site-packages into `D:\Veyra\.python`.

The target folder `.python/` is git-ignored, so this is a one-time per machine
step. Re-run it after moving the project to another computer.

Usage
-----
    D:\Veyra\.python\python.exe tools\vendor-docx.py
    D:\Veyra\.python\python.exe tools\vendor-docx.py --from "C:\path\to\site-packages"
    D:\Veyra\.python\python.exe tools\vendor-docx.py --check      # only report

Exit code 0 means `import docx` works with the embedded interpreter afterwards.

This file is intentionally ASCII-only (see docs/archive/UI-HANDOFF.md: PowerShell and
the console here mangle non-ASCII source files).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / ".python" / "Lib" / "site-packages"
PACKAGES = ("docx", "lxml")
MODULES = ("typing_extensions.py", "typing_extensions")


def candidates() -> list[Path]:
    found: list[Path] = []

    override = os.environ.get("VEYRA_DOCX_SRC", "").strip()
    if override:
        found.append(Path(override))

    profile = Path(os.environ.get("USERPROFILE", str(Path.home())))
    runtimes = profile / ".dsh" / "dsh-runtimes"
    if runtimes.is_dir():
        for runtime in sorted(runtimes.iterdir()):
            found.append(runtime / "dependencies" / "python" / "Lib" / "site-packages")

    found.append(TARGET)
    return [path for path in found if path.is_dir()]


def has_docx(site_packages: Path) -> bool:
    return (site_packages / "docx" / "__init__.py").is_file() and (site_packages / "lxml").is_dir()


def importable() -> bool:
    code = "import docx, lxml; from docx import Document; print('ok')"
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True
    )
    return result.returncode == 0 and "ok" in (result.stdout or "")


def copy_tree(source: Path) -> list[str]:
    copied: list[str] = []
    for name in PACKAGES:
        src = source / name
        dst = TARGET / name
        if not src.is_dir():
            continue
        if dst.exists():
            shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        copied.append(name)

    for name in MODULES:
        src = source / name
        dst = TARGET / name
        if not src.exists():
            continue
        if dst.exists():
            if dst.is_dir():
                shutil.rmtree(dst, ignore_errors=True)
            else:
                dst.unlink()
        if src.is_dir():
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            copied.append(name + "/")
        else:
            shutil.copy2(src, dst)
            copied.append(name)
    return copied


def main() -> int:
    parser = argparse.ArgumentParser(description="Copy python-docx into .python")
    parser.add_argument("--from", dest="source", default="", help="site-packages to copy from")
    parser.add_argument("--check", action="store_true", help="only check, do not copy")
    args = parser.parse_args()

    if args.check:
        print("import docx:", "ok" if importable() else "MISSING")
        return 0 if importable() else 1

    if importable():
        print("already available, nothing to do")
        return 0

    source: Path | None = Path(args.source) if args.source else None
    if source is None or not has_docx(source):
        for path in candidates():
            if has_docx(path):
                source = path
                break
    if source is None:
        print("Could not find a site-packages that contains docx + lxml.")
        print("Pass one explicitly:  python tools\\vendor-docx.py --from \"C:\\...\\Lib\\site-packages\"")
        return 2

    print("source:", source)
    print("target:", TARGET)
    TARGET.mkdir(parents=True, exist_ok=True)
    copied = copy_tree(source)
    if not copied:
        print("nothing copied (packages missing in source)")
        return 3
    print("copied:", ", ".join(copied))
    print("import docx:", "ok" if importable() else "STILL MISSING")
    return 0 if importable() else 4


if __name__ == "__main__":
    sys.exit(main())
