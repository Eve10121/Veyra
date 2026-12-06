"""把用户的文档附件抽成纯文字（2026-11-28）。

为什么有这个模块
----------------
聊天窗口原来只支持图片：`<input accept="image/*">` + 模型只认 image block。
用户发 Word/PDF 过来时，模型那边收不到任何文字，等于没发。

这里只做一件事：**给定文件字节和文件名，返回可塞进提示词的纯文本**。
不负责存盘、不负责显示（那些在 routes_chat / chat_media）。

支持的格式（按代价排序）：
- `.txt / .md / .csv / .json`：直接解码（utf-8 → gbk 兜底）
- `.docx`：docx 就是个 zip，读 `word/document.xml` 抽 `<w:t>`，**不需要第三方库**
- `.pdf`：尽力而为 —— 只解 FlateDecode 流里的 `(...)Tj` / `[...]TJ` 文本操作符。
  扫描件 / 子集字体 / 加密 PDF 抽不出来，这时返回空并给出原因，由调用方告诉用户。

内嵌 Python 没有任何第三方库（连 pip 都没有），所以这里全部用标准库。
"""

from __future__ import annotations

import io
import re
import zipfile
import zlib

MAX_CHARS = 20000        # 单个文档最多抽这么多字，再多就截断
TEXT_SUFFIXES = (".txt", ".md", ".markdown", ".csv", ".log", ".json", ".yaml", ".yml")

_KIND_BY_SUFFIX = {
    ".docx": "docx",
    ".docm": "docx",
    ".doc": "doc",          # Word 97-2003 二进制（OLE 复合文档），见 _from_doc
    ".xlsx": "xlsx",
    ".xlsm": "xlsx",
    ".pdf": "pdf",
}

# 暂时啃不动的老格式（给明确说法，别让人以为是坏了）
_LEGACY = {
    ".xls": "老版 .xls 不支持，请另存为 .xlsx",
}

SHEET_MAX_ROWS = 400      # 单个工作表最多读这么多行，够看内容又不至于把提示词撑爆


def kind_of(name: str) -> str:
    """按文件名判断类型：text / docx / xlsx / pdf / ""（不支持）。"""
    lowered = str(name or "").lower()
    for suffix in TEXT_SUFFIXES:
        if lowered.endswith(suffix):
            return "text"
    for suffix, kind in _KIND_BY_SUFFIX.items():
        if lowered.endswith(suffix):
            return kind
    return ""


def supported(name: str) -> bool:
    return bool(kind_of(name))


def extract(name: str, data: bytes, *, max_chars: int = MAX_CHARS) -> dict:
    """抽文字。返回 {"text", "chars", "kind", "error"}；抽不出时 text 为空、error 有原因。"""
    kind = kind_of(name)
    if not kind:
        lowered = str(name or "").lower()
        for suffix, hint in _LEGACY.items():
            if lowered.endswith(suffix):
                return {"text": "", "chars": 0, "kind": "", "error": hint}
        return {"text": "", "chars": 0, "kind": "", "error": "这个格式还不支持"}
    try:
        if kind == "text":
            text = _from_text(data)
        elif kind == "docx":
            text = _from_docx(data)
        elif kind == "doc":
            text = _from_doc(data)
        elif kind == "xlsx":
            text = _from_xlsx(data)
        else:
            text = _from_pdf(data)
    except Exception as exc:  # noqa: BLE001 - 坏文件不该把整轮对话打断
        return {"text": "", "chars": 0, "kind": kind, "error": f"读不出来：{exc}"}

    text = _tidy(text)
    if not text:
        reason = {
            "pdf": "这个 PDF 里没有能直接读的文字（可能是扫描件或加密）",
            "docx": "这个 Word 文档里没有文字（可能只有图片）",
            "doc": "这个 Word 97 文档里没有读到文字（可能是纯图片或加密）",
            "xlsx": "这个 Excel 里没有读到内容（可能只有图表或图片）",
        }.get(kind, "没有读到内容")
        return {"text": "", "chars": 0, "kind": kind, "error": reason}
    if max_chars and max_chars > 0 and len(text) > max_chars:
        text = text[:max_chars] + "\n…（后面还有内容，已截断）"
    return {"text": text, "chars": len(text), "kind": kind, "error": ""}


