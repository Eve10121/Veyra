"""文档生成扩展：把结构化文字写成真正的 .docx（2026-11-28）。

为什么有这个扩展
----------------
Veyra 原来只能**读**别人的文档（services/doc_extract.py 抽纯文字），
没法**产出**文档。用户提出「给她一份带格式要求的 Word，让她按要求写一篇论文」——
那就需要一支能写 .docx 的笔。

依赖：python-docx（.python 里已 vendor 进来，见 tools/vendor-docx.py）。
那个库能做的排版：标题层级、字体字号、行距、首行缩进、页边距、表格、分页。
做不了的：完全复刻学校模板的复杂样式（分节 / 页眉页脚偏移 / 样式继承）。

给模型的用法（见 manifest.json 的 envPrompt）：
1. 先读完用户给的格式要求；
2. 列大纲，跟用户确认；
3. 分章调 write_doc（或一次性写完整篇）；
4. 把返回的路径和自检结果告诉用户。

这里只做两件事：
- write_doc：文字 -> .docx，并回一份「结构 + 各章字数」的自检（她的眼睛）；
- check_doc：读回一份已生成的 .docx，确认结构（改稿前后对比用）。
"""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]     # D:\Veyra（这个文件在 data\extensions\docgen\ 下）

# 论文/报告默认排版（可在 style 参数里覆盖）
DEFAULT_STYLE = {
    "title_font": "黑体",
    "title_size": 22,      # 二号
    "h1_size": 16,         # 三号
    "h2_size": 14,         # 四号
    "h3_size": 12,         # 小四
    "body_font": "宋体",
    "body_size": 12,       # 小四
    "line_spacing": 1.5,
    "indent_chars": 2,     # 首行缩进两个字符
}

# 中文字号 -> 磅值（只收常用的几个）
SIZE_BY_NAME = {
    "初号": 42, "小初": 36, "一号": 26, "小一": 24,
    "二号": 22, "小二": 18, "三号": 16, "小三": 15,
    "四号": 14, "小四": 12, "五号": 10.5, "小五": 9,
}
FONT_NAMES = ("宋体", "仿宋", "仿宋_gb2312", "黑体", "楷体", "微软雅黑", "times new roman", "arial")

MAX_CHARS = 60000     # 单次最多写这么多字，再多就分几次写
ESSAY_MIN_CHARS = 1200  # 超过这个字数、且像论文/报告的，要求她先联网找来源
OFFLINE_OK = ("不需要联网", "无需联网", "不用联网", "免联网")

# 像论文/报告的特征词（命中两个以上就算"要资料的写作"）
_ESSAY_MARKERS = ("摘要", "关键词", "参考文献", "前言", "绪论", "引言", "第1章", "第一章", "一、", "实践意义")


def _docs_dir(ctx=None, folder: str = "") -> Path:
    """决定文件写到哪里：工具参数 folder > 扩展配置 output_dir > 环境变量 > data\\exports。"""
    raw = str(folder or "").strip()
    if not raw:
        config = dict(getattr(ctx, "config", {}) or {}) if ctx is not None else {}
        raw = str(config.get("output_dir") or "").strip()
    if not raw:
        raw = os.environ.get("VEYRA_DOCS_DIR", "").strip()
    if not raw:
        target = ROOT / "data" / "exports"
    else:
        target = Path(os.path.expandvars(raw)).expanduser()
        if not target.is_absolute():
            # 相对路径一律落在 data\exports 下面，避免写到仓库根目录到处都是
            target = ROOT / "data" / "exports" / target
    target.mkdir(parents=True, exist_ok=True)
    return target


# 这些地方不许写（写错地方比写不出来更糟）
_FORBIDDEN_ROOTS = (
    (
        Path(os.environ.get("SystemRoot", r"C:\Windows")),
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
        Path(os.environ.get("ProgramData", r"C:\ProgramData")),
    )
    if os.name == "nt"
    else (
        Path("/etc"),
        Path("/private/etc"),
        Path("/usr"),
        Path("/bin"),
        Path("/sbin"),
        Path("/System"),
        Path("/Library"),
    )
)


