r"""用量与花费：每轮记一笔 token，按天汇总，按价格表算钱。

价格分两层：

- `assets\prices.json`（随仓库走）：内置价目表，新机器 clone 下来就有价；
- `data\config\prices.json`（可选，本机覆盖）：只写要改的模型/字段，同名优先。

两层按模型/字段深合并，所以改内置表（比如新增模型）不会覆盖用户本机的调整。

价目表支持两种写法：

    {"match": "prefix", "models": {"deepseek-flash": {...}}}
    {"providers": {"api.deepseek.com": {"match": "exact", "models": {...}}}, "models": {...}}

同一个模型先找「当前提供商（base_url 的 host）」专属价，找不到再退回全局表；
`match` 为 `exact` 时只认模型名完全相同，`prefix` 时先精确、再按最长前缀匹配。
`tools\sync-prices.py` 可以把一份远端 JSON 合并进本机覆盖。

峰谷是按 DeepSeek 的规则算的：01:00–04:00 与 06:00–10:00 UTC、周一到周五为峰时，
其余为谷时（谷时是峰时的一半）。**中国法定节假日我们判断不了**，节假日里会被按峰时
多算一点——面板上写明了，不装作精确。
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from paths import ASSETS_DIR, DATA_DIR

logger = logging.getLogger("usage")

CONFIG_DIR = DATA_DIR / "config"
LOG_FILE = CONFIG_DIR / "usage.jsonl"
PRICE_FILE = CONFIG_DIR / "prices.json"
CATALOG_FILE = ASSETS_DIR / "prices.json"

# 官方定价页抓于 2026-10-23，单位：美元 / 百万 token
DEFAULT_PRICES = {
    "_note": (
        "美元 / 百万 token，来自 DeepSeek 官方定价页（2026-10-23）。"
        "峰时 01:00-04:00 与 06:00-10:00 UTC 的周一到周五，其余为谷时（谷时是峰时一半）。"
        "中国法定节假日这里判断不了，会按峰时多算一点。改这个文件就按你写的算。"
    ),
    "models": {
        "deepseek-flash": {
            "cache_hit": {"peak": 0.006, "off_peak": 0.003},
            "cache_miss": {"peak": 0.3, "off_peak": 0.15},
            "output": {"peak": 1.2, "off_peak": 0.6},
        },
        "deepseek-v4-pro": {
            "cache_hit": {"peak": 0.044, "off_peak": 0.022},
            "cache_miss": {"peak": 1.32, "off_peak": 0.66},
            "output": {"peak": 3.96, "off_peak": 1.98},
        },
    },
}


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _catalog() -> dict:
    r"""内置价目表（assets\prices.json）；文件不在/坏了就退回代码里的默认表。"""
    data = _read_json(CATALOG_FILE)
    if isinstance(data.get("models"), dict):
        return data
    return DEFAULT_PRICES


def _merge(base: dict, extra: dict) -> dict:
    """深合并：extra 的字段覆盖 base，没写的字段保留 base 的值。"""
    out = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def prices() -> dict:
    r"""内置价目表 + 本机覆盖（data\config\prices.json，可选）。"""
    catalog = _catalog()
    override = _read_json(PRICE_FILE)
    merged = _merge(catalog, override)
    for key in ("models", "providers"):
        if not isinstance(merged.get(key), dict):
            merged[key] = {}
    note = override.get("_note")
    if isinstance(note, str) and note.strip():
        merged["_note"] = note
    return merged


def provider_of(base_url: str) -> str:
    r"""把接口地址归一成提供商 key：`https://api.deepseek.com/v1` → `api.deepseek.com`。"""
    text = str(base_url or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    try:
        host = (urlsplit(text).hostname or "").strip().lower().rstrip(".")
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def _match_in(models: dict, model: str, mode: str) -> dict | None:
    """在一张模型表里找价：精确优先，prefix 模式再按最长前缀兜底。"""
    if not isinstance(models, dict) or not model:
        return None
    entry = models.get(model)
    if isinstance(entry, dict):
        return entry
    if str(mode or "prefix").strip().lower() == "exact":
        return None
    for key in sorted(models, key=len, reverse=True):
        if model.startswith(str(key)) and isinstance(models[key], dict):
            return models[key]
    return None


def _provider_scope(data: dict, provider: str) -> dict:
    """当前提供商的专属价格块；`*.example.com` 这种写法也认。"""
    providers = data.get("providers")
    host = str(provider or "").strip().lower()
    if not isinstance(providers, dict) or not host:
        return {}
    best: tuple[int, dict] | None = None
    for key, scope in providers.items():
        if not isinstance(scope, dict):
            continue
        name = str(key).strip().lower().lstrip("*").lstrip(".")
        if not name:
            continue
        if host == name or host.endswith("." + name):
            if best is None or len(name) > best[0]:
                best = (len(name), scope)
    return best[1] if best else {}


def price_of(model: str, provider: str = "", table: dict | None = None) -> dict | None:
    """按「提供商 → 全局」两级找价；同一级里先精确、再按最长前缀。"""
    data = table if isinstance(table, dict) else prices()
    mode = str(data.get("match") or "prefix")
    scope = _provider_scope(data, provider)
    if scope:
        entry = _match_in(scope.get("models") or {}, model, str(scope.get("match") or mode))
        if entry:
            return entry
    return _match_in(data.get("models") or {}, model, mode)


def is_peak(ts: float) -> bool:
    """UTC 周一到周五的 01-04 与 06-10 点为峰时。"""
    moment = datetime.utcfromtimestamp(ts)
    if moment.weekday() >= 5:  # 周末全谷时
        return False
    return 1 <= moment.hour < 4 or 6 <= moment.hour < 10


def _tier(entry: dict | None, ts: float, fallback: float = 0.0) -> float:
    if not isinstance(entry, dict):
        return fallback
    key = "peak" if is_peak(ts) else "off_peak"
    try:
        return float(entry.get(key, fallback))
    except (TypeError, ValueError):
        return fallback


def cost_of(model: str, usage: dict, ts: float, provider: str = "") -> float:
    """一轮的花费（美元）。没有价格表就返回 0，面板据此显示「未配置价格」。"""
    table = price_of(model, provider)
    if not table:
        return 0.0
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    hit = int(usage.get("prompt_cache_hit_tokens") or usage.get("cache_hit_tokens") or 0)
    hit = max(0, min(hit, prompt))
    miss = max(0, prompt - hit)
    return (
        hit * _tier(table.get("cache_hit"), ts) / 1_000_000
        + miss * _tier(table.get("cache_miss"), ts) / 1_000_000
        + completion * _tier(table.get("output"), ts) / 1_000_000
    )


def record(model: str, usage: dict, *, source: str = "chat", provider: str = "") -> dict | None:
    """记一笔。没有 token 数的直接忽略（不是每轮都有用量）。"""
    if not isinstance(usage, dict):
        return None
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    if prompt <= 0 and completion <= 0:
        return None
    ts = time.time()
    hit = int(usage.get("prompt_cache_hit_tokens") or usage.get("cache_hit_tokens") or 0)
    row = {
        "ts": ts,
        "model": model or "?",
        "prompt": prompt,
        "completion": completion,
        "cached": max(0, min(hit, prompt)),
        "source": source,
    }
    if provider:
        row["provider"] = str(provider)
    row["cost"] = round(cost_of(model, usage, ts, provider), 8)
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        logger.warning("用量写不进去（不影响对话）", exc_info=True)
    return row


def _rows() -> list[dict]:
    if not LOG_FILE.is_file():
        return []
    rows: list[dict] = []
    try:
        for line in LOG_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict) and item.get("ts"):
                rows.append(item)
    except OSError:
        return []
    return rows


def summary(days: int = 7) -> dict:
    """按天聚合最近 N 天（含今天），外加累计与分模型。"""
    days = max(1, min(90, int(days or 7)))
    today = datetime.now().date()
    start = today - timedelta(days=days - 1)
    buckets: dict[str, dict] = {}
    for offset in range(days):
        key = (start + timedelta(days=offset)).isoformat()
        buckets[key] = {"date": key, "prompt": 0, "completion": 0, "cost": 0.0, "turns": 0}

    total = {"prompt": 0, "completion": 0, "cost": 0.0, "turns": 0}
    models: dict[str, dict] = {}
    # 按用途分（2026-12-01）：chat = 聊天；memory = 摘要/事实抽取/档案整理（副 API）
    sources: dict[str, dict] = {}
    # 分模型还要能单独看曲线：这里顺手按 (模型, 天) 攒一份
    model_days: dict[str, dict[str, dict]] = {}
    # 价格表只读一次（2026-12-01）：以前用行里存的 cost，价格表后补的模型
    # （比如 deepseek-v4.1-flash）历史行永远是 0，面板显示「价格未配置」。
    # 现在按 token + 当前价重算，改 prices.json 立刻反映到全部历史。
    # 2026-12-05：按「行里记的 provider（base_url host）→ 全局」两级找价。
    data = prices()
    seen_providers: dict[str, set[str]] = {}

    def _price_for(name: str, provider: str) -> dict | None:
        return price_of(name, provider, data)

    for row in _rows():
        prompt = int(row.get("prompt") or 0)
        completion = int(row.get("completion") or 0)
        name = str(row.get("model") or "?")
        try:
            row_ts = float(row.get("ts") or 0)
        except (TypeError, ValueError):
            row_ts = 0.0
        provider = str(row.get("provider") or "")
        entry = _price_for(name, provider)
        if entry:
            hit = max(0, min(int(row.get("cached") or 0), prompt))
            miss = max(0, prompt - hit)
            cost = (
                hit * _tier(entry.get("cache_hit"), row_ts) / 1_000_000
                + miss * _tier(entry.get("cache_miss"), row_ts) / 1_000_000
                + completion * _tier(entry.get("output"), row_ts) / 1_000_000
            )
        else:
            cost = 0.0
        total["prompt"] += prompt
        total["completion"] += completion
        total["cost"] += cost
        total["turns"] += 1
        bucket = models.setdefault(
            name, {"model": name, "prompt": 0, "completion": 0, "cost": 0.0, "turns": 0}
        )
        bucket["prompt"] += prompt
        bucket["completion"] += completion
        bucket["cost"] += cost
        bucket["turns"] += 1
        if provider:
            seen_providers.setdefault(name, set()).add(provider)

        source_name = str(row.get("source") or "chat")
        src = sources.setdefault(
            source_name,
            {"source": source_name, "prompt": 0, "completion": 0, "cost": 0.0, "turns": 0},
        )
        src["prompt"] += prompt
        src["completion"] += completion
        src["cost"] += cost
        src["turns"] += 1
        try:
            day = datetime.fromtimestamp(float(row["ts"])).date().isoformat()
        except (TypeError, ValueError, OSError):
            continue
        if day in buckets:
            buckets[day]["prompt"] += prompt
            buckets[day]["completion"] += completion
            buckets[day]["cost"] += cost
            buckets[day]["turns"] += 1
            per = model_days.setdefault(name, {})
            slot = per.setdefault(
                day, {"date": day, "prompt": 0, "completion": 0, "cost": 0.0, "turns": 0}
            )
            slot["prompt"] += prompt
            slot["completion"] += completion
            slot["cost"] += cost
            slot["turns"] += 1

    series = [buckets[key] for key in sorted(buckets)]
    for item in series:
        item["cost"] = round(item["cost"], 6)
    # 每个模型带上自己的按天曲线（缺的天补 0），前端点一行就只画这一条
    for item in models.values():
        per = model_days.get(item["model"], {})
        item["days"] = [
            dict(per.get(key) or {"date": key, "prompt": 0, "completion": 0, "cost": 0.0, "turns": 0})
            for key in sorted(buckets)
        ]
        for slot in item["days"]:
            slot["cost"] = round(slot["cost"], 6)
        item["cost"] = round(item["cost"], 6)
    today_key = today.isoformat()
    for item in sources.values():
        item["cost"] = round(item["cost"], 6)

    def _known(name: str) -> bool:
        providers = seen_providers.get(name) or {""}
        return any(price_of(name, provider, data) is not None for provider in providers)

    return {
        "today": buckets.get(today_key),
        "days": series,
        "total": {**total, "cost": round(total["cost"], 6)},
        "models": sorted(models.values(), key=lambda m: m["cost"], reverse=True),
        # chat / memory 分开看：摘要和事实抽取走副 API，花费要和聊天分开读
        "sources": sorted(sources.values(), key=lambda s: s["cost"], reverse=True),
        "currency": "USD",
        "prices_path": str(CATALOG_FILE),
        "prices_override": str(PRICE_FILE) if PRICE_FILE.is_file() else "",
        "prices_match": str(data.get("match") or "prefix").strip().lower(),
        "prices_known": {name: _known(name) for name in models},
        "note": "中国法定节假日按峰时算，金额会略高。",
    }
