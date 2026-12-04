r"""常用站点的"首页"和"站内搜索"地址：给 `win_open_url` / `win_search` 用。

为什么要有它（2026-10-27 21:52 实机）：让模型"自己想办法打开 B 站"，它会在地址栏里**编一个视频链接**；
让它"搜美食视频"，它点进了 UP 主主页再按了个回车。这类需求本来就不该靠点坐标：
首页和站内搜索都是**固定 URL**，查表拼出来最稳。

只收常用站点；没收录的站让模型先 `win_open_url` 打开首页，再用页面里的搜索框。
"""

from __future__ import annotations

import logging
from urllib.parse import quote

logger = logging.getLogger("sites")

# 别名 → (站点名, 首页, 站内搜索模板)
_SITES: dict[str, tuple[str, str, str]] = {}
_TABLE: tuple[tuple[tuple[str, ...], str, str, str], ...] = (
    (("bilibili", "b站", "哔哩哔哩", "小破站"), "B站",
     "https://www.bilibili.com", "https://search.bilibili.com/all?keyword={q}"),
    (("baidu", "百度"), "百度", "https://www.baidu.com", "https://www.baidu.com/s?wd={q}"),
    (("bing", "必应"), "必应", "https://cn.bing.com", "https://cn.bing.com/search?q={q}"),
    (("google", "谷歌"), "谷歌", "https://www.google.com", "https://www.google.com/search?q={q}"),
    (("zhihu", "知乎"), "知乎", "https://www.zhihu.com", "https://www.zhihu.com/search?type=content&q={q}"),
    (("taobao", "淘宝"), "淘宝", "https://www.taobao.com", "https://s.taobao.com/search?q={q}"),
    (("jd", "京东"), "京东", "https://www.jd.com", "https://search.jd.com/Search?keyword={q}"),
    (("weibo", "微博"), "微博", "https://weibo.com", "https://s.weibo.com/weibo?q={q}"),
    (("youtube", "油管"), "YouTube", "https://www.youtube.com", "https://www.youtube.com/results?search_query={q}"),
    (("github",), "GitHub", "https://github.com", "https://github.com/search?q={q}"),
    (("douyin", "抖音"), "抖音", "https://www.douyin.com", "https://www.douyin.com/search/{q}"),
    (("xiaohongshu", "小红书"), "小红书", "https://www.xiaohongshu.com", "https://www.xiaohongshu.com/search_result?keyword={q}"),
    (("163", "网易云", "网易云音乐"), "网易云音乐", "https://music.163.com", "https://music.163.com/#/search/m/?s={q}"),
)
for _aliases, _name, _home, _search in _TABLE:
    for _alias in _aliases:
        _SITES[_alias.lower()] = (_name, _home, _search)


def site(name: str) -> tuple[str, str, str] | None:
    """站点名/别名 → (显示名, 首页, 搜索模板)；没收录返回 None。"""
    key = str(name or "").strip().lower()
    if not key:
        return None
    if key in _SITES:
        return _SITES[key]
    # 「打开哔哩哔哩官网」这种带尾巴的：按包含关系再找一轮
    for alias, entry in _SITES.items():
        if len(alias) >= 2 and alias in key:
            return entry
    return None


def known_sites() -> list[str]:
    """收录了哪些站（给报错时的提示用）。"""
    return sorted({entry[0] for entry in _SITES.values()})


def homepage_url(name: str) -> str | None:
    found = site(name)
    return found[1] if found else None


def search_url(name: str, keyword: str) -> str | None:
    """站内搜索地址；没收录或关键词为空返回 None。"""
    found = site(name)
    text = str(keyword or "").strip()
    if not found or not text:
        return None
    return found[2].format(q=quote(text, safe=""))


def normalize_url(raw: str) -> str | None:
    """把模型给的网址收拾成可打开的 URL：补 https://、挡住非 http(s) 的协议。"""
    text = str(raw or "").strip().strip('"').strip("'")
    if not text:
        return None
    if "://" not in text:
        if not text.startswith(("www.", "m.")) and "." not in text.split("/")[0]:
            return None
        text = "https://" + text
    scheme = text.split("://", 1)[0].lower()
    if scheme not in ("http", "https"):
        return None
    return text


__all__ = [
    "homepage_url",
    "known_sites",
    "normalize_url",
    "search_url",
    "site",
]
