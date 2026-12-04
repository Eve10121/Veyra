from __future__ import annotations

import httpx

from agent_core.bilibili import (
    BiliClient,
    BiliError,
    format_count,
    format_duration,
    parse_bvid,
    parse_danmaku,
    digest,
)
from tests.support import raises
from tests.support_agent import AgentHarness, FakeLLM, make_stimulus

VIEW = {
    "code": 0,
    "data": {
        "bvid": "BV1xx411c7mD",
        "aid": 12345,
        "title": "做了一只电子宠物",
        "desc": "记录从零开始养一只电子鱼。",
        "duration": 754,
        "tname": "生活",
        "owner": {"name": "阿鱼"},
        "stat": {"view": 123456, "like": 2345, "reply": 67, "danmaku": 890},
        "pages": [{"cid": 999}],
    },
}

REPLY = {
    "code": 0,
    "data": {"replies": [{"content": {"message": "这条鱼好好养"}}]},
}

DANMAKU_XML = (
    '<?xml version="1.0" encoding="UTF-8"?><i><d p="1">太可爱了</d><d p="2">求教程</d></i>'
).encode("utf-8")


def handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if "view" in url:
        payload = dict(VIEW)
        payload["data"] = dict(VIEW["data"])
        payload["data"]["subtitle"] = {
            "list": [{"subtitle_url": "https://i0.hdslb.com/sub.json", "lan": "zh-CN"}]
        }
        return httpx.Response(200, json=payload)
    if "reply" in url:
        return httpx.Response(200, json=REPLY)
    if "dm/list" in url:
        return httpx.Response(200, content=DANMAKU_XML)
    if "sub.json" in url:
        return httpx.Response(
            200, json={"body": [{"content": "今天我们做一条鱼"}, {"content": "它会长大"}]}
        )
    return httpx.Response(404)


def build_client():
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        headers={"User-Agent": "test"},
    )
    return BiliClient(client=http), http


def test_parse_bvid_variants():
    assert parse_bvid("https://www.bilibili.com/video/BV1xx411c7mD?share=1") == "BV1xx411c7mD"
    assert parse_bvid("BV1xx411c7mD") == "BV1xx411c7mD"
    assert parse_bvid("没链接") is None


def test_format_duration_and_count():
    assert format_duration(45) == "45秒"
    assert format_duration(754) == "12分34秒"
    assert format_duration(3661) == "1小时1分"
    assert format_count(123456) == "12.3万"


async def test_fetch_collects_metadata_and_comments():
    client, http = build_client()
    video = await client.fetch("BV1xx411c7mD")
    await http.aclose()

    assert video.title == "做了一只电子宠物"
    assert video.owner == "阿鱼"
    assert video.cid == 999
    assert video.comments == ["这条鱼好好养"]
    assert video.danmaku == ["太可爱了", "求教程"]
    assert video.subtitle == ["今天我们做一条鱼", "它会长大"]


async def test_fetch_rejects_unknown_link():
    client, http = build_client()
    with raises(BiliError) as info:
        await client.fetch("随便说点什么")
    await http.aclose()
    assert "没认出" in str(info.value)


def test_digest_contains_key_parts():
    from agent_core.bilibili import Video

    video = Video(
        bvid="BV1xx411c7mD",
        title="做了一只电子宠物",
        desc="记录从零开始养一只电子鱼。",
        owner="阿鱼",
        duration=754,
        tname="生活",
        aid=1,
        cid=2,
        stat={"view": 123456, "like": 2345, "reply": 67, "danmaku": 890},
        comments=["这条鱼好好养"],
        danmaku=["太可爱了"],
    )
    text = digest(video)
    assert "做了一只电子宠物" in text
    assert "12分34秒" in text
    assert "这条鱼好好养" in text
    assert "太可爱了" in text


def build_harness(make_settings, bili=None):
    settings = make_settings(
        rate_limit_seconds=0, time_aware=False
    )
    return AgentHarness(settings, FakeLLM("好"), bili=bili)


def test_video_tool_is_offered(make_settings):
    harness = build_harness(make_settings)
    names = [t["function"]["name"] for t in harness.tools.schemas(make_stimulus("看这个"))]
    assert "watch_video" in names


async def test_watch_video_tool_returns_digest(make_settings):
    client, http = build_client()
    harness = build_harness(make_settings, bili=client)

    note, image, send = await harness.tools.run(
        {
            "function": {
                "name": "watch_video",
                "arguments": '{"url": "BV1xx411c7mD"}',
            }
        },
        make_stimulus("看这个"),
    )
    await http.aclose()

    assert "做了一只电子宠物" in note
    assert image is None and send is False
