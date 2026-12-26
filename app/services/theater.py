r"""剧场模式（Theater / RP）后端服务：与伙伴主记忆与现实工具彻底隔离。

设计原则：
- 零新增 Python 依赖：直接使用标准库与现有 httpx + agent_core.proxy。
- 彻底隔离：绝不导入 agent_service、memory、session_service、pet_controller、
  proactive_web 或任何工具注册表；请求大模型时绝不传 tools。
- 无损存盘：角色卡按同步外层包装存放在 data/theater/cards/<id>.json，
  原样保留整个 Card V2/V3 data 对象（包括 character_book、alternate_greetings、
  system_prompt、post_history_instructions、extensions 等未知字段）。
- 密钥隔离：剧场独立 API Key 单独存放在 data/theater/secret.json，不随备份导出，
  接口只返回掩码与 has_api_key 标记。
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

import httpx

from agent_core import proxy as net_proxy
from agent_core.config import completions_url
from paths import THEATER_DIR
from services import theater_lorebooks, theater_presets, theater_providers

logger = logging.getLogger("services.theater")

# 测试中可 monkeypatch theater.ROOT 以完全隔离在临时目录
ROOT: Path = THEATER_DIR

_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,80}$")
MAX_AVATAR_URL_CHARS = 10_000_000  # ~7.5 MB base64 Data URL
MAX_BG_URL_CHARS = 10_000_000      # ~7.5 MB base64 Data URL
MAX_CARD_JSON_BYTES = 50 * 1024 * 1024
MAX_SESSION_JSON_BYTES = 50 * 1024 * 1024
MAX_CARD_ASSETS = 64
MAX_CARD_ASSET_URL_CHARS = 6_000_000  # ~4.5 MB base64 Data URL per asset

def _copy_json(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))


DEFAULT_MVU_SETTINGS: dict[str, Any] = {
    "更新方式": "随AI输出",
    "额外模型解析配置": {
        "模型来源": "与插头相同",
        "api地址": "",
        "接口协议": "auto",
        "模型名称": "",
        "启用自动请求": True,
        "请求次数": 3,
    },
}

DEFAULT_CONFIG: dict[str, Any] = {
    "use_companion_api": True,
    "base_url": "",
    "model": "",
    "provider": "",
    "api_protocol": "auto",
    "temperature": 0.9,
    "top_p": 0.95,
    "max_tokens": 2048,
    "user_name": "你",
    "user_persona": "",
    "system_override": "",
    "prefer_character_prompt": True,
    "prefer_character_jailbreak": True,
    "pin_examples": False,
    "proxy_mode": "system",
    "proxy_url": "",
    "regex_scripts": [],
    "active_preset_id": "",
    "personas": [],
    "default_persona_id": "",
    "tavern_scripts": [],
    "tavern_scripts_enabled": True,
    "preset_scripts_enabled": True,
    "ejs_enabled": True,
    "mvu_settings": DEFAULT_MVU_SETTINGS,
    # 世界书高级规则（默认保留 Veyra 旧单书预算行为；全局预算仅显式开启时生效）
    "world_info_use_global_budget": False,
    "world_info_budget": 25,
    "world_info_budget_cap": 0,
    "world_info_min_activations": 0,
    "world_info_min_activations_depth_max": 0,
    "world_info_max_recursion_steps": 0,
    "world_info_recursive": True,
    "world_info_case_sensitive": False,
    "world_info_match_whole_words": False,
    "world_info_use_group_scoring": False,
    "world_info_include_names": True,
    "world_info_character_strategy": 1,
    "world_info_overflow_alert": False,
}

_ACTIVE_LOCK = threading.Lock()
_ACTIVE_ABORTS: dict[str, threading.Event] = {}


def _root() -> Path:
    return Path(ROOT)


def _cards_dir() -> Path:
    return _root() / "cards"


def _sessions_dir() -> Path:
    return _root() / "sessions"


def _config_file() -> Path:
    return _root() / "config.json"


def _secret_file() -> Path:
    return _root() / "secret.json"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _clean_id(raw: Any, prefix: str) -> str:
    text = str(raw or "").strip()
    if text:
        if not _SAFE_ID_RE.match(text):
            raise ValueError(f"非法的 ID 格式：{text!r}")
        return text
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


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


def _mask_secret(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) <= 8:
        return "****"
    return f"{text[:4]}…{text[-4:]}"


def _clean_data_url(raw: Any, max_chars: int) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    if len(text) > max_chars:
        raise ValueError("图片体积超出限制，请压缩后再试")
    # 仅允许安全位图 Data URL，拒绝 svg/javascript 等脚本协议
    lower = text[:40].lower()
    if not (
        lower.startswith("data:image/png;base64,")
        or lower.startswith("data:image/jpeg;base64,")
        or lower.startswith("data:image/webp;base64,")
        or lower.startswith("data:image/gif;base64,")
    ):
        raise ValueError("仅支持 PNG / JPEG / WebP / GIF 格式图片")
    return text


def _clean_card_assets(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    if len(raw) > MAX_CARD_ASSETS:
        raise ValueError(f"角色卡资源数量超过上限（最多 {MAX_CARD_ASSETS} 个）")
    cleaned: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        data_url = _clean_data_url(item.get("data_url"), MAX_CARD_ASSET_URL_CHARS)
        if not data_url:
            continue
        cleaned.append(
            {
                "key": str(item.get("key") or "")[:120],
                "type": str(item.get("type") or "misc")[:40],
                "name": str(item.get("name") or "asset")[:80],
                "original_name": str(item.get("original_name") or item.get("name") or "asset")[:80],
                "mime": str(item.get("mime") or "")[:40],
                "bytes": max(0, int(item.get("bytes") or 0)),
                "uri": str(item.get("uri") or "")[:240],
                "zip_path": str(item.get("zip_path") or "")[:240],
                "data_url": data_url,
            }
        )
    return cleaned


# ── 角色卡（Card V2 / V3 无损存盘）───────────────────────────────────────────


def list_cards(*, include_deleted: bool = False) -> list[dict[str, Any]]:
    folder = _cards_dir()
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


def get_card(card_id: str) -> dict[str, Any] | None:
    cid = _clean_id(card_id, "card")
    return _read_json_file(_cards_dir() / f"{cid}.json")


def save_card(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("角色卡数据必须是对象")
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_CARD_JSON_BYTES:
        raise ValueError("角色卡体积超过 50 MB 上限")

    cid = _clean_id(payload.get("id"), "card")
    existing = _read_json_file(_cards_dir() / f"{cid}.json") or {}

    raw_data = payload.get("data")
    if not isinstance(raw_data, dict):
        raise ValueError("角色卡缺少 data 字段")
    # 无损保留所有 Card V2 / V3 字段
    data_copy = dict(raw_data)
    name = str(data_copy.get("name") or "").strip()
    if not name:
        raise ValueError("角色名不能为空")
    data_copy["name"] = name[:120]

    spec = str(payload.get("spec") or existing.get("spec") or "chara_card_v2").strip()
    if spec not in {"chara_card_v2", "chara_card_v3"}:
        spec = "chara_card_v2"
    spec_version = str(
        payload.get("spec_version")
        or existing.get("spec_version")
        or ("3.0" if spec == "chara_card_v3" else "2.0")
    ).strip()

    if "avatar_data_url" in payload:
        avatar_url = _clean_data_url(payload.get("avatar_data_url"), MAX_AVATAR_URL_CHARS)
    else:
        avatar_url = str(existing.get("avatar_data_url") or "")

    if "card_assets" in payload:
        card_assets = _clean_card_assets(payload.get("card_assets"))
    else:
        card_assets = existing.get("card_assets") if isinstance(existing.get("card_assets"), list) else []

    asset_report = payload.get("asset_report") if isinstance(payload.get("asset_report"), dict) else existing.get("asset_report")
    import_meta = payload.get("import_meta") if isinstance(payload.get("import_meta"), dict) else existing.get("import_meta")

    now = _now_ms()
    record: dict[str, Any] = {
        "id": cid,
        "spec": spec,
        "spec_version": spec_version,
        "data": data_copy,
        "avatar_data_url": avatar_url,
        "created_at": int(existing.get("created_at") or payload.get("created_at") or now),
        "updated_at": now,
        "deleted": False,
    }
    if card_assets:
        record["card_assets"] = card_assets
    if isinstance(asset_report, dict):
        record["asset_report"] = asset_report
    if isinstance(import_meta, dict):
        record["import_meta"] = import_meta
    _atomic_write_json(_cards_dir() / f"{cid}.json", record)
    return record


def delete_card(card_id: str) -> bool:
    cid = _clean_id(card_id, "card")
    path = _cards_dir() / f"{cid}.json"
    existing = _read_json_file(path)
    if not existing:
        return False
    existing["deleted"] = True
    existing["updated_at"] = _now_ms()
    _atomic_write_json(path, existing)
    return True


# ── 剧场独立会话 ─────────────────────────────────────────────────────────────


def list_sessions(*, card_id: str = "", include_deleted: bool = False) -> list[dict[str, Any]]:
    folder = _sessions_dir()
    if not folder.is_dir():
        return []
    filter_cid = str(card_id or "").strip()
    summaries: list[dict[str, Any]] = []
    for file in sorted(folder.glob("*.json")):
        obj = _read_json_file(file)
        if not obj or not obj.get("id"):
            continue
        if obj.get("deleted") and not include_deleted:
            continue
        if filter_cid and str(obj.get("card_id") or "") != filter_cid:
            continue
        msgs = obj.get("messages") if isinstance(obj.get("messages"), list) else []
        last_preview = ""
        if msgs:
            last = msgs[-1]
            if isinstance(last, dict):
                swipes = last.get("swipes")
                if isinstance(swipes, list) and swipes:
                    idx = int(last.get("swipe_id") or 0)
                    idx = max(0, min(len(swipes) - 1, idx))
                    last_preview = str(swipes[idx] or "")
                else:
                    last_preview = str(last.get("content") or "")
        summaries.append({
            "id": obj["id"],
            "card_id": str(obj.get("card_id") or ""),
            "title": str(obj.get("title") or "未命名剧场"),
            "message_count": len(msgs),
            "preview": last_preview.replace("\n", " ").strip()[:80],
            "created_at": int(obj.get("created_at") or 0),
            "updated_at": int(obj.get("updated_at") or 0),
            "deleted": bool(obj.get("deleted")),
        })
    summaries.sort(key=lambda x: int(x.get("updated_at") or 0), reverse=True)
    return summaries


def get_session(session_id: str) -> dict[str, Any] | None:
    sid = _clean_id(session_id, "sess")
    return _read_json_file(_sessions_dir() / f"{sid}.json")


def _clean_messages(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    cleaned: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        if role not in {"user", "assistant", "system"}:
            continue
        content = str(item.get("content") or "")
        msg: dict[str, Any] = {
            "id": str(item.get("id") or f"m_{uuid.uuid4().hex[:10]}")[:64],
            "role": role,
            "content": content,
            "created_at": int(item.get("created_at") or _now_ms()),
        }
        swipes = item.get("swipes")
        if isinstance(swipes, list) and swipes:
            msg["swipes"] = [str(s or "") for s in swipes]
            idx = int(item.get("swipe_id") or 0)
            msg["swipe_id"] = max(0, min(len(msg["swipes"]) - 1, idx))
            msg["content"] = msg["swipes"][msg["swipe_id"]]
        if item.get("is_greeting"):
            msg["is_greeting"] = True
        if isinstance(item.get("extra"), dict):
            msg["extra"] = dict(item["extra"])
        if isinstance(item.get("variables"), dict):
            msg["variables"] = dict(item["variables"])
        if item.get("send_date"):
            msg["send_date"] = str(item["send_date"])[:80]
        if item.get("name"):
            msg["name"] = str(item["name"])[:120]
        # 思考模型的思考过程（reasoning_content）单独存，展示层折叠用
        if item.get("reasoning"):
            msg["reasoning"] = str(item["reasoning"])[:200000]
        cleaned.append(msg)
    return cleaned


def save_session(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("会话数据必须是对象")
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_SESSION_JSON_BYTES:
        raise ValueError("会话体积超过 50 MB 上限")

    sid = _clean_id(payload.get("id"), "sess")
    existing = _read_json_file(_sessions_dir() / f"{sid}.json") or {}
    card_id = _clean_id(payload.get("card_id") or existing.get("card_id"), "card")
    title = str(payload.get("title") or existing.get("title") or "新剧场").strip()[:120]
    messages = _clean_messages(
        payload["messages"] if "messages" in payload else existing.get("messages")
    )
    if "bg_data_url" in payload:
        bg_url = _clean_data_url(payload.get("bg_data_url"), MAX_BG_URL_CHARS)
    else:
        bg_url = str(existing.get("bg_data_url") or "")

    if "chat_metadata" in payload and isinstance(payload.get("chat_metadata"), dict):
        chat_meta = dict(payload["chat_metadata"])
    elif "chatMetadata" in payload and isinstance(payload.get("chatMetadata"), dict):
        chat_meta = dict(payload["chatMetadata"])
    else:
        chat_meta = dict(existing.get("chat_metadata") or {})

    now = _now_ms()
    record: dict[str, Any] = {
        "id": sid,
        "card_id": card_id,
        "title": title,
        "messages": messages,
        "bg_data_url": bg_url,
        "chat_metadata": chat_meta,
        # 当前会话显式选择的玩家马甲（空 = 按绑定/默认规则自动挑）
        "persona_id": str(
            payload.get("persona_id")
            if "persona_id" in payload
            else (existing.get("persona_id") or "")
        ).strip()[:80],
        "created_at": int(existing.get("created_at") or payload.get("created_at") or now),
        "updated_at": now,
        "deleted": False,
    }
    _atomic_write_json(_sessions_dir() / f"{sid}.json", record)
    return record


def delete_session(session_id: str) -> bool:
    sid = _clean_id(session_id, "sess")
    path = _sessions_dir() / f"{sid}.json"
    existing = _read_json_file(path)
    if not existing:
        return False
    existing["deleted"] = True
    existing["updated_at"] = _now_ms()
    _atomic_write_json(path, existing)
    return True


# ── 剧场独立配置与密钥 ───────────────────────────────────────────────────────


def _normalize_mvu_settings(raw: Any = None, base: Any = None) -> dict[str, Any]:
    def apply_layer(target: dict[str, Any], layer: Any) -> None:
        if not isinstance(layer, dict):
            return
        if layer.get("更新方式") in ("随AI输出", "额外模型解析"):
            target["更新方式"] = str(layer.get("更新方式"))
        extra = layer.get("额外模型解析配置")
        if not isinstance(extra, dict):
            return
        out = target["额外模型解析配置"]
        if extra.get("模型来源") in ("与插头相同", "自定义"):
            out["模型来源"] = str(extra.get("模型来源"))
        if "api地址" in extra or "base_url" in extra:
            raw_url = extra.get("api地址") if "api地址" in extra else extra.get("base_url")
            out["api地址"] = str(raw_url or "").strip()[:300]
        if "接口协议" in extra or "api_protocol" in extra:
            raw_proto = extra.get("接口协议") if "接口协议" in extra else extra.get("api_protocol")
            out["接口协议"] = theater_providers.normalize_protocol(raw_proto)
        if "模型名称" in extra:
            out["模型名称"] = str(extra.get("模型名称") or "").strip()[:120]
        if isinstance(extra.get("启用自动请求"), bool):
            out["启用自动请求"] = bool(extra.get("启用自动请求"))
        if "请求次数" in extra:
            try:
                cnt = int(extra.get("请求次数"))
            except (TypeError, ValueError):
                cnt = 3
            out["请求次数"] = max(1, min(10, cnt))

    normalized = _copy_json(DEFAULT_MVU_SETTINGS)
    apply_layer(normalized, base)
    apply_layer(normalized, raw)
    return normalized


def _load_raw_config() -> dict[str, Any]:
    saved = _read_json_file(_config_file()) or {}
    merged = _copy_json(DEFAULT_CONFIG)
    for key, default_val in DEFAULT_CONFIG.items():
        if key in saved and saved[key] is not None:
            merged[key] = _copy_json(saved[key])
    merged["mvu_settings"] = _normalize_mvu_settings(merged.get("mvu_settings"), DEFAULT_MVU_SETTINGS)
    return merged


def _load_secret() -> dict[str, str]:
    saved = _read_json_file(_secret_file()) or {}
    return {
        "api_key": str(saved.get("api_key") or "").strip(),
        "mvu_api_key": str(saved.get("mvu_api_key") or "").strip(),
    }


def get_config() -> dict[str, Any]:
    cfg = _load_raw_config()
    sec = _load_secret()
    api_key = sec.get("api_key", "")
    return {
        **cfg,
        "has_api_key": bool(api_key),
        "api_key_masked": _mask_secret(api_key),
        "has_mvu_api_key": bool(sec.get("mvu_api_key", "")),
        "mvu_api_key_masked": _mask_secret(sec.get("mvu_api_key", "")),
    }


def save_config(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("配置必须是对象")
    cfg = _load_raw_config()
    if "use_companion_api" in payload:
        cfg["use_companion_api"] = bool(payload["use_companion_api"])
    if "base_url" in payload:
        cfg["base_url"] = str(payload["base_url"] or "").strip()[:300]
    if "model" in payload:
        cfg["model"] = str(payload["model"] or "").strip()[:120]
    if "temperature" in payload:
        try:
            cfg["temperature"] = max(0.0, min(2.0, float(payload["temperature"])))
        except (TypeError, ValueError) as exc:
            raise ValueError("temperature 必须是 0 到 2 之间的数字") from exc
    if "top_p" in payload:
        try:
            cfg["top_p"] = max(0.01, min(1.0, float(payload["top_p"])))
        except (TypeError, ValueError) as exc:
            raise ValueError("top_p 必须是 0.01 到 1 之间的数字") from exc
    if "max_tokens" in payload:
        raw_mt = payload.get("max_tokens")
        if raw_mt is None or raw_mt == "":
            cfg["max_tokens"] = 0
        else:
            try:
                mt_val = int(raw_mt)
            except (TypeError, ValueError) as exc:
                raise ValueError("max_tokens 必须是 0（不限）或正整数") from exc
            cfg["max_tokens"] = 0 if mt_val <= 0 else min(1_000_000, mt_val)
    if "provider" in payload:
        prov = str(payload.get("provider") or "").strip().lower()
        cfg["provider"] = prov if prov in ("", "openai", "deepseek", "gemini", "claude", "custom") else ""
    if "api_protocol" in payload:
        raw_proto = str(payload.get("api_protocol") or "").strip().lower()
        if raw_proto not in theater_providers.ALLOWED_PROTOCOLS:
            raise ValueError("api_protocol 仅支持 auto / openai / anthropic / gemini")
        cfg["api_protocol"] = raw_proto
    for fkey, low, high in (
        ("min_p", 0.0, 1.0),
        ("repetition_penalty", 0.0, 4.0),
        ("presence_penalty", -2.0, 2.0),
        ("frequency_penalty", -2.0, 2.0),
    ):
        if fkey in payload:
            raw_v = payload.get(fkey)
            if raw_v is None or raw_v == "":
                cfg.pop(fkey, None)
            else:
                try:
                    cfg[fkey] = max(low, min(high, float(raw_v)))
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"{fkey} 必须是 {low} 到 {high} 之间的数字") from exc
    for ikey, low, high in (("top_k", 0, 1000), ("seed", -2147483648, 2147483647)):
        if ikey in payload:
            raw_v = payload.get(ikey)
            if raw_v is None or raw_v == "":
                cfg.pop(ikey, None)
            else:
                try:
                    cfg[ikey] = max(low, min(high, int(raw_v)))
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"{ikey} 必须是整数") from exc
    if "stop_strings" in payload:
        raw_stops = payload.get("stop_strings")
        if raw_stops is None or raw_stops == "" or raw_stops == []:
            cfg.pop("stop_strings", None)
        elif isinstance(raw_stops, list):
            cleaned = [str(s).strip() for s in raw_stops if str(s or "").strip()][:16]
            if cleaned:
                cfg["stop_strings"] = cleaned
            else:
                cfg.pop("stop_strings", None)
        elif isinstance(raw_stops, str):
            cleaned = [s.strip() for s in re.split(r"[\r\n,]+", raw_stops) if s.strip()][:16]
            if cleaned:
                cfg["stop_strings"] = cleaned
            else:
                cfg.pop("stop_strings", None)
    if "user_name" in payload:
        cfg["user_name"] = str(payload["user_name"] or "").strip()[:60] or "你"
    if "user_persona" in payload:
        cfg["user_persona"] = str(payload["user_persona"] or "").strip()[:4000]
    for key in ("prefer_character_prompt", "prefer_character_jailbreak", "pin_examples"):
        if key in payload:
            cfg[key] = bool(payload[key])
    if "system_override" in payload:
        cfg["system_override"] = str(payload["system_override"] or "").strip()[:8000]
    if "proxy_mode" in payload:
        cfg["proxy_mode"] = net_proxy.normalize_mode(str(payload["proxy_mode"] or ""))
    if "proxy_url" in payload:
        clean_proxy, err = net_proxy.validate_proxy_url(str(payload["proxy_url"] or ""))
        if err:
            raise ValueError(err)
        cfg["proxy_url"] = clean_proxy
    if "regex_scripts" in payload:
        raw_scripts = payload.get("regex_scripts")
        if not isinstance(raw_scripts, list):
            raise ValueError("regex_scripts 必须是数组")
        # 原样保留 SillyTavern 正则规则字段，仅过滤非 dict 项
        cfg["regex_scripts"] = [dict(item) for item in raw_scripts if isinstance(item, dict)][:200]
    if "active_preset_id" in payload:
        # 空字符串表示「默认无预设」
        cfg["active_preset_id"] = str(payload.get("active_preset_id") or "").strip()[:80]
    if "personas" in payload:
        raw_list = payload.get("personas")
        if not isinstance(raw_list, list):
            raise ValueError("personas 必须是数组")
        personas: list[dict[str, Any]] = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()[:60]
            if not name:
                continue
            bound = item.get("bound_card_ids")
            personas.append({
                "id": str(item.get("id") or f"persona_{uuid.uuid4().hex[:10]}").strip()[:80],
                "name": name,
                "description": str(item.get("description") or "")[:4000],
                "avatar": str(item.get("avatar") or "")[:200000],
                "bound_card_ids": [str(x)[:80] for x in bound][:200] if isinstance(bound, list) else [],
                "updated_at": int(item.get("updated_at") or _now_ms()),
                "deleted": bool(item.get("deleted")),
            })
            if len(personas) >= 100:
                break
        cfg["personas"] = personas
    if "default_persona_id" in payload:
        cfg["default_persona_id"] = str(payload.get("default_persona_id") or "").strip()[:80]
    if "tavern_scripts_enabled" in payload:
        cfg["tavern_scripts_enabled"] = bool(payload.get("tavern_scripts_enabled"))
    if "preset_scripts_enabled" in payload:
        cfg["preset_scripts_enabled"] = bool(payload.get("preset_scripts_enabled"))
    if "ejs_enabled" in payload:
        cfg["ejs_enabled"] = bool(payload.get("ejs_enabled"))
    if "mvu_settings" in payload:
        if not isinstance(payload.get("mvu_settings"), dict):
            raise ValueError("mvu_settings 必须是对象")
        cfg["mvu_settings"] = _normalize_mvu_settings(payload["mvu_settings"], cfg.get("mvu_settings"))
    for bkey in (
        "world_info_use_global_budget",
        "world_info_recursive",
        "world_info_case_sensitive",
        "world_info_match_whole_words",
        "world_info_use_group_scoring",
        "world_info_include_names",
        "world_info_overflow_alert",
    ):
        if bkey in payload:
            cfg[bkey] = bool(payload.get(bkey))
    for ikey, low, high in (
        ("world_info_budget", 0, 100),
        ("world_info_budget_cap", 0, 2_000_000),
        ("world_info_min_activations", 0, 100_000),
        ("world_info_min_activations_depth_max", 0, 100_000),
        ("world_info_max_recursion_steps", 0, 10_000),
        ("world_info_character_strategy", 0, 2),
    ):
        if ikey not in payload:
            continue
        raw = payload.get(ikey)
        if raw is None or raw == "":
            cfg[ikey] = DEFAULT_CONFIG[ikey]
            continue
        try:
            cfg[ikey] = max(low, min(high, int(raw)))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{ikey} 必须是整数") from exc
    if "tavern_scripts" in payload:
        raw_ts = payload.get("tavern_scripts")
        if not isinstance(raw_ts, list):
            raise ValueError("tavern_scripts 必须是数组")
        cleaned_ts: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_ts):
            if not isinstance(item, dict):
                continue
            sid = str(item.get("id") or f"th_global_{uuid.uuid4().hex[:10]}").strip()[:120]
            name = str(item.get("name") or f"脚本 {idx + 1}").strip()[:120] or f"脚本 {idx + 1}"
            content = str(item.get("content") or "")
            if len(content) > 2_000_000:
                content = content[:2_000_000]
            cleaned_ts.append({
                "type": "script",
                "id": sid,
                "name": name,
                "content": content,
                "enabled": item.get("enabled", True) is not False,
                "info": str(item.get("info") or "")[:20000],
                "button": item.get("button") if isinstance(item.get("button"), dict) else None,
                "data": item.get("data") if isinstance(item.get("data"), dict) else {},
            })
            if len(cleaned_ts) >= 200:
                break
        cfg["tavern_scripts"] = cleaned_ts

    _atomic_write_json(_config_file(), cfg)

    if "api_key" in payload or "mvu_api_key" in payload:
        sec = _load_secret()
        for payload_key, secret_key in (("api_key", "api_key"), ("mvu_api_key", "mvu_api_key")):
            if payload_key not in payload:
                continue
            raw_key = str(payload.get(payload_key) or "").strip()
            # 传 "__CLEAR__" 时清空，传空字符串时保留原密钥
            if raw_key == "__CLEAR__":
                sec[secret_key] = ""
            elif raw_key:
                sec[secret_key] = raw_key
        _atomic_write_json(_secret_file(), sec)

    return get_config()


# ── 独立 OpenAI 兼容流式推理（零工具、零主记忆）──────────────────────────────


def resolve_endpoint(bridge: Any = None) -> dict[str, Any]:
    """解析剧场实际使用的 LLM 接口，优先剧场独立配置，未配置时可复用伙伴接口。"""
    cfg = _load_raw_config()
    sec = _load_secret()

    base_url = str(cfg.get("base_url") or "").strip()
    api_key = str(sec.get("api_key") or "").strip()
    model = str(cfg.get("model") or "").strip()
    proxy_mode = str(cfg.get("proxy_mode") or "system").strip()
    proxy_url = str(cfg.get("proxy_url") or "").strip()

    api_protocol = theater_providers.normalize_protocol(cfg.get("api_protocol"))
    provider = str(cfg.get("provider") or "").strip().lower()
    explicit_native = api_protocol in ("anthropic", "gemini")
    use_companion = bool(cfg.get("use_companion_api", True))
    if (use_companion or (not api_key and not base_url)) and not explicit_native:
        comp_settings = None
        if bridge is not None:
            agent_svc = getattr(bridge, "agent_service", None)
            comp_settings = getattr(agent_svc, "settings", None) if agent_svc else None
        if comp_settings is not None:
            if not base_url or use_companion:
                base_url = str(getattr(comp_settings, "base_url", "") or base_url).strip()
            if not api_key or use_companion:
                api_key = str(getattr(comp_settings, "api_key", "") or api_key).strip()
            if not model:
                model = str(getattr(comp_settings, "model", "") or "").strip()
            if use_companion:
                proxy_mode = str(getattr(comp_settings, "proxy_mode", proxy_mode) or proxy_mode)
                proxy_url = str(getattr(comp_settings, "proxy_url", proxy_url) or proxy_url)

    out_ep: dict[str, Any] = {
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "provider": provider,
        "api_protocol": api_protocol,
        "protocol": theater_providers.resolve_protocol(base_url, provider, api_protocol),
        "temperature": float(cfg.get("temperature", 0.9)),
        "top_p": float(cfg.get("top_p", 0.95)),
        "max_tokens": int(cfg.get("max_tokens", 2048)),
        "proxy_mode": proxy_mode,
        "proxy_url": proxy_url,
    }
    for extra_k in ("min_p", "top_k", "repetition_penalty", "presence_penalty", "frequency_penalty", "seed", "stop_strings"):
        if extra_k in cfg and cfg[extra_k] is not None and cfg[extra_k] != "":
            out_ep[extra_k] = cfg[extra_k]
    return out_ep


def abort_request(request_id: str) -> bool:
    rid = str(request_id or "").strip()
    if not rid:
        return False
    with _ACTIVE_LOCK:
        ev = _ACTIVE_ABORTS.get(rid)
    if ev is None:
        return False
    ev.set()
    return True


_THINK_BLOCK_RE = re.compile(
    r"<(think|thinking|reasoning)\b[^>]*>[\s\S]*?</\1\s*>",
    re.IGNORECASE,
)
_THINK_OPEN_TAIL_RE = re.compile(
    r"<(think|thinking|reasoning)\b[^>]*>[\s\S]*$",
    re.IGNORECASE,
)


def strip_think_blocks(text: Any) -> str:
    """剥掉模型写在正文里的思考块（发给下一轮 LLM 用，落盘/展示保原文）。"""
    value = str(text or "")
    if not value:
        return ""
    cleaned = _THINK_BLOCK_RE.sub("", value)
    # 未闭合的思考块（断流/截断）整段去掉
    cleaned = _THINK_OPEN_TAIL_RE.sub("", cleaned)
    return cleaned.strip() if cleaned != value else value


def _sanitize_messages_for_llm(
    raw_messages: Any,
    *,
    preserve_preset_tools: bool = False,
) -> list[dict[str, Any]]:
    if not isinstance(raw_messages, list):
        raise ValueError("messages 必须是数组")
    allowed_roles = {"system", "user", "assistant", "tool"} if preserve_preset_tools else {"system", "user", "assistant"}
    out: list[dict[str, Any]] = []
    for item in raw_messages:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        if role not in allowed_roles:
            continue
        has_tool_calls = preserve_preset_tools and isinstance(item.get("tool_calls"), list) and len(item["tool_calls"]) > 0
        has_thought_sig = preserve_preset_tools and bool(item.get("thoughtSignature"))
        raw_content = item.get("content")
        content = "" if raw_content is None else str(raw_content)
        # 只给普通 assistant 剥思考块：system/user 里的 <think> 或带 thoughtSignature 的预设注入消息保持原样
        if role == "assistant" and not has_thought_sig and not has_tool_calls:
            content = strip_think_blocks(content)
        if not content and role == "system" and not has_tool_calls:
            continue
        msg: dict[str, Any] = {"role": role}
        if content or not has_tool_calls:
            msg["content"] = content
        name = item.get("name")
        if isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9_]{1,64}", name):
            msg["name"] = name
        if preserve_preset_tools:
            if has_tool_calls:
                msg["tool_calls"] = item["tool_calls"]
            if item.get("tool_call_id"):
                msg["tool_call_id"] = str(item["tool_call_id"])
            if item.get("name"):
                msg["name"] = str(item["name"])
            if item.get("thoughtSignature"):
                msg["thoughtSignature"] = str(item["thoughtSignature"])
        out.append(msg)
    if not out:
        raise ValueError("消息列表不能为空")
    return out


_PROVIDER_WHITELISTS: dict[str, set[str] | None] = {
    "openai": {"temperature", "top_p", "max_tokens", "presence_penalty", "frequency_penalty", "seed", "stop"},
    "deepseek": {"temperature", "top_p", "max_tokens", "presence_penalty", "frequency_penalty", "stop"},
    "gemini": {"temperature", "top_p", "max_tokens", "stop"},
    "claude": {"temperature", "top_p", "top_k", "max_tokens", "stop_sequences"},
    "custom": None,
}
_DEEPSEEK_REASONER_BLOCKED = {"temperature", "top_p", "presence_penalty", "frequency_penalty", "top_k", "min_p", "repetition_penalty"}


def detect_provider(base_url: str = "", model: str = "", explicit_provider: str = "") -> str:
    exp = str(explicit_provider or "").strip().lower()
    if exp in _PROVIDER_WHITELISTS:
        return exp
    url = str(base_url or "").strip().lower()
    mdl = str(model or "").strip().lower()
    if "anthropic" in url or "claude" in mdl:
        return "claude"
    if "deepseek" in url or "deepseek" in mdl:
        return "deepseek"
    if "generativelanguage.googleapis.com" in url or "gemini" in mdl:
        return "gemini"
    if re.match(r"^https?://api\.openai\.com(/|$)", url):
        return "openai"
    return "custom"


def _apply_sampling_extras(body: dict[str, Any], sampling: Any, *, base_url: str = "", model: str = "", provider: str = "") -> list[str]:
    """把预设里的可选采样参数并进请求体，并按渠道白名单裁剪不兼容键。返回被过滤的键列表。"""
    if isinstance(sampling, dict):
        for key in ("top_k", "seed"):
            raw = sampling.get(key)
            if raw is None or raw == "":
                continue
            try:
                body[key] = int(raw)
            except (TypeError, ValueError):
                continue
        for key in ("min_p", "repetition_penalty", "frequency_penalty", "presence_penalty"):
            raw = sampling.get(key)
            if raw is None or raw == "":
                continue
            try:
                body[key] = float(raw)
            except (TypeError, ValueError):
                continue
        stops = sampling.get("stop") if sampling.get("stop") is not None else sampling.get("stop_strings")
        if isinstance(stops, list):
            clean_stops = [str(s).strip() for s in stops if str(s or "").strip()][:16]
            if clean_stops:
                body["stop"] = clean_stops
        elif isinstance(stops, str) and stops.strip():
            clean_stops = [s.strip() for s in re.split(r"[\r\n,]+", stops) if s.strip()][:16]
            if clean_stops:
                body["stop"] = clean_stops

    prov = detect_provider(base_url, model or str(body.get("model") or ""), provider)
    mdl_lower = str(model or body.get("model") or "").strip().lower()
    is_ds_reasoner = prov == "deepseek" and ("deepseek-reasoner" in mdl_lower or "reasoner" in mdl_lower)
    allow = _PROVIDER_WHITELISTS.get(prov)
    if prov == "claude" and "stop" in body:
        body["stop_sequences"] = body.pop("stop")
    filtered: list[str] = []
    sampling_keys = ("temperature", "top_p", "top_k", "min_p", "repetition_penalty", "frequency_penalty", "presence_penalty", "seed", "max_tokens", "stop", "stop_sequences")
    for k in sampling_keys:
        if k not in body:
            continue
        if is_ds_reasoner and k in _DEEPSEEK_REASONER_BLOCKED:
            body.pop(k, None)
            filtered.append(k)
        elif allow is not None and k not in allow:
            body.pop(k, None)
            filtered.append(k)
    return filtered


def stream_completion(
    messages: list[dict[str, str]],
    sampling: dict[str, Any] | None = None,
    *,
    request_id: str = "",
    bridge: Any = None,
    client_factory: Any = None,
) -> Iterator[tuple[str, dict[str, Any]]]:
    """流式调用 OpenAI 兼容 /chat/completions，绝不注入 tools 或伙伴记忆。"""
    samp = sampling if isinstance(sampling, dict) else {}
    preset_tools = samp.get("tools") if isinstance(samp.get("tools"), list) and samp.get("tools") else None
    clean_msgs = _sanitize_messages_for_llm(messages, preserve_preset_tools=bool(preset_tools))
    ep = resolve_endpoint(bridge=bridge)
    if not ep["base_url"] or not ep["model"]:
        yield ("error", {"error": "请先在「剧场设置」或伙伴「设置 → 模型连接」中配置模型与 API 地址"})
        return

    temperature = float(samp.get("temperature", ep["temperature"]))
    top_p = float(samp.get("top_p", ep["top_p"]))
    raw_mt = samp.get("max_tokens", ep["max_tokens"])
    try:
        max_tokens = int(raw_mt) if raw_mt not in (None, "") else 0
    except (TypeError, ValueError):
        max_tokens = 0
    model = str(samp.get("model") or ep["model"]).strip()

    merged_samp = dict(samp)
    for extra_k in ("min_p", "top_k", "repetition_penalty", "presence_penalty", "frequency_penalty", "seed", "stop_strings"):
        if extra_k not in merged_samp and extra_k in ep:
            merged_samp[extra_k] = ep[extra_k]
    protocol = str(ep.get("protocol") or "openai")
    if protocol == "openai":
        url = completions_url(ep["base_url"])
        headers = {"Content-Type": "application/json"}
        if ep["api_key"]:
            headers["Authorization"] = f"Bearer {ep['api_key']}"
        if "opencode.ai" in ep["base_url"].lower():
            headers["x-opencode-session"] = "veyra"

        # 绝不注入伙伴现实工具；仅透传酒馆预设（SPreset）声明的虚拟格式化 tools
        # max_tokens <= 0 表示不设限制，不传该字段，避免思考模型在推理阶段被截断
        body: dict[str, Any] = {
            "model": model,
            "messages": clean_msgs,
            "temperature": max(0.0, min(2.0, temperature)),
            "top_p": max(0.01, min(1.0, top_p)),
            "stream": True,
        }
        if max_tokens > 0:
            body["max_tokens"] = max(64, min(1_000_000, max_tokens))
        _apply_sampling_extras(body, merged_samp, base_url=ep["base_url"], model=model, provider=str(ep.get("provider") or ""))
        if isinstance(samp.get("reasoning_effort"), str) and samp["reasoning_effort"].strip():
            body["reasoning_effort"] = samp["reasoning_effort"].strip()
        if preset_tools:
            body["tools"] = preset_tools
            if samp.get("tool_choice") is not None:
                body["tool_choice"] = samp["tool_choice"]
    else:
        merged_samp.setdefault("temperature", temperature)
        merged_samp.setdefault("top_p", top_p)
        if "max_tokens" not in merged_samp:
            merged_samp["max_tokens"] = max_tokens
        if preset_tools:
            merged_samp["tools"] = preset_tools
            if samp.get("tool_choice") is not None:
                merged_samp["tool_choice"] = samp["tool_choice"]
        spec = theater_providers.build_request(protocol, ep, clean_msgs, merged_samp, stream=True, model=model)
        url = str(spec["url"])
        headers = dict(spec["headers"])
        body = spec["body"]

    rid = str(request_id or f"th_{uuid.uuid4().hex[:12]}").strip()
    abort_event = threading.Event()
    with _ACTIVE_LOCK:
        _ACTIVE_ABORTS[rid] = abort_event

    full_parts: list[str] = []
    reasoning_parts: list[str] = []
    tool_chunks = 0
    aborted = False
    try:
        proxy_kw = net_proxy.httpx_kwargs(
            url,
            mode=ep["proxy_mode"],
            proxy_url=ep["proxy_url"],
        )
        timeout = httpx.Timeout(connect=20.0, read=300.0, write=30.0, pool=10.0)
        make_client = client_factory or (lambda: httpx.Client(timeout=timeout, **proxy_kw))
        with make_client() as client:
            with client.stream("POST", url, headers=headers, json=body) as resp:
                if resp.status_code >= 400:
                    detail = ""
                    try:
                        detail = resp.read().decode("utf-8", errors="replace")[:300]
                    except Exception:  # noqa: BLE001
                        detail = ""
                    yield (
                        "error",
                        {"error": f"模型接口返回错误（HTTP {resp.status_code}）{('：' + detail) if detail else ''}"},
                    )
                    return

                for raw_line in resp.iter_lines():
                    if abort_event.is_set():
                        aborted = True
                        break
                    line = raw_line.strip()
                    if not line or line.startswith(":"):
                        continue
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                    except ValueError:
                        continue
                    if protocol != "openai":
                        failed = False
                        for kind, payload in theater_providers.parse_stream_data(protocol, chunk):
                            if kind == "error":
                                yield ("error", {"error": str(payload.get("error") or "模型接口错误")})
                                failed = True
                                break
                            if kind == "reasoning":
                                text_piece = str(payload.get("text") or "")
                                if text_piece:
                                    reasoning_parts.append(text_piece)
                                    yield ("reasoning", {"text": text_piece})
                            elif kind == "delta":
                                piece = str(payload.get("text") or "")
                                if piece:
                                    full_parts.append(piece)
                                    yield ("delta", {"text": piece})
                            elif kind == "tool_calls" and isinstance(payload.get("tool_calls"), list):
                                tool_chunks += 1
                                yield ("tool_calls", {"tool_calls": payload["tool_calls"]})
                        if failed:
                            return
                        continue
                    choices = chunk.get("choices")
                    if not isinstance(choices, list) or not choices:
                        continue
                    choice0 = choices[0] if isinstance(choices[0], dict) else {}
                    delta = choice0.get("delta")
                    if not isinstance(delta, dict):
                        delta = choice0.get("message")
                    if not isinstance(delta, dict):
                        continue
                    # 思考模型（DeepSeek R1 / Claude / Gemini）把思考放在 reasoning_content
                    reasoning = delta.get("reasoning_content")
                    if not isinstance(reasoning, str) or not reasoning:
                        reasoning = delta.get("reasoning")
                    if isinstance(reasoning, str) and reasoning:
                        reasoning_parts.append(reasoning)
                        yield ("reasoning", {"text": reasoning})
                    piece = delta.get("content")
                    if isinstance(piece, str) and piece:
                        full_parts.append(piece)
                        yield ("delta", {"text": piece})
                    tc_delta = delta.get("tool_calls")
                    if isinstance(tc_delta, list) and tc_delta:
                        tool_chunks += 1
                        yield ("tool_calls", {"tool_calls": tc_delta})
                    elif isinstance(delta.get("function_call"), dict):
                        tool_chunks += 1
                        yield ("tool_calls", {"tool_calls": [{"index": 0, "function": delta["function_call"]}]})

        logger.info(
            "剧场流式结束：model=%s content=%d reasoning=%d tool_chunks=%d aborted=%s",
            model,
            sum(len(p) for p in full_parts),
            sum(len(p) for p in reasoning_parts),
            tool_chunks,
            aborted,
        )

        yield (
            "done",
            {
                "text": "".join(full_parts),
                "reasoning": "".join(reasoning_parts),
                "aborted": aborted,
                "request_id": rid,
            },
        )
    except httpx.HTTPError as exc:
        logger.warning("剧场流式请求网络异常：%s", exc)
        yield ("error", {"error": f"网络请求失败：{exc}"})
    except Exception as exc:  # noqa: BLE001
        logger.exception("剧场流式请求异常")
        yield ("error", {"error": f"生成失败：{exc}"})
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE_ABORTS.pop(rid, None)


# ── Phase 3：PC 端 ↔ 手机端可选双向增量同步（Last-Write-Wins）──────────────


def _parse_manifest(raw_list: Any) -> dict[str, dict[str, Any]]:
    """解析客户端提交的 [{ id, updated_at, deleted }] 摘要列表。"""
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(raw_list, list):
        return out
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        raw_id = str(item.get("id") or "").strip()
        if not raw_id or not _SAFE_ID_RE.match(raw_id):
            continue
        out[raw_id] = {
            "id": raw_id,
            "updated_at": int(item.get("updated_at") or 0),
            "deleted": bool(item.get("deleted")),
        }
    return out


def compute_sync_diff(payload: dict[str, Any]) -> dict[str, Any]:
    """比对客户端摘要与 PC 本地记录，返回需要下发的完整记录与需要客户端上传的 ID 列表。"""
    client_cards = _parse_manifest(payload.get("cards") if isinstance(payload, dict) else [])
    client_sessions = _parse_manifest(payload.get("sessions") if isinstance(payload, dict) else [])
    client_lorebooks = _parse_manifest(payload.get("lorebooks") if isinstance(payload, dict) else [])

    # 卡片比对（包含软删除墓碑）
    pc_cards = {c["id"]: c for c in list_cards(include_deleted=True)}
    pull_cards: list[dict[str, Any]] = []
    need_push_cards: list[str] = []

    for cid, pc_rec in pc_cards.items():
        pc_ts = int(pc_rec.get("updated_at") or 0)
        cli = client_cards.get(cid)
        if cli is None or pc_ts > cli["updated_at"]:
            pull_cards.append(pc_rec)
        elif cli["updated_at"] > pc_ts:
            need_push_cards.append(cid)

    for cid in client_cards:
        if cid not in pc_cards:
            need_push_cards.append(cid)

    # 会话比对（包含软删除墓碑）
    pc_sessions_dir = _sessions_dir()
    pc_sessions: dict[str, dict[str, Any]] = {}
    if pc_sessions_dir.is_dir():
        for file in sorted(pc_sessions_dir.glob("*.json")):
            obj = _read_json_file(file)
            if obj and obj.get("id"):
                pc_sessions[obj["id"]] = obj

    pull_sessions: list[dict[str, Any]] = []
    need_push_sessions: list[str] = []

    for sid, pc_rec in pc_sessions.items():
        pc_ts = int(pc_rec.get("updated_at") or 0)
        cli = client_sessions.get(sid)
        if cli is None or pc_ts > cli["updated_at"]:
            pull_sessions.append(pc_rec)
        elif cli["updated_at"] > pc_ts:
            need_push_sessions.append(sid)

    for sid in client_sessions:
        if sid not in pc_sessions:
            need_push_sessions.append(sid)

    # 世界书比对（同一套 LWW + 墓碑语义）
    pc_lorebooks = {b["id"]: b for b in theater_lorebooks.list_lorebooks(include_deleted=True)}
    pull_lorebooks: list[dict[str, Any]] = []
    need_push_lorebooks: list[str] = []

    for lb_id, pc_rec in pc_lorebooks.items():
        pc_ts = int(pc_rec.get("updated_at") or 0)
        cli = client_lorebooks.get(lb_id)
        if cli is None or pc_ts > cli["updated_at"]:
            pull_lorebooks.append(pc_rec)
        elif cli["updated_at"] > pc_ts:
            need_push_lorebooks.append(lb_id)

    for lb_id in client_lorebooks:
        if lb_id not in pc_lorebooks:
            need_push_lorebooks.append(lb_id)

    # 预设比对（同一套 LWW + 墓碑语义）
    client_presets = _parse_manifest(payload.get("presets") if isinstance(payload, dict) else [])
    pc_presets = {p["id"]: p for p in theater_presets.list_presets(include_deleted=True)}
    pull_presets: list[dict[str, Any]] = []
    need_push_presets: list[str] = []

    for ps_id, pc_rec in pc_presets.items():
        pc_ts = int(pc_rec.get("updated_at") or 0)
        cli = client_presets.get(ps_id)
        if cli is None or pc_ts > cli["updated_at"]:
            pull_presets.append(pc_rec)
        elif cli["updated_at"] > pc_ts:
            need_push_presets.append(ps_id)

    for ps_id in client_presets:
        if ps_id not in pc_presets:
            need_push_presets.append(ps_id)

    # 扩展摘要（手机端据此决定拉哪些扩展包、清哪些缓存）
    try:
        from services import theater_extensions as _ext  # 局部导入：theater_extensions 依赖本模块

        extensions_meta = _ext.list_extensions_meta()
    except Exception:  # noqa: BLE001 - 扩展模块异常不该拖垮同步
        extensions_meta = []

    pc_cfg = _load_raw_config()
    return {
        "pull": {
            "cards": pull_cards,
            "sessions": pull_sessions,
            "lorebooks": pull_lorebooks,
            "presets": pull_presets,
        },
        "need_push": {
            "cards": need_push_cards,
            "sessions": need_push_sessions,
            "lorebooks": need_push_lorebooks,
            "presets": need_push_presets,
        },
        "pc_config": {
            "active_preset_id": str(pc_cfg.get("active_preset_id") or ""),
            "regex_scripts": pc_cfg.get("regex_scripts") if isinstance(pc_cfg.get("regex_scripts"), list) else [],
            "pin_examples": bool(pc_cfg.get("pin_examples", False)),
            "api_protocol": theater_providers.normalize_protocol(pc_cfg.get("api_protocol")),
            "provider": str(pc_cfg.get("provider") or ""),
            "world_info_use_global_budget": bool(pc_cfg.get("world_info_use_global_budget", False)),
            "world_info_budget": int(pc_cfg.get("world_info_budget", 25) or 0),
            "world_info_budget_cap": int(pc_cfg.get("world_info_budget_cap", 0) or 0),
            "world_info_min_activations": int(pc_cfg.get("world_info_min_activations", 0) or 0),
            "world_info_min_activations_depth_max": int(pc_cfg.get("world_info_min_activations_depth_max", 0) or 0),
            "world_info_max_recursion_steps": int(pc_cfg.get("world_info_max_recursion_steps", 0) or 0),
            "world_info_recursive": bool(pc_cfg.get("world_info_recursive", True)),
            "world_info_case_sensitive": bool(pc_cfg.get("world_info_case_sensitive", False)),
            "world_info_match_whole_words": bool(pc_cfg.get("world_info_match_whole_words", False)),
            "world_info_use_group_scoring": bool(pc_cfg.get("world_info_use_group_scoring", False)),
            "world_info_include_names": bool(pc_cfg.get("world_info_include_names", True)),
            "world_info_character_strategy": int(pc_cfg.get("world_info_character_strategy", 1) or 0),
            "world_info_overflow_alert": bool(pc_cfg.get("world_info_overflow_alert", False)),
            "mvu_settings": _normalize_mvu_settings(pc_cfg.get("mvu_settings"), DEFAULT_MVU_SETTINGS),
        },
        "extensions_meta": extensions_meta,
        "server_time": _now_ms(),
    }


def apply_sync_push(payload: dict[str, Any]) -> dict[str, int]:
    """按 Last-Write-Wins 将客户端较新的角色卡与会话合并落盘（保留原始 updated_at 与墓碑）。"""
    if not isinstance(payload, dict):
        raise ValueError("同步数据必须是对象")

    applied_cards = 0
    for item in (payload.get("cards") if isinstance(payload.get("cards"), list) else []):
        if not isinstance(item, dict):
            continue
        cid = _clean_id(item.get("id"), "card")
        in_ts = int(item.get("updated_at") or _now_ms())
        path = _cards_dir() / f"{cid}.json"
        existing = _read_json_file(path)
        if existing and int(existing.get("updated_at") or 0) > in_ts:
            continue

        is_deleted = bool(item.get("deleted"))
        raw_data = item.get("data") if isinstance(item.get("data"), dict) else (existing.get("data") if existing else {})
        avatar_raw = item.get("avatar_data_url")
        avatar_url = _clean_data_url(avatar_raw, MAX_AVATAR_URL_CHARS) if avatar_raw else ""
        spec = str(item.get("spec") or "chara_card_v2").strip()
        if spec not in {"chara_card_v2", "chara_card_v3"}:
            spec = "chara_card_v2"
        record = {
            "id": cid,
            "spec": spec,
            "spec_version": str(item.get("spec_version") or ("3.0" if spec == "chara_card_v3" else "2.0")),
            "data": dict(raw_data),
            "avatar_data_url": avatar_url,
            "created_at": int(item.get("created_at") or (existing.get("created_at") if existing else in_ts)),
            "updated_at": in_ts,
            "deleted": is_deleted,
        }
        _atomic_write_json(path, record)
        applied_cards += 1

    applied_sessions = 0
    for item in (payload.get("sessions") if isinstance(payload.get("sessions"), list) else []):
        if not isinstance(item, dict):
            continue
        sid = _clean_id(item.get("id"), "sess")
        in_ts = int(item.get("updated_at") or _now_ms())
        path = _sessions_dir() / f"{sid}.json"
        existing = _read_json_file(path)
        if existing and int(existing.get("updated_at") or 0) > in_ts:
            continue

        is_deleted = bool(item.get("deleted"))
        bg_raw = item.get("bg_data_url")
        bg_url = _clean_data_url(bg_raw, MAX_BG_URL_CHARS) if bg_raw else ""
        in_meta = item.get("chat_metadata")
        if not isinstance(in_meta, dict):
            in_meta = item.get("chatMetadata") if isinstance(item.get("chatMetadata"), dict) else (existing.get("chat_metadata", {}) if existing else {})
        record = {
            "id": sid,
            "card_id": str(item.get("card_id") or (existing.get("card_id") if existing else "")).strip(),
            "title": str(item.get("title") or (existing.get("title") if existing else "新剧场")).strip()[:120],
            "messages": _clean_messages(item.get("messages")) if "messages" in item else (existing.get("messages", []) if existing else []),
            "bg_data_url": bg_url,
            "chat_metadata": dict(in_meta),
            "created_at": int(item.get("created_at") or (existing.get("created_at") if existing else in_ts)),
            "updated_at": in_ts,
            "deleted": is_deleted,
        }
        _atomic_write_json(path, record)
        applied_sessions += 1

    applied_lorebooks = 0
    for item in (payload.get("lorebooks") if isinstance(payload.get("lorebooks"), list) else []):
        if not isinstance(item, dict):
            continue
        if theater_lorebooks.apply_sync_record(item):
            applied_lorebooks += 1

    applied_presets = 0
    for item in (payload.get("presets") if isinstance(payload.get("presets"), list) else []):
        if not isinstance(item, dict):
            continue
        if theater_presets.apply_sync_record(item):
            applied_presets += 1

    return {
        "cards": applied_cards,
        "sessions": applied_sessions,
        "lorebooks": applied_lorebooks,
        "presets": applied_presets,
    }


def _resolve_extra_model_endpoint(endpoint: Any, bridge: Any = None) -> dict[str, Any]:
    ep = resolve_endpoint(bridge=bridge)
    if not isinstance(endpoint, dict):
        return ep
    source = str(endpoint.get("source") or "same").strip().lower()
    model_override = str(endpoint.get("model") or "").strip()
    if source == "custom":
        base_url = str(endpoint.get("base_url") or "").strip().rstrip("/")
        api_key = str(_load_secret().get("mvu_api_key") or "").strip()
        if not base_url:
            raise ValueError("请先填写额外模型 API 地址")
        if not api_key:
            raise ValueError("请先填写额外模型 API Key")
        provider = str(endpoint.get("provider") or "").strip()
        api_protocol = theater_providers.normalize_protocol(endpoint.get("api_protocol") or "auto")
        ep["base_url"] = base_url
        ep["api_key"] = api_key
        ep["provider"] = provider
        ep["api_protocol"] = api_protocol
        ep["protocol"] = theater_providers.resolve_protocol(base_url, provider, api_protocol)
    if model_override:
        ep["model"] = model_override
    if not ep.get("model"):
        raise ValueError("请填写额外模型名称")
    return ep


def complete_once(
    messages: list[dict[str, str]],
    sampling: dict[str, Any] | None = None,
    *,
    bridge: Any = None,
    client_factory: Any = None,
    endpoint: dict[str, Any] | None = None,
) -> str:
    """一次性非流式模型补全（供 ST 兼容层 generateRaw 使用，零工具、零主记忆）。"""
    clean_msgs = _sanitize_messages_for_llm(messages)
    ep = _resolve_extra_model_endpoint(endpoint, bridge=bridge) if isinstance(endpoint, dict) else resolve_endpoint(bridge=bridge)
    if not ep["base_url"] or not ep["model"]:
        raise ValueError("请先在剧场设置或伙伴设置中配置模型与 API 地址")

    samp = sampling if isinstance(sampling, dict) else {}
    temperature = float(samp.get("temperature", ep["temperature"]))
    top_p = float(samp.get("top_p", ep["top_p"]))
    raw_mt = samp.get("max_tokens", ep["max_tokens"])
    try:
        max_tokens = int(raw_mt) if raw_mt not in (None, "") else 0
    except (TypeError, ValueError):
        max_tokens = 0
    model = str(samp.get("model") or ep["model"]).strip()

    merged_samp = dict(samp)
    for extra_k in ("min_p", "top_k", "repetition_penalty", "presence_penalty", "frequency_penalty", "seed", "stop_strings"):
        if extra_k not in merged_samp and extra_k in ep:
            merged_samp[extra_k] = ep[extra_k]
    protocol = str(ep.get("protocol") or "openai")
    if protocol == "openai":
        url = completions_url(ep["base_url"])
        headers = {"Content-Type": "application/json"}
        if ep["api_key"]:
            headers["Authorization"] = f"Bearer {ep['api_key']}"
        if "opencode.ai" in ep["base_url"].lower():
            headers["x-opencode-session"] = "veyra"

        body: dict[str, Any] = {
            "model": model,
            "messages": clean_msgs,
            "temperature": max(0.0, min(2.0, temperature)),
            "top_p": max(0.01, min(1.0, top_p)),
            "stream": False,
        }
        if max_tokens > 0:
            body["max_tokens"] = max(64, min(1_000_000, max_tokens))
        _apply_sampling_extras(body, merged_samp, base_url=ep["base_url"], model=model, provider=str(ep.get("provider") or ""))
    else:
        merged_samp.setdefault("temperature", temperature)
        merged_samp.setdefault("top_p", top_p)
        if "max_tokens" not in merged_samp:
            merged_samp["max_tokens"] = max_tokens
        spec = theater_providers.build_request(protocol, ep, clean_msgs, merged_samp, stream=False, model=model)
        url = str(spec["url"])
        headers = dict(spec["headers"])
        body = spec["body"]
    proxy_kw = net_proxy.httpx_kwargs(url, mode=ep["proxy_mode"], proxy_url=ep["proxy_url"])
    timeout = httpx.Timeout(connect=20.0, read=120.0, write=30.0, pool=10.0)
    make_client = client_factory or (lambda: httpx.Client(timeout=timeout, **proxy_kw))
    with make_client() as client:
        resp = client.post(url, headers=headers, json=body)
        if resp.status_code >= 400:
            raise ValueError(f"模型接口返回错误（HTTP {resp.status_code}）：{resp.text[:300]}")
        data = resp.json()
        if protocol != "openai":
            return str(theater_providers.parse_response(protocol, data).get("text") or "")
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            return ""
        msg = choices[0].get("message") if isinstance(choices[0], dict) else None
        return str((msg or {}).get("content") or "")


def export_mobile_api_config(bridge: Any = None) -> dict[str, Any]:
    """导出可供手机端一键导入的剧场 API 与偏好配置（受 Token 鉴权保护）。"""
    ep = resolve_endpoint(bridge=bridge)
    cfg = _load_raw_config()
    return {
        "base_url": ep["base_url"],
        "api_key": ep["api_key"],
        "model": ep["model"],
        "provider": str(cfg.get("provider") or ""),
        "api_protocol": ep.get("api_protocol", "auto"),
        "protocol": ep.get("protocol", "openai"),
        "temperature": ep["temperature"],
        "top_p": ep["top_p"],
        "max_tokens": ep["max_tokens"],
        "user_name": cfg.get("user_name", "你"),
        "user_persona": cfg.get("user_persona", ""),
        "system_override": cfg.get("system_override", ""),
        "regex_scripts": cfg.get("regex_scripts", []),
        "pin_examples": bool(cfg.get("pin_examples", False)),
        "world_info_use_global_budget": bool(cfg.get("world_info_use_global_budget", False)),
        "world_info_budget": cfg.get("world_info_budget", 25),
        "world_info_budget_cap": cfg.get("world_info_budget_cap", 0),
        "world_info_min_activations": cfg.get("world_info_min_activations", 0),
        "world_info_min_activations_depth_max": cfg.get("world_info_min_activations_depth_max", 0),
        "world_info_max_recursion_steps": cfg.get("world_info_max_recursion_steps", 0),
        "world_info_recursive": bool(cfg.get("world_info_recursive", True)),
        "world_info_case_sensitive": bool(cfg.get("world_info_case_sensitive", False)),
        "world_info_match_whole_words": bool(cfg.get("world_info_match_whole_words", False)),
        "world_info_use_group_scoring": bool(cfg.get("world_info_use_group_scoring", False)),
        "world_info_include_names": bool(cfg.get("world_info_include_names", True)),
        "world_info_character_strategy": cfg.get("world_info_character_strategy", 1),
        "world_info_overflow_alert": bool(cfg.get("world_info_overflow_alert", False)),
        "mvu_settings": _normalize_mvu_settings(cfg.get("mvu_settings"), DEFAULT_MVU_SETTINGS),
        "mvu_api_key": _load_secret().get("mvu_api_key", ""),
    }


def list_models(payload: dict[str, Any] | None = None, bridge: Any = None) -> dict[str, Any]:
    """向服务商 /models 接口拉取当前 Key 可调用的模型列表（复用代理配置，不落盘不污染伙伴模式）。"""
    body = payload if isinstance(payload, dict) else {}
    use_companion = body.get("use_companion_api")
    base_url = str(body.get("base_url") or "").strip()
    api_key = str(body.get("api_key") or "").strip()
    cfg = _load_raw_config()
    proxy_mode = str(cfg.get("proxy_mode") or "system").strip()
    proxy_url = str(cfg.get("proxy_url") or "").strip()

    if str(body.get("key_source") or "").strip().lower() == "mvu" and not api_key:
        api_key = str(_load_secret().get("mvu_api_key") or "").strip()

    if use_companion is True or (use_companion is None and not base_url and not api_key):
        ep = resolve_endpoint(bridge=bridge)
        base_url = str(ep.get("base_url") or "").strip()
        api_key = str(ep.get("api_key") or "").strip()
        proxy_mode = str(ep.get("proxy_mode") or proxy_mode).strip()
        proxy_url = str(ep.get("proxy_url") or proxy_url).strip()
    else:
        if not base_url:
            base_url = str(cfg.get("base_url") or "").strip()
        if not api_key:
            api_key = str(_load_secret().get("api_key") or "").strip()

    base_url = re.sub(r"/chat/completions/?$", "", base_url, flags=re.IGNORECASE).rstrip("/")
    if not base_url:
        return {"ok": False, "error": "请先填写 API 地址", "models": []}
    if not api_key:
        return {"ok": False, "error": "请先填写 API Key", "models": []}

    api_protocol = theater_providers.normalize_protocol(body.get("api_protocol") or cfg.get("api_protocol"))
    protocol = theater_providers.resolve_protocol(base_url, str(body.get("provider") or cfg.get("provider") or ""), api_protocol)
    if protocol == "openai":
        url = f"{base_url}/models"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        }
        if "opencode.ai" in base_url.lower():
            headers["x-opencode-session"] = "veyra"
    else:
        url, headers = theater_providers.models_url_and_headers(protocol, base_url, api_key)

    proxy_kw = net_proxy.httpx_kwargs(url, mode=proxy_mode, proxy_url=proxy_url)
    try:
        with httpx.Client(timeout=15.0, **proxy_kw) as client:
            resp = client.get(url, headers=headers)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"连接失败：{exc}", "models": []}

    if resp.status_code >= 400:
        detail = (resp.text or "").strip()[:160]
        return {"ok": False, "error": f"HTTP {resp.status_code}：{detail or '拉取失败'}", "models": []}

    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        return {"ok": False, "error": "接口返回的不是有效 JSON", "models": []}

    models = theater_providers.parse_models(protocol, data)
    if not models:
        return {"ok": False, "error": "接口未返回模型列表", "models": []}
    return {"ok": True, "models": models}


def _native_test_connection(
    protocol: str,
    base_url: str,
    api_key: str,
    model: str,
    proxy_mode: str,
    proxy_url: str,
) -> dict[str, Any]:
    ep = {"base_url": base_url, "api_key": api_key, "model": model}
    spec = theater_providers.build_request(
        protocol,
        ep,
        [{"role": "user", "content": "请只回复 OK"}],
        {"max_tokens": 512, "temperature": 0.1, "top_p": 1, "include_reasoning": True},
        stream=True,
        model=model,
    )
    url = str(spec["url"])
    headers = dict(spec["headers"])
    body = spec["body"]
    proxy_kw = net_proxy.httpx_kwargs(url, mode=proxy_mode, proxy_url=proxy_url)
    t0 = time.monotonic()
    status = 0
    sse_chunks = 0
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    raw_lines: list[str] = []
    stream_err = ""
    try:
        with httpx.Client(timeout=httpx.Timeout(connect=15.0, read=45.0, write=15.0, pool=10.0), **proxy_kw) as client:
            with client.stream("POST", url, headers=headers, json=body) as resp:
                status = resp.status_code
                if status >= 400:
                    detail = resp.read().decode("utf-8", errors="replace").strip()[:320]
                    return {
                        "ok": False, "status": status,
                        "elapsed_ms": int((time.monotonic() - t0) * 1000),
                        "url": url, "model": model, "protocol": protocol,
                        "error": f"HTTP {status}：{detail or '请求失败'}", "raw_sample": detail,
                    }
                for raw_line in resp.iter_lines():
                    line = raw_line.strip()
                    if not line:
                        continue
                    if len(raw_lines) < 8:
                        raw_lines.append(line[:240])
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    sse_chunks += 1
                    try:
                        chunk = json.loads(data_str)
                    except ValueError:
                        continue
                    for kind, payload in theater_providers.parse_stream_data(protocol, chunk):
                        if kind == "error":
                            stream_err = str(payload.get("error") or "上游报错")
                        elif kind == "delta":
                            content_parts.append(str(payload.get("text") or ""))
                        elif kind == "reasoning":
                            reasoning_parts.append(str(payload.get("text") or ""))
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False, "status": status,
            "elapsed_ms": int((time.monotonic() - t0) * 1000),
            "url": url, "model": model, "protocol": protocol,
            "error": f"连接失败：{exc}",
        }
    raw_joined = "\n".join(raw_lines)
    if sse_chunks == 0 and raw_joined.strip():
        try:
            parsed = theater_providers.parse_response(protocol, json.loads(raw_joined))
            if parsed.get("text"):
                content_parts.append(str(parsed["text"]))
            if parsed.get("reasoning"):
                reasoning_parts.append(str(parsed["reasoning"]))
        except ValueError:
            pass
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    content_text = "".join(content_parts).strip()
    reasoning_text = "".join(reasoning_parts).strip()
    if stream_err and not content_text:
        return {
            "ok": False, "status": status, "elapsed_ms": elapsed_ms, "url": url,
            "model": model, "protocol": protocol, "sse_chunks": sse_chunks,
            "error": f"上游报错：{stream_err}", "raw_sample": raw_joined[:320],
        }
    if not content_text and not reasoning_text:
        return {
            "ok": False, "status": status, "elapsed_ms": elapsed_ms, "url": url,
            "model": model, "protocol": protocol, "sse_chunks": sse_chunks,
            "error": "连接成功但模型返回了空内容", "raw_sample": raw_joined[:320],
        }
    return {
        "ok": True, "status": status, "elapsed_ms": elapsed_ms, "url": url,
        "model": model, "protocol": protocol, "sse_chunks": sse_chunks,
        "content_preview": content_text[:120], "reasoning_len": len(reasoning_text),
    }


def test_connection(payload: dict[str, Any] | None = None, bridge: Any = None) -> dict[str, Any]:
    """发一条极简对话探针，返回 HTTP 状态、耗时、正文/思考字数与异常原始响应，便于排查空回复。"""
    body = payload if isinstance(payload, dict) else {}
    use_companion = body.get("use_companion_api")
    base_url = str(body.get("base_url") or "").strip()
    api_key = str(body.get("api_key") or "").strip()
    model = str(body.get("model") or "").strip()
    cfg = _load_raw_config()
    proxy_mode = str(cfg.get("proxy_mode") or "system").strip()
    proxy_url = str(cfg.get("proxy_url") or "").strip()

    if str(body.get("key_source") or "").strip().lower() == "mvu" and not api_key:
        api_key = str(_load_secret().get("mvu_api_key") or "").strip()

    if use_companion is True or (use_companion is None and not base_url and not api_key):
        ep = resolve_endpoint(bridge=bridge)
        base_url = str(ep.get("base_url") or "").strip()
        api_key = str(ep.get("api_key") or "").strip()
        if not model:
            model = str(ep.get("model") or "").strip()
        proxy_mode = str(ep.get("proxy_mode") or proxy_mode).strip()
        proxy_url = str(ep.get("proxy_url") or proxy_url).strip()
    else:
        if not base_url:
            base_url = str(cfg.get("base_url") or "").strip()
        if not api_key:
            api_key = str(_load_secret().get("api_key") or "").strip()
        if not model:
            model = str(cfg.get("model") or "").strip()

    if not base_url:
        return {"ok": False, "error": "请先填写 API 地址"}
    if not api_key:
        return {"ok": False, "error": "请先填写 API Key"}
    if not model:
        return {"ok": False, "error": "请先填写模型名"}

    api_protocol = theater_providers.normalize_protocol(body.get("api_protocol") or cfg.get("api_protocol"))
    protocol = theater_providers.resolve_protocol(base_url, str(body.get("provider") or cfg.get("provider") or ""), api_protocol)
    if protocol != "openai":
        return _native_test_connection(protocol, base_url, api_key, model, proxy_mode, proxy_url)

    url = completions_url(base_url)
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "Accept": "text/event-stream, application/json, */*",
    }
    if "opencode.ai" in base_url.lower():
        headers["x-opencode-session"] = "veyra"

    req_body = {
        "model": model,
        "messages": [{"role": "user", "content": "请只回复 OK"}],
        "max_tokens": 512,
        "stream": True,
    }
    proxy_kw = net_proxy.httpx_kwargs(url, mode=proxy_mode, proxy_url=proxy_url)
    t0 = time.monotonic()
    status = 0
    sse_chunks = 0
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    finish_reason = ""
    raw_lines: list[str] = []
    stream_err = ""

    try:
        with httpx.Client(timeout=httpx.Timeout(connect=15.0, read=45.0, write=15.0, pool=10.0), **proxy_kw) as client:
            with client.stream("POST", url, headers=headers, json=req_body) as resp:
                status = resp.status_code
                if status >= 400:
                    detail = resp.read().decode("utf-8", errors="replace").strip()[:320]
                    return {
                        "ok": False,
                        "status": status,
                        "elapsed_ms": int((time.monotonic() - t0) * 1000),
                        "url": url,
                        "model": model,
                        "error": f"HTTP {status}：{detail or '请求失败'}",
                        "raw_sample": detail,
                    }
                for raw_line in resp.iter_lines():
                    line = raw_line.strip()
                    if not line:
                        continue
                    if len(raw_lines) < 8:
                        raw_lines.append(line[:240])
                    if line.startswith(":"):
                        continue
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    sse_chunks += 1
                    try:
                        chunk = json.loads(data_str)
                    except ValueError:
                        continue
                    if isinstance(chunk, dict) and chunk.get("error"):
                        err_val = chunk["error"]
                        stream_err = err_val.get("message") if isinstance(err_val, dict) else str(err_val)
                        break
                    choices = chunk.get("choices") if isinstance(chunk, dict) else None
                    if not isinstance(choices, list) or not choices:
                        continue
                    c0 = choices[0] if isinstance(choices[0], dict) else {}
                    if c0.get("finish_reason"):
                        finish_reason = str(c0["finish_reason"])
                    delta = c0.get("delta") if isinstance(c0.get("delta"), dict) else c0.get("message")
                    if not isinstance(delta, dict):
                        continue
                    r_piece = delta.get("reasoning_content") or delta.get("reasoning")
                    if isinstance(r_piece, str) and r_piece:
                        reasoning_parts.append(r_piece)
                    c_piece = delta.get("content")
                    if isinstance(c_piece, str) and c_piece:
                        content_parts.append(c_piece)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "status": status,
            "elapsed_ms": int((time.monotonic() - t0) * 1000),
            "url": url,
            "model": model,
            "error": f"连接失败：{exc}",
        }

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    raw_joined = "\n".join(raw_lines)
    # 若非 SSE（直接回了普通 JSON），尝试整体解析
    if sse_chunks == 0 and raw_joined.strip():
        try:
            obj = json.loads(raw_joined)
            if isinstance(obj, dict) and obj.get("error"):
                err_val = obj["error"]
                stream_err = err_val.get("message") if isinstance(err_val, dict) else str(err_val)
            elif isinstance(obj, dict) and isinstance(obj.get("choices"), list) and obj["choices"]:
                c0 = obj["choices"][0] if isinstance(obj["choices"][0], dict) else {}
                if c0.get("finish_reason"):
                    finish_reason = str(c0["finish_reason"])
                msg = c0.get("message") if isinstance(c0.get("message"), dict) else c0.get("delta")
                if isinstance(msg, dict):
                    if isinstance(msg.get("content"), str):
                        content_parts.append(msg["content"])
                    r_val = msg.get("reasoning_content") or msg.get("reasoning")
                    if isinstance(r_val, str):
                        reasoning_parts.append(r_val)
        except ValueError:
            pass

    content_text = "".join(content_parts).strip()
    reasoning_text = "".join(reasoning_parts).strip()
    if stream_err and not content_text:
        return {
            "ok": False,
            "status": status,
            "elapsed_ms": elapsed_ms,
            "url": url,
            "model": model,
            "sse_chunks": sse_chunks,
            "error": f"上游报错：{stream_err}",
            "raw_sample": raw_joined[:320],
        }

    if not content_text and not reasoning_text:
        return {
            "ok": False,
            "status": status,
            "elapsed_ms": elapsed_ms,
            "url": url,
            "model": model,
            "sse_chunks": sse_chunks,
            "finish_reason": finish_reason,
            "error": "连接成功但模型返回了空内容",
            "raw_sample": raw_joined[:320],
        }

    return {
        "ok": True,
        "status": status,
        "elapsed_ms": elapsed_ms,
        "url": url,
        "model": model,
        "sse_chunks": sse_chunks,
        "finish_reason": finish_reason,
        "content_preview": content_text[:120],
        "reasoning_len": len(reasoning_text),
    }
