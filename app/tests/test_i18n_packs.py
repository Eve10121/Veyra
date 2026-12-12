r"""界面语言包：目录发现、合并覆盖、语言校验。

语言包本身是 JSON（`app\i18n\<code>.json`、`data\i18n\<code>.json`），
这里只管"能不能被发现、能不能用、坏了会不会炸整页"，
界面渲染在 `app\web\static\app.js` 的 applyI18n() 里，不在测试范围内。
"""

from __future__ import annotations

import json

from services import i18n_packs, ui_prefs


def test_builtin_packs_are_discovered():
    """内置的三种语言要能被发现，且中文/英文永远排在最前。"""
    items = i18n_packs.discover()
    codes = [item["code"] for item in items]
    assert codes[:2] == ["zh", "en"], f"zh/en 应该排最前，实际 {codes[:2]}"
    for code in ("ja", "ko", "zh-Hant"):
        assert code in codes, f"少了 {code} 语言包"
    assert len(codes) == len(set(codes)), "语言代码不该重复"


def test_pack_has_label_and_strings():
    """每个包都要有母语名和成规模的词条，否则界面上看不出选了啥。"""
    for code in ("en", "ja", "ko", "zh-Hant"):
        pack = i18n_packs.load_pack(code)
        assert pack, f"{code} 读不出来"
        assert pack["code"] == code
        assert isinstance(pack["label"], str) and pack["label"].strip()
        assert len(pack["strings"]) >= 1000, f"{code} 只有 {len(pack['strings'])} 条，覆盖不全"
        assert len(pack["patterns"]) >= 100, f"{code} 只有 {len(pack['patterns'])} 条动态模板"


def test_packs_share_the_same_key_set():
    """四个内置包的键和动态模板必须一致 —— 少一条就是那条界面永远显示中文。"""
    packs = {code: (i18n_packs.load_pack(code) or {}) for code in ("en", "ja", "ko", "zh-Hant")}
    sets = {code: set(pack.get("strings") or {}) for code, pack in packs.items()}
    reference = sets["en"]
    assert reference, "en 包是空的"
    for code, keys in sets.items():
        missing = reference - keys
        extra = keys - reference
        assert not missing, f"{code} 少了这些键：{sorted(missing)[:5]}"
        assert not extra, f"{code} 多了这些键（别的包没有）：{sorted(extra)[:5]}"
    ref_patterns = [p[0] for p in (packs["en"].get("patterns") or [])]
    for code, pack in packs.items():
        cur_patterns = [p[0] for p in (pack.get("patterns") or [])]
        assert cur_patterns == ref_patterns, f"{code} 的 patterns 列表与 en 不一致"


def test_pack_values_are_non_empty_strings():
    """空译文比没译文更糟：界面会变成空白，测试挡住这种。"""
    for code in ("en", "ja", "ko", "zh-Hant"):
        pack = i18n_packs.load_pack(code) or {}
        strings = pack.get("strings") or {}
        for key, value in strings.items():
            assert isinstance(value, str) and value.strip(), f"{code} 里「{key}」是空的"
            assert isinstance(key, str) and key.strip()
        for pat, rep in pack.get("patterns") or []:
            assert isinstance(pat, str) and pat.strip()
            assert isinstance(rep, str) and rep.strip(), f"{code} 的正则「{pat}」译文是空的"


def test_unknown_or_unsafe_codes_are_rejected():
    """不存在的语言、以及想穿目录的写法，都只能是 None / False。"""
    assert i18n_packs.load_pack("no-such-lang") is None
    assert i18n_packs.load_pack("../../windows/win.ini") is None
    assert i18n_packs.load_pack("") is None
    assert i18n_packs.exists("no-such-lang") is False
    assert i18n_packs.exists("../evil") is False
    # zh / en 不靠包，永远可用
    assert i18n_packs.exists("zh") and i18n_packs.exists("en")


def test_ui_prefs_accepts_installed_language():
    """装了的语言包要能存进 ui.json；大写/空格也算同一个。"""
    values, errors = ui_prefs.clean({"language": "ja"})
    assert not errors, errors
    assert values["language"] == "ja"
    values, errors = ui_prefs.clean({"language": " zh-Hant "})
    assert not errors, errors
    assert values["language"] == "zh-Hant"


def test_ui_prefs_rejects_unknown_language():
    """没装的语言必须报错，不然下拉框会显示空值。"""
    values, errors = ui_prefs.clean({"language": "klingon"})
    assert "language" not in values
    assert errors and "language" in errors[0]


def test_ui_prefs_language_default_and_legacy_values():
    """默认中文；老的 zh/en 仍然有效（老配置不能因为加了语言包就读不出来）。"""
    assert ui_prefs.DEFAULTS["language"] == "zh"
    for code in ("zh", "en"):
        values, errors = ui_prefs.clean({"language": code})
        assert not errors, errors
        assert values["language"] == code


def test_describe_exposes_packs_to_frontend():
    """前端下拉靠 describe() 里的 i18n.packs 长出来，别只给代码不给名字。"""
    data = ui_prefs.describe()
    assert "i18n" in data and data["i18n"]["current"] == ui_prefs.load()["language"]
    packs = data["i18n"]["packs"]
    assert packs and all({"code", "label"} <= set(item) for item in packs)
    assert data["options"]["language"] == [item["code"] for item in packs]


def test_user_pack_overrides_builtin():
    """用户包按 key 覆盖内置包：想改一条译文，不用动 app 里的文件。

    这里不打真磁盘：直接替换 `_pack_files` / `_read`，
    模拟「同一语言有内置 + 用户两份」，免得测试依赖可写的临时目录。
    """
    from pathlib import Path

    real_files, real_read = i18n_packs._pack_files, i18n_packs._read
    builtin = Path("builtin/ja.json")
    user = Path("user/ja.json")

    def fake_files():
        return {"ja": [builtin, user]}

    def fake_read(path):
        if str(path).endswith("builtin\\ja.json") or str(path).endswith("builtin/ja.json"):
            return {"label": "日本語", "strings": {"设置": "設定", "对话": "会話"},
                    "patterns": []}
        return {"label": "日本語（自定义）", "strings": {"设置": "設定（改）"}, "patterns": []}

    i18n_packs._pack_files, i18n_packs._read = fake_files, fake_read
    try:
        pack = i18n_packs.load_pack("ja")
        assert pack["label"] == "日本語（自定义）", "用户包的 label 应该赢"
        assert pack["strings"]["设置"] == "設定（改）", "同键要按用户包覆盖"
        assert pack["strings"]["对话"] == "会話", "内置包里别的条目不能丢"
    finally:
        i18n_packs._pack_files, i18n_packs._read = real_files, real_read


def test_broken_pack_does_not_explode():
    """坏包只让它自己读不出来，不能把 /api/ui 连带打挂。"""
    from pathlib import Path

    # 1) 文件不存在：_read 自己吞掉 OSError
    assert i18n_packs._read(Path("no-such-dir/nope.json")) is None

    # 2) 目录里有个读不出来的包：discover 仍然要能出声
    real_files, real_read = i18n_packs._pack_files, i18n_packs._read
    i18n_packs._pack_files = lambda: {"xx": [Path("xx.json")]}
    i18n_packs._read = lambda path: None
    try:
        items = i18n_packs.discover()
        assert any(item["code"] == "xx" and item["count"] == 0 for item in items), \
            "坏包应该以 0 条出现，而不是消失或抛异常"
        pack = i18n_packs.load_pack("xx")
        assert pack is not None and pack["strings"] == {}
    finally:
        i18n_packs._pack_files, i18n_packs._read = real_files, real_read
