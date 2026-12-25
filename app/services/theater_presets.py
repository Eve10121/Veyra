r"""剧场酒馆预设（SillyTavern Chat Completion Presets）持久化。

设计原则：
- 与角色卡 / 会话 / 世界书同构：一个预设一个文件 `data/theater/presets/<id>.json`，
  软删除 `deleted = true`，`updated_at` 供 PC ↔ 手机 Last-Write-Wins 同步。
- 无损存盘：导入酒馆预设 JSON 时整份原样留在 `raw`，`prompts` / `prompt_order` 照抄，
  采样参数按酒馆的 `openai_max_tokens` / `openai_max_context` 兜底映射。
- 解析与拼装（marker 展开、深度插入排序）在前端纯 JS 引擎 `preset-engine.js` 里做，
  PC 与离线手机共用同一套逻辑；这里只做存储与结构校验。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from paths import THEATER_DIR

# 测试中可 monkeypatch theater_presets.ROOT 以完全隔离在临时目录
ROOT: Path = THEATER_DIR

_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,80}$")
MAX_PRESET_JSON_BYTES = 10 * 1024 * 1024
MAX_PROMPTS = 500
MAX_PRESETS = 200

_ST_PRESET_MARKERS = ("openai_max_tokens", "openai_max_context", "preset_settings", "chat_completion_source")


def _root() -> Path:
    return Path(ROOT)


def _presets_dir() -> Path:
    return _root() / "presets"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _clean_id(raw: Any) -> str:
    text = str(raw or "").strip()
    if text:
        if not _SAFE_ID_RE.match(text):
            raise ValueError(f"非法的 ID 格式：{text!r}")
        return text
    return f"ps_{uuid.uuid4().hex[:16]}"


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(raw, encoding="utf-8")
    os.replace(tmp, path)


def _read_json_file(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _opt_float(raw: Any, low: float, high: float) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        num = float(raw)
    except (TypeError, ValueError):
        return None
    return max(low, min(high, num))


def _opt_int(raw: Any, low: int, high: int) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        num = int(raw)
    except (TypeError, ValueError):
        return None
    return max(low, min(high, num))


def _clean_prompts(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        out.append(dict(item))
        if len(out) >= MAX_PROMPTS:
            break
    return out


def _clean_prompt_order(raw: Any) -> list[Any]:
    if not isinstance(raw, list):
        return []
    out: list[Any] = []
    for item in raw:
        if isinstance(item, dict):
            entry = dict(item)
            if isinstance(entry.get("order"), list):
                entry["order"] = [dict(x) for x in entry["order"] if isinstance(x, dict)]
            out.append(entry)
        elif isinstance(item, list):
            out.append([dict(x) for x in item if isinstance(x, dict)])
    return out


def _looks_like_st_preset(payload: dict[str, Any]) -> bool:
    if isinstance(payload.get("presets"), dict):
        return True
    if any(key in payload for key in _ST_PRESET_MARKERS):
        return True
    # 酒馆 Chat Completion 预设：顶层直接是提示词列表 + 采样参数，没有我们自己的 id/updated_at
    return isinstance(payload.get("prompts"), list) and "id" not in payload and "updated_at" not in payload


def normalize_preset(payload: dict[str, Any], existing: dict[str, Any] | None = None) -> dict[str, Any]:
    """把「酒馆原始预设」或「本项目预设」整理成统一结构。"""
    if not isinstance(payload, dict):
        raise ValueError("预设数据必须是对象")
    base = existing or {}
    st_raw = _looks_like_st_preset(payload)

    source = payload
    # 酒馆的「预设大全」导出格式：{ presets: { name: {...} } }，取第一份
    if isinstance(payload.get("presets"), dict) and payload["presets"]:
        first_key = sorted(payload["presets"].keys())[0]
        inner = payload["presets"][first_key]
        if isinstance(inner, dict):
            source = inner
            if not payload.get("name") and not inner.get("name"):
                payload = dict(payload)
                payload["name"] = str(first_key)

    name = str(
        payload.get("name") or source.get("name") or base.get("name") or "导入预设"
    ).strip()[:120] or "导入预设"

    prompts_in = source.get("prompts")
    if prompts_in is None and isinstance(source.get("prompt_order"), list):
        prompts_in = []
    if isinstance(prompts_in, list) and prompts_in:
        prompts = _clean_prompts(prompts_in)
    elif "prompts" in source:
        prompts = []
    else:
        prompts = base.get("prompts") if isinstance(base.get("prompts"), list) else []

    order_in = source.get("prompt_order")
    if isinstance(order_in, list) and order_in:
        prompt_order = _clean_prompt_order(order_in)
    elif "prompt_order" in source:
        prompt_order = []
    else:
        prompt_order = base.get("prompt_order") if isinstance(base.get("prompt_order"), list) else []

    max_tokens = None
    for key in ("max_tokens", "openai_max_tokens"):
        if key in source:
            max_tokens = _opt_int(source.get(key), 0, 1_000_000)
            break
    if max_tokens is None and "max_tokens" not in source:
        max_tokens = _opt_int(base.get("max_tokens"), 0, 1_000_000)

    max_context = None
    for key in ("max_context", "openai_max_context"):
        if key in source:
            max_context = _opt_int(source.get(key), 512, 1_000_000)
            break
    if max_context is None and "max_context" not in source:
        max_context = _opt_int(base.get("max_context"), 512, 1_000_000)

    if isinstance(source.get("raw"), dict):
        raw = dict(source["raw"])
    elif st_raw:
        raw = dict(payload)
    else:
        raw = dict(base.get("raw") or {})

    def pick_float(key: str, low: float, high: float) -> float | None:
        if key in source:
            return _opt_float(source.get(key), low, high)
        return _opt_float(base.get(key), low, high)

    def pick_int(key: str, low: int, high: int) -> int | None:
        if key in source:
            return _opt_int(source.get(key), low, high)
        return _opt_int(base.get(key), low, high)

    def pick_stops() -> list[str] | None:
        for key in ("stop_strings", "stop", "custom_stopping_strings"):
            if key in source:
                raw_s = source.get(key)
                if isinstance(raw_s, list):
                    cleaned = [str(s).strip() for s in raw_s if str(s or "").strip()][:16]
                    return cleaned or None
                if isinstance(raw_s, str) and raw_s.strip():
                    cleaned = [s.strip() for s in re.split(r"[\r\n,]+", raw_s) if s.strip()][:16]
                    return cleaned or None
                return None
        base_s = base.get("stop_strings")
        return list(base_s) if isinstance(base_s, list) and base_s else None

    def pick_text(key: str) -> str:
        if key in source and source.get(key) is not None:
            return str(source.get(key))[:20000]
        if key in base and base.get(key) is not None:
            return str(base.get(key))[:20000]
        return ""

    return {
        "name": name,
        "temperature": pick_float("temperature", 0.0, 2.0),
        "top_p": pick_float("top_p", 0.01, 1.0),
        "top_k": pick_int("top_k", 0, 1000),
        "min_p": pick_float("min_p", 0.0, 1.0),
        "repetition_penalty": pick_float("repetition_penalty", 0.0, 4.0),
        "frequency_penalty": pick_float("frequency_penalty", -2.0, 2.0),
        "presence_penalty": pick_float("presence_penalty", -2.0, 2.0),
        "seed": pick_int("seed", -2147483648, 2147483647),
        "stop_strings": pick_stops(),
        "max_tokens": max_tokens,
        "max_context": max_context,
        "impersonation_prompt": pick_text("impersonation_prompt"),
        "assistant_impersonation": pick_text("assistant_impersonation"),
        "prompts": prompts,
        "prompt_order": prompt_order,
        "raw": raw,
    }


# ── 读写 ────────────────────────────────────────────────────────────────────


def list_presets(*, include_deleted: bool = False) -> list[dict[str, Any]]:
    folder = _presets_dir()
    if not folder.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for file in sorted(folder.glob("*.json")):
        obj = _read_json_file(file)
        if not obj or not obj.get("id"):
            continue
        if obj.get("deleted") and not include_deleted:
            continue
        items.append(obj)
    items.sort(key=lambda x: int(x.get("updated_at") or 0), reverse=True)
    return items


def get_preset(preset_id: str) -> dict[str, Any] | None:
    pid = _clean_id(preset_id)
    return _read_json_file(_presets_dir() / f"{pid}.json")


def save_preset(payload: dict[str, Any]) -> dict[str, Any]:
    """新建 / 覆盖保存 / 导入酒馆预设（同一个入口）。"""
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_PRESET_JSON_BYTES:
        raise ValueError("预设体积超过 10 MB 上限")

    pid = _clean_id(payload.get("id") if isinstance(payload, dict) else None)
    path = _presets_dir() / f"{pid}.json"
    existing = _read_json_file(path) or {}
    if not existing and len(list_presets(include_deleted=True)) >= MAX_PRESETS:
        raise ValueError(f"预设数量已达上限（{MAX_PRESETS} 个），先删掉几个再导入")

    fields = normalize_preset(payload, existing)
    record = {
        "id": pid,
        **fields,
        "created_at": int(existing.get("created_at") or (payload.get("created_at") if isinstance(payload, dict) else 0) or _now_ms()),
        "updated_at": _now_ms(),
        "deleted": False,
    }
    _atomic_write_json(path, record)
    return record


def delete_preset(preset_id: str) -> bool:
    pid = _clean_id(preset_id)
    path = _presets_dir() / f"{pid}.json"
    existing = _read_json_file(path)
    if not existing:
        return False
    existing["deleted"] = True
    existing["updated_at"] = _now_ms()
    _atomic_write_json(path, existing)
    return True


# ── 同步（Last-Write-Wins）──────────────────────────────────────────────────


def apply_sync_record(record: dict[str, Any]) -> bool:
    if not isinstance(record, dict):
        return False
    pid = _clean_id(record.get("id"))
    in_ts = int(record.get("updated_at") or _now_ms())
    path = _presets_dir() / f"{pid}.json"
    existing = _read_json_file(path)
    if existing and int(existing.get("updated_at") or 0) > in_ts:
        return False

    fields = normalize_preset(record, existing)
    out = {
        "id": pid,
        **fields,
        "created_at": int(record.get("created_at") or (existing or {}).get("created_at") or in_ts),
        "updated_at": in_ts,
        "deleted": bool(record.get("deleted")),
    }
    _atomic_write_json(path, out)
    return True
