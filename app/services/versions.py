r"""版本历史：人设、笔记、会话每次改动留一份，可以回滚。

存在 `data\versions\`：

- `objects\<sha256>`：按内容寻址，同样内容只存一份，所以重复快照几乎不占地方；
- `manifest.jsonl`：一行一次快照，记着「那一刻每个文件是什么 hash」。

为什么不直接用 git：分发的机器上不一定有 git，而这件事只需要「存内容 + 记账 + 取回来」，
自己写更省事，也不会把 .git 塞进用户数据目录。
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from pathlib import Path

from paths import DATA_DIR

logger = logging.getLogger("versions")

ROOT = DATA_DIR / "versions"
OBJECTS = ROOT / "objects"
MANIFEST = ROOT / "manifest.jsonl"

# 只盯「核心资产」：人设、笔记、会话、长期档案。配置和日志改了不值得回滚
TRACKED = {
    "persona": DATA_DIR / "persona",
    "notes": DATA_DIR / "memory" / "notes",
    # 2026-11-19：profile 是"每轮拼进系统提示"的东西，被误删过（面板一次误保存
    # 从 4 条掉到 1 条），必须能回滚
    "profiles": DATA_DIR / "memory" / "profiles",
    "sessions": DATA_DIR / "memory" / "sessions",
}

MAX_ENTRIES = 400
# 会话每轮都变，每轮记一条太吵；人设和笔记是人工改动，每次都记
CHAT_MIN_INTERVAL = 300.0

REASON_LABEL = {
    "persona": "改人设",
    "persona:reset": "恢复默认人设",
    "notes": "改笔记",
    "chat": "对话后",
    "before-restore": "回滚前存档",
    "manual": "手动存档",
}


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _collect() -> dict[str, bytes]:
    """把当前受管文件全读出来：{「persona/persona.txt」: 内容}。"""
    files: dict[str, bytes] = {}
    for name, root in TRACKED.items():
        if not Path(root).exists():
            continue
        for path in Path(root).rglob("*"):
            if not path.is_file() or path.suffix == ".tmp":
                continue
            try:
                data = path.read_bytes()
            except OSError:
                logger.warning("读不了 %s，这次快照跳过它", path)
                continue
            files[f"{name}/{path.relative_to(root).as_posix()}"] = data
    return files


def _entries() -> list[dict]:
    if not MANIFEST.is_file():
        return []
    rows: list[dict] = []
    try:
        for line in MANIFEST.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict) and item.get("id") and isinstance(item.get("files"), dict):
                rows.append(item)
    except OSError:
        return []
    return rows


def _write_manifest(rows: list[dict]) -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    tmp = MANIFEST.with_suffix(".jsonl.tmp")
    tmp.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
    tmp.replace(MANIFEST)


def _diff(prev: dict | None, cur: dict) -> list[dict]:
    """和上一份快照比，哪些文件变了。"""
    before = (prev or {}).get("files") or {}
    after = cur.get("files") or {}
    changes: list[dict] = []
    for rel, digest in after.items():
        if rel not in before:
            changes.append({"path": rel, "state": "added"})
        elif before[rel] != digest:
            changes.append({"path": rel, "state": "changed"})
    for rel in before:
        if rel not in after:
            changes.append({"path": rel, "state": "removed"})
    return changes


def snapshot(reason: str = "manual", *, min_interval: float = 0.0, force: bool = False) -> dict | None:
    """存一份。内容没变、或者没到间隔就返回 None（不产生垃圾记录）。"""
    files = _collect()
    hashes = {rel: _hash(data) for rel, data in files.items()}
    rows = _entries()
    last = rows[-1] if rows else None
    if not force and last and last.get("files") == hashes:
        return None
    now = time.time()
    if min_interval and last and now - float(last.get("ts") or 0) < min_interval:
        return None

    OBJECTS.mkdir(parents=True, exist_ok=True)
    for rel, data in files.items():
        digest = hashes[rel]
        target = OBJECTS / digest
        if target.is_file():
            continue
        tmp = target.with_suffix(".part")
        try:
            tmp.write_bytes(data)
            tmp.replace(target)
        except OSError:
            logger.warning("对象写不进去：%s", target, exc_info=True)
            return None

    entry = {"id": f"{int(now * 1000)}", "ts": now, "reason": reason, "files": hashes}
    rows.append(entry)
    try:
        ROOT.mkdir(parents=True, exist_ok=True)
        with MANIFEST.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        logger.warning("manifest 写不进去", exc_info=True)
        return None
    if len(rows) > MAX_ENTRIES:
        _prune(rows)
    return entry


def _prune(rows: list[dict]) -> None:
    """只留最近 MAX_ENTRIES 份，顺手删没人引用的对象。"""
    keep = rows[-MAX_ENTRIES:]
    used = {digest for row in keep for digest in (row.get("files") or {}).values()}
    try:
        _write_manifest(keep)
        for obj in OBJECTS.glob("*"):
            if obj.is_file() and obj.stem not in used:
                obj.unlink(missing_ok=True)
        logger.info("版本历史裁到最近 %d 份", len(keep))
    except OSError:
        logger.warning("裁剪版本历史失败", exc_info=True)


def history(limit: int = 20) -> list[dict]:
    """最近 N 份，新的在前。"""
    rows = _entries()
    out: list[dict] = []
    for index, row in enumerate(rows):
        changes = _diff(rows[index - 1] if index else None, row)
        out.append(
            {
                "id": row["id"],
                "ts": row["ts"],
                "reason": row.get("reason") or "manual",
                "label": REASON_LABEL.get(str(row.get("reason")), str(row.get("reason"))),
                "files": len(row.get("files") or {}),
                "changes": changes[:8],
                "changed_count": len(changes),
            }
        )
    return out[::-1][: max(1, min(200, int(limit or 20)))]


def _target(rel: str) -> Path | None:
    name, _, rest = rel.partition("/")
    root = TRACKED.get(name)
    if root is None or not rest:
        return None
    return Path(root) / rest


def restore(snapshot_id: str) -> dict:
    """把某个快照里的文件写回去。

    只覆盖快照里有的文件——快照之后新加的东西不动。回滚前先给现在存一份，
    所以回滚本身也能反悔。
    """
    rows = _entries()
    entry = next((row for row in rows if str(row.get("id")) == str(snapshot_id)), None)
    if entry is None:
        raise KeyError(snapshot_id)

    safety = snapshot("before-restore", force=True)
    restored: list[str] = []
    missing: list[str] = []
    for rel, digest in (entry.get("files") or {}).items():
        target = _target(rel)
        if target is None:
            continue
        obj = OBJECTS / str(digest)
        if not obj.is_file():
            missing.append(rel)
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(target.suffix + ".tmp")
            tmp.write_bytes(obj.read_bytes())
            tmp.replace(target)
            restored.append(rel)
        except OSError:
            logger.warning("回滚写不了 %s", target, exc_info=True)
            missing.append(rel)
    logger.info("回滚到 %s：写回 %d 个文件", snapshot_id, len(restored))
    return {
        "restored": restored,
        "missing": missing,
        "safety": (safety or {}).get("id"),
    }


def status() -> dict:
    rows = _entries()
    counts = {name: 0 for name in TRACKED}
    for name, root in TRACKED.items():
        if Path(root).exists():
            counts[name] = sum(1 for path in Path(root).rglob("*") if path.is_file() and path.suffix != ".tmp")
    last = rows[-1] if rows else None
    return {
        "dir": str(ROOT),
        "entries": len(rows),
        "files": counts,
        "last": None if not last else {"id": last["id"], "ts": last["ts"], "reason": last.get("reason")},
        "max_entries": MAX_ENTRIES,
    }
