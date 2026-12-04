"""外观契约守卫（2026-11-28）。

为什么有这条测试
----------------
**2026-11-28 真出过事**：手工"美化"时把 `.row.user .bubble` 的

    background: var(--user);
    color: var(--on-user, var(--on-accent));

改成了 `background: color-mix(in srgb, var(--accent) 12%, transparent)` +
`color: var(--accent)`。看着只是换个底色，实际上 `--user` 是外观页「跟主题 / 单色 /
渐变 / 角度」的**唯一出口**（由 `applyAppearance()` 内联写进 `:root`），
一换掉整套气泡配色全部失效。

同类"看着无害、其实是枢纽"的位置还有几个，这里逐条钉死：

1. `.row.user .bubble` 的 background 必须是 `var(--user)`，color 必须带
   `--on-user` / `--on-accent` 兜底；
2. 外观页预览卡 `.pv-row.user .pv-bubble` 同理；
3. `.send` 必须继续用主色实心（`--accent-fill` / `--accent`），不能被改成浅底；
4. `#log` 必须保留 `background-attachment: local` 与 `background-image: var(--tex-image)`
   （聊天背景 + 纹理都靠它），且**不能**出现 `background` 简写（会重置 background-image）；
5. 主题 id 集合必须与 `services/ui_prefs.py` 的 `PALETTES` 一致（改名会清空用户设置）。

改这些之前先想清楚：它们不是"样式参数"，是**别的代码正在读写的接口**。
"""

from __future__ import annotations

import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
CHAT_HTML = APP / "web" / "chat.html"
STATIC_DIR = APP / "web" / "static"

_LINK_RE = re.compile(r'<link[^>]+rel=["\']stylesheet["\'][^>]+href=["\'](/static/[^"\']+)["\']', re.I)


def stylesheet_paths() -> list[Path]:
    """按 chat.html 声明顺序解析实际加载的全部静态 CSS 文件。"""
    html = CHAT_HTML.read_text(encoding="utf-8")
    paths: list[Path] = []
    for href in _LINK_RE.findall(html):
        rel = href.split("?", 1)[0][len("/static/"):]
        target = STATIC_DIR / rel
        assert target.is_file(), f"chat.html 引用的样式表不存在：{target}"
        paths.append(target)
    assert paths, "chat.html 里没有找到任何 /static/ 样式表"
    return paths


def _css_text() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in stylesheet_paths())


def _strip_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def _rules(text: str) -> list[tuple[list[str], str]]:
    """返回顶层（不在 @media 等 at-rule 里）的规则：[(选择器列表, 声明块正文)]。"""
    clean = _strip_comments(text)
    rules: list[tuple[list[str], str]] = []
    stack: list[str] = []
    buf: list[str] = []
    start = 0
    for ch in clean:
        if ch == "{":
            head = "".join(buf).strip()
            buf = []
            stack.append(head)
            start = 0
            continue
        if ch == "}":
            body = "".join(buf)
            if stack and len(stack) == 1 and not stack[0].startswith("@"):
                rules.append(([part.strip() for part in stack[0].split(",")], body))
            buf = []
            if stack:
                stack.pop()
            continue
        if not stack:
            buf.append(ch)
            continue
        # 在花括号里：只有最外层规则的正文才收集
        if len(stack) == 1:
            buf.append(ch)
    return rules


def _decls(body: str) -> dict[str, str]:
    """声明块 -> {属性: 值}；同名属性后者生效（和浏览器一致）。"""
    out: dict[str, str] = {}
    for chunk in body.split(";"):
        if ":" not in chunk:
            continue
        prop, _, value = chunk.partition(":")
        out[prop.strip().lower()] = " ".join(value.split())
    return out


def _last_rule(selector: str) -> dict[str, str]:
    found = [_decls(body) for selectors, body in _rules(_css_text())
             if selector in selectors]
    assert found, f"样式表里找不到 {selector} 规则（被删了？改名了？）"
    return found[-1]


def _rules_with(selector: str) -> list[dict[str, str]]:
    return [_decls(body) for selectors, body in _rules(_css_text())
            if selector in selectors]


