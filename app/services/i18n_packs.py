r"""界面语言包：内置在 `app\i18n\`，用户自定义放 `data\i18n\`。

文件名就是语言代码：`ja.json` / `ko.json` / `zh-Hant.json`。一个包长这样：

    {
      "label": "日本語",
      "strings": {"对话": "対話", "发送": "送信"},
      "patterns": [["^(\\d+) 条对话$", "{1} 件の会話"]]
    }

约定（改前端文案的人要看）：

- `strings` 的键是**界面里写死的中文原文**，值是译文。查不到就保持中文显示，
  没翻的不会变成空白，也不会串到别的键上（精确匹配，不做前缀/模糊）。
- `patterns` 可选，管动态文案（带数字、名字那类），`{1}` 是第 1 个捕获组。
- `zh` 不需要包（原文就是中文）；`en` 仍走 `app.js` 里那张老小字典，行为不变。
- 用户包与内置包**同名同键时用户包赢**：想改一条译文，不用动 app 里的文件。

这个模块只管"有哪些语言、每个语言有哪些词"，不碰界面渲染；
渲染在 `app\web\static\app.js` 的 `applyI18n()` 里。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import paths

BUILTIN_DIR = paths.APP_DIR / "i18n"
USER_DIR = paths.DATA_DIR / "i18n"

# 语言代码：zh / en / ja / ko / zh-Hant 这类；不允许路径分隔符，防止穿目录
SAFE_CODE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")

# 不需要语言包的两个：中文是原文，英文由前端老字典负责
BUILTIN_CODES: tuple[tuple[str, str], ...] = (("zh", "中文"), ("en", "English"))


def _read(path: Path) -> dict | None:
    """读一个包；坏 JSON / 结构不对就返回 None（坏包不该把整页拖垮）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    label = data.get("label")
    if not isinstance(label, str) or not label.strip():
        label = path.stem
    strings: dict[str, str] = {}
    raw_strings = data.get("strings")
    if isinstance(raw_strings, dict):
        for key, value in raw_strings.items():
            if isinstance(key, str) and isinstance(value, str) and key.strip():
                strings[key] = value
    patterns: list[list[str]] = []
    for item in data.get("patterns") or []:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            pat, rep = item
            if isinstance(pat, str) and isinstance(rep, str):
                # 坏正则留到前端 try/catch，这里只挡住空串
                if pat.strip():
                    patterns.append([pat, rep])
    return {"label": label.strip(), "strings": strings, "patterns": patterns}


def _pack_files() -> dict[str, list[Path]]:
    """{语言代码: [内置文件, 用户文件]}；后读的覆盖先读的。"""
    found: dict[str, list[Path]] = {}
    for directory in (BUILTIN_DIR, USER_DIR):
        try:
            entries = sorted(directory.glob("*.json"))
        except OSError:
            continue
        for path in entries:
            code = path.stem
            if not SAFE_CODE.match(code):
                continue
            found.setdefault(code, []).append(path)
    return found


def codes() -> list[str]:
    """目录里实际存在的语言包代码（不含 zh/en）。"""
    return sorted(_pack_files())


def exists(code: str) -> bool:
    """这个语言代码能不能用：zh/en 永远可以，其余要有包。"""
    if not isinstance(code, str):
        return False
    text = code.strip()
    if not text or not SAFE_CODE.match(text):
        return False
    if any(text == known for known, _ in BUILTIN_CODES):
        return True
    return text in _pack_files()


def discover() -> list[dict]:
    """给前端下拉用的列表：中文、English 固定在最前面，其余按代码排序。"""
    files = _pack_files()
    items: list[dict] = [
        {"code": "zh", "label": "中文", "builtin": True, "user": False, "count": 0}
    ]
    # English 优先读语言包（app\i18n\en.json + data\i18n\en.json），缺包时仍保留占位
    en_merged = load_pack("en") if "en" in files else None
    items.append(
        {
            "code": "en",
            "label": str((en_merged or {}).get("label") or "English"),
            "builtin": True,
            "user": (USER_DIR / "en.json").is_file(),
            "count": len((en_merged or {}).get("strings") or {}),
        }
    )
    for code in sorted(files):
        if code in ("zh", "en"):
            continue
        merged = load_pack(code) or {}
        items.append(
            {
                "code": code,
                "label": str(merged.get("label") or code),
                "builtin": (BUILTIN_DIR / f"{code}.json").is_file(),
                "user": (USER_DIR / f"{code}.json").is_file(),
                "count": len(merged.get("strings") or {}),
            }
        )
    return items


def load_pack(code: str) -> dict | None:
    """读一个包并合并（用户包按 key 覆盖内置包）；没有就返回 None。"""
    if not isinstance(code, str):
        return None
    text = code.strip()
    if not SAFE_CODE.match(text):
        return None
    files = _pack_files().get(text) or []
    if not files:
        return None
    label = text
    strings: dict[str, str] = {}
    patterns: list[list[str]] = []
    for path in files:  # 内置在前、用户在后
        data = _read(path)
        if not data:
            continue
        label = data["label"]
        strings.update(data["strings"])
        patterns = data["patterns"] or patterns
    return {"code": text, "label": label, "strings": strings, "patterns": patterns}
