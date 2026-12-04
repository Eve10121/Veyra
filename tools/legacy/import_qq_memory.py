r"""把旧 QQ 机器人的记忆（人格 + 私聊）导入 agent。

一次性工具，可重复执行。只搬「记忆」，不搬任何 QQ 代码：

    人格  app\persona.txt（或 --persona 指定）→ data\persona\persona.txt
    会话  <来源>\sessions\*.json 里指定 key 的那一个
          → data\memory\sessions\<sha1("web:main")[:16]>.json（最近 N 轮 + facts + summary）
    归档  <来源>\archive\<key>.json → data\memory\archive\web_main.json（可检索）

用法：

    # 先看有哪些会话、会导入什么
    python tools\legacy\import_qq_memory.py --list
    python tools\legacy\import_qq_memory.py --dry-run

    # 真正导入（主人私聊；--turns 默认 40）
    python tools\legacy\import_qq_memory.py --key private:3406044143

    # 换一份人会覆盖，先备份成 *.bak-<时间戳>
    python tools\legacy\import_qq_memory.py --key private:3406044143 --force

说明：
- `web:main` 是网页/桌面版的主会话 key，导入后她一开口就带着这段记忆。
- facts 是「7 天缓存」语义（agent_core.session.FACT_TTL_SECONDS），导入时把时间刷成现在，
  过期后自然淡出；长期记忆靠 turns + summary + archive。
- 旧机器人如果在跑，先 `--dry-run` 看数量；本工具是只读源、原子写目标，不会改来源。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2] / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from paths import ARCHIVE_DIR, MEMORY_DIR, SESSION_DIR, PERSONA_DIR  # noqa: E402

MAIN_KEY = "web:main"
DEFAULT_SOURCE = r"D:\qqpet\state"
DEFAULT_PERSONA = APP_DIR / "persona.txt"
MANIFEST = MEMORY_DIR / "imports.json"
BACKUP_SUFFIX = ".bak-{stamp}"


# —— 工具 ——


def session_filename(key: str) -> str:
    """与会话存储一致的命名：sha1(key)[:16].json。"""
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] + ".json"


def archive_filename(key: str) -> str:
    return key.replace(":", "_").replace("/", "_").replace("\\", "_") + ".json"


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(tmp, path)


def human_time(value: float | None) -> str:
    if not value:
        return "?"
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(value)))
    except (OSError, ValueError, TypeError):
        return "?"


def load_sessions(source: Path) -> dict[str, tuple[Path, dict]]:
    """{key: (路径, 数据)}；坏文件跳过。"""
    found: dict[str, tuple[Path, dict]] = {}
    for path in sorted((source / "sessions").glob("*.json")):
        try:
            data = read_json(path)
        except (OSError, ValueError):
            continue
        key = str(data.get("key") or "")
        if key:
            found[key] = (path, data)
    return found


# —— 报告 ——


def cmd_list(source: Path) -> int:
    sessions = load_sessions(source)
    if not sessions:
        print(f"{source}\\sessions 里没有可读的会话")
        return 1
    print(f"来源：{source}\\sessions（{len(sessions)} 个会话）\n")
    rows = sorted(sessions.items(), key=lambda kv: len(kv[1][1].get("turns") or []), reverse=True)
    for key, (path, data) in rows:
        turns = len(data.get("turns") or [])
        facts = len(data.get("facts") or [])
        summary = len(data.get("summary") or "")
        marker = "  ← 主人" if key == "private:3406044143" else ""
        print(
            f"  {key:<34} {turns:>4} 轮  facts {facts:>2}  摘要 {summary:>3} 字  "
            f"更新 {human_time(data.get('updated_at'))}{marker}"
        )
    return 0


# —— 导入 ——


def build_main_session(source_data: dict, turns_limit: int) -> dict:
    turns = [
        {"role": str(t.get("role")), "content": str(t.get("content"))}
        for t in (source_data.get("turns") or [])
        if t.get("role") in {"user", "assistant"} and isinstance(t.get("content"), str)
    ]
    kept = turns[-turns_limit:] if turns_limit > 0 else turns
    now = time.time()
    facts = []
    for item in (source_data.get("facts") or [])[-30:]:
        if not isinstance(item, dict) or not item.get("query") or not item.get("digest"):
            continue
        facts.append(
            {
                "query": str(item["query"])[:60],
                "digest": str(item["digest"])[:200],
                "url": str(item.get("url") or "")[:200],
                "at": now,  # 刷新时间，避免一导入就超过 FACT_TTL
            }
        )
    return {
        "key": MAIN_KEY,
        "summary": str(source_data.get("summary") or "")[:400],
        "turns": kept,
        "facts": facts,
        "actions": [],
        "updated_at": now,
    }


def cmd_import(args) -> int:
    source = Path(args.source)
    sessions = load_sessions(source)
    if args.key not in sessions:
        print(f"找不到会话 {args.key}；可用的有：")
        for key in sessions:
            print("  " + key)
        return 2

    src_path, source_data = sessions[args.key]
    main = build_main_session(source_data, args.turns)
    target = SESSION_DIR / session_filename(MAIN_KEY)
    # 权威副本：会话有 TTL，这份没有；丢了会被 memory_assets.restore_imported 补回来
    canonical = MEMORY_DIR / "imported" / archive_filename(MAIN_KEY)
    archive_src = source / "archive" / archive_filename(args.key)
    archive_dst = ARCHIVE_DIR / archive_filename(MAIN_KEY)
    persona_src = Path(args.persona) if args.persona else DEFAULT_PERSONA
    persona_dst = PERSONA_DIR / "persona.txt"

    print("导入计划")
    print(f"  来源会话   {args.key}（{src_path.name}，{len(source_data.get('turns') or [])} 轮，"
          f"更新 {human_time(source_data.get('updated_at'))}）")
    print(f"  主会话 key {MAIN_KEY}")
    print(f"  带入轮次   {len(main['turns'])} 轮（--turns {args.turns}）")
    print(f"  事实       {len(main['facts'])} 条（时间刷成现在）")
    print(f"  摘要       {len(main['summary'])} 字")
    print(f"  人格       {persona_src} → {persona_dst}"
          + ("" if persona_src.is_file() else "  [源不存在，跳过]"))
    print(f"  目标会话   {target}")
    print(f"  目标归档   {archive_dst}"
          + ("" if archive_src.is_file() else "  [来源没有归档，跳过]"))
    if target.exists():
        print(f"  ⚠ 目标已存在：{'会备份后覆盖' if args.force else '没有 --force，拒绝覆盖'}")

    if args.dry_run:
        print("\n--dry-run：什么都没写。")
        return 0
    if target.exists() and not args.force:
        print("\n目标会话已存在，加 --force 才覆盖（会先备份）。")
        return 3

    stamp = time.strftime("%Y%m%d-%H%M%S")
    if target.exists():
        backup = target.with_name(target.name + BACKUP_SUFFIX.format(stamp=stamp))
        shutil.copy2(target, backup)
        print(f"  已备份旧会话 → {backup.name}")

    write_json_atomic(target, main)
    print(f"  已写入 {target}")
    write_json_atomic(canonical, main)
    print(f"  已写入常驻副本 {canonical}（会话过期时用它恢复）")
    # 重新导入意味着「又要这段记忆」：清掉之前的“已清空”标记
    try:
        from services import memory_assets

        memory_assets.clear_marker(MAIN_KEY)
    except Exception:  # noqa: BLE001 - 标记清不掉不影响导入本身
        pass

    if archive_src.is_file():
        ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        if archive_dst.exists():
            shutil.copy2(archive_dst, archive_dst.with_name(archive_dst.name + BACKUP_SUFFIX.format(stamp=stamp)))
        shutil.copy2(archive_src, archive_dst)
        print(f"  已写入 {archive_dst}")

    if persona_src.is_file():
        PERSONA_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copy2(persona_src, persona_dst)
        print(f"  已写入 {persona_dst}")

    manifest = {"version": 1, "imports": []}
    if MANIFEST.is_file():
        try:
            manifest = read_json(MANIFEST)
        except (OSError, ValueError):
            pass
    manifest.setdefault("imports", []).append(
        {
            "at": time.time(),
            "source": str(source),
            "source_key": args.key,
            "session": str(target),
            "turns": len(main["turns"]),
            "facts": len(main["facts"]),
            "archive": str(archive_dst) if archive_src.is_file() else "",
            "persona": str(persona_dst) if persona_src.is_file() else "",
        }
    )
    write_json_atomic(MANIFEST, manifest)
    print(f"  已记录 {MANIFEST}")
    print("\n完成。启动桌面版后她一开口就带着这段记忆。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把旧 QQ 机器人的私聊记忆导入 agent")
    parser.add_argument("--source", default=DEFAULT_SOURCE, help="旧机器人的 state 目录")
    parser.add_argument("--key", default="private:3406044143", help="要导入的会话 key")
    parser.add_argument("--turns", type=int, default=40, help="带入主会话的最近轮数（0=全部）")
    parser.add_argument("--persona", default="", help="人格文件，默认 app\\persona.txt")
    parser.add_argument("--list", action="store_true", help="只列出可导入的会话")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不写文件")
    parser.add_argument("--force", action="store_true", help="覆盖已有主会话（先备份）")
    args = parser.parse_args(argv)

    source = Path(args.source)
    if not (source / "sessions").is_dir():
        print(f"找不到 {source}\\sessions")
        return 1
    if args.list:
        return cmd_list(source)
    return cmd_import(args)


if __name__ == "__main__":
    raise SystemExit(main())
