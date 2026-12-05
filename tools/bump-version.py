r"""一条命令改三个版本号：`app/version.py`、`pyproject.toml`、`mobile/version.json`。

发版时容易漏改（漏了桌面端「检查更新」就会一直报旧版本，或者 APK 门禁直接红），
这个脚本把三处一次改齐，并顺手把 `versionCode` 加一。

用法：

    python tools\bump-version.py 0.1.8          # 指定新版本
    python tools\bump-version.py --bump patch   # 0.1.7 → 0.1.8（默认就是 patch）
    python tools\bump-version.py --bump minor   # 0.1.7 → 0.2.0
    python tools\bump-version.py --bump major   # 0.1.7 → 1.0.0
    python tools\bump-version.py --check        # 只校验 app/version.py 与 pyproject 是否一致
    python tools\bump-version.py --bump patch --dry-run   # 只看会改什么

`--code 30` 可以指定 `versionCode`（默认在现有值上 +1）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_PY = ROOT / "app" / "version.py"
PYPROJECT = ROOT / "pyproject.toml"
MOBILE_VERSION = ROOT / "mobile" / "version.json"

VERSION_RE = re.compile(r'(?m)^APP_VERSION\s*=\s*"([^"]+)"')
PROJECT_RE = re.compile(r'(?m)^version\s*=\s*"([^"]+)"')
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def current_versions() -> dict:
    app_match = VERSION_RE.search(VERSION_PY.read_text(encoding="utf-8"))
    project_match = PROJECT_RE.search(PYPROJECT.read_text(encoding="utf-8"))
    mobile = json.loads(MOBILE_VERSION.read_text(encoding="utf-8-sig"))
    try:
        code = int(mobile.get("versionCode") or 0)
    except (TypeError, ValueError):
        code = 0
    return {
        "app": app_match.group(1) if app_match else "",
        "pyproject": project_match.group(1) if project_match else "",
        "mobile_name": str(mobile.get("versionName") or ""),
        "code": code,
    }


def next_version(current: str, kind: str) -> str:
    parts = [int(part) for part in str(current).split(".") if part.isdigit()]
    while len(parts) < 3:
        parts.append(0)
    if kind == "major":
        parts = [parts[0] + 1, 0, 0]
    elif kind == "minor":
        parts = [parts[0], parts[1] + 1, 0]
    else:
        parts = [parts[0], parts[1], parts[2] + 1]
    return ".".join(str(part) for part in parts[:3])


def check() -> int:
    versions = current_versions()
    if not versions["app"] or not versions["pyproject"]:
        print("找不到版本号（app/version.py 或 pyproject.toml）")
        return 1
    if versions["app"] != versions["pyproject"]:
        print(f"MISMATCH app/version.py={versions['app']} pyproject={versions['pyproject']}")
        return 1
    print(f"OK app/pyproject={versions['app']} versionCode={versions['code']}")
    if versions["mobile_name"] and versions["mobile_name"] != versions["app"]:
        print(
            f"NOTE mobile/version.json versionName={versions['mobile_name']}"
            "（只在本地打包时用，发版 APK 的 versionName 由 tag 注入）"
        )
    return 0


def write(app_version: str, code: int) -> None:
    version_src = VERSION_PY.read_text(encoding="utf-8")
    VERSION_PY.write_text(
        VERSION_RE.sub(f'APP_VERSION = "{app_version}"', version_src, count=1),
        encoding="utf-8",
    )
    project_src = PYPROJECT.read_text(encoding="utf-8")
    PYPROJECT.write_text(
        PROJECT_RE.sub(f'version = "{app_version}"', project_src, count=1),
        encoding="utf-8",
    )
    mobile = json.loads(MOBILE_VERSION.read_text(encoding="utf-8-sig"))
    mobile["versionCode"] = code
    mobile["versionName"] = app_version
    MOBILE_VERSION.write_text(
        json.dumps(mobile, ensure_ascii=False, indent=4) + "\n",
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="一次改齐三处版本号")
    parser.add_argument("version", nargs="?", default="", help="新版本号，例如 0.1.8")
    parser.add_argument("--bump", choices=["patch", "minor", "major"], default="", help="按段自增")
    parser.add_argument("--code", type=int, default=0, help="指定 versionCode（默认 +1）")
    parser.add_argument("--check", action="store_true", help="只校验版本号是否一致")
    parser.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    args = parser.parse_args(argv)

    if args.check:
        return check()

    versions = current_versions()
    if not versions["app"]:
        print("找不到 app/version.py 里的 APP_VERSION")
        return 1

    if args.version:
        if not SEMVER_RE.match(args.version):
            print("版本号要写成 0.1.8 这样（三段数字）")
            return 1
        new_version = args.version
    else:
        new_version = next_version(versions["app"], args.bump or "patch")

    if new_version == versions["app"]:
        print(f"版本号没变（{new_version}）")
        return 1
    try:
        old_tuple = tuple(int(part) for part in versions["app"].split("."))
        new_tuple = tuple(int(part) for part in new_version.split("."))
        newer = new_tuple > old_tuple
    except ValueError:
        newer = True
    if not newer:
        print(f"新版本号必须比现在大（{versions['app']} → {new_version}）")
        return 1
    new_code = args.code or versions["code"] + 1
    if new_code <= versions["code"]:
        print(f"versionCode 必须比现在大（{versions['code']} → {new_code}）")
        return 1

    print(f"app/version.py : {versions['app']} → {new_version}")
    print(f"pyproject.toml : {versions['pyproject']} → {new_version}")
    print(f"mobile         : versionCode {versions['code']} → {new_code}，versionName → {new_version}")
    if args.dry_run:
        print("（--dry-run，不写文件）")
        return 0

    write(new_version, new_code)
    print("改好了：记得 commit 后再打 tag（release.yml 会读 mobile/version.json 的 versionCode 做门禁）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
