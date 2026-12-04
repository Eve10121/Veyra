"""文档生成扩展 `write_doc` / `check_doc`（2026-11-28）。

为什么有这条测试
----------------
用户要 Veyra「按 Word 里的格式要求写论文」——那是本仓库第一次让她**产出**文件，
而不是只读别人的文件。这里钉住：
1. 轻量标记（# 标题 / - 列表 / | 表格 |）解析成正确的块；
2. write_doc 真的写出一个能被 python-docx 读回来的 .docx，标题层级 / 表格都在；
3. 返回的自检里带各章字数（这是她的"眼睛"，没有它她判断不出哪章太短）；
4. 超过 6 万字明确拒绝，别写出半截文件；
5. check_doc 能读回文件并给出总字数；
6. 没装 python-docx 时返回"跑一次 vendor"的提示，而不是抛异常。

依赖：python-docx 通过 tools/vendor-docx.py 装进 .python。
"""

from __future__ import annotations

import builtins
import os
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
DOCGEN_DIR = APP.parent / "data" / "extensions" / "docgen"

if str(DOCGEN_DIR) not in sys.path:
    sys.path.insert(0, str(DOCGEN_DIR))

import docgen  # noqa: E402 - 扩展目录得先加进 sys.path
from tests.support import test_tmp_root


SAMPLE = """# 一、绪论
这是绪论的正文，用来占位。
## 1.1 研究背景
背景正文。
- 要点一
- 要点二
| 指标 | 数值 |
| 样本量 | 120 |
# 二、结论
结论正文。
"""


class Exports:
    """临时导出目录：把 VEYRA_DOCS_DIR 指过去，测完删掉。"""

    def __enter__(self) -> Path:
        root = test_tmp_root()
        self.path = root / f"docgen-{uuid.uuid4().hex[:8]}"
        self.path.mkdir(parents=True, exist_ok=True)
        self.previous = os.environ.get("VEYRA_DOCS_DIR")
        os.environ["VEYRA_DOCS_DIR"] = str(self.path)
        return self.path

    def __exit__(self, *exc_info) -> None:
        if self.previous is None:
            os.environ.pop("VEYRA_DOCS_DIR", None)
        else:
            os.environ["VEYRA_DOCS_DIR"] = self.previous
        shutil.rmtree(self.path, ignore_errors=True)


def test_parse_blocks_understands_the_markup():
    blocks = docgen.parse_blocks(SAMPLE)
    kinds = [block["type"] for block in blocks]
    assert kinds.count("heading") == 3, kinds
    assert kinds.count("bullet") == 2, kinds
    assert kinds.count("table") == 1, kinds
    table = [block for block in blocks if block["type"] == "table"][0]
    assert table["rows"][0] == ["指标", "数值"]
    assert table["rows"][1] == ["样本量", "120"]


def test_write_doc_produces_a_real_docx():
    with Exports() as exports:
        result = docgen.write_doc(
            None, title="测试论文", content=SAMPLE, filename="测试论文", style="宋体 小四 1.5倍行距"
        )
        assert "已生成 Word 文档" in result, result
        assert "各章节字数" in result, result

        path = exports / "测试论文.docx"
        assert path.is_file(), f"没写出文件：{path}"
        assert path.stat().st_size > 5000, path.stat().st_size

        from docx import Document

        document = Document(str(path))
        headings = [p.text for p in document.paragraphs if p.style.name.lower().startswith("heading")]
        assert "一、绪论" in headings, headings
        assert "1.1 研究背景" in headings, headings
        assert len(document.tables) == 1
        body = "\n".join(p.text for p in document.paragraphs)
        assert "这是绪论的正文" in body, body[:200]


def test_write_doc_reports_per_section_counts():
    with Exports():
        result = docgen.write_doc(None, title="字数检查", content=SAMPLE, filename="字数检查")
        assert "一、绪论 —— " in result, result
        assert "提醒：" in result, "占位正文都很短，应该触发字数不足提醒"


def test_write_doc_refuses_oversized_content():
    with Exports() as exports:
        huge = "# 一、超长\n" + ("字数" * 70000)
        result = docgen.write_doc(None, title="太长", content=huge, filename="太长")
        assert "太长了" in result, result
        assert not (exports / "太长.docx").exists()


