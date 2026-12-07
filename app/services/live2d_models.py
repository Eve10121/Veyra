r"""桌宠形象清单：`assets\live2d\` 下有哪几套可切换的 Live2D 模型。

约定（都不满足就当没这个模型）：

    assets\live2d\
        models.json          {"example_model": "示例模型"}   ← 可选，显示名
        example_model\
            c_0120.model3.json                        ← 必须有一个
            c_0120.moc3
            c_0120.2048\texture_00.png …

**目录名就是要传给宿主的 id**（只允许字母数字下划线横线，避免命令行注入）。
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from paths import ASSETS_DIR, DATA_DIR, WORKSPACE

ROOT = ASSETS_DIR / "live2d"
SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
HOST_EXE = WORKSPACE / "runtime" / "webview" / "Veyra.exe"
PREVIEW_WIDTH = 420

# 「静态图」这个特殊值：老的静态立绘已经下线，现在等同于分件形象（见 host_webview）
STATIC = "__static__"

# 宿主兜底用的默认立绘（PNG）。分件形象不需要它；Live2D 那条路只用它算初始尺寸 /
# 渲染失败时兜底。旧的 figure.webp（最初那版角色原画）已删除，别再引用。
STATIC_FIGURE = ASSETS_DIR / "figure.png"

# 「分件形象」这个特殊值：读 pet.data.json，走宿主的分件渲染（不是 Live2D，也不是静态图）
RIG = "__rig__"
RIG_JSON_CANDIDATES = (
    ASSETS_DIR / "pet" / "rig" / "pet.data.json",      # 正式位置（以后搬进 assets 就优先用它）
    WORKSPACE / ".preview" / "pet.data.json",          # 现在的开发位置
)


def rig_json() -> Path | None:
    """分件形象的数据文件（pet.data.json）。找不到就返回 None。"""
    for path in RIG_JSON_CANDIDATES:
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


def _names() -> dict:
    """models.json 里的显示名；读不到就当空表。"""
    try:
        data = json.loads((ROOT / "models.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


# —— 形象包元数据 pet.json（格式见 assets\live2d\FORMAT.md）——
# 这里只做"读 + 白名单化"：文件是用户手改的，坏一个字段不能让整个形象页炸掉，
# 也不能让几 MB 的字符串塞进 /api/ui 的响应里。


def _pick_text(value, limit: int = 200) -> str:
    """字符串 / {"zh": "..."} / 别的语言键 → 一行字。其它类型当没有。"""
    if isinstance(value, str):
        return value.strip()[:limit]
    if isinstance(value, dict):
        for key in ("zh", "zh-Hans", "zh-CN", "en"):
            item = value.get(key)
            if isinstance(item, str) and item.strip():
                return item.strip()[:limit]
        for item in value.values():   # 兜底：第一个像样的字符串
            if isinstance(item, str) and item.strip():
                return item.strip()[:limit]
    return ""


def _credits(raw) -> list[dict]:
    out: list[dict] = []
    if not isinstance(raw, list):
        return out
    for item in raw[:6]:
        if isinstance(item, dict):
            name = _pick_text(item.get("name"), 80)
            role = _pick_text(item.get("role"), 20)
        elif isinstance(item, str):
            name, role = item.strip()[:80], ""
        else:
            continue
        if name:
            out.append({"role": role, "name": name})
    return out


def _poses(raw) -> dict:
    """姿势表：{"sit": {"expression": "脸红", "sink": 0.06, "breath": 1.25}}。"""
    out: dict[str, dict] = {}
    if not isinstance(raw, dict):
        return out
    for key, value in list(raw.items())[:12]:
        if not isinstance(key, str) or not SAFE_ID.match(key):
            continue
        if not isinstance(value, dict):
            continue
        entry: dict = {}
        expression = _pick_text(value.get("expression"), 40)
        if expression:
            entry["expression"] = expression
        for field in ("sink", "breath"):
            number = value.get(field)
            if isinstance(number, (int, float)) and not isinstance(number, bool):
                entry[field] = round(float(number), 3)
        if entry:
            out[key] = entry
    return out


def _vocab(raw) -> list[dict]:
    out: list[dict] = []
    if not isinstance(raw, list):
        return out
    for item in raw[:40]:
        if not isinstance(item, dict):
            continue
        expression = _pick_text(item.get("expression"), 40)
        vid = _pick_text(item.get("id"), 40) or expression
        if not vid:
            continue
        names = item.get("names")
        pretty: list[str] = []
        if isinstance(names, dict):
            for value in names.values():
                if isinstance(value, list):
                    pretty.extend(str(x) for x in value)
                elif isinstance(value, str):
                    pretty.append(value)
        elif isinstance(names, str):
            pretty.append(names)
        out.append(
            {
                "id": vid,
                "expression": expression,
                "names": [n.strip()[:20] for n in pretty if str(n).strip()][:6],
                "about": _pick_text(item.get("about"), 80),
            }
        )
    return out


def _can(raw) -> dict:
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    for key in ("expressions", "lipSync", "ask"):
        if isinstance(raw.get(key), bool):
            out[key] = raw[key]
    poses = raw.get("poses")
    if isinstance(poses, list):
        out["poses"] = [p for p in (str(x).strip()[:20] for x in poses[:12]) if p]
    return out


_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _png_size(path: Path) -> tuple[int, int] | None:
    """只读 PNG 头（IHDR）拿宽高，不解码。"""
    try:
        with path.open("rb") as fh:
            head = fh.read(24)
    except OSError:
        return None
    if len(head) < 24 or not head.startswith(_PNG_SIG):
        return None
    width = int.from_bytes(head[16:20], "big")
    height = int.from_bytes(head[20:24], "big")
    return (width, height) if width and height else None


def texture_megapixels(model_id: str) -> float:
    """这套模型的贴图加起来多少百万像素。

    桌宠是 **CPU 软件光栅化**，这个数直接决定每帧耗时（实测 5MP 的 Live2D 模型是 9.5ms/帧，
    155MP 的高清版是 40~135ms/帧）。形象页用它提示"这套会很卡"。
    """
    line = str(model_id or "").strip()
    if line == STATIC or not SAFE_ID.match(line):
        return 0.0
    folder = ROOT / line
    total = 0
    try:
        candidates = list(folder.glob("*.png")) + list(folder.glob("*/*.png"))
    except OSError:
        return 0.0
    for path in candidates:
        if path.name.lower().startswith(("preview", "thumb")):
            continue          # 预览图不算贴图
        size = _png_size(path)
        if size:
            total += size[0] * size[1]
    return round(total / 1e6, 1)


def meta(model_id: str) -> dict:
    """一套形象的元数据。没有 pet.json 就只给 id/name/空表（= 老行为）。

    `poses` 三态很重要：**None = 文件里没这段（桌宠用内置表）**，
    `{}` = 明确写了空表（这套模型没有姿势表情），有内容 = 按这张表来。
    """
    line = str(model_id or "").strip()
    empty = {
        "id": line,
        "name": str(_names().get(line) or line),
        "about": "",
        "credits": [],
        "license": "",
        "licenseUrl": "",
        "poses": None,
        "vocab": [],
        "can": {},
        "source": "none",
    }
    if line == STATIC or not SAFE_ID.match(line):
        return empty
    try:
        raw = json.loads((ROOT / line / "pet.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return empty
    if not isinstance(raw, dict):
        return empty
    result = dict(empty)
    result["source"] = "pet.json"
    result["name"] = _pick_text(raw.get("name"), 60) or empty["name"]
    result["about"] = _pick_text(raw.get("about"), 300)
    result["credits"] = _credits(raw.get("credits"))
    result["license"] = _pick_text(raw.get("license"), 60)
    result["licenseUrl"] = _pick_text(raw.get("licenseUrl"), 200)
    if "poses" in raw:
        result["poses"] = _poses(raw.get("poses"))
    result["vocab"] = _vocab(raw.get("vocab"))
    result["can"] = _can(raw.get("can"))
    return result


def discover() -> list[dict]:
    """[{"id","name","about","credits","license"}]，按目录名排序；分件形象在最前。

    2026-12-01：静态图（`__static__`）不再出现在列表里 —— 用户已改用分件形象，
    那张旧卡片只会占位置。`STATIC` 常量和 exists()/default_id() 的兜底保留，
    老配置里选了 `__static__` 的仍然能用（只是面板里不再显示）。
    """
    found = []
    if rig_json() is not None:
        # 名字走 assets\live2d\models.json 的 "__rig__" 键（和 Live2D 模型同一套改名方式）
        rig_name = str(_names().get(RIG) or "").strip() or "分件形象（新版）"
        found.append(
            {
                "id": RIG,
                "name": rig_name,
                "about": "Veyra 的分件骨骼形象：5 套表情、坐姿 / 行走 / 打盹、说话口型，过渡带眨眼遮罩。",
                "credits": [],
                "license": "",
                "expressions": 5,
                "poses": ["sit", "walk", "sleep"],
                "megapixels": 0.0,
            }
        )
    if not ROOT.is_dir():
        return found
    names = _names()
    try:
        entries = sorted(ROOT.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return found
    for entry in entries:
        try:
            if not entry.is_dir():
                continue
            if not any(entry.glob("*.model3.json")):
                continue
        except OSError:
            continue
        if not SAFE_ID.match(entry.name):
            continue
        info = meta(entry.name)
        heavy = texture_megapixels(entry.name)
        found.append(
            {
                "id": entry.name,
                "name": info["name"] if info["source"] == "pet.json" else str(
                    names.get(entry.name) or entry.name
                ),
                "about": info["about"],
                "credits": info["credits"],
                "license": info["license"],
                "expressions": len(info["vocab"]),
                "poses": sorted(info["poses"]) if info["poses"] else [],
                "megapixels": heavy,
            }
        )
    return found


def exists(model_id: str) -> bool:
    """这个 id 现在还能不能用（分件形象看 json 在不在；Live2D 看目录和 model3.json）。"""
    line = str(model_id or "").strip()
    if line == STATIC:
        # 老选项：有分件形象就等价于分件形象，没有才退回默认立绘 PNG
        return rig_json() is not None or STATIC_FIGURE.is_file()
    if line == RIG:
        return rig_json() is not None
    if not SAFE_ID.match(line):
        return False
    folder = ROOT / line
    try:
        return folder.is_dir() and any(folder.glob("*.model3.json"))
    except OSError:
        return False


def default_id() -> str:
    """默认用哪套：优先分件形象，其次第一套可用的 Live2D，都没有就静态兜底。"""
    items = discover()
    for item in items:
        if item["id"] == RIG:
            return RIG
    for item in items:
        if item["id"] != STATIC:
            return item["id"]
    return STATIC


_PREVIEW_CAPABLE: bool | None = None


def _supports_preview() -> bool:
    """宿主 exe 认不认 `--render-preview`。

    老版本的 exe 会把第一个参数当 URL 去开窗——那会让用户莫名其妙看到一个空窗口。
    所以调用前先扫一遍二进制里有没有这个字符串（UTF-16 和 ASCII 都查），查不到就不调。
    """
    global _PREVIEW_CAPABLE
    if _PREVIEW_CAPABLE is not None:
        return _PREVIEW_CAPABLE
    try:
        data = HOST_EXE.read_bytes()
    except OSError:
        _PREVIEW_CAPABLE = False
        return False
    marker = "--render-preview"
    _PREVIEW_CAPABLE = (
        marker.encode("utf-16-le") in data or marker.encode("ascii") in data
    )
    return _PREVIEW_CAPABLE


def _supports_rig_frame() -> bool:
    """宿主 exe 认不认 `--rig-frame`（分件形象的预览图靠它渲）。"""
    try:
        data = HOST_EXE.read_bytes()
    except OSError:
        return False
    marker = "--rig-frame"
    return marker.encode("utf-16-le") in data or marker.encode("ascii") in data


def _rig_static_preview() -> Path | None:
    """仓库里预渲染的静态缩略图（没有宿主时给面板用）。"""
    path = ASSETS_DIR / "pet" / "rig" / "preview.png"
    try:
        return path if path.is_file() and path.stat().st_size > 0 else None
    except OSError:
        return None


def _rig_preview() -> Path | None:
    """分件形象的预览图：用宿主的 `--rig-frame` 渲一张，缓存在 data\\cache\\pet。"""
    json_path = rig_json()
    if json_path is None:
        return None
    target = DATA_DIR / "cache" / "pet" / "rig-preview.png"
    try:
        if target.is_file() and target.stat().st_size > 0 and target.stat().st_mtime >= json_path.stat().st_mtime:
            return target
    except OSError:
        pass
    if not HOST_EXE.is_file() or not _supports_rig_frame():
        return None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [str(HOST_EXE), f"--rig-frame={json_path}", f"--dump-out={target}"],
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    try:
        return target if target.is_file() and target.stat().st_size > 0 else None
    except OSError:
        return None


def preview(model_id: str) -> Path | None:
    """预览图路径。没有 `preview.png` 就用宿主那个渲染器**现场渲一张**并缓存。

    为什么不在这里用 Python 重画：预览必须和桌宠上看到的一模一样，
    所以走同一个 C# 渲染器（`--render-preview` / `--rig-frame`），避免两套画法对不上。
    宿主不在（Linux / 便攜包）时退回仓库里那张静态 `preview.png`。
    """
    line = str(model_id or "").strip()
    if line == STATIC:
        # 旧静态立绘已下线：优先给分件形象的预览，再退回默认立绘 PNG
        return _rig_preview() or _rig_static_preview() or (
            STATIC_FIGURE if STATIC_FIGURE.is_file() else None
        )
    if line == RIG:
        return _rig_preview() or _rig_static_preview()
    if not exists(line):
        return None
    folder = ROOT / line
    target = folder / "preview.png"
    try:
        if target.is_file() and target.stat().st_size > 0:
            return target
    except OSError:
        return None
    if not HOST_EXE.is_file():
        return None
    if not _supports_preview():
        return None
    try:
        subprocess.run(
            [
                str(HOST_EXE),
                f"--render-preview={folder}",
                f"--preview-out={target}",
                f"--preview-width={PREVIEW_WIDTH}",
            ],
            cwd=str(HOST_EXE.parent),
            timeout=30,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    try:
        return target if target.is_file() and target.stat().st_size > 0 else None
    except OSError:
        return None
