"""文档附件抽取（2026-11-28）。

为什么有这条测试
----------------
聊天框原来只认图片：`<input accept="image/*">` + 模型只收 image block。
用户发 Word/PDF 时模型什么都拿不到，等于没发。`services/doc_extract.py`
负责把文件字节转成纯文字（内嵌 Python 没有第三方库，连 pip 都没有，所以全用标准库）。

这里钉住三条最容易退化的行为：
1. txt/md/csv 能读（含 GBK 兜底）；
2. docx 能从 zip 里的 word/document.xml 抽正文，且段落换行不乱；
3. 不支持的格式 / 空文件返回空文本 + 原因，绝不抛异常打断整轮对话。
"""

from __future__ import annotations

import io
import zipfile

from services import doc_extract


def _docx_bytes(paragraphs: list[str]) -> bytes:
    """手搓一个最小 .docx（docx 本质就是 zip + 一段 XML）。"""
    body = "".join(
        f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


def _doc_bytes(paragraphs: list[str]) -> bytes:
    """手搓一个最小 Word 97 二进制 .doc（OLE 复合文档 + FIB + 片段表）。

    只实现读取器需要的部分：一个 FAT 扇区、一个目录扇区、两条流（WordDocument / 1Table）。
    把 header 里的 mini cutoff 设成 0，所有流都走 FAT，省掉 miniFAT 那套。
    """
    import struct

    text = "\r".join(paragraphs) + "\r"
    payload = text.encode("utf-16-le")
    text_offset = 0x400
    size = text_offset + len(payload)
    size = (size + 511) // 512 * 512            # 扇区对齐
    word_stream = bytearray(size)
    # FIB 里读代码用到的两处：flags（用 1Table）与 CLX 的偏移/长度
    struct.pack_into("<H", word_stream, 0x0A, 0x0200)
    word_stream[text_offset:text_offset + len(payload)] = payload

    # CLX：0x02 + lcb + [CPs] + [PCD]
    count = 1
    cps = struct.pack("<II", 0, len(text))
    pcd = struct.pack("<H", 0) + struct.pack("<I", text_offset) + struct.pack("<H", 0)
    plc = cps + pcd
    clx = b"\x02" + struct.pack("<I", len(plc)) + plc
    table_stream = clx
    struct.pack_into("<II", word_stream, 0x01A2, 0, len(clx))

    streams = [(b"WordDocument", bytes(word_stream)), (b"1Table", table_stream)]

    sector = 512
    fat_sector, dir_sector = 0, 1
    next_sector = 2
    chains: list[list[int]] = []
    data = bytearray()
    for _name, blob in streams:
        blocks = [blob[i:i + sector] for i in range(0, len(blob), sector)]
        chain = list(range(next_sector, next_sector + len(blocks)))
        next_sector += len(blocks)
        chains.append(chain)
        for block in blocks:
            data.extend(block.ljust(sector, b"\x00"))

    total_sectors = next_sector
    fat = [0xFFFFFFFF] * 128
    fat[fat_sector] = 0xFFFFFFFD          # FATSECT
    fat[dir_sector] = 0xFFFFFFFE          # 目录链结束
    for chain in chains:
        for index, sector_id in enumerate(chain):
            last = index == len(chain) - 1
            fat[sector_id] = 0xFFFFFFFE if last else chain[index + 1]
    fat_bytes = b"".join(struct.pack("<I", value) for value in fat)

    def directory_entry(name: bytes, kind: int, start: int, length: int) -> bytes:
        entry = bytearray(128)
        encoded = name.decode("ascii").encode("utf-16-le") + b"\x00\x00"
        entry[:len(encoded)] = encoded
        struct.pack_into("<H", entry, 0x40, len(encoded))
        entry[0x42] = kind
        entry[0x43] = 1
        struct.pack_into("<III", entry, 0x44, 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF)
        struct.pack_into("<I", entry, 0x74, start)
        struct.pack_into("<Q", entry, 0x78, length)
        return bytes(entry)

    directory = bytearray(sector * 1)
    directory[0:128] = directory_entry(b"Root Entry", 5, 0, 0)
    offset = 128
    for (name, blob), chain in zip(streams, chains):
        directory[offset:offset + 128] = directory_entry(name, 2, chain[0], len(blob))
        offset += 128
    # 其余 2 个槽保持全零（类型 0 = 空）

    header = bytearray(sector)
    header[:8] = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    struct.pack_into("<H", header, 0x18, 0x003E)
    struct.pack_into("<H", header, 0x1A, 0x0003)
    struct.pack_into("<H", header, 0x1C, 0xFFFE)
    struct.pack_into("<H", header, 0x1E, 9)          # 512
    struct.pack_into("<H", header, 0x20, 6)          # 64
    struct.pack_into("<I", header, 0x2C, 1)          # FAT 扇区数
    struct.pack_into("<I", header, 0x30, dir_sector)
    struct.pack_into("<I", header, 0x38, 0)          # mini cutoff = 0
    struct.pack_into("<I", header, 0x3C, 0xFFFFFFFE)
    struct.pack_into("<I", header, 0x40, 0)
    struct.pack_into("<I", header, 0x44, 0xFFFFFFFE)
    struct.pack_into("<I", header, 0x48, 0)
    struct.pack_into("<I", header, 0x4C, fat_sector)  # DIFAT[0]
    for index in range(1, 109):
        struct.pack_into("<I", header, 0x4C + index * 4, 0xFFFFFFFF)

    return bytes(header) + fat_bytes + bytes(directory) + bytes(data)


def test_doc_binary_piece_table_is_read():
    """Word 97 二进制 .doc：CFB -> FIB -> 片段表 -> UTF-16 正文。"""
    raw = _doc_bytes(["第一段：测试段落。", "第二段：再来一行。"])
    result = doc_extract.extract("old.doc", raw)
    assert result["kind"] == "doc", result
    assert result["error"] == "", result
    assert "第一段：测试段落。" in result["text"], result["text"][:200]
    assert "第二段：再来一行。" in result["text"], result["text"][:200]


def test_doc_field_codes_are_stripped():
    """域代码只留结果（超链接的地址不该出现在正文里）。"""
    cleaned = doc_extract._doc_clean('\x13 HYPERLINK "http://x" \x14链接文字\x15，后面正常。')
    assert "链接文字" in cleaned
    assert "http" not in cleaned
    assert "后面正常。" in cleaned


def test_kind_of_recognises_supported_formats():
    assert doc_extract.kind_of("a.txt") == "text"
    assert doc_extract.kind_of("A.MD") == "text"
    assert doc_extract.kind_of("报告.docx") == "docx"
    assert doc_extract.kind_of("paper.pdf") == "pdf"
    assert doc_extract.kind_of("photo.png") == ""
    assert doc_extract.supported("photo.png") is False


def test_text_files_decode_utf8_and_gbk():
    utf8 = doc_extract.extract("note.txt", "中文内容\n第二行".encode("utf-8"))
    assert utf8["chars"] > 0
    assert "中文内容" in utf8["text"]

    gbk = doc_extract.extract("note.txt", "国标编码".encode("gb18030"))
    assert "国标编码" in gbk["text"]


def test_docx_paragraphs_become_lines():
    raw = _docx_bytes(["第一段", "第二段", "第三段"])
    result = doc_extract.extract("report.docx", raw)
    assert result["kind"] == "docx"
    assert result["error"] == ""
    assert "第一段" in result["text"]
    assert "第二段" in result["text"]


def test_unsupported_and_empty_are_reported_not_raised():
    unsupported = doc_extract.extract("photo.png", b"\x89PNG\r\n\x1a\n")
    assert unsupported["text"] == ""
    assert unsupported["error"]

    empty = doc_extract.extract("empty.txt", b"   \n\n  ")
    assert empty["text"] == ""
    assert empty["error"]

    broken_pdf = doc_extract.extract("broken.pdf", b"%PDF-1.7 not really a pdf")
    assert broken_pdf["text"] == ""
    assert broken_pdf["error"]


def _xlsx_bytes(rows: list[list[str]]) -> bytes:
    """手搓最小 .xlsx：共享字符串 + 一张工作表（Excel 的本质就是 zip + 几段 XML）。"""
    main_ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    shared = ["姓名", "部门", "张三", "技术部"]
    sheet_rows = []
    for index, row in enumerate(rows, start=1):
        cells = "".join(
            f'<c r="{chr(65 + col)}{index}" t="s"><v>{shared.index(value)}</v></c>'
            for col, value in enumerate(row)
        )
        sheet_rows.append(f'<row r="{index}">{cells}</row>')

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{main_ns}" xmlns:r="{rel_ns}"><sheets>'
            '<sheet name="员工表" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
        )
        archive.writestr(
            "xl/sharedStrings.xml",
            f'<sst xmlns="{main_ns}">'
            + "".join(f"<si><t>{value}</t></si>" for value in shared)
            + "</sst>",
        )
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            f'<worksheet xmlns="{main_ns}"><sheetData>'
            + "".join(sheet_rows)
            + "</sheetData></worksheet>",
        )
    return buffer.getvalue()


