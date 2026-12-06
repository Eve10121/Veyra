r"""人设卡片一键导出 / 导入（*.veyra-card.json，零新增依赖）。

隐私铁律（白名单装配）：
- 导出器只读人设文本、可选头像字节（<= 512 KB）与白名单外观字段；
- 物理上绝不读取 data/memory/sessions、archive、imported、profiles、.env、
  secret.json、server.token 或任何本机绝对路径。
- 导入器严格校验 schema、文本长度、图片魔数（仅 PNG/JPEG/WebP，拒绝 SVG），
  支持「新建独立人格（默认）」与「快照后覆盖当前人格」。
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import media
from agent_core import images as img_mod
from services import persona, ui_prefs, versions

SCHEMA = "veyra.persona.card.v1"
MAX_CARD_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_AVATAR_BYTES = 512 * 1024     # 512 KB
MAX_PERSONA_CHARS = 16000

ALLOWED_AVATAR_MIMES = frozenset({"image/png", "image/jpeg", "image/webp"})

# 外观白名单：只导出/导入纯视觉主题字段，绝不碰路径、密钥或热键
APPEARANCE_KEYS = (
    "theme_mode",
    "theme_light",
    "theme_dark",
    "theme_accent",
    "bubble_style",
    "pet_model",
)

_NAME_LINE_RE = re.compile(r"【角色名字】\s*([^\n\r]+)")
_SAFE_FILENAME_RE = re.compile(r"[^a-zA-Z0-9\u4e00-\u9fff_-]+")


def _extract_name(persona_text: str, fallback: str = "veyra-persona") -> str:
    m = _NAME_LINE_RE.search(str(persona_text or ""))
    if m:
        name = m.group(1).strip()[:40]
        if name:
            return name
    return fallback


def _safe_filename(name: str) -> str:
    cleaned = _SAFE_FILENAME_RE.sub("-", str(name or "").strip()).strip("-")[:40]
    return f"veyra-card-{cleaned or 'persona'}.json"


def pick_export_folder(title: str = "选择人设卡片导出文件夹") -> str:
    """在 Windows 上弹出原生文件夹选择框，返回用户选择的目录路径（取消返回空串）。"""
    if os.name != "nt":
        return ""
    safe_title = str(title or "").replace("'", "''")
    script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
        f"$d.Description = '{safe_title}'; "
        "$d.ShowNewFolderButton = $true; "
        "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }"
    )
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-STA", "-Command", script],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        return str(proc.stdout or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def save_card_to_dir(card: dict[str, Any], directory: str | Path, filename: str) -> Path:
    """将人设卡片原子写入用户选定的目录。"""
    target_dir = Path(directory).resolve()
    if not target_dir.is_dir():
        raise ValueError(f"目标文件夹不存在：{target_dir}")
    safe_name = Path(str(filename or "veyra-card.json")).name
    if not safe_name.lower().endswith(".json"):
        safe_name += ".json"
    dest = target_dir / safe_name
    tmp = dest.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, dest)
    return dest


def _save_session_avatar(session_key: str, data: bytes) -> Path:
    media.SESSION_AVATAR_DIR.mkdir(parents=True, exist_ok=True)
    target = media.SESSION_AVATAR_DIR / media.session_avatar_name(session_key)
    tmp = target.with_suffix(".png.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)
    return target


def export_card(
    session_key: str = "",
    *,
    name: str = "",
    author: str = "",
    tagline: str = "",
    tags: list[str] | str | None = None,
    include_avatar: bool = True,
    include_appearance: bool = True,
) -> tuple[dict[str, Any], list[str], str]:
    """按白名单导出人设卡片；返回 (card_dict, warnings, suggested_filename)。"""
    warnings: list[str] = []
    key = str(session_key or "").strip()
    text = persona.text_for(key) if key else persona.load()[0]
    text = str(text or "").strip()
    if not text:
        raise ValueError("当前没有可导出的人设正文")
    if len(text) > MAX_PERSONA_CHARS:
        text = text[:MAX_PERSONA_CHARS]
        warnings.append(f"人设正文超过 {MAX_PERSONA_CHARS} 字，已截断导出")

    card_name = str(name or "").strip()[:60] or _extract_name(text, "未命名人设")
    card_author = str(author or "").strip()[:40]
    card_tagline = str(tagline or "").strip()[:120]
    if isinstance(tags, str):
        tag_list = [t.strip()[:20] for t in re.split(r"[,，\s]+", tags) if t.strip()][:8]
    elif isinstance(tags, list):
        tag_list = [str(t).strip()[:20] for t in tags if str(t).strip()][:8]
    else:
        tag_list = []

    avatar_block = {"mime": "", "data_base64": ""}
    if include_avatar:
        avatar_path = media.avatar_for(key)
        if avatar_path is not None and avatar_path.is_file():
            try:
                raw_img = avatar_path.read_bytes()
            except OSError:
                raw_img = b""
            if raw_img:
                mime = img_mod.sniff_mime(raw_img)
                if len(raw_img) > MAX_AVATAR_BYTES:
                    warnings.append(f"头像超过 512 KB（当前 {len(raw_img) // 1024} KB），已跳过头像以控制卡片体积")
                elif mime in ALLOWED_AVATAR_MIMES:
                    avatar_block = {
                        "mime": mime,
                        "data_base64": base64.b64encode(raw_img).decode("ascii"),
                    }
                else:
                    warnings.append("当前头像格式不受卡片支持（仅支持 PNG/JPEG/WebP），已跳过")

    appearance: dict[str, Any] = {}
    if include_appearance:
        prefs = ui_prefs.load()
        for k in APPEARANCE_KEYS:
            if k in prefs:
                appearance[k] = prefs[k]

    card: dict[str, Any] = {
        "schema": SCHEMA,
        "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "meta": {
            "name": card_name,
            "author": card_author,
            "tagline": card_tagline,
            "tags": tag_list,
        },
        "persona_text": text,
        "avatar": avatar_block,
        "appearance": appearance,
    }

    encoded = json.dumps(card, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_CARD_BYTES:
        # 若仍超 2 MB，剥离头像兜底
        card["avatar"] = {"mime": "", "data_base64": ""}
        warnings.append("卡片总大小超过 2 MB，已自动剥离头像")

    return card, warnings, _safe_filename(card_name)


def parse_card(raw: bytes | str | dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """校验并清洗上传的人设卡片，返回 (sanitized_card, error)。"""
    if isinstance(raw, bytes):
        if len(raw) > MAX_CARD_BYTES:
            return None, f"卡片文件过大（上限 {MAX_CARD_BYTES // (1024 * 1024)} MB）"
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None, "卡片不是合法的 UTF-8 JSON 文件"
    elif isinstance(raw, str):
        if len(raw.encode("utf-8")) > MAX_CARD_BYTES:
            return None, f"卡片内容过大（上限 {MAX_CARD_BYTES // (1024 * 1024)} MB）"
        try:
            data = json.loads(raw)
        except ValueError:
            return None, "卡片不是合法的 JSON"
    elif isinstance(raw, dict):
        encoded_size = len(json.dumps(raw, ensure_ascii=False).encode("utf-8"))
        if encoded_size > MAX_CARD_BYTES:
            return None, f"卡片内容过大（上限 {MAX_CARD_BYTES // (1024 * 1024)} MB）"
        data = raw
    else:
        return None, "不支持的卡片输入格式"

    if not isinstance(data, dict):
        return None, "卡片根节点必须是 JSON 对象"
    if str(data.get("schema") or "").strip() != SCHEMA:
        return None, f"不支持的卡片版本（需要 {SCHEMA}）"

    persona_text = str(data.get("persona_text") or "").strip()
    if not persona_text:
        return None, "卡片缺少人设正文（persona_text）"
    if len(persona_text) > MAX_PERSONA_CHARS:
        return None, f"人设正文过长（{len(persona_text)} 字，上限 {MAX_PERSONA_CHARS} 字）"

    meta_raw = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    tags_raw = meta_raw.get("tags")
    tags = (
        [str(t).strip()[:20] for t in tags_raw if str(t).strip()][:8]
        if isinstance(tags_raw, list)
        else []
    )
    meta = {
        "name": str(meta_raw.get("name") or "").strip()[:60] or _extract_name(persona_text, "导入人设"),
        "author": str(meta_raw.get("author") or "").strip()[:40],
        "tagline": str(meta_raw.get("tagline") or "").strip()[:120],
        "tags": tags,
    }

    # 头像严格魔数校验（拒绝 SVG / HTML / 伪装脚本）
    avatar_raw = data.get("avatar") if isinstance(data.get("avatar"), dict) else {}
    b64 = str(avatar_raw.get("data_base64") or "").strip()
    avatar_bytes = b""
    avatar_mime = ""
    if b64:
        try:
            avatar_bytes = base64.b64decode(b64, validate=True)
        except Exception:  # noqa: BLE001
            return None, "卡片头像 base64 编码损坏"
        if len(avatar_bytes) > MAX_AVATAR_BYTES:
            return None, "卡片头像超过 512 KB 上限"
        sniffed = img_mod.sniff_mime(avatar_bytes)
        if sniffed not in ALLOWED_AVATAR_MIMES:
            return None, "卡片头像格式非法（仅允许 PNG、JPEG 或 WebP，禁止 SVG 等脚本格式）"
        avatar_mime = sniffed

    # 外观字段经 ui_prefs 白名单清洗，非法值静默忽略
    app_raw = data.get("appearance") if isinstance(data.get("appearance"), dict) else {}
    filtered_app: dict[str, Any] = {}
    # 兼容文档里的简写字段（theme / pet_rig）
    if "theme" in app_raw and "theme_light" not in app_raw:
        filtered_app["theme_light"] = app_raw["theme"]
    if "pet_rig" in app_raw and "pet_model" not in app_raw:
        filtered_app["pet_model"] = app_raw["pet_rig"]
    for k in APPEARANCE_KEYS:
        if k in app_raw:
            filtered_app[k] = app_raw[k]
    clean_app, _ignored_errors = ui_prefs.clean(filtered_app)

    parsed = {
        "schema": SCHEMA,
        "exported_at": str(data.get("exported_at") or ""),
        "meta": meta,
        "persona_text": persona_text,
        "avatar": {
            "mime": avatar_mime,
            "data_base64": base64.b64encode(avatar_bytes).decode("ascii") if avatar_bytes else "",
            "bytes": len(avatar_bytes),
        },
        "appearance": clean_app,
    }
    return parsed, ""


def import_card(
    raw_card: bytes | str | dict[str, Any],
    *,
    mode: str = "new",
    target_session_key: str = "",
    apply_appearance: bool = False,
    bridge=None,
) -> tuple[bool, str, dict[str, Any]]:
    """执行导入：mode='new' 新建独立人格（推荐），mode='overwrite' 快照后覆盖当前人格。"""
    parsed, err = parse_card(raw_card)
    if parsed is None:
        return False, err, {}

    import_mode = str(mode or "new").strip().lower()
    if import_mode not in ("new", "overwrite"):
        import_mode = "new"

    meta = parsed["meta"]
    text = parsed["persona_text"]
    avatar_b64 = parsed["avatar"]["data_base64"]
    avatar_bytes = base64.b64decode(avatar_b64) if avatar_b64 else b""

    snapshot_info: dict[str, Any] | None = None
    if import_mode == "new":
        new_key = f"web:card_{int(time.time() * 1000)}"
        if bridge is not None and hasattr(bridge, "sessions"):
            conv = bridge.sessions.get(new_key)
            if conv is not None:
                conv.title = meta["name"]
                conv.save()
        persona.save_session(new_key, text)
        if avatar_bytes:
            _save_session_avatar(new_key, avatar_bytes)
        session_key = new_key
    else:
        session_key = str(target_session_key or "").strip()
        if not session_key and bridge is not None and hasattr(bridge, "active_key"):
            session_key = str(bridge.active_key or "web:main")
        session_key = session_key or "web:main"
        snapshot_info = versions.snapshot("before-card-import")
        persona.save_session(session_key, text)
        if avatar_bytes:
            _save_session_avatar(session_key, avatar_bytes)

    applied_appearance: dict[str, Any] = {}
    if apply_appearance and parsed["appearance"]:
        try:
            ui_prefs.save(parsed["appearance"])
            applied_appearance = dict(parsed["appearance"])
        except ValueError:
            pass

    return True, "", {
        "mode": import_mode,
        "session_key": session_key,
        "name": meta["name"],
        "snapshot": snapshot_info,
        "applied_appearance": applied_appearance,
        "has_avatar": bool(avatar_bytes),
    }


__all__ = [
    "ALLOWED_AVATAR_MIMES",
    "APPEARANCE_KEYS",
    "MAX_AVATAR_BYTES",
    "MAX_CARD_BYTES",
    "MAX_PERSONA_CHARS",
    "SCHEMA",
    "export_card",
    "import_card",
    "parse_card",
    "pick_export_folder",
    "save_card_to_dir",
]