def _check_folder(path: Path) -> str:
    """返回空字符串表示可以写；否则返回给模型的拒绝理由。"""
    try:
        resolved = path.resolve()
    except OSError:
        return ""
    for root in _FORBIDDEN_ROOTS:
        try:
            resolved.relative_to(root.resolve())
        except (ValueError, OSError):
            continue
        return f"这个目录不能写：{path}（系统目录）。换个普通文件夹吧（比如用户目录下的「文档」）。"
    return ""


def _safe_name(text: str, fallback: str = "文档") -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "", str(text or "")).strip()
    name = name[:60]
    return name or fallback


def _parse_style(style: str) -> dict:
    """把「宋体 / 小四 / 1.5 倍行距」这种要求解析成参数；认不出的就保持默认。"""
    config = dict(DEFAULT_STYLE)
    text = str(style or "").strip()
    if not text:
        return config
    lowered = text.lower()
    for font in FONT_NAMES:
        if font in lowered:
            config["body_font"] = "仿宋" if font == "仿宋_gb2312" else font.title() if font.isascii() else font
            break
    for name, size in SIZE_BY_NAME.items():
        if name in text:
            config["body_size"] = size
            break
    match = re.search(r"(\d+(?:\.\d+)?)\s*倍", text)
    if match:
        config["line_spacing"] = float(match.group(1))
    elif "单倍" in text:
        config["line_spacing"] = 1.0
    elif "双倍" in text:
        config["line_spacing"] = 2.0
    if "不缩进" in text or "无缩进" in text:
        config["indent_chars"] = 0
    return config


def _set_cjk(run, font_name: str) -> None:
    """python-docx 只设西文字体，中文得自己写 w:eastAsia。"""
    from docx.oxml.ns import qn

    run.font.name = font_name
    rpr = run._element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(fonts)
    fonts.set(qn("w:eastAsia"), font_name)
    fonts.set(qn("w:ascii"), font_name)
    fonts.set(qn("w:hAnsi"), font_name)


def parse_blocks(content: str) -> list[dict]:
    """把轻量标记的文本解析成块。

    支持：# / ## / ### 标题，- 列表，| a | b | 表格（连续行），--- 分页，其余是正文。
    """
    blocks: list[dict] = []
    table: list[list[str]] = []

    def flush_table() -> None:
        nonlocal table
        if table:
            blocks.append({"type": "table", "rows": table})
            table = []

    for raw in str(content or "").splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2:
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            # 分隔行 |---|---| 不算数据
            if not all(re.fullmatch(r":?-{2,}:?", cell or "-") for cell in cells):
                table.append(cells)
            continue
        flush_table()
        if not stripped:
            continue
        if stripped in {"---", "***", "___"}:
            blocks.append({"type": "pagebreak"})
            continue
        match = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if match:
            level = len(match.group(1))
            blocks.append({"type": "heading", "level": level, "text": match.group(2).strip()})
            continue
        if re.match(r"^[-*+]\s+", stripped):
            blocks.append({"type": "bullet", "text": re.sub(r"^[-*+]\s+", "", stripped)})
            continue
        blocks.append({"type": "text", "text": stripped})
    flush_table()
    return blocks


def _count_words(text: str) -> int:
    """中文按字算，英文按词算（够用，别追求精确）。"""
    chinese = len(re.findall(r"[\u4e00-\u9fff]", text))
    words = len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'’\-]*", text))
    return chinese + words


# ── 套模板（2026-11-28）─────────────────────────────────────────────
# 用户要的是「按学校模板生成」：字体字号行距页边距都是模板定死的，不能每次重新瞎猜。
# 做法：**复制模板文件**，清掉正文（保留 sectPr 页面设置、页眉页脚、所有样式），
# 再用模板自己的样式往里写。这样产出跟模板长得一样，而不是「像模板」。

