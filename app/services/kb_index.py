r"""本地文件夹 / 知识库只读索引与混合检索引擎（零新增依赖）。

职责：
1. 管理 `data/config/knowledge_bases.json` 挂载配置（含敏感目录拦截与人格 scope 隔离）；
2. 对目录内文档做结构感知切片（Markdown 标题 + 代码块保护、Excel 按表分块、Word/PDF/纯文本段落聚合），
   增量同步写入独立索引库 `data/memory/kb_fts.sqlite3`；
3. 提供 FTS5 BM25 + 可选 Embedding RRF 混合检索（单文件限流防刷屏）与白名单安全上下文读取。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sqlite3
import threading
import time
from array import array
from pathlib import Path
from typing import Any, Sequence

from agent_core import embeddings as embed_mod
from agent_core import recall_index
from paths import CONFIG_DIR, MEMORY_DIR
from services import doc_extract

logger = logging.getLogger("kb_index")

CONFIG_FILE = CONFIG_DIR / "knowledge_bases.json"
DB_PATH = MEMORY_DIR / "kb_fts.sqlite3"

MAX_FILES_PER_KB = 5000
DEFAULT_MAX_FILE_MB = 10
DEFAULT_CHUNK_MAX = 560
DEFAULT_CHUNK_OVERLAP = 80
MD_SECTION_MAX = 500
XLSX_ROWS_PER_CHUNK = 15
PER_FILE_MAX_HITS = 2
RRF_K = 60

DEFAULT_EXCLUDE_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".obsidian",
        ".trash",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        ".idea",
        ".vscode",
        ".hg",
        ".svn",
        "$recycle.bin",
        "system volume information",
    }
)

_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,48}$")
_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_XLSX_SHEET_RE = re.compile(r"^【工作表：(.+?)】$")

_POSIX_FORBIDDEN = (
    "/etc",
    "/usr",
    "/bin",
    "/sbin",
    "/var/log",
    "/var/lib",
    "/var/run",
    "/var/spool",
    "/var/mail",
    "/var/db",
    "/private/var/log",
    "/private/var/db",
    "/proc",
    "/sys",
    "/dev",
    "/root",
    "/boot",
    "/lib",
    "/lib64",
    "/system",
    "/library",
    "/private/etc",
)

_POSIX_FORBIDDEN_EXACT = frozenset({"/var", "/private/var"})

_WIN_FORBIDDEN_ROOTS = (
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "system volume information",
    "$recycle.bin",
)

_SENSITIVE_SUBDIRS = (
    ".ssh",
    ".gnupg",
    ".aws",
    ".kube",
    ".azure",
    ".docker",
)

_cfg_lock = threading.RLock()
_sync_lock = threading.RLock()
_sync_states: dict[str, dict[str, Any]] = {}
_sync_threads: dict[str, threading.Thread] = {}
_kb_run_locks: dict[str, threading.Lock] = {}


def _run_lock_for(kb_id: str) -> threading.Lock:
    with _sync_lock:
        lock = _kb_run_locks.get(kb_id)
        if lock is None:
            lock = threading.Lock()
            _kb_run_locks[kb_id] = lock
        return lock


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# ── 目录安全校验 ──────────────────────────────────────────────────────────


def _is_sensitive_path(raw: str, resolved: Path | None = None) -> str:
    """检查是否为系统敏感目录或凭据目录，命中则返回拒绝原因，否则返回空串。"""
    text = str(raw or "").strip()
    if not text:
        return "路径不能为空"

    norm_slash = text.replace("\\", "/").rstrip("/")
    low = norm_slash.lower()

    # 根目录（/ 或 C: / C:/）
    if not norm_slash or norm_slash == "/" or re.fullmatch(r"[a-z]:", low):
        return "不允许挂载磁盘或系统根目录"

    # POSIX 敏感目录（跨平台按字面先拦，避免测试环境差异；放行 macOS /var/folders 与 /var/tmp）
    if low in _POSIX_FORBIDDEN_EXACT:
        return f"不允许挂载系统敏感目录：{text}"
    for prefix in _POSIX_FORBIDDEN:
        if low == prefix or low.startswith(prefix + "/"):
            return f"不允许挂载系统敏感目录：{text}"

    # ~/.ssh 等用户凭据目录（字面检查 + 展开检查）
    if low.startswith("~/"):
        tail_parts = [p for p in low[2:].split("/") if p]
        if tail_parts and tail_parts[0] in _SENSITIVE_SUBDIRS:
            return f"不允许挂载敏感凭据目录：{text}"

    # Windows 系统目录字面检查
    win_match = re.match(r"^[a-z]:/([^/]+)(?:/(.*))?$", low)
    if win_match:
        top = win_match.group(1)
        if top in _WIN_FORBIDDEN_ROOTS:
            return f"不允许挂载系统敏感目录：{text}"

    candidates: list[Path] = []
    if resolved is not None:
        candidates.append(resolved)
    else:
        try:
            candidates.append(Path(os.path.expanduser(text)).resolve())
        except OSError:
            pass

    home: Path | None = None
    try:
        home = Path.home().resolve()
    except OSError:
        home = None

    for cand in candidates:
        if cand == cand.parent:
            return "不允许挂载磁盘或系统根目录"
        posix_low = cand.as_posix().lower().rstrip("/")
        if posix_low in _POSIX_FORBIDDEN_EXACT:
            return f"不允许挂载系统敏感目录：{cand}"
        for prefix in _POSIX_FORBIDDEN:
            if posix_low == prefix or posix_low.startswith(prefix + "/"):
                return f"不允许挂载系统敏感目录：{cand}"
        parts_low = [p.lower() for p in cand.parts]
        # Windows 盘符根目录的下一级系统目录
        if len(parts_low) >= 2 and re.fullmatch(r"[a-z]:[\\/]", parts_low[0]):
            if parts_low[1] in _WIN_FORBIDDEN_ROOTS:
                return f"不允许挂载系统敏感目录：{cand}"
            if parts_low[1] == "users" and len(parts_low) == 2:
                return "不允许直接挂载整个 Users 目录"
        # 任何路径中包含 .ssh / .gnupg / .aws / .kube 等敏感凭据目录
        for seg in parts_low:
            if seg in _SENSITIVE_SUBDIRS:
                return f"不允许挂载敏感凭据目录：{cand}"
        if home is not None and cand == home:
            return "不允许直接挂载整个用户主目录，请选择具体的笔记或资料子目录"

    return ""


def validate_kb_path(raw_path: str) -> tuple[Path | None, str]:
    """校验要挂载的本地文件夹路径：非系统敏感目录、存在且为目录。"""
    text = str(raw_path or "").strip()
    if not text:
        return None, "文件夹路径不能为空"
    reason = _is_sensitive_path(text)
    if reason:
        return None, reason
    try:
        expanded = Path(os.path.expanduser(text))
        resolved = expanded.resolve()
    except OSError as exc:
        return None, f"无法解析路径：{exc}"
    reason = _is_sensitive_path(text, resolved)
    if reason:
        return None, reason
    if not resolved.exists():
        return None, f"目录不存在：{resolved}"
    if not resolved.is_dir():
        return None, f"路径不是文件夹：{resolved}"
    return resolved, ""


# ── 配置读写 ──────────────────────────────────────────────────────────────


def _normalize_base(raw: dict[str, Any]) -> dict[str, Any]:
    kb_id = str(raw.get("id") or "").strip()
    name = str(raw.get("name") or kb_id or "未命名资料库").strip()[:80]
    path = str(raw.get("path") or "").strip()
    scope = str(raw.get("scope") or "global").strip() or "global"
    try:
        max_mb = float(raw.get("max_file_mb", DEFAULT_MAX_FILE_MB))
    except (TypeError, ValueError):
        max_mb = float(DEFAULT_MAX_FILE_MB)
    max_mb = max(0.5, min(100.0, max_mb))
    excludes_raw = raw.get("exclude_dirs")
    if isinstance(excludes_raw, list):
        exclude_dirs = [str(x).strip() for x in excludes_raw if str(x).strip()]
    else:
        exclude_dirs = []
    try:
        updated_at = float(raw.get("updated_at") or 0.0)
    except (TypeError, ValueError):
        updated_at = 0.0
    return {
        "id": kb_id,
        "name": name,
        "path": path,
        "enabled": bool(raw.get("enabled", True)),
        "scope": scope,
        "max_file_mb": max_mb,
        "exclude_dirs": exclude_dirs,
        "updated_at": updated_at,
    }


def load_config() -> list[dict[str, Any]]:
    with _cfg_lock:
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        bases = data.get("bases") if isinstance(data, dict) else None
        if not isinstance(bases, list):
            return []
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in bases:
            if not isinstance(item, dict):
                continue
            norm = _normalize_base(item)
            if not norm["id"] or norm["id"] in seen:
                continue
            seen.add(norm["id"])
            out.append(norm)
        return out


def save_config(bases: list[dict[str, Any]]) -> None:
    with _cfg_lock:
        payload = {"bases": [_normalize_base(item) for item in bases]}
        _atomic_write(CONFIG_FILE, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _make_kb_id(name: str, existing_ids: set[str]) -> str:
    slug = _SLUG_RE.sub("-", str(name or "").strip().lower()).strip("-")[:32]
    base = slug if slug and _ID_RE.fullmatch(slug) else "kb"
    if base not in existing_ids:
        return base
    idx = 2
    while f"{base}-{idx}" in existing_ids:
        idx += 1
    return f"{base}-{idx}"


def get_base(kb_id: str) -> dict[str, Any] | None:
    needle = str(kb_id or "").strip()
    if not needle:
        return None
    for item in load_config():
        if item["id"] == needle:
            return item
    return None


def _matches_scope(base: dict[str, Any], scope: str) -> bool:
    kb_scope = str(base.get("scope") or "global").strip() or "global"
    if not scope:
        return True
    return kb_scope == "global" or kb_scope == scope


def has_enabled_kb(scope: str = "") -> bool:
    for base in load_config():
        if base.get("enabled") and _matches_scope(base, scope):
            return True
    return False


def upsert_base(payload: dict[str, Any]) -> tuple[bool, str, dict[str, Any] | None]:
    """新增或更新知识库配置；返回 (ok, error, base_dict)。"""
    if not isinstance(payload, dict):
        return False, "配置格式无效", None

    raw_path = str(payload.get("path") or "").strip()
    resolved, err = validate_kb_path(raw_path)
    if resolved is None:
        return False, err, None

    name = str(payload.get("name") or "").strip() or resolved.name
    scope = str(payload.get("scope") or "global").strip() or "global"
    enabled = bool(payload.get("enabled", True))
    try:
        max_mb = float(payload.get("max_file_mb", DEFAULT_MAX_FILE_MB))
    except (TypeError, ValueError):
        max_mb = float(DEFAULT_MAX_FILE_MB)
    max_mb = max(0.5, min(100.0, max_mb))

    excludes_raw = payload.get("exclude_dirs")
    if isinstance(excludes_raw, list):
        exclude_dirs = [str(x).strip() for x in excludes_raw if str(x).strip()]
    elif isinstance(excludes_raw, str):
        exclude_dirs = [x.strip() for x in excludes_raw.split(",") if x.strip()]
    else:
        exclude_dirs = []

    with _cfg_lock:
        bases = load_config()
        existing_ids = {b["id"] for b in bases}
        raw_id = str(payload.get("id") or "").strip()
        if raw_id:
            if not _ID_RE.fullmatch(raw_id):
                return False, "知识库 ID 只能包含字母、数字、下划线和短横线（最长 48 字）", None
            kb_id = raw_id
        else:
            kb_id = _make_kb_id(name, existing_ids)

        entry = {
            "id": kb_id,
            "name": name[:80],
            "path": str(resolved),
            "enabled": enabled,
            "scope": scope,
            "max_file_mb": max_mb,
            "exclude_dirs": exclude_dirs,
            "updated_at": time.time(),
        }

        updated = False
        for idx, item in enumerate(bases):
            if item["id"] == kb_id:
                bases[idx] = entry
                updated = True
                break
        if not updated:
            bases.append(entry)
        save_config(bases)

    return True, "", entry


def toggle_base(kb_id: str, enabled: bool) -> tuple[bool, str, dict[str, Any] | None]:
    target = str(kb_id or "").strip()
    with _cfg_lock:
        bases = load_config()
        for item in bases:
            if item["id"] == target:
                item["enabled"] = bool(enabled)
                item["updated_at"] = time.time()
                save_config(bases)
                return True, "", item
    return False, f"找不到知识库：{target}", None


def remove_base(kb_id: str) -> tuple[bool, str]:
    """从配置中移除并清理 SQLite 索引（绝不触碰用户原文件）。"""
    target = str(kb_id or "").strip()
    with _cfg_lock:
        bases = load_config()
        kept = [b for b in bases if b["id"] != target]
        if len(kept) == len(bases):
            return False, f"找不到知识库：{target}"
        save_config(kept)

    _delete_kb_index(target)
    with _sync_lock:
        _sync_states.pop(target, None)
    return True, ""


# ── SQLite 索引库结构 ──────────────────────────────────────────────────────


def _open_db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB_PATH), timeout=5.0, isolation_level=None)
    _ensure_schema(con)
    return con


def _ensure_schema(con: sqlite3.Connection) -> None:
    con.execute("PRAGMA journal_mode=DELETE")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS kb_files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kb_id TEXT NOT NULL,
            rel_path TEXT NOT NULL,
            mtime_ns INTEGER NOT NULL,
            size INTEGER NOT NULL,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            error TEXT NOT NULL DEFAULT '',
            UNIQUE(kb_id, rel_path)
        )
        """
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_kb_files_kb ON kb_files(kb_id)")
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS kb_chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file_id INTEGER NOT NULL,
            kb_id TEXT NOT NULL,
            rel_path TEXT NOT NULL,
            chunk_index INTEGER NOT NULL,
            heading TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL
        )
        """
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_kb_chunks_file ON kb_chunks(file_id)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_kb_chunks_kb_path ON kb_chunks(kb_id, rel_path)")
    con.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(title, body, tokenize='unicode61')"
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS kb_vec (
            chunk_id INTEGER PRIMARY KEY,
            model TEXT NOT NULL,
            dim INTEGER NOT NULL,
            vec BLOB NOT NULL
        )
        """
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_kb_vec_model ON kb_vec(model)")


