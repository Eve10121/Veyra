r"""把 `qqpet-memory-portable` 快照导进 Veyra 的一个会话里。

快照格式见 `D:\qqpet\exports\记忆文件说明.md`：

- `conversations[].summary` 才是「她记得的事」（长期记忆，进 system prompt）；
- `messages` 是历史明细，只把**最近 N 条**当对话上下文，其余进归档（可检索，不塞上下文）；
- `facts` 是查过的资料，跟着会话走。

导入结果（三处，都是 app 自己的格式）：

    data\memory\sessions\<sha1(key)[:16]>.json   正文 + 摘要 + facts（工作副本，受 TTL）
    data\memory\archive\<key 的 : 换成 _>.json   老对话按批次归档（记忆面板能检索）
    data\memory\imported\<同上>.json             常驻副本（TTL 清了会自动补回来）

用法：

    python tools\import_memory_portable.py D:\qqpet\exports\memory-portable-xxx.json \
        --key web:imported --title 导入会话
    # 加 --dry-run 只看计划，不写文件；--force 覆盖已存在的会话
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1] / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from paths import MEMORY_DIR  # noqa: E402

SESSION_DIR = Path(MEMORY_DIR) / "sessions"
ARCHIVE_DIR = Path(MEMORY_DIR) / "archive"
IMPORTED_DIR = Path(MEMORY_DIR) / "imported"

MAIN_ID = "private:1000000001"
DEFAULT_KEY = "web:imported"
DEFAULT_TITLE = "导入会话"
DEFAULT_RECENT = 40


def session_filename(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] + ".json"


def safe(key: str) -> str:
    return key.replace(":", "_").replace("/", "_").replace("\\", "_")


def pick_main(mem: dict) -> dict:
    for conv in mem.get("conversations") or []:
        if conv.get("id") == MAIN_ID:
            return conv
    # 没有那个 id 就退而求其次：取消息最多的私聊
    privates = [c for c in (mem.get("conversations") or []) if c.get("kind") == "private"]
    if not privates:
        raise SystemExit(f"快照里找不到 {MAIN_ID}，也没有任何私聊")
    best = max(privates, key=lambda c: len(c.get("messages") or []))
    print(f"！没找到 {MAIN_ID}，改用消息最多的私聊：{best.get('id')}")
    return best


def build_batches(old: list[dict]) -> list[dict]:
    """按 archived_at 分批（同批的连在一起），没有时间的归到最后一批。"""
    batches: list[dict] = []
    for msg in old:
        when = str(msg.get("archived_at") or "").strip()
        turn = {"role": str(msg.get("role") or "user"), "content": str(msg.get("content") or "")}
        if not turn["content"]:
            continue
        if batches and batches[-1]["archived_at"] == when:
            batches[-1]["turns"].append(turn)
        else:
            batches.append({"archived_at": when, "turns": [turn]})
    return batches


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导入 qqpet-memory-portable 快照")
    parser.add_argument("export", help="快照 json 路径")
    parser.add_argument("--key", default=DEFAULT_KEY, help=f"会话 key（默认 {DEFAULT_KEY}）")
    parser.add_argument("--title", default=DEFAULT_TITLE, help=f"会话名（默认 {DEFAULT_TITLE}）")
    parser.add_argument("--recent", type=int, default=DEFAULT_RECENT, help="带进上下文的最近消息条数")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不写文件")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的会话")
    args = parser.parse_args(argv)

    path = Path(args.export)
    if not path.is_file():
        raise SystemExit(f"找不到快照：{path}")
    mem = json.loads(path.read_text(encoding="utf-8"))
    if mem.get("format") != "qqpet-memory-portable":
        raise SystemExit(f"格式不对：{mem.get('format')!r}（要 qqpet-memory-portable）")

    conv = pick_main(mem)
    messages = list(conv.get("messages") or [])
    recent_n = max(0, min(args.recent, len(messages)))
    recent = messages[len(messages) - recent_n :] if recent_n else []
    old = messages[: len(messages) - recent_n] if recent_n else messages

    now = time.time()
    turns = [
        {"role": str(m.get("role") or "user"), "content": str(m.get("content") or "")}
        for m in recent
        if str(m.get("content") or "").strip()
    ]
    facts = [
        {
            "query": str(f.get("topic") or "")[:60],
            "digest": " ".join(str(f.get("digest") or "").split())[:200],
            "url": str(f.get("url") or "")[:200],
            "at": now,
        }
        for f in (conv.get("facts") or [])
        if str(f.get("digest") or "").strip()
    ]
    session = {
        "key": args.key,
        "title": args.title,
        "updated_at": now,
        "turns": turns,
        "summary": str(conv.get("summary") or "").strip(),
        "actions": [],
        "facts": facts,
    }
    batches = build_batches(old)
    archived_turns = sum(len(b["turns"]) for b in batches)

    target = SESSION_DIR / session_filename(args.key)
    archive_path = ARCHIVE_DIR / f"{safe(args.key)}.json"
    imported_path = IMPORTED_DIR / f"{safe(args.key)}.json"

    print(f"快照      : {path.name}（导出 {mem.get('exported_at')}）")
    print(f"主会话    : {conv.get('id')}  共 {len(messages)} 条")
    print(f"新会话    : {args.key}  名字「{args.title}」")
    print(f"  上下文  : 最近 {len(turns)} 条")
    print(f"  摘要    : {len(session['summary'])} 字")
    print(f"  facts   : {len(facts)} 条")
    print(f"  归档    : {archived_turns} 条 / {len(batches)} 批")
    print("要写      :")
    print(f"  {target}")
    print(f"  {archive_path}")
    print(f"  {imported_path}")

    if target.exists() and not args.force:
        print("！这个会话已经存在，没覆盖（要覆盖加 --force）")
        return 1
    if args.dry_run:
        print("（--dry-run：什么都没写）")
        return 0

    for folder in (SESSION_DIR, ARCHIVE_DIR, IMPORTED_DIR):
        folder.mkdir(parents=True, exist_ok=True)

    body = json.dumps(session, ensure_ascii=False, indent=2) + "\n"
    target.write_text(body, encoding="utf-8")
    imported_path.write_text(body, encoding="utf-8")
    archive_path.write_text(
        json.dumps(batches, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    # 清掉「用户清空过」的标记：重新导入就是重新开始
    marker = IMPORTED_DIR / f"{safe(args.key)}.cleared"
    if marker.exists():
        marker.unlink()
    print("导入完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