_HEADING_STYLE_CANDIDATES = {
    1: ("Heading 1", "heading 1", "标题 1", "标题1"),
    2: ("Heading 2", "heading 2", "标题 2", "标题2"),
    3: ("Heading 3", "heading 3", "标题 3", "标题3"),
}
_BODY_STYLE_CANDIDATES = ("Normal", "正文", "Body Text", "正文文本")
_BULLET_STYLE_CANDIDATES = ("List Bullet", "List Paragraph", "列表段落", "项目符号")


def _style_names(document) -> dict[str, object]:
    return {str(style.name): style for style in document.styles}


def _pick_style(document, level: int, *, bullet: bool = False) -> str:
    """在模板里挑一个合适的样式名；找不到就返回空串（用默认）。"""
    available = _style_names(document)
    if bullet:
        for name in _BULLET_STYLE_CANDIDATES:
            if name in available:
                return name
        return ""
    if level <= 0:
        for name in _BODY_STYLE_CANDIDATES:
            if name in available:
                return name
        return ""
    for name in _HEADING_STYLE_CANDIDATES.get(level, ()):
        if name in available:
            return name
    return ""


def _clear_body(document, keep_until: str = "") -> int:
    """清空正文，但保留 sectPr（页面设置/分节）、页眉页脚和样式定义。

    keep_until：
      - 给了文字：保留到「第一个包含这段文字的段落」之前（那一段之后全清）——
        学校模板常见结构是「封面 + 说明 + 正文」，用 keep_until="正文" 就能只填空处；
      - 留空：自动保留封面 —— 若前 12 段里有分页符，就保到分页符为止；否则全清。
    返回：保留下来的段落数（给自检用）。
    """
    body = document.element.body
    paragraphs = list(document.paragraphs)
    keep_count = 0

    marker = str(keep_until or "").strip()
    if marker:
        for index, paragraph in enumerate(paragraphs):
            if marker in (paragraph.text or ""):
                keep_count = index
                break
    else:
        for index, paragraph in enumerate(paragraphs[:12]):
            xml = paragraph._element.xml  # noqa: SLF001 - 只为找分页符
            if 'w:type="page"' in xml or "lastRenderedPageBreak" in xml:
                keep_count = index + 1
                break

    keep_elements = {id(p._element) for p in paragraphs[:keep_count]}  # noqa: SLF001
    removed = 0
    for child in list(body):
        if child.tag.endswith("}sectPr"):
            continue
        if id(child) in keep_elements:
            continue
        body.remove(child)
        removed += 1
    return keep_count if removed or keep_count else 0


def _template_style_summary(document) -> str:
    """模板的正文样式长什么样（报告里用，别拿默认值糊弄用户）。"""
    name = _pick_style(document, 0)
    if not name:
        return "模板未定义正文样式"
    try:
        style = _style_names(document)[name]
        font = style.font
        size = f"{font.size.pt:.1f}pt" if font.size else "继承"
        return f"正文样式「{name}」：{font.name or '继承'} / {size}"
    except Exception:  # noqa: BLE001
        return f"正文样式「{name}」"


def _parse_replace(pairs: str) -> list[tuple[str, str]]:
    """`网***=网络工程; ***=张三` -> [("网***","网络工程"), ("***","张三")]"""
    out: list[tuple[str, str]] = []
    for chunk in re.split(r"[;；\n]+", str(pairs or "")):
        chunk = chunk.strip()
        if not chunk:
            continue
        for sep in ("→", "->", "=>", "=", ":"):
            if sep in chunk:
                old, _, new = chunk.partition(sep)
                old, new = old.strip(), new.strip()
                if old:
                    out.append((old, new))
                break
    return out


def _replace_everywhere(document, pairs: list[tuple[str, str]]) -> int:
    """在段落、表格、页眉页脚里做文本替换（占位符填充）。"""
    if not pairs:
        return 0
    parts = [document]
    for section in document.sections:
        parts.extend([section.header, section.footer])

    hits = 0
    for part in parts:
        paragraphs = list(part.paragraphs)
        for table in getattr(part, "tables", []):
            for row in table.rows:
                for cell in row.cells:
                    paragraphs.extend(cell.paragraphs)
        for paragraph in paragraphs:
            for run in paragraph.runs:
                for old, new in pairs:
                    if old and old in run.text:
                        run.text = run.text.replace(old, new)
                        hits += 1
    return hits