def test_user_bubble_still_reads_the_user_variable():
    """气泡背景必须是 --user 变量，否则外观页的单色/渐变/角度全部失效。"""
    decls = _last_rule(".row.user .bubble")
    assert decls.get("background") == "var(--user)", (
        "`.row.user .bubble` 的 background 被改掉了：\n"
        "  现在 = " + repr(decls.get("background")) + "\n"
        "  期望 = 'var(--user)'\n"
        "--user 是外观页（跟主题 / 单色 / 渐变 / 角度）唯一的出口，"
        "换成 tint / 固定色会让用户的选择静默失效。"
    )
    color = decls.get("color", "")
    assert "var(--on-user" in color or "var(--on-accent)" in color, (
        "`.row.user .bubble` 的 color 要留 --on-user / --on-accent 兜底（用户自选浅色底时靠它切深字），"
        "现在是 " + repr(color)
    )


def test_preview_bubble_still_reads_the_user_variable():
    """外观页顶部预览卡里的气泡同理。"""
    decls = _last_rule(".pv-row.user .pv-bubble")
    assert decls.get("background") == "var(--user)", (
        "预览卡气泡的背景也要是 var(--user)，现在是 " + repr(decls.get("background"))
    )


def test_send_button_stays_a_filled_accent_button():
    """发送键是输入舱里权重最高的按钮：必须是实心（跟气泡色或主色），不能改成浅底。"""
    blocks = [b for b in _rules_with(".send") if "background" in b or "background-image" in b]
    assert blocks, "分层样式里找不到 .send 的背景声明"
    last = blocks[-1]
    background = last.get("background", "") + last.get("background-image", "")
    assert "var(--user)" in background or "--accent-fill" in background or "var(--accent)" in background, (
        "`.send` 的背景要实心（--user 跟气泡 / --accent-fill 主色），现在是 " + repr(background)
    )
    color = last.get("color", "")
    if color:
        assert "var(--on-user" in color or "var(--on-accent)" in color, (
            "`.send` 文字色要留 --on-user / --on-accent 兜底，现在是 " + repr(color)
        )


def test_chat_log_keeps_texture_background_layer():
    """#log 同时承载聊天背景色和纹理，必须用长写属性，且 attachment 为 local。"""
    blocks = _rules_with("#log")
    assert blocks, "分层样式里找不到 #log 规则"
    joined = " ".join(f"{k}:{v}" for block in blocks for k, v in block.items())
    assert "background-attachment:local" in joined.replace(" ", ""), (
        "#log 缺 background-attachment: local —— 纹理滚到下面就看不见了"
    )
    assert "--tex-image" in joined, "#log 的 background-image 要读 var(--tex-image)"
    for block in blocks:
        if "background" in block:
            raise AssertionError(
                "#log 上出现了 background 简写（" + repr(block["background"]) + "）：\n"
                "简写会把 background-image 重置成 none，聊天纹理直接消失。"
                "请继续用 background-color / background-image 长写。"
            )


def test_idle_state_only_slows_the_breath_and_dims_the_avatar():
    """生物钟（2026-11-29）：打盹只允许「呼吸放慢 + 头像压暗」。

    守两件事：

    1. `--duration-breath` 是呼吸的唯一旋钮（`:root` 里 4s）——打盹时必须**真的更慢**，
       不能另起一个动画时长，否则「降低呼吸频率」调两处就会漂；
    2. 打盹不能顺手动颜色变量（`--user` 之类），否则主题和外观页会静默失效
       —— 2026-11-28 的 `.row.user .bubble` 事故就是这么来的。
    """

    def seconds(value) -> float:
        try:
            return float(str(value).strip().rstrip("s"))
        except ValueError:
            return 0.0

    base = next(
        (block["--duration-breath"] for block in _rules_with(":root")
         if "--duration-breath" in block),
        "",
    )
    assert seconds(base) > 0, f"分层样式的 :root 里找不到 --duration-breath（现在是 {base!r}）"

    idle = _last_rule("body.is-idle")
    assert seconds(idle.get("--duration-breath")) > seconds(base), (
        "打盹时呼吸没变慢："
        f" base={base!r} idle={idle.get('--duration-breath')!r}"
        "（body.is-idle 要覆盖 --duration-breath）"
    )

    dim = [block for block in _rules_with("body.is-idle .avatar") if "filter" in block]
    assert dim, "body.is-idle .avatar 缺 filter：打盹时头像不会压暗"
    assert "brightness" in dim[-1]["filter"] or "saturate" in dim[-1]["filter"], (
        "打盹的 filter 要压暗/降饱和，现在是 " + repr(dim[-1]["filter"])
    )
    for block in [idle, *dim]:
        leaked = [key for key in block if key.startswith("--") and key != "--duration-breath"]
        assert not leaked, (
            "打盹不该动其它自定义属性（会让主题/外观页失效）：" + ", ".join(leaked)
        )


