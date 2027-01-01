r"""界面偏好：语言、字号、语音与全局热键，存 `data\config\ui.json`。

与 `config_overlay` 分开是因为它只影响界面和输入方式，不影响 agent 内核行为；
删掉这个文件就回到默认值。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from paths import CONFIG_DIR, DATA_DIR

from services import i18n_packs, live2d_models

FILE = CONFIG_DIR / "ui.json"
FONTS_DIR = DATA_DIR / "fonts"
FONT_MIMES: dict[str, str] = {
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
}
_FONT_LABELS: dict[str, str] = {
    "LXGWWenKaiGBScreen": "霞鹜文楷屏幕阅读版",
    "LXGWWenKaiScreen": "霞鹜文楷屏幕阅读版（通用）",
    "LXGWWenKaiMonoGBScreen": "霞鹜文楷等宽屏幕版",
    "LXGWWenKaiMonoScreen": "霞鹜文楷等宽屏幕版（通用）",
}


def discover_fonts(fonts_dir: Path | None = None) -> list[dict[str, str]]:
    """扫描 data\\fonts 下的本地字体文件（不进仓库，用户放入即自动识别）。"""
    root = fonts_dir or FONTS_DIR
    if not root.is_dir():
        return []
    found: list[dict[str, str]] = []
    for item in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not item.is_file():
            continue
        if item.suffix.lower() not in FONT_MIMES:
            continue
        found.append({
            "file": item.name,
            "label": _FONT_LABELS.get(item.stem, item.stem),
        })
    return found


def resolve_font(filename: str, fonts_dir: Path | None = None) -> tuple[Path, str] | None:
    """按单段文件名解析本地字体路径与 MIME，拒绝任何路径穿越。"""
    name = (filename or "").strip()
    if not name or "/" in name or "\\" in name or ".." in name or Path(name).name != name:
        return None
    mime = FONT_MIMES.get(Path(name).suffix.lower())
    if not mime:
        return None
    root = (fonts_dir or FONTS_DIR).resolve()
    target = (root / name).resolve()
    if target.parent != root or not target.is_file():
        return None
    return target, mime

DEFAULTS: dict[str, Any] = {
    # zh 是原文；en 走 app.js 的老字典；其余代码要装语言包（见 services\i18n_packs.py）
    "language": "zh",
    "font_size": "normal",  # small | normal | large
    "font_family": "",      # 空 = 系统默认；非空 = data\fonts 下的单段字体文件名
    "voice_enabled": False,
    "voice_mode": "hold",  # hold | toggle
    "voice_auto_send": True,
    "talk_hotkey": "LeftAlt*2",
    "type_hotkey": "LeftCtrl*2",
    "pet_enabled": False,   # 是否显示桌面上的桌宠窗（习惯面板里开关）
    # 摸/戳/甩之后要不要让她开口（Step 2.3）：
    #   poke   = 只有被戳才回应（默认，省 token）
    #   all    = 戳 / 摸头 / 甩出 都回应
    #   silent = 只做动作，始终不发言
    "pet_interact_mode": "poke",
    # 桌宠气泡的两个倍率，对应 Coopanion 的 --bubble-font / --bubble-size。
    # 1.0 = 基准（字号 14.5 CSS px、卡片最宽 300 CSS px）；超出范围会被夹住。
    "pet_bubble_font": 1.0,
    "pet_bubble_width": 1.0,
    # 桌宠多大（逻辑像素 DIP 宽）。改它会重开桌宠窗——窗宽是宿主启动时定的，没有热重载入口。
    # 150 小 / 200 默认 / 280 大（宿主再按真实 DPI 缩放成物理像素）
    "pet_width": 200,
    # 允许桌宠待机时自主走动（默认开启；右键菜单也可一键切换）
    "pet_roam_enabled": True,
    # 用哪套形象：assets\live2d\ 下的目录名，或 "__rig__"（分件形象，默认）。
    # 改它同样会重开桌宠；目录不在了就退回默认立绘（见 services\live2d_models.py）。
    "pet_model": live2d_models.RIG,
    # PC 电脑操作（Phase 4）：**默认关闭**。读它的是 services\cua_win32.py。
    #   off            什么都不给（工具都不暴露）
    #   ask-each-turn  每次看屏/动手都问（保留旧配置键）
    #   ask-once       看屏不问，第一次动鼠标键盘要点头（点头后 30 分钟有效）
    #   never-ask      不问
    "cua_permission": "off",
    "cua_images": True,  # 关闭后只读控件文本，禁用电脑截图和图像观察
    # 高危工具（关程序、游戏脚本、写文件、桌面键鼠 / risk=confirm）执行前是否弹「允许/拒绝」。
    # 默认 false：跟 2026-12-06 起的免确认行为一致；在 习惯 → 电脑操作 打开。
    "tool_confirm_prompt": False,
    # 顶栏显示的名字。留空 = 用人设里的角色名（【角色名字】那行）。
    # 只影响界面，不改提示词、不改窗口标题（标题被打字热键依赖着，动不得）。
    "bot_nickname": "",
    # 桌面端更新弹窗：用户点过「不再提醒」的版本（只压这一版，新版本会再提醒）
    "update_skip_version": "",
    # 界面配色：浅色/深色各一套预设（见 styles/themes.css 的 :root[data-mode][data-theme]）
    "theme_mode": "light",   # light | dark | system
    "theme_light": "studio",
    "theme_dark": "studio",
    # 自定义主色，形如 "#3b6ef6"；非空时压过预设
    "theme_accent": "",
    # 聊天气泡（2026-11-28）：
    #   accent   = 跟主题色（默认，主题里那套渐变）
    #   solid    = 单色（用 bubble_color，空的话用主题色）
    #   gradient = 同色渐变（bubble_color → 压暗 28%）
    "bubble_style": "accent",
    # 气泡自定义色；空串 = 跟着主题色算
    "bubble_color": "",
    # 渐变终点色（旧字段，保留给老配置读，新代码用 bubble_stops）
    "bubble_color2": "",
    # 渐变站点："#4f556d@0,#ff8a3d@100"（2~6 个，位置 0~100）；空 = 用气泡色自动压暗
    "bubble_stops": "",
    # 聊天区纹理：空 = 没有；dots/grid/diagonal/paper 见 styles/themes.css 的 --tex-* 定义
    "chat_texture": "",
    # 纹理透明度（0~80，60 以上明显但不至于盖住字）
    "chat_texture_opacity": 30.0,
    # 聊天背景：空 = 跟主题；solid = 单色；gradient = 站点渐变
    "chat_bg_style": "",
    "chat_bg_color": "",
    # 背景渐变站点，格式同 bubble_stops
    "chat_bg_stops": "",
    # 渐变角度（0~360，默认 135 = 左上到右下）
    "bubble_angle": 135.0,
    "chat_bg_angle": 135.0,
    # 手机/平板访问：开一个额外的 0.0.0.0 监听（见 services/remote_access.py）。
    # 默认关闭；开了以后只放行本机/局域网/Tailscale 的 Host，API 仍要令牌。
    "remote_access": False,
    # 手机地址：留空 = 用自动探测的（Tailscale / 局域网）。填了就按这个显示/复制，
    # 探测出来的地址不对（多网卡、虚拟网卡、域名）时用它兜底。
    "remote_url": "",
    # 桌宠轻量情境感知（Windows 专属，默认关闭 Opt-in，只读进程名映射分类，绝不截图）：
    "context_watch_enabled": False,
    "context_focus_minutes": 90.0,
    "context_night_hour": "23:30",
    "context_use_llm": False,
    "context_apps": "",
}

# 数值型偏好：取值范围。超界夹住而不是报错——滑块永远在范围内，手改 json 也别炸。
RANGES: dict[str, tuple[float, float]] = {
    "pet_bubble_font": (0.7, 1.6),
    "pet_bubble_width": (0.7, 1.6),
    "pet_width": (120, 360),
    "chat_texture_opacity": (0.0, 80.0),
    "bubble_angle": (0.0, 360.0),
    "chat_bg_angle": (0.0, 360.0),
    "context_focus_minutes": (45.0, 180.0),
}

# 配色预设：浅色/深色共用同一组 id，CSS 里各自给背景和主色
PALETTES = ("studio", "original", "canopy", "current", "hearth", "orchid", "classic")
# 渐变站点：一个站点 = #rrggbb@位置（位置 0~100 的整数）
_STOP_RE = re.compile(r"#[0-9a-f]{6}@(?:100|[1-9]?\d)")
# 老版本只有 theme_palette（sea/mint/...），第一次读时映射到新的浅色 id
OLD_THEME_MAP = {
    "sea": "studio",
    "mint": "current",
    "amber": "hearth",
    "violet": "orchid",
    "mono": "classic",
}

CHOICES: dict[str, tuple] = {
    # language 不在这里：它由语言包目录动态决定，见 clean() 里那一段
    "font_size": ("small", "normal", "large"),
    "bubble_style": ("accent", "solid", "gradient"),
    # 空串 = 不铺纹理
    "chat_texture": ("", "dots", "grid", "diagonal", "paper"),
    # 空串 = 跟主题
    "chat_bg_style": ("", "solid", "gradient"),
    "voice_mode": ("hold", "toggle"),
    "pet_interact_mode": ("poke", "all", "silent"),
    "talk_hotkey": ("LeftAlt*2", "F8", "Ctrl+Space", "off"),
    "type_hotkey": ("LeftCtrl*2", "Alt+Space", "off"),
    "cua_permission": ("off", "ask-each-turn", "ask-once", "never-ask"),
    "theme_mode": ("light", "dark", "system"),
    "theme_light": PALETTES,
    "theme_dark": PALETTES,
}

# 字号映射到根字号，页面用 rem/em 跟着缩放
FONT_SCALE = {"small": "14px", "normal": "15px", "large": "17px"}


def _read() -> dict:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def clean(updates: dict) -> tuple[dict, list[str]]:
    values: dict[str, Any] = {}
    errors: list[str] = []
    for key, raw in (updates or {}).items():
        if raw is None or key not in DEFAULTS:
            continue
        if key in {"voice_enabled", "voice_auto_send", "pet_enabled", "pet_roam_enabled",
                   "remote_access", "tool_confirm_prompt", "cua_images", "context_watch_enabled", "context_use_llm"}:
            # 别用 bool("false")（那是 True）；字符串按常见写法判断
            if isinstance(raw, str):
                values[key] = raw.strip().lower() in {"1", "true", "yes", "on"}
            else:
                values[key] = bool(raw)
            continue
        if key in RANGES:
            # 数值型：能转就转，超界夹住，保留两位（滑块步长 0.05）
            try:
                number = float(raw)
            except (TypeError, ValueError):
                errors.append(f"{key} 要是数字")
                continue
            low, high = RANGES[key]
            values[key] = round(min(high, max(low, number)), 2)
            continue
        if key == "bot_nickname":
            # 自由文本：去掉换行/控制字符，最长 16 个字
            text = "".join(ch for ch in str(raw) if ch.isprintable()).strip()
            values[key] = text[:16]
            continue
        if key == "update_skip_version":
            # 版本号：只记用户点过「不再提醒」的那一版
            values[key] = "".join(ch for ch in str(raw) if ch.isprintable()).strip()[:32]
            continue
        if key == "remote_url":
            # 自由文本：手机访问地址（可以填局域网 / Tailscale / 域名），最长 500
            text = "".join(ch for ch in str(raw) if ch.isprintable()).strip()
            values[key] = text[:500]
            continue
        if key == "context_night_hour":
            text = str(raw).strip()
            if not re.fullmatch(r"(?:[01]?\d|2[0-3]):[0-5]\d", text):
                errors.append("context_night_hour 要是 HH:MM 格式（如 23:30）")
                continue
            values[key] = text
            continue
        if key == "context_apps":
            text = "".join(ch for ch in str(raw) if ch.isprintable()).strip()
            values[key] = text[:300]
            continue
        if key == "theme_accent":
            # 只收 #rrggbb；空串表示「用预设」
            text = str(raw).strip().lower()
            if not text:
                values[key] = ""
                continue
            if not re.fullmatch(r"#[0-9a-f]{6}", text):
                errors.append("theme_accent 要是 #rrggbb 形式")
                continue
            values[key] = text
            continue
        if key in {"bubble_stops", "chat_bg_stops"}:
            # 渐变站点：2~6 段 "#rrggbb@0~100"，逗号分隔；空串表示"自动"
            text = "".join(ch for ch in str(raw) if not ch.isspace()).lower()
            if not text:
                values[key] = ""
                continue
            parts = [part for part in text.split(",") if part]
            if not (2 <= len(parts) <= 6) or not all(_STOP_RE.fullmatch(p) for p in parts):
                errors.append(f"{key} 要像 #4f556d@0,#ff8a3d@100 这样（2~6 段）")
                continue
            values[key] = ",".join(parts)
            continue
        if key in {"bubble_color", "bubble_color2", "chat_bg_color"}:
            # 同 theme_accent：只收 #rrggbb，空串表示「跟主题色 / 自动压暗」
            text = str(raw).strip().lower()
            if not text:
                values[key] = ""
                continue
            if not re.fullmatch(r"#[0-9a-f]{6}", text):
                errors.append(f"{key} 要是 #rrggbb 形式")
                continue
            values[key] = text
            continue
        if key == "pet_model":
            # 形象 id 是动态的（扫 assets\live2d），不适合塞进 CHOICES：
            # 这里只做"是不是个安全的目录名"，真存不存在由 live2d_models.exists() 兜底
            text = str(raw).strip()
            if text and not live2d_models.SAFE_ID.match(text) and text != live2d_models.STATIC:
                errors.append("pet_model 只能填模型目录名")
                continue
            values[key] = text or live2d_models.STATIC
            continue
        if key == "font_family":
            name = str(raw).strip()
            if not name:
                values[key] = ""
            elif "/" in name or "\\" in name or ".." in name or Path(name).name != name:
                errors.append("font_family 只能是单段字体文件名")
            elif Path(name).suffix.lower() not in FONT_MIMES:
                errors.append("font_family 仅支持 ttf / otf / woff2 / woff")
            else:
                values[key] = name
            continue
        if key == "language":
            # 语言代码由语言包目录决定（内置 app\i18n + 用户 data\i18n）；
            # 认不出来的代码不落盘，免得下次启动下拉框显示一个空值
            code = str(raw).strip()
            if i18n_packs.exists(code):
                values[key] = code
            else:
                errors.append("language 只能是已安装的语言包")
            continue
        text = str(raw).strip()
        if text not in CHOICES[key]:
            errors.append(f"{key} 只能是 {' / '.join(CHOICES[key])}")
            continue
        values[key] = text
    return values, errors


def load() -> dict:
    values = dict(DEFAULTS)
    raw = _read()
    legacy = raw.get("theme_palette")
    if isinstance(legacy, str):
        # 老配置只有 theme_palette；第一次读时映射成新的浅色/深色 id
        raw.setdefault("theme_light", OLD_THEME_MAP.get(legacy, DEFAULTS["theme_light"]))
        raw.setdefault("theme_dark", OLD_THEME_MAP.get(legacy, DEFAULTS["theme_dark"]))
    # 第五轮短暂用过的 sky（原浅蓝配色）已并回 studio；旧配置照常按 studio 读取。
    for key in ("theme_light", "theme_dark"):
        if raw.get(key) == "sky":
            raw[key] = "studio"
    legacy_width = raw.get("pet_width")
    if legacy_width is not None:
        try:
            old_w = float(legacy_width)
        except (TypeError, ValueError):
            old_w = None
        if old_w is not None and old_w > RANGES["pet_width"][1]:
            low, high = RANGES["pet_width"]
            raw["pet_width"] = int(max(low, min(high, round(old_w / 1.5))))
    stored, _ = clean(raw)
    values.update(stored)
    return values


def save(updates: dict) -> dict:
    values, errors = clean(updates)
    if errors:
        raise ValueError("；".join(errors))
    merged = load()
    revoke = any(key in values and values[key] != merged.get(key)
                 for key in ("cua_permission", "cua_images", "tool_confirm_prompt"))
    merged.update(values)
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, FILE)
    if revoke:
        from services import desktop_policy

        desktop_policy.revoke()
    return merged


def describe() -> dict:
    values = load()
    return {
        "values": values,
        "font_px": FONT_SCALE.get(values["font_size"], FONT_SCALE["normal"]),
        "options": {
            # 语言下拉的选项就是「装了的语言包」；前端不用再写死一份
            "language": [item["code"] for item in i18n_packs.discover()],
            "font_size": list(CHOICES["font_size"]),
            "voice_mode": list(CHOICES["voice_mode"]),
            "talk_hotkey": list(CHOICES["talk_hotkey"]),
            "type_hotkey": list(CHOICES["type_hotkey"]),
            # 电脑操作的档位给面板做下拉；默认值也在里面，前端不用再写一份
            "cua_permission": list(CHOICES["cua_permission"]),
            "pet_interact_mode": list(CHOICES["pet_interact_mode"]),
            "theme_mode": list(CHOICES["theme_mode"]),
            "bubble_style": list(CHOICES["bubble_style"]),
            "chat_texture": list(CHOICES["chat_texture"]),
            "chat_bg_style": list(CHOICES["chat_bg_style"]),
            "theme_light": list(PALETTES),
            "theme_dark": list(PALETTES),
            "palettes": list(PALETTES),
        },
        # 滑块的 min/max 由后端给，免得 HTML 和校验两头写死后对不上
        "ranges": {key: {"min": low, "max": high} for key, (low, high) in RANGES.items()},
        # 可选的桌宠形象（前端下拉直接用；静态图永远在里面当兜底）
        "models": live2d_models.discover(),
        # data\fonts 下的本地字体（前端下拉直接用，不进仓库）
        "fonts": discover_fonts(),
        # 桌宠窗口目前仅支持 Windows（WebView2 宿主），Linux / macOS 暂未上线
        "pet_supported": os.name == "nt",
        # 语言包：当前语言 + 装了哪些（label 是母语名，count 是已翻条数）
        "i18n": {
            "current": values["language"],
            "packs": i18n_packs.discover(),
        },
        "path": str(FILE),
    }
