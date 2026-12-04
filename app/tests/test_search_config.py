"""搜索配置与自检（2026-11-28）。

为什么有这条测试
----------------
`web_search` 打的是**模型网关**的 `/tools/search`：DeepSeek 官方有，很多第三方网关没有。
2026-11-28 的现场：模型切到 opencode 网关，她照着记忆写了一篇 2000 字的「论文」，
一条出处都没有——因为搜索其实一直在 404，她收到「搜索失败」后就再也不搜了。

日志里的两条证据：
    POST https://api.deepseek.com/v1/tools/search        → 200 OK
    POST https://opencode.ai/inference/go/openai/v1/v1/tools/search → 404

注意那个 `/v1/v1/` —— 是拼接 bug。这里钉三件事：
1. `url_for` 拼出来的地址只会有一个 `/v1`；
2. 配置里允许覆盖「搜索接口地址 / 搜索 key」（否则换了模型就只能吃 404）；
3. 启动自检 `probe_search` 失败时只记日志、不抛异常（不能把启动搞挂）。
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

import agent_setup  # noqa: E402
import config_overlay  # noqa: E402
from agent_core.config import Settings  # noqa: E402
from agent_core.websearch import SearchClient  # noqa: E402


def _settings(**overrides) -> Settings:
    return replace(Settings(api_key="sk-test-1234567890"), **overrides)


def test_search_url_has_exactly_one_v1():
    deepseek = SearchClient(_settings(base_url="https://api.deepseek.com/v1"))
    assert deepseek.url_for("/tools/search") == "https://api.deepseek.com/v1/tools/search"

    gateway = SearchClient(_settings(base_url="https://opencode.ai/inference/go/openai/v1"))
    url = gateway.url_for("/tools/search")
    assert url == "https://opencode.ai/inference/go/openai/v1/tools/search"
    assert "/v1/v1/" not in url, url

    bare = SearchClient(_settings(base_url="https://api.deepseek.com"))
    assert bare.url_for("/tools/search") == "https://api.deepseek.com/v1/tools/search"


def test_search_endpoint_can_be_overridden_in_config():
    """换模型网关后，搜索要能单独指回一个支持 /tools/search 的服务。"""
    assert "search_base_url" in config_overlay.EDITABLE
    assert "search_api_key" in config_overlay.SECRET_KEYS

    base = _settings(base_url="https://opencode.ai/inference/go/openai/v1")
    patched = config_overlay.apply(
        base,
        {"search_base_url": "https://api.deepseek.com/v1"},
        {"search_api_key": "sk-search"},
    )
    client = SearchClient(patched)
    assert client.url_for("/tools/search") == "https://api.deepseek.com/v1/tools/search"
    assert patched.search_api_key == "sk-search"


def test_probe_search_never_raises():
    """自检失败只能写日志：不能让 build_agent 因为搜索坏了就启动不起来。"""
    real_search = SearchClient.search

    async def boom(self, query, **kwargs):
        raise RuntimeError("网关没有 /tools/search")

    SearchClient.search = boom
    try:
        # 有问题的网关地址：任何异常都必须被吞掉
        agent_setup.probe_search(_settings(base_url="http://127.0.0.1:9"), timeout=1.0)
    finally:
        SearchClient.search = real_search
    assert True
