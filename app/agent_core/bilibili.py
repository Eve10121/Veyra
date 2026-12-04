"""看 B 站视频：抓标题、简介、标签、热门评论、弹幕，整理成她能"读过"的材料。

不下载视频本身，靠公开接口里的文字信号 + 封面信息来理解内容；
要看画面再配合 ffmpeg 抽帧（可选）。
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlencode

import httpx

logger = logging.getLogger("agent_core.bilibili")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": UA,
    "Referer": "https://www.bilibili.com/",
    "Accept": "application/json, text/plain, */*",
}

VIEW_API = "https://api.bilibili.com/x/web-interface/view"
REPLY_API = "https://api.bilibili.com/x/v2/reply"
DM_API = "https://api.bilibili.com/x/v1/dm/list.so"

BV_RE = re.compile(r"(BV[0-9A-Za-z]{10})")
AV_RE = re.compile(r"av(\d+)", re.IGNORECASE)
SHORT_RE = re.compile(r"https?://b23\.tv/[0-9A-Za-z]+")


class BiliError(RuntimeError):
    """看视频失败，message 可以直接给用户看。"""


@dataclass
class Video:
    bvid: str
    title: str
    desc: str
    owner: str
    duration: int
    tname: str
    aid: int
    cid: int
    pic: str = ""
    stat: dict[str, Any] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)
    danmaku: list[str] = field(default_factory=list)
    subtitle: list[str] = field(default_factory=list)


def parse_bvid(text: str) -> str | None:
    match = BV_RE.search(text or "")
    return match.group(1) if match else None


def parse_av(text: str) -> int | None:
    match = AV_RE.search(text or "")
    return int(match.group(1)) if match else None


def short_link(text: str) -> str | None:
    match = SHORT_RE.search(text or "")
    return match.group(0) if match else None


def format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    minute, second = divmod(seconds, 60)
    hour, minute = divmod(minute, 60)
    if hour:
        return f"{hour}小时{minute}分"
    if minute:
        return f"{minute}分{second}秒"
    return f"{second}秒"


def format_count(value: Any) -> str:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return str(value)
    if number >= 10000:
        return f"{number / 10000:.1f}万"
    return str(number)


def _decompress(raw: bytes) -> bytes:
    """弹幕接口返回的常常是裸 deflate 流。"""
    for wbits in (-zlib.MAX_WBITS, zlib.MAX_WBITS | 32):
        try:
            return zlib.decompress(raw, wbits)
        except zlib.error:
            continue
    return raw


def parse_danmaku(xml_bytes: bytes, limit: int = 30) -> list[str]:
    try:
        root = ET.fromstring(_decompress(xml_bytes))
    except ET.ParseError:
        return []
    out: list[str] = []
    for node in root.iter("d"):
        text = (node.text or "").strip()
        if text:
            out.append(text)
        if len(out) >= limit:
            break
    return out


class BiliClient:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client
        self._owns = client is None

    async def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(20.0, connect=10.0), headers=HEADERS
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and self._owns:
            await self._client.aclose()
            self._client = None

    async def _get_json(self, url: str, params: dict[str, Any]) -> dict:
        client = await self._http()
        try:
            response = await client.get(url, params=params)
        except httpx.HTTPError as exc:
            raise BiliError(f"连不上 B 站：{exc}") from exc
        if response.status_code != 200:
            raise BiliError(f"B 站返回 HTTP {response.status_code}")
        try:
            return response.json()
        except ValueError as exc:
            raise BiliError("B 站返回的不是 JSON") from exc

    async def resolve(self, text: str) -> tuple[str | None, int | None]:
        """从各种输入里找出 BV 号或 av 号，短链接会跟一次跳转。"""
        bvid = parse_bvid(text)
        if bvid:
            return bvid, None
        av = parse_av(text)
        if av:
            return None, av

        link = short_link(text)
        if link:
            client = await self._http()
            try:
                response = await client.get(link, follow_redirects=True)
            except httpx.HTTPError as exc:
                raise BiliError(f"短链接打不开：{exc}") from exc
            return parse_bvid(str(response.url)), parse_av(str(response.url))
        return None, None

    async def fetch(self, text: str, *, comment_limit: int = 8, dm_limit: int = 30) -> Video:
        bvid, av = await self.resolve(text)
        if not bvid and not av:
            raise BiliError("没认出视频链接，发个 b23.tv 短链或者 BV 号给我")

        params: dict[str, Any] = {"bvid": bvid} if bvid else {"aid": av}
        payload = await self._get_json(VIEW_API, params)
        if payload.get("code") != 0:
            raise BiliError(f"B 站说：{payload.get('message') or '视频取不到'}")
        data = payload.get("data") or {}

        pages = data.get("pages") or []
        cid = int((pages[0] or {}).get("cid") or data.get("cid") or 0)

        video = Video(
            bvid=str(data.get("bvid") or bvid or ""),
            title=str(data.get("title") or "").strip(),
            desc=str(data.get("desc") or "").strip(),
            owner=str((data.get("owner") or {}).get("name") or ""),
            duration=int(data.get("duration") or 0),
            tname=str(data.get("tname") or ""),
            aid=int(data.get("aid") or 0),
            cid=cid,
            pic=str(data.get("pic") or ""),
            stat=dict(data.get("stat") or {}),
            tags=[str(t) for t in (data.get("tag") or []) if t] if isinstance(data.get("tag"), list) else [],
        )

        if video.aid and comment_limit:
            video.comments = await self._comments(video.aid, comment_limit)
        if video.cid and dm_limit:
            video.danmaku = await self._danmaku(video.cid, dm_limit)

        subtitle_url = ""
        for item in ((data.get("subtitle") or {}).get("list") or []):
            url = str(item.get("subtitle_url") or "")
            if url:
                subtitle_url = url
                break
        if subtitle_url:
            video.subtitle = await self._subtitle(subtitle_url)
        return video

    async def _subtitle(self, url: str, limit: int = 40) -> list[str]:
        if url.startswith("//"):
            url = "https:" + url
        client = await self._http()
        try:
            response = await client.get(url)
        except httpx.HTTPError:
            return []
        if response.status_code != 200:
            return []
        try:
            data = response.json()
        except ValueError:
            return []
        out: list[str] = []
        for line in (data.get("body") or [])[:limit]:
            text = str(line.get("content") or "").strip()
            if text:
                out.append(text)
        return out

    async def _comments(self, aid: int, limit: int) -> list[str]:
        try:
            payload = await self._get_json(
                REPLY_API, {"type": 1, "oid": aid, "sort": 2, "ps": limit}
            )
        except BiliError:
            return []
        if payload.get("code") != 0:
            return []
        replies = (payload.get("data") or {}).get("replies") or []
        out: list[str] = []
        for item in replies[:limit]:
            text = ((item.get("content") or {}).get("message") or "").strip()
            if text:
                out.append(text[:80])
        return out

    async def _danmaku(self, cid: int, limit: int) -> list[str]:
        client = await self._http()
        try:
            response = await client.get(DM_API, params={"oid": cid})
        except httpx.HTTPError:
            return []
        if response.status_code != 200:
            return []
        return parse_danmaku(response.content, limit)


NAV_API = "https://api.bilibili.com/x/web-interface/nav"
RCMD_API = "https://api.bilibili.com/x/web-interface/wbi/index/top/feed/rcmd"

# wbi 签名用的固定混淆表（B 站前端写死的）
MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
]


def _filename_key(url: str) -> str:
    """从 wbi 的图片地址里抠出 key：.../7cd084941338484aae1ad9425b84077c.png"""
    name = (url or "").rsplit("/", 1)[-1]
    return name.split(".", 1)[0]


def mixin_key(img_url: str, sub_url: str) -> str:
    raw = _filename_key(img_url) + _filename_key(sub_url)
    if len(raw) < 64:
        return ""
    return "".join(raw[index] for index in MIXIN_KEY_ENC_TAB)[:32]


def sign_params(params: dict[str, Any], key: str, wts: int) -> dict[str, str]:
    """按 B 站规则排序、过滤特殊字符、拼 wts，再算 w_rid。"""
    if not key:
        return {k: str(v) for k, v in params.items()}
    cleaned = {
        str(k): "".join(ch for ch in str(v) if ch not in "!'()*")
        for k, v in params.items()
    }
    cleaned["wts"] = str(wts)
    query = urlencode(sorted(cleaned.items()))
    cleaned["w_rid"] = hashlib.md5((query + key).encode()).hexdigest()
    return cleaned


class BiliAccount:
    """带登录态的 B 站客户端：取推荐流用。只读，不上报播放行为。"""

    def __init__(
        self,
        settings,
        *,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings
        self._client = client
        self._owns = client is None
        self._clock = clock
        self._key = ""
        self._key_at = 0.0

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.settings, "bili_sessdata", ""))

    def cookie_header(self) -> str:
        pairs = {
            "SESSDATA": getattr(self.settings, "bili_sessdata", ""),
            "bili_jct": getattr(self.settings, "bili_jct", ""),
            "buvid3": getattr(self.settings, "bili_buvid3", ""),
        }
        return "; ".join(f"{k}={v}" for k, v in pairs.items() if v)

    async def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(20.0, connect=10.0),
                headers={**HEADERS, "Cookie": self.cookie_header()},
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and self._owns:
            await self._client.aclose()
            self._client = None

    async def _get(self, url: str, params: dict[str, Any]) -> dict:
        client = await self._http()
        try:
            response = await client.get(url, params=params)
        except httpx.HTTPError as exc:
            raise BiliError(f"连不上 B 站：{exc}") from exc
        if response.status_code == 412:
            raise BiliError("被 B 站拦了（412），先歇一会儿再试")
        if response.status_code != 200:
            raise BiliError(f"B 站返回 HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise BiliError("B 站返回的不是 JSON") from exc
        if payload.get("code") not in (0, None):
            raise BiliError(f"B 站说：{payload.get('message') or payload.get('code')}")
        return payload.get("data") or {}

    async def nav(self) -> dict:
        return await self._get(NAV_API, {})

    async def signed_key(self) -> str:
        if self._key and self._clock() - self._key_at < 600:
            return self._key
        data = await self.nav()
        wbi = data.get("wbi_img") or {}
        self._key = mixin_key(str(wbi.get("img_url") or ""), str(wbi.get("sub_url") or ""))
        self._key_at = self._clock()
        return self._key

    async def signed_get(self, url: str, params: dict[str, Any]) -> dict:
        key = await self.signed_key()
        signed = sign_params(params, key, int(self._clock()))
        return await self._get(url, signed)

    async def recommend(self, limit: int = 5) -> list[dict]:
        params = {
            "web_location": 1430654,
            "y_num": limit,
            "fresh_type": 3,
            "feed_version": "V8",
            "fresh_idx": 1,
            "fresh_idx_1h": 1,
            "homepage_ver": 1,
            "last_y_num": 0,
            "screen": "1920-1080",
            "brush": 0,
        }
        data = await self.signed_get(RCMD_API, params)
        items = data.get("item") or []
        out: list[dict] = []
        for item in items:
            bvid = str(item.get("bvid") or "")
            if not bvid:
                continue
            out.append(
                {
                    "bvid": bvid,
                    "title": str(item.get("title") or ""),
                    "owner": str((item.get("owner") or {}).get("name") or ""),
                    "duration": int(item.get("duration") or 0),
                    "view": (item.get("stat") or {}).get("view"),
                }
            )
            if len(out) >= limit:
                break
        return out


def digest(video: Video) -> str:
    """把视频整理成她能读的一段材料。"""
    lines = [f"标题：{video.title}"]
    meta = [f"UP主：{video.owner}", f"分区：{video.tname}", f"时长：{format_duration(video.duration)}"]
    lines.append("｜".join(part for part in meta if part and not part.endswith("：")))

    stat = video.stat
    if stat:
        lines.append(
            "数据：播放 {0}｜点赞 {1}｜评论 {2}｜弹幕 {3}".format(
                format_count(stat.get("view")),
                format_count(stat.get("like")),
                format_count(stat.get("reply")),
                format_count(stat.get("danmaku")),
            )
        )
    if video.desc:
        lines.append(f"简介：{video.desc[:200]}")
    if video.subtitle:
        lines.append("字幕节选：" + " ".join(video.subtitle[:20])[:300])
    if video.comments:
        lines.append("热门评论：")
        lines.extend(f"- {item}" for item in video.comments)
    if video.danmaku:
        lines.append("弹幕里在刷：" + "、".join(video.danmaku[:20]))
    return "\n".join(lines)
