"""天气扩展：open-meteo 的地理编码 + 预报，不需要 API key。

只用标准库；网络请求走系统代理设置（启动时已经清理过坏掉的 NO_PROXY 条目）。
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request

TIMEOUT = 8

# WMO 天气代码 → 中文（open-meteo 用的就是这套）
CODES = {
    0: "晴",
    1: "大致晴",
    2: "多云",
    3: "阴",
    45: "雾",
    48: "雾凇",
    51: "小毛毛雨",
    53: "毛毛雨",
    55: "大毛毛雨",
    61: "小雨",
    63: "中雨",
    65: "大雨",
    66: "冻雨",
    67: "强冻雨",
    71: "小雪",
    73: "中雪",
    75: "大雪",
    77: "雪粒",
    80: "阵雨",
    81: "强阵雨",
    82: "暴雨",
    85: "阵雪",
    86: "强阵雪",
    95: "雷雨",
    96: "雷雨伴冰雹",
    99: "强雷雨伴冰雹",
}


def _get_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "MineAgent/1.0"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def _geocode(city: str) -> dict | None:
    query = urllib.parse.urlencode(
        {"name": city, "count": 1, "language": "zh", "format": "json"}
    )
    data = _get_json(f"https://geocoding-api.open-meteo.com/v1/search?{query}")
    results = data.get("results") or []
    return results[0] if results else None


def _weather(lat: float, lon: float) -> dict:
    query = urllib.parse.urlencode(
        {
            "latitude": lat,
            "longitude": lon,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,"
            "weather_code,wind_speed_10m,precipitation",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
            "precipitation_probability_max",
            "timezone": "auto",
            "forecast_days": 3,
        }
    )
    return _get_json(f"https://api.open-meteo.com/v1/forecast?{query}")


def get_weather(ctx, city: str = "") -> str:
    city = str(city or "").strip() or str(ctx.config.get("default_city") or "").strip()
    if not city:
        return "不知道查哪个城市：告诉我城市名，或在扩展配置里填默认城市。"
    place = _geocode(city)
    if not place:
        return f"没找到「{city}」这个地方，换个说法试试？"
    name = place.get("name") or city
    admin = place.get("admin1") or ""
    data = _weather(float(place["latitude"]), float(place["longitude"]))

    current = data.get("current") or {}
    daily = data.get("daily") or {}
    code = int(current.get("weather_code") or 0)
    temp = current.get("temperature_2m")
    feels = current.get("apparent_temperature")
    rain = current.get("precipitation")
    wind = current.get("wind_speed_10m")

    lines = [f"{name}{('·' + admin) if admin else ''}现在{CODES.get(code, '天气不明')}"]
    if temp is not None:
        lines.append(f"气温 {temp}℃（体感 {feels}℃）")
    details = []
    if rain not in (None, 0):
        details.append(f"降水 {rain}mm")
    if wind is not None:
        details.append(f"风速 {wind}km/h")
    if details:
        lines.append("、".join(details))

    dates = daily.get("time") or []
    codes = daily.get("weather_code") or []
    highs = daily.get("temperature_2m_max") or []
    lows = daily.get("temperature_2m_min") or []
    rains = daily.get("precipitation_probability_max") or []
    labels = ["今天", "明天", "后天"]
    for index, day in enumerate(dates[:3]):
        label = labels[index] if index < len(labels) else day
        parts = [CODES.get(int(codes[index]) if index < len(codes) else 0, "")]
        if index < len(highs) and index < len(lows):
            parts.append(f"{lows[index]}~{highs[index]}℃")
        if index < len(rains) and rains[index] is not None:
            parts.append(f"降水概率 {rains[index]}%")
        lines.append(f"{label}：{'，'.join(part for part in parts if part)}")

    if rains and rains[0] is not None and float(rains[0]) >= 50:
        lines.append("出门记得带伞。")
    return "\n".join(lines)