def inspect_template(ctx, template="", folder="") -> str:
    """读一份 .docx 模板的排版规格（页面、样式、字体字号），写之前先看它。"""
    try:
        from docx import Document
    except ImportError:
        return "读不了：python-docx 还没装进来。跑一次 tools\\vendor-docx.py。"

    path = _resolve_path(ctx, template, folder)
    if not path.is_file():
        return f"找不到模板：{path}（要 .docx；.doc 请先在 Word 里另存为 .docx）"
    try:
        document = Document(str(path))
    except Exception as exc:  # noqa: BLE001
        return f"读不出来：{exc}"

    lines = [f"模板：{path}"]
    section = document.sections[0]
    from docx.shared import Cm

    lines.append(
        f"纸张 {section.page_width.cm:.1f}×{section.page_height.cm:.1f} cm，"
        f"页边距 上{section.top_margin.cm:.1f} 下{section.bottom_margin.cm:.1f} "
        f"左{section.left_margin.cm:.1f} 右{section.right_margin.cm:.1f} cm"
    )
    header_text = " ".join(p.text.strip() for p in section.header.paragraphs).strip()
    footer_text = " ".join(p.text.strip() for p in section.footer.paragraphs).strip()
    if header_text:
        lines.append(f"页眉：{header_text[:60]}")
    if footer_text:
        lines.append(f"页脚：{footer_text[:60]}")

    available = _style_names(document)
    usable = []
    for level, names in _HEADING_STYLE_CANDIDATES.items():
        for name in names:
            if name in available:
                usable.append(f"{level}级标题→「{name}」")
                break
    body_style = _pick_style(document, 0)
    if body_style:
        usable.append(f"正文→「{body_style}」")
    lines.append("可用样式：" + ("、".join(usable) if usable else "（模板没有定义标题样式，会退回默认）"))

    # 正文里出现最多的段落，用来判断「模板正文长什么样」
    sample = next((p for p in document.paragraphs if p.text.strip()), None)
    if sample is not None:
        font = sample.style.font
        size = f"{font.size.pt:.1f}pt" if font.size else "继承"
        lines.append(f"样例段落样式「{sample.style.name}」：字体 {font.name or '继承'}，字号 {size}")
        lines.append(f"样例文字：{sample.text.strip()[:40]}")
    lines.append(f"段落总数 {len(document.paragraphs)}，表格 {len(document.tables)} 张")
    return "\n".join(lines)


def _resolve_path(ctx, value: str, folder: str = "") -> Path:
    raw = str(value or "").strip().strip('"')
    if not raw:
        return Path("")
    path = Path(os.path.expandvars(raw)).expanduser()
    if path.is_absolute():
        return path
    try:
        return _docs_dir(ctx, folder) / path
    except OSError:
        return Path(raw)