def _decode(data: bytes) -> str:
    for encoding in ("utf-8", "utf-8-sig", "gb18030", "utf-16"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _from_text(data: bytes) -> str:
    return _decode(data)


def _from_docx(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        try:
            xml = archive.read("word/document.xml").decode("utf-8", "replace")
        except KeyError as exc:
            raise ValueError("不是标准的 .docx（缺 word/document.xml）") from exc
    # 段落边界换成换行，<w:t> 里的才是正文；表格里的文字也在 <w:t>
    xml = xml.replace("</w:p>", "\n")
    xml = xml.replace("<w:tab/>", "\t").replace("<w:br/>", "\n")
    pieces = re.findall(r"<w:t[^>]*>(.*?)</w:t>", xml, flags=re.S)
    text = "".join(pieces) if pieces else ""
    if not text.strip():
        # 兜底：直接扒所有标签外的文字
        text = re.sub(r"<[^>]+>", "", xml)
    return _unescape(text)


_XML_ENTITIES = {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&apos;": "'"}


def _unescape(text: str) -> str:
    for entity, char in _XML_ENTITIES.items():
        text = text.replace(entity, char)
    return re.sub(r"&#(\d+);", lambda m: chr(int(m.group(1))), text)


# ── Word 97-2003 二进制（.doc）───────────────────────────────────────────
# 结构：OLE 复合文档（CFB）里装两条流——
#   WordDocument：文件头 FIB，正文按"片段表"指向这里；
#   1Table / 0Table：CLX（片段表 + 每段的字符偏移和文件偏移）。
# 一篇 .doc 的正文常是 UTF-16 和 cp1252 混着存的，所以必须按片段表逐段取。
# 这套实现跟 Word 自己的 Content.Text 对过：同一份 224KB 的申报表，
# 归一化空白后 1734 字符完全一致。

_CFB_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_FREESECT = 0xFFFFFFFF
_ENDOFCHAIN = 0xFFFFFFFE


class _CompoundFile:
    """够用就好的 OLE 复合文档读取器（只读流，不写）。"""

    def __init__(self, data: bytes) -> None:
        if data[:8] != _CFB_MAGIC:
            raise ValueError("不是 OLE 复合文档")
        self.data = data
        self.sector_size = 1 << self._u16(0x1E)
        self.mini_size = 1 << self._u16(0x20)
        self.num_fat = self._u32(0x2C)
        self.dir_start = self._u32(0x30)
        self.mini_cutoff = self._u32(0x38)
        self.minifat_start = self._u32(0x3C)
        self.num_minifat = self._u32(0x40)
        self.difat_start = self._u32(0x44)
        self.num_difat = self._u32(0x48)
        self.fat = self._read_fat()
        self.entries = self._read_directory()
        self.minifat = self._read_minifat()
        self.ministream = self._read_ministream()

    def _u16(self, offset: int) -> int:
        return int.from_bytes(self.data[offset:offset + 2], "little")

    def _u32(self, offset: int) -> int:
        return int.from_bytes(self.data[offset:offset + 4], "little")

    def _sector(self, index: int) -> bytes:
        start = (index + 1) * self.sector_size
        return self.data[start:start + self.sector_size]

    def _read_fat(self) -> list[int]:
        sectors: list[int] = []
        for i in range(109):
            value = self._u32(0x4C + i * 4)
            if value == _FREESECT:
                break
            sectors.append(value)
        following, guard = self.difat_start, 0
        while following not in (_FREESECT, _ENDOFCHAIN) and guard < self.num_difat + 8:
            block = self._sector(following)
            if not block:
                break
            count = self.sector_size // 4 - 1
            for i in range(count):
                value = int.from_bytes(block[i * 4:i * 4 + 4], "little")
                if value == _FREESECT:
                    break
                sectors.append(value)
            following = int.from_bytes(block[count * 4:count * 4 + 4], "little")
            guard += 1

        table: list[int] = []
        for sector in sectors:
            block = self._sector(sector)
            for i in range(len(block) // 4):
                table.append(int.from_bytes(block[i * 4:i * 4 + 4], "little"))
        return table

    def _chain(self, start: int, table: list[int]) -> list[int]:
        chain: list[int] = []
        current = start
        while 0 <= current < len(table) and current not in (_FREESECT, _ENDOFCHAIN) and len(chain) < 500_000:
            chain.append(current)
            current = table[current]
        return chain

    def _read_directory(self) -> list[dict]:
        entries: list[dict] = []
        for sector in self._chain(self.dir_start, self.fat):
            block = self._sector(sector)
            for offset in range(0, len(block), 128):
                chunk = block[offset:offset + 128]
                if len(chunk) < 128:
                    break
                name_len = int.from_bytes(chunk[0x40:0x42], "little")
                if name_len < 2 or name_len > 64:
                    continue
                entries.append(
                    {
                        "name": chunk[:name_len - 2].decode("utf-16-le", "ignore"),
                        "type": chunk[0x42],
                        "start": int.from_bytes(chunk[0x74:0x78], "little"),
                        "size": int.from_bytes(chunk[0x78:0x80], "little") & 0xFFFFFFFF,
                    }
                )
        return entries

    def _read_minifat(self) -> list[int]:
        table: list[int] = []
        for sector in self._chain(self.minifat_start, self.fat):
            block = self._sector(sector)
            for i in range(len(block) // 4):
                table.append(int.from_bytes(block[i * 4:i * 4 + 4], "little"))
        return table

    def _read_ministream(self) -> bytes:
        root = next((entry for entry in self.entries if entry["type"] == 5), None)
        if not root:
            return b""
        chunks = [self._sector(sector) for sector in self._chain(root["start"], self.fat)]
        return b"".join(chunks)

    def stream(self, name: str) -> bytes:
        entry = next(
            (item for item in self.entries if item["name"] == name and item["type"] == 2), None
        )
        if entry is None:
            return b""
        if entry["size"] < self.mini_cutoff:
            chunks = []
            for sector in self._chain(entry["start"], self.minifat):
                start = sector * self.mini_size
                chunks.append(self.ministream[start:start + self.mini_size])
            return b"".join(chunks)[: entry["size"]]
        chunks = [self._sector(sector) for sector in self._chain(entry["start"], self.fat)]
        return b"".join(chunks)[: entry["size"]]


def _from_doc(data: bytes) -> str:
    compound = _CompoundFile(data)
    word = compound.stream("WordDocument")
    if len(word) < 0x1AA:
        raise ValueError("WordDocument 流太短")
    flags = int.from_bytes(word[0x0A:0x0C], "little")
    table = compound.stream("1Table" if flags & 0x0200 else "0Table")
    fc_clx = int.from_bytes(word[0x01A2:0x01A6], "little")
    lcb_clx = int.from_bytes(word[0x01A6:0x01AA], "little")
    clx = table[fc_clx:fc_clx + lcb_clx]
    if not clx:
        raise ValueError("读不到片段表（CLX）")
    pieces = _doc_piece_table(clx)
    chunks: list[str] = []
    for cp_start, cp_end, offset, compressed in pieces:
        length = cp_end - cp_start
        if length <= 0:
            continue
        if compressed:
            raw = word[offset:offset + length]
            chunks.append(raw.decode("cp1252", "replace"))
        else:
            raw = word[offset:offset + length * 2]
            chunks.append(raw.decode("utf-16-le", "replace"))
    return _doc_clean("".join(chunks))


def _doc_piece_table(clx: bytes) -> list[tuple[int, int, int, bool]]:
    position = 0
    while position < len(clx) and clx[position] == 0x01:      # Prc：跳过
        size = int.from_bytes(clx[position + 1:position + 3], "little")
        position += 3 + size
    if position >= len(clx) or clx[position] != 0x02:          # Pcdt
        raise ValueError("CLX 里没有 Pcdt")
    lcb = int.from_bytes(clx[position + 1:position + 5], "little")
    plc = clx[position + 5:position + 5 + lcb]
    count = (len(plc) - 4) // 12
    if count <= 0:
        raise ValueError("片段表是空的")
    cps = [int.from_bytes(plc[i * 4:i * 4 + 4], "little") for i in range(count + 1)]
    pieces: list[tuple[int, int, int, bool]] = []
    for i in range(count):
        base = (count + 1) * 4 + i * 8
        fc = int.from_bytes(plc[base + 2:base + 6], "little")
        compressed = bool(fc & 0x40000000)
        offset = (fc & 0x3FFFFFFF) // 2 if compressed else fc
        pieces.append((cps[i], cps[i + 1], offset, compressed))
    return pieces


def _doc_clean(text: str) -> str:
    """去掉域代码的指令部分、控制字符；表格单元格换行、段落换行。"""
    out: list[str] = []
    in_field = 0
    skipping = False          # 正在跳过域指令（域分隔符之前的部分）
    for char in text:
        code = ord(char)
        if code == 0x13:                      # 域开始
            in_field += 1
            skipping = True
            continue
        if code == 0x14:                      # 域分隔符：后面是结果，要留下
            skipping = False
            continue
        if code == 0x15:                      # 域结束
            in_field = max(0, in_field - 1)
            skipping = False
            continue
        if skipping:
            continue
        if code in (0x0D, 0x0B, 0x0C):
            out.append("\n")
        elif code == 0x07:                    # 单元格/行结束
            out.append("\t")
        elif code in (0x01, 0x02, 0x05, 0x08, 0x1E, 0x1F):
            continue
        else:
            out.append(char)
    return "".join(out)


def _from_xlsx(data: bytes) -> str:
    """xlsx 也是 zip：workbook 里有工作表清单，sharedStrings 里是共享字符串。"""
    from xml.etree import ElementTree as ET

    main_ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

    def tag(name: str) -> str:
        return f"{{{main_ns}}}{name}"

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = set(archive.namelist())

        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            for item in root.findall(tag("si")):
                shared.append("".join(node.text or "" for node in item.iter(tag("t"))))

        # 工作表名 -> 文件路径（workbook.xml 里只有 r:id，路径要去 rels 里查）
        rels: dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in names:
            for rel in ET.fromstring(archive.read("xl/_rels/workbook.xml.rels")):
                target = str(rel.get("Target") or "").lstrip("/")
                if target and not target.startswith("xl/"):
                    target = "xl/" + target
                rels[str(rel.get("Id") or "")] = target

        sheets: list[tuple[str, str]] = []
        if "xl/workbook.xml" in names:
            book = ET.fromstring(archive.read("xl/workbook.xml"))
            for sheet in book.iter(tag("sheet")):
                rid = sheet.get(f"{{{rel_ns}}}id") or ""
                path = rels.get(rid, "")
                if path and path in names:
                    sheets.append((str(sheet.get("name") or "Sheet"), path))
        if not sheets:
            # 兜底：直接按文件名排（有些生成器不写 rels）
            sheets = [
                (name.rsplit("/", 1)[-1].replace(".xml", ""), name)
                for name in sorted(names)
                if name.startswith("xl/worksheets/") and name.endswith(".xml")
            ]

        lines: list[str] = []
        for title, path in sheets:
            try:
                rows = _xlsx_sheet_rows(archive.read(path), shared, tag)
            except ET.ParseError:
                continue
            if not rows:
                continue
            lines.append(f"【工作表：{title}】")
            lines.extend(rows[:SHEET_MAX_ROWS])
            if len(rows) > SHEET_MAX_ROWS:
                lines.append(f"…（还有 {len(rows) - SHEET_MAX_ROWS} 行，已省略）")
        return "\n".join(lines)


def _xlsx_sheet_rows(xml_bytes: bytes, shared: list[str], tag) -> list[str]:
    """一张工作表 -> 每行一条 `a | b | c`（去掉空行和行尾空列）。"""
    from xml.etree import ElementTree as ET

    root = ET.fromstring(xml_bytes)
    rows: list[str] = []
    for row in root.iter(tag("row")):
        cells: list[str] = []
        for cell in row.findall(tag("c")):
            kind = str(cell.get("t") or "")
            if kind == "inlineStr":
                text = "".join(node.text or "" for node in cell.iter(tag("t")))
            else:
                value = cell.find(tag("v"))
                raw = (value.text or "") if value is not None else ""
                if kind == "s":
                    try:
                        text = shared[int(raw)]
                    except (ValueError, IndexError):
                        text = ""
                else:
                    text = raw
            cells.append(str(text).replace("\n", " ").strip())
        while cells and not cells[-1]:
            cells.pop()
        if any(cells):
            rows.append(" | ".join(cells))
    return rows


def _pdf_streams(data: bytes):
    """吐出所有解压后的内容流（FlateDecode）；解不开的跳过。"""
    for match in re.finditer(rb"stream\r?\n", data):
        start = match.end()
        end = data.find(b"endstream", start)
        if end < 0:
            continue
        chunk = data[start:end]
        try:
            yield zlib.decompress(chunk)
        except zlib.error:
            # 有些 PDF 的流没压缩，或参数不对；原文里如果直接有 Tj 也算
            if b"Tj" in chunk or b"TJ" in chunk:
                yield chunk


def _from_pdf(data: bytes) -> str:
    pieces: list[str] = []
    for stream in _pdf_streams(data):
        pieces.extend(_pdf_text_from_stream(stream))
    return " ".join(pieces)


def _pdf_text_from_stream(stream: bytes) -> list[str]:
    """从内容流里抽 (...)Tj 和 [(..)(..)]TJ 的文本。"""
    out: list[str] = []
    for match in re.finditer(rb"\((?:\\.|[^\\()])*\)\s*Tj", stream):
        out.append(_pdf_unescape(match.group(0)))
    for match in re.finditer(rb"\[(.*?)\]\s*TJ", stream, flags=re.S):
        for inner in re.finditer(rb"\((?:\\.|[^\\()])*\)", match.group(1)):
            out.append(_pdf_unescape(inner.group(0)))
    return out


_PDF_ESCAPES = {
    b"n": "\n", b"r": "\r", b"t": "\t", b"b": "\b", b"f": "\f",
    b"(": "(", b")": ")", b"\\": "\\",
}


def _pdf_unescape(raw: bytes) -> str:
    body = raw[raw.find(b"(") + 1: raw.rfind(b")")]
    out = bytearray()
    i = 0
    while i < len(body):
        char = body[i:i + 1]
        if char == b"\\" and i + 1 < len(body):
            nxt = body[i + 1:i + 2]
            if nxt in _PDF_ESCAPES:
                out.extend(_PDF_ESCAPES[nxt].encode("utf-8"))
                i += 2
                continue
            octal = re.match(rb"[0-7]{1,3}", body[i + 1:i + 4])
            if octal:
                out.append(int(octal.group(0), 8) & 0xFF)
                i += 1 + len(octal.group(0))
                continue
            i += 1
            continue
        out.extend(char)
        i += 1
    return _decode(bytes(out))


def _tidy(text: str) -> str:
    text = str(text or "").replace("\x00", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


__all__ = ["MAX_CHARS", "kind_of", "supported", "extract"]
