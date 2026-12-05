r"""用量价格表：内置目录（`assets\prices.json`）与本机覆盖（`data\config\prices.json`）的合并。

规则很简单但容易写错：本机只写要改的字段时，同一模型里没写的字段必须保留内置值；
本机新加的模型要能生效；`price_of` 的前缀匹配（`demo-flash-1017`）不能因此坏掉。
"""

from __future__ import annotations

import json
from pathlib import Path

from services import usage
from tests.support import test_tmp_root

CATALOG = {
    "models": {
        "demo-flash": {
            "cache_hit": {"peak": 0.01, "off_peak": 0.005},
            "cache_miss": {"peak": 0.2, "off_peak": 0.1},
            "output": {"peak": 1.0, "off_peak": 0.5},
        }
    }
}
OVERRIDE = {
    "models": {
        "demo-flash": {"output": {"peak": 2.0}},
        "demo-pro": {"cache_miss": {"peak": 3.0}},
    }
}


def _tmp() -> Path:
    base = test_tmp_root() / "usage_prices_test"
    base.mkdir(parents=True, exist_ok=True)
    for path in base.rglob("*"):
        if path.is_file():
            path.unlink()
    return base


def test_prices_merge_catalog_with_local_overrides():
    base = _tmp()
    catalog = base / "catalog.json"
    catalog.write_text(json.dumps(CATALOG, ensure_ascii=False), encoding="utf-8")
    override = base / "prices.json"
    override.write_text(json.dumps(OVERRIDE, ensure_ascii=False), encoding="utf-8")

    old_catalog, old_price = usage.CATALOG_FILE, usage.PRICE_FILE
    usage.CATALOG_FILE, usage.PRICE_FILE = catalog, override
    try:
        table = usage.prices()["models"]
        assert table["demo-flash"]["cache_hit"]["peak"] == 0.01, "内置字段被覆盖了"
        assert table["demo-flash"]["output"]["peak"] == 2.0, "本机覆盖没生效"
        assert table["demo-flash"]["output"]["off_peak"] == 0.5, "没覆盖的兄弟字段丢了"
        assert table["demo-pro"]["cache_miss"]["peak"] == 3.0, "本机新增的模型没合进来"
        assert usage.price_of("demo-flash-1017") is not None, "前缀匹配坏了"

        override.unlink()  # 没有本机覆盖时，应当就是内置目录
        assert usage.prices()["models"]["demo-flash"]["output"]["peak"] == 1.0
    finally:
        usage.CATALOG_FILE, usage.PRICE_FILE = old_catalog, old_price


def test_price_lookup_prefers_provider_scope_then_global():
    base = _tmp()
    catalog = base / "catalog.json"
    catalog.write_text(
        json.dumps(
            {
                "match": "prefix",
                "providers": {
                    "api.example.com": {"models": {"demo-flash": {"output": {"peak": 9.0}}}}
                },
                "models": {
                    "demo-flash": {
                        "cache_hit": {"peak": 0.1, "off_peak": 0.1},
                        "cache_miss": {"peak": 0.2, "off_peak": 0.2},
                        "output": {"peak": 1.0, "off_peak": 1.0},
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    old_catalog, old_price = usage.CATALOG_FILE, usage.PRICE_FILE
    usage.CATALOG_FILE, usage.PRICE_FILE = catalog, base / "missing.json"
    try:
        assert usage.provider_of("https://api.example.com/v1") == "api.example.com"
        assert usage.provider_of("") == ""
        # 专属价按 host 匹配（子域也算），别的域名退回全局表
        assert usage.price_of("demo-flash", "api.example.com")["output"]["peak"] == 9.0
        assert usage.price_of("demo-flash", "edge.api.example.com")["output"]["peak"] == 9.0
        assert usage.price_of("demo-flash", "other.example.com")["output"]["peak"] == 1.0
        assert usage.price_of("demo-flash")["output"]["peak"] == 1.0
    finally:
        usage.CATALOG_FILE, usage.PRICE_FILE = old_catalog, old_price


def test_price_lookup_exact_mode_skips_prefix():
    base = _tmp()
    catalog = base / "catalog.json"
    catalog.write_text(
        json.dumps(
            {
                "match": "exact",
                "models": {"demo-flash": {"output": {"peak": 1.0, "off_peak": 1.0}}},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    old_catalog, old_price = usage.CATALOG_FILE, usage.PRICE_FILE
    usage.CATALOG_FILE, usage.PRICE_FILE = catalog, base / "missing.json"
    try:
        assert usage.price_of("demo-flash") is not None
        assert usage.price_of("demo-flash-1017") is None, "exact 模式不该再按前缀命中"
    finally:
        usage.CATALOG_FILE, usage.PRICE_FILE = old_catalog, old_price
