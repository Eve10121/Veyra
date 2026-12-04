"""把网页端的两张图标做成 Android 的启动图标（普通 + 圆形 + 自适应前景）。

用法（用带 Pillow 的 Python）：
    python tools/make-icons.py

源图：
    app/web/static/icons/icon-512.png          普通 / 圆形图标
    app/web/static/icons/icon-maskable-512.png 自适应前景（已带底色和安全边距）
两张都是 tools/build-icon.ps1 从 assets/icon-source.png 生成的。
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT.parent / "app" / "web" / "static" / "icons"
SRC = ICONS / "icon-512.png"
FG_SRC = ICONS / "icon-maskable-512.png"
RES = ROOT / "android" / "app" / "src" / "main" / "res"

LEGACY = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
FOREGROUND = {"mdpi": 108, "hdpi": 162, "xhdpi": 216, "xxhdpi": 324, "xxxhdpi": 432}
# 自适应图标底色：和网页端 maskable 那张一致
BG = (246, 247, 249, 255)


def circular(img: Image.Image) -> Image.Image:
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).ellipse((0, 0, img.size[0] - 1, img.size[1] - 1), fill=255)
    out = img.copy()
    out.putalpha(mask)
    return out


def main() -> int:
    if not SRC.is_file():
        print(f"找不到源图：{SRC}（先跑 tools/build-icon.ps1）", file=sys.stderr)
        return 1
    src = Image.open(SRC).convert("RGBA")
    fg_src = Image.open(FG_SRC).convert("RGBA") if FG_SRC.is_file() else src
    print(f"源图 {src.size}，自适应前景 {fg_src.size}")

    for bucket, size in LEGACY.items():
        folder = RES / f"mipmap-{bucket}"
        folder.mkdir(parents=True, exist_ok=True)
        full = src.resize((size, size), Image.LANCZOS)
        full.save(folder / "ic_launcher.png")
        circular(full).save(folder / "ic_launcher_round.png")

        # 自适应前景：直接用 maskable 那张（底色 + 中间 78% 的画面），系统按形状裁
        fg = fg_src.resize((FOREGROUND[bucket], FOREGROUND[bucket]), Image.LANCZOS)
        fg.save(folder / "ic_launcher_foreground.png")
        print(f"  {bucket}: {size}px + 前景 {FOREGROUND[bucket]}px")

    color_xml = RES / "values" / "ic_launcher_background.xml"
    color_xml.parent.mkdir(parents=True, exist_ok=True)
    hexed = "#%02X%02X%02X" % BG[:3]
    color_xml.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<resources>\n"
        f'    <color name="ic_launcher_background">{hexed}</color>\n'
        "</resources>\n",
        encoding="utf-8",
    )
    print(f"底色写进 {color_xml.name}：{hexed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