def test_night_tint_is_a_passive_overlay_and_touches_no_color_tokens():
    """夜间色温（2026-11-29）：只许盖一层不挡点击的暖色，不许改颜色令牌。

    `--user` / `--accent*` 是主题与外观页的接口（见本文件开头的事故），
    夜间模式去改它们，会让用户自选的气泡色/主题在夜里静默失效。
    """
    base = _last_rule("body::after")
    assert base.get("opacity") == "0", (
        "body::after 默认必须是透明的，否则白天也一直盖着一层；现在是 "
        + repr(base.get("opacity"))
    )
    assert base.get("pointer-events") == "none", "夜间覆盖层不能挡点击（要 pointer-events: none）"
    assert "fixed" in base.get("position", ""), "夜间覆盖层要 position: fixed 铺满视口"

    night = _last_rule("body.is-night::after")
    assert night.get("opacity") == "1", (
        "body.is-night::after 要把覆盖层点亮；现在是 " + repr(night.get("opacity"))
    )
    assert "filter" not in night, (
        "夜间色温别用 filter：祖先带 filter 会改变 position:fixed 后代的包含块，弹窗会错位"
    )
    for block in (base, night):
        leaked = [key for key in block if key.startswith("--")]
        assert not leaked, "夜间色温不许改颜色令牌：" + ", ".join(leaked)


def test_bond_popover_is_inert_when_closed_and_touches_no_color_tokens():
    """羁绊浮窗（2026-11-29）：关着时不可见也不挡点击，且不改颜色/主题令牌。

    曾经的版本是「右侧抽屉 + 全屏遮罩」，用户认为太重、改成点按钮展开的小浮窗，
    所以这里额外钉一条：**不要再挂全屏遮罩**（它会盖住聊天和输入框）。
    """
    base = _last_rule(".bond-pop")
    assert "fixed" in base.get("position", ""), ".bond-pop 要 position: fixed（贴着按钮放）"
    assert base.get("pointer-events") == "none", (
        ".bond-pop 关闭态必须 pointer-events: none，否则会挡住下面的聊天；现在是 "
        + repr(base.get("pointer-events"))
    )
    assert base.get("opacity") == "0" or base.get("visibility") == "hidden", (
        ".bond-pop 关闭态必须不可见（opacity: 0 或 visibility: hidden）"
    )

    opened = _last_rule(".bond-pop.open")
    assert opened.get("pointer-events") == "auto", ".bond-pop.open 需要 pointer-events: auto"
    assert opened.get("opacity") == "1", ".bond-pop.open 需要 opacity: 1"
    assert opened.get("visibility") == "visible", ".bond-pop.open 需要 visibility: visible"

    assert not _rules_with(".bond-scrim"), (
        "羁绊已改成浮窗：不该再有全屏遮罩（.bond-scrim 会盖住聊天和输入框）"
    )

    ball = _last_rule(".bond-ball")
    assert "fixed" in ball.get("position", ""), ".bond-ball 要 position: fixed（浮在聊天区上）"
    assert ball.get("border-radius") == "50%", (
        "悬浮球要正圆（border-radius: 50%），现在是 " + repr(ball.get("border-radius"))
    )
    assert int(base.get("z-index", "0")) > int(ball.get("z-index", "0")), (
        "浮窗要盖在球上面：.bond-pop 的 z-index 必须大于 .bond-ball"
    )

    card = _last_rule(".bond-card")
    for sel, block in ((".bond-pop", base), (".bond-pop.open", opened), (".bond-card", card)):
        leaked = [key for key in block if key.startswith("--")]
        assert not leaked, f"{sel} 不许改颜色/自定义变量：{', '.join(leaked)}"


def test_theme_ids_match_the_backend():
    """CSS 里的主题 id 必须和后端 PALETTES 完全一致（改名会让用户设置失效）。"""
    from services import ui_prefs

    text = _strip_comments(_css_text())
    found = set(re.findall(r':root\[data-theme="([a-z0-9_-]+)"\]', text))
    found &= set(ui_prefs.PALETTES)
    assert found == set(ui_prefs.PALETTES), (
        "主题 id 对不上：\n"
        f"  CSS 有而后端没有：{sorted(found - set(ui_prefs.PALETTES))}\n"
        f"  后端有而 CSS 没有：{sorted(set(ui_prefs.PALETTES) - found)}"
    )