def _delete_kb_index(kb_id: str) -> None:
    if not DB_PATH.exists():
        return
    con = _open_db()
    try:
        con.execute("BEGIN IMMEDIATE")
        try:
            con.execute(
                "DELETE FROM kb_fts WHERE rowid IN (SELECT id FROM kb_chunks WHERE kb_id = ?)",
                (kb_id,),
            )
            con.execute(
                "DELETE FROM kb_vec WHERE chunk_id IN (SELECT id FROM kb_chunks WHERE kb_id = ?)",
                (kb_id,),
            )
            con.execute("DELETE FROM kb_chunks WHERE kb_id = ?", (kb_id,))
            con.execute("DELETE FROM kb_files WHERE kb_id = ?", (kb_id,))
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
    finally:
        con.close()


def _delete_file_rows(con: sqlite3.Connection, file_id: int) -> None:
    con.execute(
        "DELETE FROM kb_fts WHERE rowid IN (SELECT id FROM kb_chunks WHERE file_id = ?)",
        (file_id,),
    )
    con.execute(
        "DELETE FROM kb_vec WHERE chunk_id IN (SELECT id FROM kb_chunks WHERE file_id = ?)",
        (file_id,),
    )
    con.execute("DELETE FROM kb_chunks WHERE file_id = ?", (file_id,))
    con.execute("DELETE FROM kb_files WHERE id = ?", (file_id,))