def _build(
    title: str,
    blocks: list[dict],
    config: dict,
    *,
    template: Path | None = None,
    inherit: bool = False,
    keep_until: str = "",
) -> dict:
    """生成文档。template 给了就「套模板」：复制模板、清正文、用模板自己的样式写。

    inherit=True 表示排版交给模板（不覆盖字体字号行距）——只有用户显式传 style 时才覆盖。
    keep_until 见 _clear_body。
    """
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.shared import Pt

    kept = 0
    if template is not None:
        document = Document(str(template))
        kept = _clear_body(document, keep_until)
    else:
        document = Document()

    body_style = _pick_style(document, 0)
    bullet_style = _pick_style(document, 1, bullet=True)

    def _style_for(level: int) -> str:
        return _pick_style(document, level)

    if title:
        style_name = next(
            (name for name in ("Title", "标题", "标题 1") if name in _style_names(document)), ""
        )
        if style_name and template is not None:
            paragraph = document.add_paragraph(title, style=style_name)
        else:
            paragraph = document.add_paragraph()
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = paragraph.add_run(title)
            if not inherit:
                _set_cjk(run, config["title_font"])
                run.font.size = Pt(config["title_size"])
            run.bold = True

    sections: list[dict] = []
    current = {"title": title or "（全文）", "chars": 0}
    counts = {"heading": 0, "text": 0, "bullet": 0, "table": 0}

    for block in blocks:
        kind = block["type"]
        if kind == "heading":
            level = min(int(block.get("level") or 1), 3)
            style_name = _style_for(level)
            if style_name:
                heading = document.add_paragraph(block["text"], style=style_name)
                if not inherit:
                    for run in heading.runs:
                        _set_cjk(run, config["title_font"])
                        run.font.size = Pt(
                            {1: config["h1_size"], 2: config["h2_size"], 3: config["h3_size"]}[level]
                        )
            else:
                heading = document.add_heading(block["text"], level=level)
                for run in heading.runs:
                    if not inherit:
                        _set_cjk(run, config["title_font"])
                        run.font.size = Pt(
                            {1: config["h1_size"], 2: config["h2_size"], 3: config["h3_size"]}[level]
                        )
            counts["heading"] += 1
            if current["chars"]:
                sections.append(current)
            current = {"title": block["text"], "chars": 0}
        elif kind == "bullet":
            if bullet_style:
                paragraph = document.add_paragraph(block["text"], style=bullet_style)
            else:
                paragraph = document.add_paragraph(block["text"], style="List Bullet")
            if not inherit:
                for run in paragraph.runs:
                    _set_cjk(run, config["body_font"])
                    run.font.size = Pt(config["body_size"])
            counts["bullet"] += 1
            current["chars"] += _count_words(block["text"])
        elif kind == "table":
            rows = block["rows"]
            if not rows:
                continue
            width = max(len(row) for row in rows)
            table = document.add_table(rows=0, cols=width)
            try:
                table.style = "Table Grid"
            except KeyError:
                pass
            for row in rows:
                cells = table.add_row().cells
                for index in range(width):
                    value = row[index] if index < len(row) else ""
                    cells[index].text = value
                    if not inherit:
                        for paragraph in cells[index].paragraphs:
                            for run in paragraph.runs:
                                _set_cjk(run, config["body_font"])
                                run.font.size = Pt(max(config["body_size"] - 1.5, 9))
            counts["table"] += 1
        elif kind == "pagebreak":
            document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        else:
            if body_style:
                paragraph = document.add_paragraph(block["text"], style=body_style)
            else:
                paragraph = document.add_paragraph()
            if not inherit:
                paragraph.paragraph_format.line_spacing = config["line_spacing"]
                if config["indent_chars"]:
                    paragraph.paragraph_format.first_line_indent = Pt(
                        config["body_size"] * config["indent_chars"]
                    )
                run = paragraph.add_run(block["text"])
                _set_cjk(run, config["body_font"])
                run.font.size = Pt(config["body_size"])
            counts["text"] += 1
            current["chars"] += _count_words(block["text"])

    if current["chars"]:
        sections.append(current)
    summary = _template_style_summary(document) if template is not None else ""
    return {
        "document": document,
        "sections": sections,
        "counts": counts,
        "kept": kept,
        "style_summary": summary,
    }


def _looks_like_essay(content: str, total_chars: int) -> bool:
    """字数够长、又命中论文/报告特征词的，算"需要查资料"的写作。"""
    if total_chars < ESSAY_MIN_CHARS:
        return False
    hits = sum(1 for marker in _ESSAY_MARKERS if marker in content)
    return hits >= 2


def _source_lines(sources: str) -> list[str]:
    """把 sources 参数拆成一行一条（容忍逗号/分号/换行混用）。"""
    raw = str(sources or "").strip()
    if not raw:
        return []
    parts = re.split(r"[\n;；]+", raw)
    return [part.strip(" -•\t") for part in parts if part.strip(" -•\t")]


