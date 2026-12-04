"""前端 CSS 的层叠顺序守卫（2026-11-26）。

为什么有这条测试
----------------
样式原来是 `app/web/static/app.css` 一个文件（「基础样式 + 按日期追加的补丁段」长出来的），
现在拆成 `styles/*.css`（顺序只声明在 `tests/css_manifest.py`），同样没有构建、没有 @layer。CSS 里**媒体查询不增加优先级**，同优先级下后写的赢，
所以只要有人在文件末尾追加一段无条件声明，就会静默盖掉前面的手机端样式：

- 2026-11-24：`.panel label`（0-1-1）压过 `.game-switch`（0-1-0），游戏卡开关变竖排；
- 2026-11-26：第 17 段（3 层质感）追加在文件末尾，把 `@media (max-width:600px)` 里的
  header / #log / footer 内边距全盖回桌面值 —— 手机上对话列从 338px 缩到 278px，
  气泡被压到 219px，用户反馈「很挤」。

这两次都不是写错值，是**顺序**错了。所以这里钉两条规则：

A. 某个「选择器 + 属性」只要在 `@media (max-width: …)` 里出现过，
   它后面就不能再有**无条件**声明（值不同）——否则手机端那条等于没写。
B. 同一个「选择器 + 属性」出现在多个 max-width 块里时，**窄的必须写在后面**
   （值不同才算；值一样谁在后面都无所谓）。

值完全相同不算违规（是空操作，不影响渲染），避免为了洁癖去删无害的重复。

解析规则和浏览器一致的简化版：去注释、去字符串、按花括号配对，
选择器列表按逗号拆开。不处理 `@supports`/嵌套媒体查询（本项目没有）。
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.css_manifest import STYLE_LAYERS

APP = Path(__file__).resolve().parents[1]
CHAT_HTML = APP / "web" / "chat.html"
STATIC_DIR = APP / "web" / "static"

MAX_WIDTH = re.compile(r"@media[^{]*max-width:\s*(\d+)px")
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


def _blank_comments(text: str) -> str:
    """注释换成等长空白（保留换行），这样行号不会漂。"""

    def repl(match: re.Match[str]) -> str:
        body = match.group(0)
        newlines = body.count("\n")
        return "\n" * newlines + " " * (len(body) - newlines)

    return re.sub(r"/\*.*?\*/", repl, text, flags=re.S)


def _blank_strings(text: str) -> str:
    """把字符串字面量换成等长空白，避免其中的 {} ; 打乱配对。"""
    out: list[str] = []
    i, quote = 0, None
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                out.append("  ")
                i += 2
                continue
            if ch == quote:
                quote = None
            out.append(" ")
        else:
            if ch in "'\"":
                quote = ch
                out.append(" ")
            else:
                out.append(ch)
        i += 1
    return "".join(out)


def parse_declarations(
    text: str, *, file_name: str = "styles", start_order: int = 0
) -> list[dict]:
    """返回 [{file, line, media, selector, prop, value, important, order}]。"""
    clean = _blank_strings(_blank_comments(text))

    line_of: list[int] = []
    for lineno, line in enumerate(clean.split("\n"), 1):
        line_of.extend([lineno] * (len(line) + 1))

    decls: list[dict] = []
    stack: list[tuple[str, int | None, str]] = []
    buf: list[str] = []
    order = start_order

    for i, ch in enumerate(clean):
        if ch == "{":
            head = "".join(buf).strip()
            buf = []
            found = MAX_WIDTH.search(head)
            if found:
                stack.append(("media", int(found.group(1)), head))
            elif head.startswith("@"):
                stack.append(("at", None, head))
            else:
                stack.append(("rule", None, head))
        elif ch == "}":
            if stack:
                stack.pop()
            buf = []
        elif ch == ";":
            body = "".join(buf).strip()
            buf = []
            if not body or ":" not in body or not stack or stack[-1][0] != "rule":
                continue
            prop, _, value = body.partition(":")
            media = next((width for kind, width, _ in stack if kind == "media"), None)
            order += 1
            for part in stack[-1][2].split(","):
                selector = " ".join(part.split())
                if not selector:
                    continue
                decls.append(
                    {
                        "file": file_name,
                        "line": line_of[i],
                        "media": media,
                        "selector": selector,
                        "prop": prop.strip().lower(),
                        "value": value.strip(),
                        "important": "!important" in value,
                        "order": order,
                    }
                )
        else:
            buf.append(ch)

    return decls


def parse_all_declarations() -> list[dict]:
    decls: list[dict] = []
    order = 0
    for path in stylesheet_paths():
        chunk = parse_declarations(
            path.read_text(encoding="utf-8"),
            file_name=path.name,
            start_order=order,
        )
        if chunk:
            order = chunk[-1]["order"]
        decls.extend(chunk)
    return decls


def _overrides(later: dict, earlier: dict) -> bool:
    """later 在层叠上会不会盖掉 earlier（同选择器同属性、值不同）。"""
    if later["value"] == earlier["value"]:
        return False
    if earlier["important"] and not later["important"]:
        return False
    return True


def _group(decls: list[dict]) -> dict[tuple[str, str], list[dict]]:
    grouped: dict[tuple[str, str], list[dict]] = {}
    for decl in decls:
        grouped.setdefault((decl["selector"], decl["prop"]), []).append(decl)
    return grouped


def test_media_queries_are_not_overridden_by_later_plain_rules():
    """规则 A：媒体块里的声明，后面不许再有无条件声明把它盖掉。"""
    grouped = _group(parse_all_declarations())
    problems: list[str] = []

    for (selector, prop), items in grouped.items():
        medias = [d for d in items if d["media"] is not None]
        if not medias:
            continue
        first_media_order = min(d["order"] for d in medias)
        for later in items:
            if later["media"] is not None or later["order"] < first_media_order:
                continue
            # 后面这条无条件声明会盖掉「它之前最近的一条」媒体声明
            earlier = [d for d in medias if d["order"] < later["order"]]
            if earlier and _overrides(later, earlier[-1]):
                problems.append(
                    f"  {selector} {{ {prop} }} —— 媒体块 {earlier[-1]['file']}:L{earlier[-1]['line']}"
                    f"（max-width:{earlier[-1]['media']}px）写了 {earlier[-1]['value']!r}，"
                    f"但 {later['file']}:L{later['line']} 又无条件写了 {later['value']!r}（会盖掉手机端）"
                )

    assert not problems, (
        "有媒体查询被后面的无条件声明覆盖（手机端等于没写）。\n"
        "改法：把那条新值搬到**基础规则**里（在媒体块之前），或者给它套 @media (min-width: …)。\n"
        + "\n".join(sorted(problems))
    )


def test_narrower_media_blocks_come_after_wider_ones():
    """规则 B：同一属性出现在多个媒体块时，窄的必须写在后面。"""
    grouped = _group(parse_all_declarations())
    problems: list[str] = []

    for (selector, prop), items in grouped.items():
        medias = [d for d in items if d["media"] is not None]
        for earlier in medias:
            for later in medias:
                if later["order"] <= earlier["order"]:
                    continue
                if later["media"] <= earlier["media"]:
                    continue
                if _overrides(later, earlier):
                    problems.append(
                        f"  {selector} {{ {prop} }} —— {earlier['media']}px 块 {earlier['file']}:L{earlier['line']}"
                        f"（{earlier['value']!r}）被更宽的 {later['media']}px 块"
                        f" {later['file']}:L{later['line']}（{later['value']!r}）压在后面"
                    )

    assert not problems, (
        "媒体块顺序反了：宽的写在窄的后面，会把窄屏的值盖掉。\n"
        "改法：把更窄的媒体块挪到后面，或把两条合并。\n" + "\n".join(sorted(problems))
    )


def test_stylesheet_manifest_matches_chat_html():
    """chat.html 链接的分层样式顺序，必须与 tests/css_manifest.py 的声明完全一致。"""
    paths = stylesheet_paths()
    for path in paths:
        assert path.read_text(encoding="utf-8").strip(), f"样式表为空：{path}"
    html_rels = [path.relative_to(STATIC_DIR).as_posix() for path in paths]
    assert html_rels == list(STYLE_LAYERS), (
        f"chat.html 与 tests/css_manifest.py 的样式顺序不一致：\n"
        f"  chat.html = {html_rels}\n"
        f"  manifest  = {list(STYLE_LAYERS)}"
    )