# ── 结构感知切片（Chunking）───────────────────────────────────────────────


def _split_blocks_preserving_fences(text: str) -> list[str]:
    """按空行切段落，同时保护 ``` / ~~~ 围栏代码块不被拦腰截断。"""
    lines = text.splitlines()
    blocks: list[str] = []
    buf: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line in lines:
        m = _FENCE_RE.match(line)
        if m:
            marker = m.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                buf.append(line)
                continue
            if marker[0] == fence_char and len(marker) >= fence_len:
                buf.append(line)
                in_fence = False
                fence_char = ""
                fence_len = 0
                continue

        if not in_fence and not line.strip():
            if buf:
                block = "\n".join(buf).strip()
                if block:
                    blocks.append(block)
                buf = []
        else:
            buf.append(line)

    if buf:
        block = "\n".join(buf).strip()
        if block:
            blocks.append(block)
    return blocks


def _hard_split(text: str, max_chars: int, overlap: int) -> list[str]:
    """单段超长且没有空行时按换行或字符窗口切分，保留重叠。"""
    if len(text) <= max_chars:
        return [text]
    step = max(1, max_chars - overlap)
    out: list[str] = []
    pos = 0
    n = len(text)
    while pos < n:
        end = min(n, pos + max_chars)
        if end < n:
            # 尽量在换行或中文句号处断开
            nl = text.rfind("\n", pos + step // 2, end)
            if nl > pos:
                end = nl + 1
            else:
                for sep in ("。", "！", "？", ". ", "; "):
                    hit = text.rfind(sep, pos + step // 2, end)
                    if hit > pos:
                        end = hit + len(sep)
                        break
        piece = text[pos:end].strip()
        if piece:
            out.append(piece)
        if end >= n:
            break
        next_pos = max(pos + 1, end - overlap)
        pos = next_pos
    return out


def _pack_paragraphs(
    blocks: list[str],
    *,
    max_chars: int = DEFAULT_CHUNK_MAX,
    overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> list[str]:
    """将段落块聚合成不超过 max_chars 的切片，相邻切片保留约 overlap 字重叠。"""
    chunks: list[str] = []
    current: list[str] = []
    cur_len = 0

    def _flush() -> None:
        nonlocal current, cur_len
        if current:
            merged = "\n\n".join(current).strip()
            if merged:
                chunks.append(merged)
            current = []
            cur_len = 0

    for block in blocks:
        is_fenced = bool(_FENCE_RE.match(block))
        if len(block) > max_chars and not is_fenced:
            _flush()
            tail_overlap = ""
            if chunks and overlap > 0:
                tail_overlap = chunks[-1][-overlap:].strip()
            pieces = _hard_split(block, max_chars, overlap)
            if tail_overlap and pieces and len(tail_overlap) + 2 + len(pieces[0]) <= max_chars + overlap:
                pieces[0] = f"{tail_overlap}\n\n{pieces[0]}"
            chunks.extend(pieces)
            continue

        if is_fenced and len(block) > max_chars:
            # 围栏代码块尽量不截断，单独成片（超长上限保护：最多 2400 字）
            _flush()
            chunks.append(block[:2400])
            continue

        sep_len = 2 if current else 0
        if current and cur_len + sep_len + len(block) > max_chars:
            prev_merged = "\n\n".join(current).strip()
            _flush()
            if overlap > 0 and prev_merged:
                ov = prev_merged[-overlap:].strip()
                if ov and len(ov) + 2 + len(block) <= max_chars:
                    current = [ov, block]
                    cur_len = len(ov) + 2 + len(block)
                    continue
            current = [block]
            cur_len = len(block)
        else:
            current.append(block)
            cur_len += sep_len + len(block)

    _flush()
    return chunks


def chunk_markdown(text: str) -> list[tuple[str, str]]:
    """按 Markdown 标题层级切分；单节超 500 字时二次段落切分并保留 80 字重叠。"""
    lines = text.splitlines()
    sections: list[tuple[str, list[str]]] = []
    heading_stack: list[tuple[int, str]] = []
    cur_heading = ""
    cur_lines: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line in lines:
        fm = _FENCE_RE.match(line)
        if fm:
            marker = fm.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
                fence_char = ""
                fence_len = 0
            cur_lines.append(line)
            continue

        if not in_fence:
            hm = _MD_HEADING_RE.match(line)
            if hm:
                if cur_lines:
                    body = "\n".join(cur_lines).strip()
                    if body:
                        sections.append((cur_heading, cur_lines))
                    cur_lines = []
                level = len(hm.group(1))
                title = hm.group(2).strip()
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, title))
                cur_heading = " > ".join(t for _lvl, t in heading_stack)
                continue

        cur_lines.append(line)

    if cur_lines:
        body = "\n".join(cur_lines).strip()
        if body:
            sections.append((cur_heading, cur_lines))

    out: list[tuple[str, str]] = []
    for heading, sec_lines in sections:
        sec_text = "\n".join(sec_lines).strip()
        if not sec_text:
            continue
        if len(sec_text) <= MD_SECTION_MAX:
            out.append((heading, sec_text))
        else:
            blocks = _split_blocks_preserving_fences(sec_text)
            for piece in _pack_paragraphs(blocks, max_chars=MD_SECTION_MAX, overlap=DEFAULT_CHUNK_OVERLAP):
                out.append((heading, piece))
    return out


def chunk_xlsx(text: str) -> list[tuple[str, str]]:
    """按工作表拆分，每 15 行附带表头组成一个切片，heading 记录 Sheet 名。"""
    sheets: list[tuple[str, list[str]]] = []
    cur_sheet = "Sheet1"
    cur_rows: list[str] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = _XLSX_SHEET_RE.match(line)
        if m:
            if cur_rows:
                sheets.append((cur_sheet, cur_rows))
                cur_rows = []
            cur_sheet = m.group(1).strip() or "Sheet"
            continue
        cur_rows.append(line)

    if cur_rows:
        sheets.append((cur_sheet, cur_rows))

    out: list[tuple[str, str]] = []
    for sheet_name, rows in sheets:
        if not rows:
            continue
        header = rows[0]
        data_rows = rows[1:]
        if not data_rows:
            out.append((sheet_name, header))
            continue
        for start in range(0, len(data_rows), XLSX_ROWS_PER_CHUNK):
            batch = data_rows[start : start + XLSX_ROWS_PER_CHUNK]
            body = "\n".join([header, *batch])
            out.append((sheet_name, body))
    return out


def chunk_plain(text: str) -> list[tuple[str, str]]:
    """Word / PDF / 纯文本按段落聚合成 450~600 字切片，保留 80 字重叠。"""
    blocks = _split_blocks_preserving_fences(text)
    if not blocks:
        return []
    return [("", piece) for piece in _pack_paragraphs(blocks, max_chars=DEFAULT_CHUNK_MAX, overlap=DEFAULT_CHUNK_OVERLAP)]


def chunk_document(name: str, text: str, kind: str) -> list[tuple[str, str]]:
    """根据文档类型选择结构感知切片策略，返回 [(heading, content), ...]。"""
    lowered = str(name or "").lower()
    if lowered.endswith((".md", ".markdown")):
        return chunk_markdown(text)
    if kind == "xlsx" or lowered.endswith((".xlsx", ".xlsm")):
        return chunk_xlsx(text)
    return chunk_plain(text)


# ── 增量同步引擎 ──────────────────────────────────────────────────────────


def _set_sync_state(kb_id: str, **updates: Any) -> dict[str, Any]:
    with _sync_lock:
        state = _sync_states.setdefault(
            kb_id,
            {
                "state": "idle",
                "scanned": 0,
                "updated": 0,
                "removed": 0,
                "skipped": 0,
                "errors": 0,
                "total_chunks": 0,
                "error": "",
                "started_at": 0.0,
                "finished_at": 0.0,
            },
        )
        state.update(updates)
        return dict(state)


def sync_status(kb_id: str) -> dict[str, Any]:
    with _sync_lock:
        state = _sync_states.get(kb_id)
        if state:
            return dict(state)
    return {
        "state": "idle",
        "scanned": 0,
        "updated": 0,
        "removed": 0,
        "skipped": 0,
        "errors": 0,
        "total_chunks": 0,
        "error": "",
        "started_at": 0.0,
        "finished_at": 0.0,
    }


def _scan_files(root: Path, *, max_bytes: int, exclude_dirs: set[str]) -> list[tuple[str, Path, os.stat_result]]:
    """递归扫描目录（跳过符号链接、噪声目录、超大文件，限制总文件数 <= 5000）。"""
    found: list[tuple[str, Path, os.stat_result]] = []
    exclude_low = {d.lower() for d in exclude_dirs}

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        # 原地裁剪噪声目录与符号链接目录
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            if d.lower() in exclude_low or d.startswith(".") and d.lower() in DEFAULT_EXCLUDE_DIRS:
                continue
            full_dir = Path(dirpath) / d
            if full_dir.is_symlink():
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            if len(found) >= MAX_FILES_PER_KB:
                return found
            if not doc_extract.supported(fname):
                continue
            full = Path(dirpath) / fname
            if full.is_symlink():
                continue
            try:
                st = full.stat()
            except OSError:
                continue
            if st.st_size <= 0 or st.st_size > max_bytes:
                continue
            try:
                rel = full.relative_to(root).as_posix()
            except ValueError:
                continue
            found.append((rel, full, st))
    return found


def sync_kb(kb_id: str, *, rebuild: bool = False) -> dict[str, Any]:
    """同步单个知识库到 SQLite FTS5 索引（增量比对 mtime_ns + size，按 kb_id 串行防并发写冲突）。"""
    with _run_lock_for(kb_id):
        return _sync_kb_locked(kb_id, rebuild=rebuild)


def _sync_kb_locked(kb_id: str, *, rebuild: bool = False) -> dict[str, Any]:
    base = get_base(kb_id)
    if base is None:
        return _set_sync_state(kb_id, state="error", error=f"找不到知识库：{kb_id}")

    root, err = validate_kb_path(base["path"])
    if root is None:
        return _set_sync_state(kb_id, state="error", error=err, finished_at=time.time())

    started = time.time()
    _set_sync_state(
        kb_id,
        state="syncing",
        scanned=0,
        updated=0,
        removed=0,
        skipped=0,
        errors=0,
        total_chunks=0,
        error="",
        started_at=started,
        finished_at=0.0,
    )

    excludes = set(DEFAULT_EXCLUDE_DIRS) | {str(x).lower() for x in (base.get("exclude_dirs") or [])}
    max_bytes = int(float(base.get("max_file_mb", DEFAULT_MAX_FILE_MB)) * 1024 * 1024)

    try:
        disk_files = _scan_files(root, max_bytes=max_bytes, exclude_dirs=excludes)
        disk_map = {rel: (full, st) for rel, full, st in disk_files}

        con = _open_db()
        try:
            if rebuild:
                con.execute("BEGIN IMMEDIATE")
                try:
                    con.execute(
                        "DELETE FROM kb_fts WHERE rowid IN (SELECT id FROM kb_chunks WHERE kb_id = ?)",
                        (kb_id,),
                    )
                    con.execute(
                        "DELETE FROM kb_vec WHERE chunk_id IN (SELECT id FROM kb_chunks WHERE kb_id = ?)",
                        (kb_id,),
                    )
                    con.execute("DELETE FROM kb_chunks WHERE kb_id = ?", (kb_id,))
                    con.execute("DELETE FROM kb_files WHERE kb_id = ?", (kb_id,))
                    con.execute("COMMIT")
                except Exception:
                    con.execute("ROLLBACK")
                    raise

            existing_rows = con.execute(
                "SELECT id, rel_path, mtime_ns, size FROM kb_files WHERE kb_id = ?",
                (kb_id,),
            ).fetchall()
            db_map: dict[str, tuple[int, int, int]] = {
                str(r[1]): (int(r[0]), int(r[2]), int(r[3])) for r in existing_rows
            }

            removed_count = 0
            stale_ids = [file_id for rel, (file_id, _m, _s) in db_map.items() if rel not in disk_map]
            if stale_ids:
                con.execute("BEGIN IMMEDIATE")
                try:
                    for fid in stale_ids:
                        _delete_file_rows(con, fid)
                        removed_count += 1
                    con.execute("COMMIT")
                except Exception:
                    con.execute("ROLLBACK")
                    raise

            scanned = 0
            updated = 0
            skipped = 0
            errors = 0

            for rel, full, st in disk_files:
                scanned += 1
                prev = db_map.get(rel)
                if prev and prev[1] == int(st.st_mtime_ns) and prev[2] == int(st.st_size):
                    skipped += 1
                    if scanned % 50 == 0:
                        _set_sync_state(kb_id, scanned=scanned, updated=updated, skipped=skipped, removed=removed_count)
                    continue

                try:
                    raw_bytes = full.read_bytes()
                    extracted = doc_extract.extract(full.name, raw_bytes, max_chars=0)
                except OSError as exc:
                    extracted = {"text": "", "chars": 0, "kind": "", "error": f"读取失败：{exc}"}

                doc_err = str(extracted.get("error") or "")
                text = str(extracted.get("text") or "")
                kind = str(extracted.get("kind") or "")
                chunks = chunk_document(full.name, text, kind) if text and not doc_err else []
                if doc_err:
                    errors += 1

                con.execute("BEGIN IMMEDIATE")
                try:
                    if prev:
                        _delete_file_rows(con, prev[0])
                    else:
                        dup = con.execute(
                            "SELECT id FROM kb_files WHERE kb_id = ? AND rel_path = ?",
                            (kb_id, rel),
                        ).fetchone()
                        if dup:
                            _delete_file_rows(con, int(dup[0]))
                    cur = con.execute(
                        """
                        INSERT INTO kb_files(kb_id, rel_path, mtime_ns, size, chunk_count, error)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (kb_id, rel, int(st.st_mtime_ns), int(st.st_size), len(chunks), doc_err),
                    )
                    file_id = int(cur.lastrowid or 0)
                    if chunks:
                        next_id = int(con.execute("SELECT COALESCE(MAX(id), 0) FROM kb_chunks").fetchone()[0]) + 1
                        chunk_rows: list[tuple] = []
                        fts_rows: list[tuple] = []
                        for idx, (heading, content) in enumerate(chunks):
                            cid = next_id
                            next_id += 1
                            chunk_rows.append((cid, file_id, kb_id, rel, idx, heading, content))
                            title_tokens = recall_index.tokenize_for_fts(f"{rel} {heading}")
                            body_tokens = recall_index.tokenize_for_fts(content)
                            fts_rows.append((cid, title_tokens, body_tokens))
                        con.executemany(
                            """
                            INSERT INTO kb_chunks(id, file_id, kb_id, rel_path, chunk_index, heading, content)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            chunk_rows,
                        )
                        con.executemany(
                            "INSERT INTO kb_fts(rowid, title, body) VALUES (?, ?, ?)",
                            fts_rows,
                        )
                    con.execute("COMMIT")
                except Exception:
                    con.execute("ROLLBACK")
                    raise

                updated += 1
                if scanned % 20 == 0:
                    _set_sync_state(
                        kb_id,
                        scanned=scanned,
                        updated=updated,
                        skipped=skipped,
                        removed=removed_count,
                        errors=errors,
                    )

            total_chunks = int(
                con.execute("SELECT COUNT(*) FROM kb_chunks WHERE kb_id = ?", (kb_id,)).fetchone()[0]
            )
        finally:
            con.close()

        return _set_sync_state(
            kb_id,
            state="done",
            scanned=scanned,
            updated=updated,
            skipped=skipped,
            removed=removed_count,
            errors=errors,
            total_chunks=total_chunks,
            error="",
            finished_at=time.time(),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("知识库 %s 同步失败：%s", kb_id, exc, exc_info=True)
        return _set_sync_state(kb_id, state="error", error=str(exc), finished_at=time.time())


def start_sync(kb_id: str, *, rebuild: bool = False, settings=None) -> dict[str, Any]:
    """在后台线程异步触发同步（同一 kb_id 正在同步时直接返回当前进度）。"""
    with _sync_lock:
        existing = _sync_threads.get(kb_id)
        if existing is not None and existing.is_alive():
            return sync_status(kb_id)

        def _worker() -> None:
            try:
                res = sync_kb(kb_id, rebuild=rebuild)
                if res.get("state") == "done" and settings is not None:
                    try:
                        asyncio.run(embed_pending_chunks(kb_id, settings=settings))
                    except Exception:  # noqa: BLE001 - 向量补齐失败不影响 FTS5 索引
                        logger.debug("知识库 %s 后台向量补齐失败", kb_id, exc_info=True)
            finally:
                with _sync_lock:
                    _sync_threads.pop(kb_id, None)

        thread = threading.Thread(target=_worker, name=f"kb-sync-{kb_id}", daemon=True)
        _sync_threads[kb_id] = thread
        _set_sync_state(kb_id, state="syncing", error="", started_at=time.time(), finished_at=0.0)
        thread.start()
        return sync_status(kb_id)


def sync_all_async(settings=None) -> None:
    """启动后静默增量同步所有已启用的知识库（低优先级后台线程）。"""
    bases = [b for b in load_config() if b.get("enabled")]
    if not bases:
        return

    def _runner() -> None:
        for base in bases:
            try:
                res = sync_kb(base["id"], rebuild=False)
                if res.get("state") == "done" and settings is not None:
                    try:
                        asyncio.run(embed_pending_chunks(base["id"], settings=settings))
                    except Exception:  # noqa: BLE001
                        logger.debug("知识库 %s 静默向量补齐失败", base["id"], exc_info=True)
            except Exception:  # noqa: BLE001
                logger.debug("知识库 %s 启动静默同步失败", base["id"], exc_info=True)

    threading.Thread(target=_runner, name="kb-startup-sync", daemon=True).start()


# ── Phase 2：Embedding 向量后台补齐 ────────────────────────────────────────


async def embed_pending_chunks(
    kb_id: str = "",
    *,
    settings=None,
    client: embed_mod.EmbeddingClient | None = None,
    batch_size: int = 32,
    max_chunks: int = 500,
) -> int:
    """为尚未建立向量的切片补齐 Embedding（关闭 Embedding 时零调用）。"""
    emb_client = client or (embed_mod.embedding_client(settings) if settings is not None else None)
    if emb_client is None:
        return 0
    if not DB_PATH.exists():
        return 0

    model = emb_client.model
    con = _open_db()
    try:
        if kb_id:
            rows = con.execute(
                """
                SELECT c.id, c.rel_path, c.heading, c.content
                FROM kb_chunks c
                LEFT JOIN kb_vec v ON v.chunk_id = c.id AND v.model = ?
                WHERE c.kb_id = ? AND v.chunk_id IS NULL
                ORDER BY c.id ASC
                LIMIT ?
                """,
                (model, kb_id, max(1, int(max_chunks))),
            ).fetchall()
        else:
            rows = con.execute(
                """
                SELECT c.id, c.rel_path, c.heading, c.content
                FROM kb_chunks c
                LEFT JOIN kb_vec v ON v.chunk_id = c.id AND v.model = ?
                WHERE v.chunk_id IS NULL
                ORDER BY c.id ASC
                LIMIT ?
                """,
                (model, max(1, int(max_chunks))),
            ).fetchall()
    finally:
        con.close()

    if not rows:
        return 0

    total_written = 0
    step = max(1, min(int(batch_size), embed_mod.MAX_BATCH_SIZE))
    for start in range(0, len(rows), step):
        batch = rows[start : start + step]
        texts = [
            f"{r[1]} {r[2]}\n{r[3]}".strip()[: embed_mod.MAX_TEXT_CHARS]
            for r in batch
        ]
        try:
            vectors = await emb_client.embed_texts(texts)
        except embed_mod.EmbeddingError as exc:
            logger.info("知识库向量补齐中断（已写 %d 条）：%s", total_written, exc)
            break
        if len(vectors) != len(batch):
            break

        vec_rows = [
            (int(r[0]), model, len(vec), recall_index.pack_vector(vec))
            for r, vec in zip(batch, vectors)
            if vec
        ]
        if not vec_rows:
            continue
        con = _open_db()
        try:
            con.execute("BEGIN IMMEDIATE")
            try:
                con.executemany(
                    "INSERT OR REPLACE INTO kb_vec(chunk_id, model, dim, vec) VALUES (?, ?, ?, ?)",
                    vec_rows,
                )
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise
        finally:
            con.close()
        total_written += len(vec_rows)
    return total_written


# ── 混合检索排序 & 安全切片读取 ────────────────────────────────────────────


def _eligible_bases(kb_filter: str = "", scope: str = "") -> list[dict[str, Any]]:
    needle = str(kb_filter or "").strip().lower()
    out: list[dict[str, Any]] = []
    for base in load_config():
        if not base.get("enabled"):
            continue
        if not _matches_scope(base, scope):
            continue
        if needle and base["id"].lower() != needle and base["name"].lower() != needle:
            continue
        out.append(base)
    return out


def search_kb(
    query: str,
    *,
    kb_id: str = "",
    scope: str = "",
    limit: int = 5,
    query_vec: Sequence[float] | None = None,
    embed_model: str = "",
    min_cosine: float = 0.25,
) -> list[dict[str, Any]]:
    """在已启用的知识库中检索：FTS5 BM25（标题权重 2.0、正文 1.0）+ 可选向量 RRF + 单文件限流。"""
    cleaned = str(query or "").strip()
    if not cleaned:
        return []
    bases = _eligible_bases(kb_id, scope)
    if not bases or not DB_PATH.exists():
        return []

    base_by_id = {b["id"]: b for b in bases}
    kb_ids = list(base_by_id.keys())
    placeholders = ",".join("?" for _ in kb_ids)
    lim = max(1, min(20, int(limit or 5)))

    qtoks = list(dict.fromkeys(recall_index.tokenize_for_fts(cleaned).split()))
    match_expr = " OR ".join(f'"{tok}"' for tok in qtoks[:16]) if qtoks else ""

    meta_by_id: dict[int, tuple[str, str, int, str, str]] = {}
    fts_ranks: dict[int, tuple[int, float]] = {}  # chunk_id -> (rank, bm25_score)
    vec_hits: list[tuple[float, int]] = []

    con = _open_db()
    try:
        if match_expr:
            sql_fts = f"""
                SELECT c.id, c.kb_id, c.rel_path, c.chunk_index, c.heading, c.content,
                       bm25(kb_fts, 2.0, 1.0) AS score
                FROM kb_fts
                JOIN kb_chunks c ON kb_fts.rowid = c.id
                WHERE kb_fts MATCH ? AND c.kb_id IN ({placeholders})
                ORDER BY score ASC
                LIMIT 30
            """
            rows = con.execute(sql_fts, [match_expr, *kb_ids]).fetchall()
            for rank, row in enumerate(rows, start=1):
                cid = int(row[0])
                fts_ranks[cid] = (rank, max(0.0, -float(row[6])))
                meta_by_id[cid] = (str(row[1]), str(row[2]), int(row[3]), str(row[4]), str(row[5]))

        if query_vec:
            q_arr = array("f", (float(v) for v in query_vec))
            q_dim = len(q_arr)
            if q_dim > 0:
                model_filter = str(embed_model or "").strip()
                if model_filter:
                    sql_vec = f"""
                        SELECT c.id, c.kb_id, c.rel_path, c.chunk_index, c.heading, c.content, v.vec
                        FROM kb_vec v
                        JOIN kb_chunks c ON v.chunk_id = c.id
                        WHERE c.kb_id IN ({placeholders}) AND v.dim = ? AND v.model = ?
                    """
                    params: list[Any] = [*kb_ids, q_dim, model_filter]
                else:
                    sql_vec = f"""
                        SELECT c.id, c.kb_id, c.rel_path, c.chunk_index, c.heading, c.content, v.vec
                        FROM kb_vec v
                        JOIN kb_chunks c ON v.chunk_id = c.id
                        WHERE c.kb_id IN ({placeholders}) AND v.dim = ?
                    """
                    params = [*kb_ids, q_dim]

                for row in con.execute(sql_vec, params).fetchall():
                    cid = int(row[0])
                    sim = recall_index.cosine_similarity(q_arr, recall_index.unpack_vector(row[6]))
                    if sim >= min_cosine:
                        vec_hits.append((sim, cid))
                        if cid not in meta_by_id:
                            meta_by_id[cid] = (str(row[1]), str(row[2]), int(row[3]), str(row[4]), str(row[5]))
    finally:
        con.close()

    vec_hits.sort(key=lambda item: item[0], reverse=True)
    vec_ranks: dict[int, tuple[int, float]] = {
        cid: (rank, sim) for rank, (sim, cid) in enumerate(vec_hits[:30], start=1)
    }

    cand_ids = set(fts_ranks.keys()) | set(vec_ranks.keys())
    if not cand_ids:
        return []

    scored: list[tuple[float, int, str, float]] = []
    use_rrf = bool(vec_ranks)
    for cid in cand_ids:
        rank_fts, bm25_val = fts_ranks.get(cid, (0, 0.0))
        rank_vec, sim = vec_ranks.get(cid, (0, 0.0))
        if use_rrf:
            score = (1.0 / (RRF_K + rank_fts) if rank_fts else 0.0) + (
                1.0 / (RRF_K + rank_vec) if rank_vec else 0.0
            )
            mtype = "hybrid" if (rank_fts and rank_vec) else ("vector" if rank_vec else "fts")
        else:
            score = bm25_val + (1.0 / (10.0 + rank_fts))
            mtype = "fts"
        scored.append((score, cid, mtype, sim))

    scored.sort(key=lambda item: item[0], reverse=True)

    out: list[dict[str, Any]] = []
    per_file_count: dict[tuple[str, str], int] = {}
    for score, cid, mtype, sim in scored:
        kid, rel_path, chunk_idx, heading, content = meta_by_id[cid]
        fkey = (kid, rel_path)
        if per_file_count.get(fkey, 0) >= PER_FILE_MAX_HITS:
            continue
        per_file_count[fkey] = per_file_count.get(fkey, 0) + 1
        item: dict[str, Any] = {
            "kb_id": kid,
            "kb_name": base_by_id[kid]["name"],
            "rel_path": rel_path,
            "heading": heading,
            "chunk_index": chunk_idx,
            "content": content,
            "score": round(score, 4),
            "match_type": mtype,
        }
        if sim > 0.0:
            item["semantic_sim"] = round(sim, 4)
        out.append(item)
        if len(out) >= lim:
            break
    return out


async def search_kb_async(
    query: str,
    *,
    kb_id: str = "",
    scope: str = "",
    limit: int = 5,
    settings=None,
) -> list[dict[str, Any]]:
    """异步混合检索：开启 Embedding 时先编码查询向量，失败自动退回纯 FTS5。"""
    query_vec: list[float] | None = None
    embed_model = ""
    if settings is not None:
        client = embed_mod.embedding_client(settings)
        if client is not None:
            query_vec = await client.embed_one(query)
            embed_model = client.model
    return search_kb(
        query,
        kb_id=kb_id,
        scope=scope,
        limit=limit,
        query_vec=query_vec,
        embed_model=embed_model,
    )


def task_files(scope: str) -> list[dict[str, str]]:
    """只提供当前人格可以选择的已索引文件，不暴露本机目录或文件内容。"""
    if not scope or not DB_PATH.exists():
        return []
    bases = {b["id"]: b["name"] for b in _eligible_bases(scope=scope)}
    con = _open_db()
    try:
        return [{"target": f"{kid}:{path}", "label": f"{bases[kid]} / {path}"}
                for kid, path in con.execute(
                    "SELECT kb_id,rel_path FROM kb_files WHERE chunk_count>0 AND error='' ORDER BY kb_id,rel_path"
                ) if kid in bases]
    finally:
        con.close()


def task_document(target: str, scope: str, *, max_chars: int = 32000) -> str:
    """只按确认过的库 ID 和相对路径精确匹配索引。过长、缺片或不可用时不生成片面结果。"""
    kid, _, path = target.partition(":")
    base = get_base(kid)
    if not scope or not base or not base["enabled"] or not _matches_scope(base, scope):
        raise PermissionError("资料未授权或知识库已停用")
    if not DB_PATH.exists():
        raise ValueError("请先同步知识库")
    con = _open_db()
    try:
        rows = con.execute(
            """SELECT f.chunk_count,c.content FROM kb_files f JOIN kb_chunks c ON c.file_id=f.id
               WHERE f.kb_id=? AND f.rel_path=? AND f.error='' ORDER BY c.chunk_index""", (kid, path)
        )
        parts = []
        used = expected = 0
        for expected, content in rows:
            used += len(content)
            if used > max_chars:
                raise ValueError(f"资料超过 {max_chars} 字，请选择更短的文件后重试")
            parts.append(content)
    finally:
        con.close()
    if not parts or len(parts) != expected or not "".join(parts).strip():
        raise ValueError("所选资料不在索引中或内容不完整，请重新同步或更换文件")
    return "\n\n".join(parts)


def read_kb_chunks(
    kb: str,
    rel_path: str,
    *,
    around_chunk: int = 0,
    scope: str = "",
    max_chars: int = 2500,
) -> dict[str, Any]:
    """白名单安全读取相邻 3 个切片（只查 kb_files/kb_chunks，绝不读任意磁盘路径）。"""
    bases = _eligible_bases(kb, scope)
    if not bases:
        return {"ok": False, "error": f"找不到已启用的知识库：{kb}"}
    base = bases[0]
    kid = base["id"]

    norm_rel = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
    if not norm_rel or ".." in norm_rel.split("/"):
        return {"ok": False, "error": "无效的文件路径"}
    if not DB_PATH.exists():
        return {"ok": False, "error": "知识库尚未建立索引"}

    center = max(0, int(around_chunk or 0))
    start_idx = max(0, center - 1) if center > 0 else 0
    end_idx = start_idx + 2

    con = _open_db()
    try:
        file_row = con.execute(
            "SELECT id, chunk_count FROM kb_files WHERE kb_id = ? AND rel_path = ?",
            (kid, norm_rel),
        ).fetchone()
        if not file_row:
            return {"ok": False, "error": f"文件不在知识库索引中：{norm_rel}"}
        file_id, total_chunks = int(file_row[0]), int(file_row[1])
        rows = con.execute(
            """
            SELECT chunk_index, heading, content
            FROM kb_chunks
            WHERE file_id = ? AND chunk_index BETWEEN ? AND ?
            ORDER BY chunk_index ASC
            """,
            (file_id, start_idx, end_idx),
        ).fetchall()
    finally:
        con.close()

    if not rows:
        return {"ok": False, "error": f"该位置没有切片（总计 {total_chunks} 片）"}

    parts: list[str] = []
    used = 0
    returned_chunks: list[dict[str, Any]] = []
    for cidx, heading, content in rows:
        text = str(content or "")
        remaining = max_chars - used
        if remaining <= 0:
            break
        if len(text) > remaining:
            text = text[:remaining] + "…"
        returned_chunks.append({"chunk_index": int(cidx), "heading": str(heading or ""), "content": text})
        header = f"[chunk #{cidx}" + (f" · {heading}" if heading else "") + "]"
        parts.append(f"{header}\n{text}")
        used += len(text)

    return {
        "ok": True,
        "kb_id": kid,
        "kb_name": base["name"],
        "rel_path": norm_rel,
        "total_chunks": total_chunks,
        "chunks": returned_chunks,
        "text": "\n\n".join(parts),
    }


# ── 管理面板聚合视图 ───────────────────────────────────────────────────────


def public_view() -> dict[str, Any]:
    """返回所有知识库配置、索引统计（文件数/切片数/向量数）与实时同步状态。"""
    bases = load_config()
    stats: dict[str, dict[str, int]] = {}
    if DB_PATH.exists():
        con = _open_db()
        try:
            for row in con.execute(
                "SELECT kb_id, COUNT(*), COALESCE(SUM(chunk_count), 0) FROM kb_files GROUP BY kb_id"
            ).fetchall():
                stats[str(row[0])] = {"file_count": int(row[1]), "chunk_count": int(row[2]), "vec_count": 0}
            for row in con.execute(
                """
                SELECT c.kb_id, COUNT(DISTINCT v.chunk_id)
                FROM kb_vec v
                JOIN kb_chunks c ON c.id = v.chunk_id
                GROUP BY c.kb_id
                """
            ).fetchall():
                entry = stats.setdefault(str(row[0]), {"file_count": 0, "chunk_count": 0, "vec_count": 0})
                entry["vec_count"] = int(row[1])
        finally:
            con.close()

    items: list[dict[str, Any]] = []
    for base in bases:
        st = stats.get(base["id"], {"file_count": 0, "chunk_count": 0, "vec_count": 0})
        sync = sync_status(base["id"])
        items.append(
            {
                **base,
                "file_count": st["file_count"],
                "chunk_count": st["chunk_count"],
                "vec_count": st["vec_count"],
                "sync": sync,
            }
        )
    return {
        "bases": items,
        "config_file": str(CONFIG_FILE),
        "db_file": str(DB_PATH),
    }


__all__ = [
    "CONFIG_FILE",
    "DB_PATH",
    "DEFAULT_EXCLUDE_DIRS",
    "MAX_FILES_PER_KB",
    "chunk_document",
    "chunk_markdown",
    "chunk_plain",
    "chunk_xlsx",
    "embed_pending_chunks",
    "get_base",
    "has_enabled_kb",
    "load_config",
    "public_view",
    "read_kb_chunks",
    "remove_base",
    "save_config",
    "search_kb",
    "search_kb_async",
    "start_sync",
    "sync_all_async",
    "sync_kb",
    "sync_status",
    "toggle_base",
    "upsert_base",
    "validate_kb_path",
]