def write_doc(
    ctx,
    title="",
    content="",
    filename="",
    style="",
    folder="",
    sources="",
    template="",
    replace="",
    keep_until="",
) -> str:
    """把文字写成 .docx，返回文件路径 + 结构自检（各章字数）。

    content 用轻量标记：`#`/`##`/`###` 标题，`-` 列表，`| a | b |` 表格，
    `---` 分页，其余每行是正文段落。
    folder 指定输出目录：绝对路径直接用，相对路径落在 data\\exports 下面；
    留空就用扩展配置里的「默认保存目录」，再没有就 data\\exports。
    sources：写论文/报告前联网查到的来源（一行一个）。长文没来源会被拦下来
    —— 这条是为了防她凭记忆编（2026-11-28 用户实测：一篇 2000 字的「明日方舟」论文，
    全程没搜过一次网，内容看着通顺但没有任何可核对的出处）。
    template：模板 .docx 的路径。给了就**复制模板、清空正文、用模板自己的样式写**，
    字体/字号/行距/页边距/页眉页脚全部沿用模板（这时 style 留空就好）。
    replace：模板占位符替换，`网***=网络工程; ***=张三` 这种，逗号/分号/换行都行。
    """
    try:
        import docx  # noqa: F401 - 只是探测依赖
    except ImportError:
        return "生成不了：python-docx 还没装进来。跑一次 tools\\vendor-docx.py 再试。"

    blocks = parse_blocks(content)
    if not blocks:
        return "内容还是空的：把论文正文按 `# 一级标题` / 正文行 的格式给我，我才能写进去。"

    total_chars = sum(_count_words(block.get("text", "")) for block in blocks if block["type"] != "table")
    table_chars = sum(
        _count_words(" ".join(" ".join(row) for row in block["rows"]))
        for block in blocks
        if block["type"] == "table"
    )
    total_chars += table_chars
    if total_chars > MAX_CHARS:
        return (
            f"太长了：这次有 {total_chars} 字，单次上限 {MAX_CHARS} 字。"
            "分两三次写（比如先写前两章，再用同一文件名接着写），或者先让我砍掉不需要的部分。"
        )

    # 长论文/报告：先有来源，再动笔（防凭记忆编）
    source_list = _source_lines(sources)
    offline = any(word in str(sources or "") for word in OFFLINE_OK)
    if not source_list and not offline and _looks_like_essay(content, total_chars):
        return (
            f"先别急着生成：这份内容约 {total_chars} 字，看着像论文/报告，但没有列任何来源。\n"
            "写这类东西前，先用 web_search 查 3~5 次（主题现状、关键技术、案例或数据），"
            "把查到的标题/链接整理成 sources（一行一个）再调我；\n"
            "顺带在正文末尾加一节 `# 参考文献`，把用到的来源写进去。\n"
            "如果这次确实不需要联网（比如只整理用户自己给的材料），把 sources 传成 "
            "「不需要联网」再调一次。\n"
            "另外：搜索工具要是报错（当前模型的网关不支持 /tools/search），把这件事直接告诉用户，"
            "不要用记忆硬编。"
        )

    config = _parse_style(style)
    if source_list:
        blocks.extend(
            [
                {"type": "heading", "level": 1, "text": "资料来源"},
                *[{"type": "bullet", "text": item} for item in source_list[:40]],
            ]
        )

    # 模板：给了就套模板（样式/页面设置/页眉页脚都保留），排版以模板为准
    template_path: Path | None = None
    if str(template or "").strip():
        candidate = _resolve_path(ctx, template, folder)
        if candidate.suffix.lower() == ".doc":
            return (
                f"模板是 .doc（老格式）：{candidate}\n"
                "先在 Word 里另存为 .docx，或者把 .docx 路径给我。"
            )
        if not candidate.is_file():
            return f"找不到模板：{candidate}"
        template_path = candidate

    try:
        built = _build(
            str(title or "").strip(),
            blocks,
            config,
            template=template_path,
            inherit=template_path is not None and not str(style or "").strip(),
            keep_until=keep_until,
        )
    except Exception as exc:  # noqa: BLE001 - 模板坏了别把整轮对话打挂
        return f"套模板失败：{exc}（模板可能被加密或不是标准 .docx）"

    replaced = _replace_everywhere(built["document"], _parse_replace(replace)) if replace else 0

    try:
        target_dir = _docs_dir(ctx, folder)
    except OSError as exc:
        return f"那个文件夹建不出来：{exc}。换一个路径试试。"

    refusal = _check_folder(target_dir)
    if refusal:
        return refusal
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return f"那个文件夹建不出来：{exc}。换一个路径试试。"
    base = _safe_name(filename or title, "文档")
    base = re.sub(r"\.docx$", "", base, flags=re.I)
    path = target_dir / f"{base}.docx"
    index = 2
    while path.exists():
        path = target_dir / f"{base}-{index}.docx"
        index += 1

    try:
        built["document"].save(str(path))
    except OSError as exc:
        return f"写文件失败：{exc}（是不是 Word 正开着这个文件？）"

    size_kb = max(1, round(path.stat().st_size / 1024))
    counts = built["counts"]
    lines = [f"已生成 Word 文档：{path}（{size_kb} KB）"]
    if template_path is not None:
        lines.append(f"套用模板：{template_path}（样式、页面设置、页眉页脚都沿用模板）")
        if built.get("kept"):
            lines.append(f"保留了模板前 {built['kept']} 段（封面/说明），之后的内容是新写的")
        if built.get("style_summary"):
            lines.append(f"排版（来自模板）：{built['style_summary']}")
    else:
        lines.append(
            f"排版：{config['body_font']} {config['body_size']}pt / {config['line_spacing']} 倍行距"
            + (" / 首行缩进 2 字符" if config["indent_chars"] else "")
        )
    lines.extend(
        [
            (
                f"结构：标题 {1 if title else 0} 个、小标题 {counts['heading']} 个、"
                f"正文 {counts['text']} 段、列表 {counts['bullet']} 项、表格 {counts['table']} 张"
            ),
            f"字数：约 {total_chars} 字",
        ]
    )
    if replace:
        lines.append(f"占位符替换：{replaced} 处（没替换到可能是模板里的文字被拆成了多个 run）")
    if built["sections"]:
        lines.append("各章节字数：")
        for section in built["sections"][:24]:
            lines.append(f"  · {section['title']} —— {section['chars']} 字")
        if len(built["sections"]) > 24:
            lines.append(f"  · …（还有 {len(built['sections']) - 24} 节）")
    thin = [section for section in built["sections"] if section["chars"] < 200]
    if thin:
        lines.append(
            "提醒："
            + "、".join(f"「{section['title']}」只有 {section['chars']} 字" for section in thin[:3])
            + "，如果格式要求写了字数下限，这几节还要扩写。"
        )
    return "\n".join(lines)