def test_xlsx_sheet_becomes_rows_with_sheet_name():
    raw = _xlsx_bytes([["姓名", "部门"], ["张三", "技术部"]])
    result = doc_extract.extract("员工表.xlsx", raw)
    assert result["kind"] == "xlsx"
    assert result["error"] == ""
    assert "【工作表：员工表】" in result["text"]
    assert "姓名 | 部门" in result["text"]
    assert "张三 | 技术部" in result["text"]


def test_legacy_office_formats_get_a_clear_hint():
    # .xls（BIFF 二进制）还啃不动，要给明确说法
    assert "另存为 .xlsx" in doc_extract.extract("旧表.xls", b"\xd0\xcf\x11\xe0")["error"]
    # .doc 现在支持了：坏文件也要返回"读不出来"，不能抛异常
    broken = doc_extract.extract("坏.doc", b"not an ole file at all")
    assert broken["kind"] == "doc"
    assert broken["text"] == ""
    assert broken["error"]
    assert doc_extract.kind_of("报告.xlsm") == "xlsx"
    assert doc_extract.kind_of("申报表.doc") == "doc"


def test_pdf_simple_text_stream_is_extracted():
    """最小 PDF：一个未压缩的内容流，里面一句 (Hello PDF) Tj。"""
    stream = b"BT /F1 12 Tf 72 720 Td (Hello PDF) Tj ET"
    pdf = (
        b"%PDF-1.4\n"
        b"1 0 obj<</Length " + str(len(stream)).encode() + b">>stream\n"
        + stream + b"\nendstream endobj\n"
        b"trailer<</Root 1 0 R>>"
        b"%%EOF"
    )
    result = doc_extract.extract("simple.pdf", pdf)
    assert "Hello PDF" in result["text"]