def test_check_doc_reads_back_the_file():
    with Exports():
        docgen.write_doc(None, title="回读", content=SAMPLE, filename="回读")
        result = docgen.check_doc(None, filename="回读.docx")
        assert "字数：约" in result, result
        assert "一、绪论" in result, result


def test_missing_dependency_is_a_message_not_a_crash():
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "docx":
            raise ImportError("no docx")
        return real_import(name, *args, **kwargs)

    builtins.__import__ = fake_import
    try:
        with Exports():
            result = docgen.write_doc(None, title="x", content="# 一\n正文", filename="x")
    finally:
        builtins.__import__ = real_import
    assert "vendor-docx.py" in result, result


class Ctx:
    """假的扩展上下文：只要 config 字典。"""

    def __init__(self, config: dict | None = None) -> None:
        self.config = dict(config or {})


def test_folder_parameter_uses_an_absolute_path():
    with Exports():
        target = docgen.ROOT / "data" / "exports" / f"_probe_{uuid.uuid4().hex[:6]}"
        try:
            result = docgen.write_doc(
                Ctx(), title="绝对路径", content="# 一\n正文", filename="abs", folder=str(target)
            )
            assert str(target) in result, result
            assert (target / "abs.docx").is_file()
        finally:
            shutil.rmtree(target, ignore_errors=True)


def test_folder_config_is_used_when_parameter_is_empty():
    with Exports():
        target = docgen.ROOT / "data" / "exports" / f"_cfg_{uuid.uuid4().hex[:6]}"
        try:
            result = docgen.write_doc(
                Ctx({"output_dir": str(target)}), title="配置目录", content="# 一\n正文", filename="cfg"
            )
            assert str(target) in result, result
            assert (target / "cfg.docx").is_file()
        finally:
            shutil.rmtree(target, ignore_errors=True)


def test_relative_folder_lands_under_data_exports():
    with Exports():
        name = f"_rel_{uuid.uuid4().hex[:6]}"
        target = docgen.ROOT / "data" / "exports" / name
        try:
            result = docgen.write_doc(
                Ctx(), title="相对", content="# 一\n正文", filename="rel", folder=name
            )
            assert str(target) in result, result
            assert (target / "rel.docx").is_file()
        finally:
            shutil.rmtree(target, ignore_errors=True)


def test_refuses_to_write_into_system_folders():
    bad_dir = r"C:\Windows\System32" if os.name == "nt" else "/etc"
    with Exports():
        result = docgen.write_doc(
            Ctx(), title="坏路径", content="# 一\n正文", filename="bad", folder=bad_dir
        )
        assert "不能写" in result, result


def test_root_points_at_the_project_not_the_data_folder():
    """ROOT 曾经少了一层（parents[2]），默认目录变成 data\\data\\exports —— 钉住它。"""
    assert docgen.ROOT.name.lower() != "data", docgen.ROOT
    assert (docgen.ROOT / "app").is_dir(), docgen.ROOT
    assert (docgen.ROOT / "data").is_dir(), docgen.ROOT


# —— 防"凭记忆编"：长论文必须先有来源（2026-11-28 用户实测踩过）——

ESSAY = """# 摘要
本文研究游戏自动化。
关键词：自动化；脚本
# 一、绪论
""" + ("这是一段用来凑字数的正文，描述系统设计与实现细节。" * 60) + """
# 参考文献
[1] 某文献
"""


def test_long_essay_without_sources_is_refused():
    with Exports() as exports:
        result = docgen.write_doc(None, title="没来源的论文", content=ESSAY, filename="没来源")
        assert "先别急着生成" in result, result
        assert "web_search" in result, result
        assert not (exports / "没来源.docx").exists()


def test_long_essay_with_sources_gets_a_source_section():
    with Exports() as exports:
        result = docgen.write_doc(
            "ctx",
            title="有来源的论文",
            content=ESSAY,
            filename="有来源",
            sources="自动化测试综述 https://example.com/a\n另一篇 https://example.com/b",
        )
        assert "已生成 Word 文档" in result, result
        path = exports / "有来源.docx"
        assert path.is_file()

        from docx import Document

        text = "\n".join(p.text for p in Document(str(path)).paragraphs)
        assert "资料来源" in text, text[-400:]
        assert "https://example.com/a" in text


