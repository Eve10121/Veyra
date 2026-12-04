from __future__ import annotations

import httpx

from agent_core.bilibili import BiliAccount, BiliError, mixin_key, sign_params

from tests.support import raises

IMG = "https://i1.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png"
SUB = "https://i1.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac45.png"


def test_mixin_key_matches_reference():
    # B 站文档里那对示例 key 算出来的标准值
    assert mixin_key(IMG, SUB) == "ea1db124af3c7062474693fa704f4ff8"


def test_mixin_key_needs_both_parts():
    assert mixin_key("", "") == ""


def test_sign_params_filters_and_signs():
    signed = sign_params({"foo": "114", "bar": "514", "baz": "1919810"}, "key" * 8, 1700000000)
    assert signed["wts"] == "1700000000"
    assert len(signed["w_rid"]) == 32
    assert "foo" in signed


def test_sign_params_strips_special_chars():
    signed = sign_params({"q": "a!b'c(d)e*f"}, "k" * 32, 1)
    assert signed["q"] == "abcdef"


def build_account(make_settings, handler=None, **overrides):
    overrides.setdefault("bili_sessdata", "sess")
    overrides.setdefault("bili_jct", "jct")
    overrides.setdefault("bili_buvid3", "buv")
    settings = make_settings(**overrides)
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler or (lambda r: httpx.Response(200, json={"code": 0, "data": {}}))))
    return BiliAccount(settings, client=http, clock=lambda: 1700000000.0), http


def nav_handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if "nav" in url:
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "isLogin": True,
                    "uname": "鱼的小号",
                    "level_info": {"current_level": 5},
                    "wbi_img": {"img_url": IMG, "sub_url": SUB},
                },
            },
        )
    if "rcmd" in url:
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "item": [
                        {
                            "bvid": "BV1aa411c7aa",
                            "title": "第一条推荐",
                            "owner": {"name": "UP甲"},
                            "duration": 300,
                            "stat": {"view": 1000},
                        },
                        {"bvid": "", "title": "没有 bv 的条目"},
                    ]
                },
            },
        )
    return httpx.Response(404)


async def test_nav_reports_login(make_settings):
    account, http = build_account(make_settings, nav_handler)
    data = await account.nav()
    await http.aclose()
    assert data["isLogin"] is True


async def test_recommend_parses_items(make_settings):
    account, http = build_account(make_settings, nav_handler)
    items = await account.recommend(3)
    await http.aclose()
    assert len(items) == 1
    assert items[0]["bvid"] == "BV1aa411c7aa"
    assert items[0]["owner"] == "UP甲"


async def test_412_is_reported(make_settings):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(412)

    account, http = build_account(make_settings, handler)
    with raises(BiliError) as info:
        await account.nav()
    await http.aclose()
    assert "412" in str(info.value)


def test_account_disabled_without_session(make_settings):
    account = BiliAccount(make_settings(bili_sessdata=""))
    assert account.enabled is False