def check_doc(ctx, filename="") -> str:
    """读回一份已生成的 .docx，回报结构和各章字数（改稿前后对比用）。"""
    try:
        from docx import Document
    except ImportError:
        return "读不了：python-docx 还没装进来。跑一次 tools\\vendor-docx.py。"

    name = str(filename or "").strip()
    if not name:
        return "要检查哪个文件？给我文件名（比如 论文.docx）。"
    path = Path(name)
    if not path.is_absolute():
        try:
            path = _docs_dir(ctx) / name
        except OSError:
            path = _docs_dir() / name
    if path.suffix.lower() != ".docx":
        path = path.with_suffix(".docx")
    if not path.is_file():
        return f"找不到：{path}"

    try:
        document = Document(str(path))
    except Exception as exc:  # noqa: BLE001 - 坏文件不该抛栈
        return f"读不出来：{exc}"

    headings: list[tuple[str, int]] = []
    current = ("（开头）", 0)
    total = 0
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        words = _count_words(text)
        total += words
        style = (paragraph.style.name or "").lower()
        if style.startswith("heading") or style.startswith("title"):
            if current[1]:
                headings.append(current)
            current = (text, 0)
        else:
            current = (current[0], current[1] + words)
    if current[1]:
        headings.append(current)

    lines = [
        f"文件：{path}（{max(1, round(path.stat().st_size / 1024))} KB）",
        f"字数：约 {total} 字，表格 {len(document.tables)} 张",
    ]
    for name_, chars in headings[:24]:
        lines.append(f"  · {name_} —— {chars} 字")
    return "\n".join(lines)