def test_offline_can_be_declared_explicitly():
    with Exports() as exports:
        result = docgen.write_doc(
            None, title="离线整理", content=ESSAY, filename="离线", sources="不需要联网"
        )
        assert "已生成 Word 文档" in result, result
        assert (exports / "离线.docx").is_file()


def test_short_text_does_not_need_sources():
    with Exports() as exports:
        result = docgen.write_doc(None, title="短通知", content="# 一、通知\n明天九点开会。", filename="短")
        assert "已生成 Word 文档" in result, result
        assert (exports / "短.docx").is_file()


# —— 套模板（2026-11-28）——

def _make_template(path: Path) -> None:
    """造一个「封面 + 分页 + 说明」的学校模板：页边距 3cm、正文 10.5pt。"""
    from docx import Document
    from docx.enum.text import WD_BREAK
    from docx.shared import Cm, Pt

    document = Document()
    section = document.sections[0]
    section.left_margin = Cm(3.0)
    section.right_margin = Cm(2.0)
    document.styles["Normal"].font.size = Pt(10.5)
    document.add_paragraph("《软件工程》课程考核小论文")
    document.add_paragraph("专业：网***  姓名：***")
    document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    document.add_paragraph("说明：请按模板格式撰写。")
    document.save(str(path))


def test_template_keeps_page_setup_and_styles():
    with Exports() as exports:
        template = exports / "school.docx"
        _make_template(template)
        result = docgen.write_doc(
            None, title="", content="# 一、绪论\n正文内容。", filename="套模板", template=str(template)
        )
        assert "套用模板" in result, result
        assert "来自模板" in result or "保留了模板" in result, result

        from docx import Document

        produced = Document(str(exports / "套模板.docx"))
        section = produced.sections[0]
        assert round(section.left_margin.cm, 1) == 3.0      # 页面设置沿用模板
        assert round(section.right_margin.cm, 1) == 2.0
        assert produced.styles["Normal"].font.size.pt == 10.5
        text = "\n".join(p.text for p in produced.paragraphs)
        assert "一、绪论" in text
        assert "正文内容。" in text


def test_template_cover_is_kept_by_default():
    with Exports() as exports:
        template = exports / "school.docx"
        _make_template(template)
        docgen.write_doc(
            None, title="", content="# 一、绪论\n正文。", filename="留封面", template=str(template)
        )
        from docx import Document

        text = "\n".join(p.text for p in Document(str(exports / "留封面.docx")).paragraphs)
        assert "《软件工程》课程考核小论文" in text, "封面应该保留"
        assert "说明：请按模板格式撰写。" not in text, "封面之后的说明应该被清掉"


def test_template_keep_until_marker():
    with Exports() as exports:
        template = exports / "school.docx"
        _make_template(template)
        docgen.write_doc(
            None,
            title="",
            content="# 一、绪论\n正文。",
            filename="按标记",
            template=str(template),
            keep_until="说明",
        )
        from docx import Document

        text = "\n".join(p.text for p in Document(str(exports / "按标记.docx")).paragraphs)
        assert "《软件工程》课程考核小论文" in text
        assert "说明：请按模板格式撰写。" not in text


def test_template_placeholders_can_be_replaced():
    with Exports() as exports:
        template = exports / "school.docx"
        _make_template(template)
        result = docgen.write_doc(
            None,
            title="",
            content="# 一、正文\n内容。",
            filename="填表",
            template=str(template),
            replace="网***=网络工程; ***=张三",
        )
        assert "占位符替换：2 处" in result, result
        from docx import Document

        text = "\n".join(p.text for p in Document(str(exports / "填表.docx")).paragraphs)
        assert "专业：网络工程" in text
        assert "姓名：张三" in text


def test_doc_template_is_rejected_with_a_hint():
    with Exports() as exports:
        old = exports / "old.doc"
        old.write_bytes(b"\xd0\xcf\x11\xe0")
        result = docgen.write_doc(None, title="x", content="# 一\n正文", filename="x", template=str(old))
        assert "另存为 .docx" in result, result


def test_inspect_template_reports_page_and_styles():
    with Exports() as exports:
        template = exports / "school.docx"
        _make_template(template)
        report = docgen.inspect_template(None, template=str(template))
        assert "页边距" in report, report
        assert "可用样式" in report, report
        assert "10.5pt" in report, report
