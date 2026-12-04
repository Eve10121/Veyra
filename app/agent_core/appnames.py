"""常见 App 的中文名 → 包名。

她说「打开哔哩哔哩」时不一定知道包名，先查这张表，
查不到再去设备上 `pm list packages` 模糊匹配。
"""

from __future__ import annotations

ALIASES: dict[str, str] = {
    "哔哩哔哩": "tv.danmaku.bili",
    "b站": "tv.danmaku.bili",
    "bilibili": "tv.danmaku.bili",
    "哔哩": "tv.danmaku.bili",
    "微信": "com.tencent.mm",
    "wechat": "com.tencent.mm",
    "qq": "com.tencent.mobileqq",
    "qq音乐": "com.tencent.qqmusic",
    "抖音": "com.ss.android.ugc.aweme",
    "抖音极速版": "com.ss.android.ugc.aweme.lite",
    "快手": "com.smile.gifmaker",
    "小红书": "com.xingin.xhs",
    "微博": "com.sina.weibo",
    "知乎": "com.zhihu.android",
    "淘宝": "com.taobao.taobao",
    "支付宝": "com.eg.android.AlipayGphone",
    "京东": "com.jingdong.app.mall",
    "拼多多": "com.xunmeng.pinduoduo",
    "网易云": "com.netease.cloudmusic",
    "网易云音乐": "com.netease.cloudmusic",
    "酷安": "com.coolapk.market",
    "高德": "com.autonavi.minimap",
    "高德地图": "com.autonavi.minimap",
    "百度地图": "com.baidu.BaiduMap",
    "相机": "com.android.camera",
    "设置": "com.android.settings",
    "浏览器": "com.android.browser",
    "相册": "com.android.gallery3d",
    "图库": "com.android.gallery3d",
    "计算器": "com.android.calculator2",
    "时钟": "com.android.deskclock",
    "日历": "com.android.calendar",
    "文件管理": "com.android.documentsui",
    "应用商店": "com.android.vending",
}

# 模糊匹配时优先认这些关键字
HINTS = {
    "bili": "tv.danmaku.bili",
    "danmaku": "tv.danmaku.bili",
    "aweme": "com.ss.android.ugc.aweme",
    "weibo": "com.sina.weibo",
    "zhihu": "com.zhihu.android",
    "cloudmusic": "com.netease.cloudmusic",
    "wechat": "com.tencent.mm",
    "mobileqq": "com.tencent.mobileqq",
}


def normalize(text: str) -> str:
    return (text or "").strip().lower().replace(" ", "")


def lookup(name: str) -> str:
    """按中文名/英文名查包名，查不到返回空串。"""
    key = normalize(name)
    if not key:
        return ""
    direct = ALIASES.get(key)
    if direct:
        return direct
    for alias, package in ALIASES.items():
        if normalize(alias) == key:
            return package
    return ""


def guess_from_packages(name: str, packages: list[str]) -> str:
    """在设备已装应用里模糊找一个最像的。"""
    key = normalize(name)
    if not key:
        return ""
    for hint, package in HINTS.items():
        if hint in key and package in packages:
            return package
    # 再看包名里有没有包含这个关键词
    for package in packages:
        if key in package.lower():
            return package
    return ""
