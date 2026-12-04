r"""记忆文件（.md）：把对话导出成 markdown，或手工新建/修改长期记忆。

存在 `data\memory\notes\*.md`，纯文本、可被任何编辑器打开；文件名做了白名单校验，
不允许跳出 notes 目录。它们既是「可读、可编辑、可备份的长期记忆」，也会通过
`search_notes` 自动参与对话召回注入（导出的会话笔记按 `- 会话：` 隔离人格）
和记忆面板的关键词检索。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

from paths import MEMORY_DIR, SESSION_DIR

from . import versions

NOTES_DIR = MEMORY_DIR / "notes"
MAX_CHARS = 200_000
NAME_RE = re.compile(r"^[\w\u4e00-\u9fff][\w\u4e00-\u9fff .\-]{0,59}$")


def _safe_name(name: str) -> str:
    raw = (name or "").strip()
    if raw.lower().endswith(".md"):
        raw = raw[:-3].strip()
    if not NAME_RE.match(raw):
        raise ValueError("名字只能用中英文、数字、空格、点和横线（1~60 字）")
    return raw + ".md"


def _path(name: str) -> Path:
    return NOTES_DIR / _safe_name(name)


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def list_notes() -> list[dict]:
    if not NOTES_DIR.is_dir():
        return []
    items = []
    for path in sorted(NOTES_DIR.glob("*.md")):
        try:
            stat = path.stat()
        except OSError:
            continue
        text = _read_text(path)
        first = next((line.strip() for line in text.splitlines() if line.strip()), "")
        items.append(
            {
                "name": path.stem,
                "title": first.lstrip("# ").strip()[:60] or path.stem,
                "chars": len(text),
                "updated_at": stat.st_mtime,
            }
        )
    items.sort(key=lambda item: item["updated_at"], reverse=True)
    return items


def read_note(name: str) -> dict | None:
    path = _path(name)
    if not path.is_file():
        return None
    text = _read_text(path)
    return {
        "name": path.stem,
        "text": text,
        "chars": len(text),
        "updated_at": path.stat().st_mtime,
    }


def save_note(name: str, text: str) -> dict:
    path = _path(name)
    clean = (text or "").replace("\r\n", "\n")
    if len(clean) > MAX_CHARS:
        raise ValueError(f"文件太长了（{len(clean)} 字，上限 {MAX_CHARS}）")
    NOTES_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".md.tmp")
    tmp.write_text(clean, encoding="utf-8")
    os.replace(tmp, path)
    versions.snapshot("notes")
    return read_note(path.stem) or {}


def delete_note(name: str) -> bool:
    path = _path(name)
    try:
        path.unlink()
        versions.snapshot("notes")
        return True
    except OSError:
        return False


# —— 导出当前会话 ——


def _session_file(key: str) -> Path:
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    return Path(SESSION_DIR) / f"{digest}.json"


def _load_session(key: str) -> dict | None:
    path = _session_file(key)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def build_markdown(key: str, limit: int = 200) -> tuple[str, str]:
    """返回 (文件名, markdown 正文)。limit 是导出最近多少轮。"""
    data = _load_session(key)
    if not data:
        raise ValueError(f"找不到会话：{key}")
    turns = [
        (str(t.get("role")), str(t.get("content")))
        for t in (data.get("turns") or [])
        if t.get("role") in {"user", "assistant"} and isinstance(t.get("content"), str)
    ]
    shown = turns[-limit:] if limit > 0 else turns
    stamp = time.strftime("%Y%m%d-%H%M")
    filename = f"会话-{stamp}"
    lines = [
        f"# 对话记忆 · {time.strftime('%Y-%m-%d %H:%M')}",
        "",
        f"- 会话：{key}",
        f"- 导出：{time.strftime('%Y-%m-%d %H:%M')}",
        f"- 轮数：{len(shown)} / {len(turns)}",
    ]
    summary = str(data.get("summary") or "").strip()
    if summary:
        lines += ["", "## 摘要", "", summary]
    lines += ["", "## 对话", ""]
    for role, content in shown:
        who = "你" if role == "user" else "她"
        lines.append(f"**{who}**：{content}")
        lines.append("")
    return filename, "\n".join(lines).rstrip() + "\n"


def _unique_name(base: str) -> str:
    """同一分钟导出两次时不要互相覆盖。"""
    if not (Path(NOTES_DIR) / f"{base}.md").exists():
        return base
    for index in range(2, 100):
        candidate = f"{base}-{index}"
        if not (Path(NOTES_DIR) / f"{candidate}.md").exists():
            return candidate
    return f"{base}-{int(time.time())}"


def export_session(key: str, name: str = "", limit: int = 200) -> dict:
    filename, text = build_markdown(key, limit=limit)
    # 用户自己起的名字就按他的来（允许覆盖），自动生成的名字要唯一
    return save_note(name or _unique_name(filename), text)


# —— 检索与按人格过滤 ——

_NOTE_NOISE = {
    "今天", "明天", "昨天", "刚才", "最近", "现在", "时候", "东西", "事情",
    "问题", "什么", "怎么", "怎样", "如何", "多少", "一下", "一点", "这个",
    "那个", "这样", "那样", "这么", "那么", "我们", "你们", "他们", "她们",
    "自己", "在哪", "哪儿", "哪里", "说的", "说了", "跟你", "你说", "我要",
    "一个", "就是", "不是", "没有", "可以", "应该", "可能", "其实", "已经",
    "还有", "还是", "因为", "所以", "但是", "不过", "虽然", "而且", "如果",
    "然后", "请问", "告诉", "我的", "你的", "他的", "她的", "我家", "到底",
    "记得", "记住", "上次", "上回", "之前", "以前", "那次", "那天", "还记",
}
_EN_NOISE = {"the", "and", "for", "with", "this", "that", "what", "when", "where", "how", "is", "are", "in", "on", "at", "to", "of", "my", "me", "it"}
_OWNER_RE = re.compile(r"^-\s*会话[：:]\s*(\S+)")
_META_PREFIXES = ("- 会话：", "- 会话:", "- 导出：", "- 导出:", "- 轮数：", "- 轮数:")


def _note_session_owner(text: str) -> str:
    """识别由「导出当前会话」生成的 `- 会话：<key>` 归属；手写笔记返回空串。"""
    for line in str(text or "").splitlines()[:10]:
        matched = _OWNER_RE.match(line.strip())
        if matched:
            return matched.group(1).strip()
    return ""


def _split_chunks(text: str) -> list[tuple[str, str]]:
    """按 Markdown 标题与空行切分成 (章节标题, <=240字片段) 列表。"""
    chunks: list[tuple[str, str]] = []
    section = ""
    buf: list[str] = []

    def flush() -> None:
        if not buf:
            return
        body = " ".join(buf).strip()
        buf.clear()
        if not body:
            return
        for pos in range(0, len(body), 240):
            piece = body[pos : pos + 240].strip()
            if piece:
                chunks.append((section, piece))

    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line:
            flush()
            continue
        if line.startswith(_META_PREFIXES):
            continue
        if line.startswith("#"):
            flush()
            section = line.lstrip("#").strip()[:40]
            continue
        buf.append(line)
    flush()
    return chunks


def _note_tokens(queries: list[str]) -> tuple[set[str], list[str]]:
    """从查询词列表抽取去噪后的双字片、英文词以及短完整词组。"""
    tokens: set[str] = set()
    phrases: list[str] = []
    for raw in queries:
        q = str(raw or "").strip()
        if not q:
            continue
        if 2 <= len(q) <= 16:
            phrases.append(q.lower())
        cleaned = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", " ", q)
        for word in cleaned.split():
            if word.isascii():
                low = word.lower()
                if len(low) >= 2 and low not in _EN_NOISE:
                    tokens.add(low)
            else:
                if len(word) == 1:
                    continue
                for i in range(len(word) - 1):
                    gram = word[i : i + 2]
                    if gram not in _NOTE_NOISE:
                        tokens.add(gram)
    return tokens, phrases


def search_notes(
    queries: list[str] | str,
    *,
    notes_dir: str | Path | None = None,
    session_key: str = "",
    limit: int = 2,
    min_score: int = 2,
) -> list[dict]:
    """在 Markdown 记忆笔记中检索相关片段。

    手写笔记（没有 `- 会话：` 头）对当前人格可用；
    从某个特定会话导出的笔记只对同一 `session_key` 开放，防止人格串记忆。
    """
    root = Path(notes_dir) if notes_dir is not None else Path(NOTES_DIR)
    if not root.is_dir():
        return []
    query_list = (
        [queries]
        if isinstance(queries, str)
        else [str(q or "").strip() for q in (queries or []) if str(q or "").strip()]
    )
    if not query_list:
        return []

    query_tokens, phrases = _note_tokens(query_list)
    if not query_tokens and not phrases:
        return []

    scored: list[tuple[float, float, dict]] = []
    for path in sorted(root.glob("*.md")):
        text = _read_text(path)
        if not text.strip():
            continue
        owner = _note_session_owner(text)
        if owner and session_key and owner != session_key:
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0

        for section, content in _split_chunks(text):
            title_hay = f"{path.stem} {section}".lower()
            hay = f"{title_hay}\n{content}".lower()
            token_hits = sum(1 for tok in query_tokens if tok in hay)
            title_bonus = sum(1 for tok in query_tokens if tok in title_hay)
            phrase_bonus = (
                2
                if any(p in title_hay for p in phrases)
                else (1 if any(p in hay for p in phrases) else 0)
            )
            raw_score = token_hits + title_bonus + phrase_bonus
            if raw_score < min_score:
                continue
            length_factor = 1.0 / (1.0 + max(0, len(content) - 180) / 360.0)
            final_score = round(raw_score * length_factor, 2)
            scored.append(
                (
                    final_score,
                    mtime,
                    {
                        "name": path.stem,
                        "section": section,
                        "content": content[:240],
                        "score": final_score,
                    },
                )
            )

    if not scored:
        return []
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for _score, _mtime, item in scored:
        sig = (item["name"], item["content"][:80])
        if sig in seen:
            continue
        seen.add(sig)
        out.append(item)
        if len(out) >= limit:
            break
    return out
