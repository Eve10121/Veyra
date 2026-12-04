"""长期笔记扩展：直接读写 data\\memory\\notes 下的 .md（和「记忆」页是同一批文件）。

路径从扩展自己的位置推出来（data\\extensions\\notes → data\\memory\\notes），
这样换目录也不用改代码。
"""

from __future__ import annotations

import time
from pathlib import Path

NOTES_DIR = Path(__file__).resolve().parents[2] / "memory" / "notes"
MAX_READ = 4000


def _files() -> list[Path]:
    if not NOTES_DIR.is_dir():
        return []
    return sorted(NOTES_DIR.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def search(ctx, query: str = "") -> str:
    """搜笔记。参数正好是某篇笔记的名字时，直接返回那篇全文。

    2026-11-17：原来的 `read_note` 并进来了——两个工具名字太像、模型经常先 read 再 search，
    白花一轮。现在一个工具两用：给关键词就搜，给笔记名就给全文。
    """
    raw = str(query or "").strip()
    needle = raw.lower()
    if not needle:
        files = _files()
        if not files:
            return "还没有笔记。"
        return "现有笔记：\n" + "\n".join(f"- {path.stem}" for path in files)

    stem = raw[:-3] if needle.endswith(".md") else raw
    exact = NOTES_DIR / f"{stem}.md"
    if exact.is_file():
        text = _read(exact)
        if len(text) > MAX_READ:
            return text[:MAX_READ] + f"\n…（还有 {len(text) - MAX_READ} 字，太长就不全贴了）"
        return text or "（这篇是空的）"

    hits: list[str] = []
    for path in _files():
        text = _read(path)
        position = text.lower().find(needle)
        if position < 0:
            continue
        start = max(0, position - 60)
        snippet = text[start : position + 160].replace("\n", " ").strip()
        hits.append(f"- {path.stem}：…{snippet}…")
        if len(hits) >= 5:
            break
    if not hits:
        return f"笔记里没搜到「{query}」。"
    return "在笔记里找到：\n" + "\n".join(hits)


def remember(ctx, text: str = "") -> str:
    text = str(text or "").strip()
    if not text:
        return "要记什么？"
    NOTES_DIR.mkdir(parents=True, exist_ok=True)
    path = NOTES_DIR / "随手记.md"
    stamp = time.strftime("%Y-%m-%d %H:%M")
    prefix = "" if path.is_file() and path.stat().st_size else "# 随手记\n\n"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{prefix}- {stamp}：{text}\n")
    return f"记到「随手记」里了：{text}"
