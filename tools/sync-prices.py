r"""把一份远端价格表合并进本机覆盖 `data\config\prices.json`。

远端文件格式和 `assets\prices.json` 一样（`match` / `providers` / `models`）：

    python tools\sync-prices.py https://example.com/veyra-prices.json
    python tools\sync-prices.py --file .\prices.json --dry-run
    python tools\sync-prices.py <url> --keep-local     # 本机优先（默认远端优先）

规则：
- 默认「远端优先」：远端写了什么就覆盖本机同名模型/字段，本机独有的保留；
- `--keep-local` 反过来，只把本机缺的补进来；
- 写入前把旧文件备份成 `prices.json.bak`，写文件用临时文件 + 原子替换；
- `--dry-run` 只打印会合并成什么，不落盘。

价格表是纯配置，不涉及凭据；URL 可以是 gist、内网静态文件或你自己架的服务。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from services import usage  # noqa: E402


def load_remote(url: str = "", timeout: float = 15.0, path: str = "") -> dict:
    if path:
        text = Path(path).read_text(encoding="utf-8-sig")
    else:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            text = resp.read().decode("utf-8-sig")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise SystemExit(f"远端不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise SystemExit("远端必须是 JSON 对象")
    if not isinstance(data.get("models"), dict) and not isinstance(data.get("providers"), dict):
        raise SystemExit("远端缺少 models 或 providers")
    match = data.get("match")
    if match is not None and str(match).strip().lower() not in ("exact", "prefix"):
        raise SystemExit("match 只能是 exact 或 prefix")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把远端价格表合并进本机 data/config/prices.json")
    parser.add_argument("url", nargs="?", default="", help="远端 JSON 地址")
    parser.add_argument("--file", default="", help="改用本地 JSON 文件，不发请求")
    parser.add_argument("--keep-local", action="store_true", help="本机优先（默认远端优先）")
    parser.add_argument("--dry-run", action="store_true", help="只看合并结果，不写入")
    parser.add_argument("--timeout", type=float, default=15.0, help="请求超时秒数（默认 15）")
    args = parser.parse_args(argv)

    if not args.url and not args.file:
        parser.error("需要一个 URL，或用 --file 指定本地 JSON")

    remote = load_remote(args.url, args.timeout, args.file)
    local = usage._read_json(usage.PRICE_FILE)
    merged = usage._merge(remote, local) if args.keep_local else usage._merge(local, remote)
    merged.setdefault("models", {})
    merged.setdefault("providers", {})

    print(
        f"远端模型 {len(remote.get('models') or {})} 个 / 提供商 {len(remote.get('providers') or {})} 个；"
        f"合并后模型 {len(merged.get('models') or {})} 个 / 提供商 {len(merged.get('providers') or {})} 个"
    )
    if args.dry_run:
        print("（--dry-run，不写入）")
        return 0

    target = usage.PRICE_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        shutil.copyfile(target, target.with_name(target.name + ".bak"))
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)
    print(f"已写入 {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
