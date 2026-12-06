"""本地知识库（Local RAG）索引、切片、安全闸、工具与 HTTP 路由测试。"""

from __future__ import annotations

import asyncio
import io
import json
import os
import tempfile
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

from server import routes_kb
from services import kb_index, kb_tools, memory_profile


@contextmanager
def _isolated_kb_env():
    """把 knowledge_bases.json 和 kb_fts.sqlite3 隔离到临时目录，绝不污染真实 data/。"""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        old_cfg = kb_index.CONFIG_FILE
        old_db = kb_index.DB_PATH
        old_active = memory_profile.active_key()
        kb_index.CONFIG_FILE = root / "config" / "knowledge_bases.json"
        kb_index.DB_PATH = root / "memory" / "kb_fts.sqlite3"
        kb_index._sync_states.clear()
        memory_profile.set_active_key("web:main")
        try:
            yield root
        finally:
            kb_index.CONFIG_FILE = old_cfg
            kb_index.DB_PATH = old_db
            kb_index._sync_states.clear()
            memory_profile.set_active_key(old_active)


def _docx_bytes(paragraphs: list[str]) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


def _xlsx_bytes(sheet_name: str, rows: list[list[str]]) -> bytes:
    wb = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{sheet_name}" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/></Relationships>'
    )
    row_xml = []
    for idx, cols in enumerate(rows, start=1):
        cells = "".join(
            f'<c t="inlineStr"><is><t>{c}</t></is></c>' for c in cols
        )
        row_xml.append(f'<row r="{idx}">{cells}</row>')
    sheet = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(row_xml)}</sheetData></worksheet>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("xl/workbook.xml", wb)
        zf.writestr("xl/_rels/workbook.xml.rels", rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet)
    return buf.getvalue()


class _Handler:
    def __init__(self, path: str, method: str = "GET", body: dict | None = None, bridge=None) -> None:
        self.path = path
        self.command = method
        self.bridge = bridge
        raw = json.dumps(body or {}).encode("utf-8")
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.status: int | None = None

    def send_response(self, code: int) -> None:
        self.status = code

    def send_header(self, key: str, value: str) -> None:
        return None

    def end_headers(self) -> None:
        return None


def test_sensitive_dirs_rejected_and_noise_dirs_skipped():
    for bad in ("/etc", "/etc/ssh", "/usr/bin", "/var", "/var/log", "C:\\Windows", "C:\\Windows\\System32", "~/.ssh", "C:\\"):
        resolved, err = kb_index.validate_kb_path(bad)
        assert resolved is None, f"敏感目录不应通过校验：{bad}"
        assert err
    # macOS 临时目录 /var/folders 与 /private/var/folders 不应被误判为敏感系统目录
    assert kb_index._is_sensitive_path("/var/folders/ab/tmp123/vault") == ""
    assert kb_index._is_sensitive_path("/private/var/folders/ab/tmp123/vault") == ""

    with _isolated_kb_env() as root:
        vault = root / "vault"
        (vault / ".git").mkdir(parents=True)
        (vault / ".obsidian").mkdir(parents=True)
        (vault / "node_modules").mkdir(parents=True)
        (vault / "notes").mkdir(parents=True)
        (vault / ".git" / "config.txt").write_text("git secret token", encoding="utf-8")
        (vault / ".obsidian" / "workspace.json").write_text('{"secret":"obs"}', encoding="utf-8")
        (vault / "node_modules" / "pkg.md").write_text("# ignored pkg", encoding="utf-8")
        (vault / "notes" / "real.md").write_text("# 真实笔记\n这里是正文内容。", encoding="utf-8")

        ok, err, item = kb_index.upsert_base({"id": "v1", "name": "笔记库", "path": str(vault)})
        assert ok and not err and item is not None
        res = kb_index.sync_kb("v1")
        assert res["state"] == "done"
        assert res["scanned"] == 1
        assert res["updated"] == 1
        assert kb_index.search_kb("git secret") == []
        assert kb_index.search_kb("ignored pkg") == []
        hits = kb_index.search_kb("真实笔记")
        assert len(hits) == 1
        assert hits[0]["rel_path"] == "notes/real.md"


def test_markdown_docx_xlsx_txt_chunking_and_indexing():
    with _isolated_kb_env() as root:
        docs = root / "docs"
        docs.mkdir()

        # Markdown：标题层级 + 超长段落二次切分 + 围栏代码块保护
        long_para = "这是关于三层记忆架构的详细说明。" * 35  # > 500 字
        code_block = "```python\ndef hello():\n    return 'fenced_code_intact'\n```"
        md_text = (
            "# 架构设计\n\n"
            "## 记忆系统\n\n"
            f"{long_para}\n\n"
            f"{code_block}\n\n"
            "## 部署方式\n\n"
            "使用便携版 Python 零依赖启动。\n"
        )
        (docs / "arch.md").write_text(md_text, encoding="utf-8")

        # Word (.docx)
        (docs / "spec.docx").write_bytes(_docx_bytes(["需求规格说明书", "本项目支持本地离线知识库检索。"]))

        # Excel (.xlsx)：20 行数据 -> 应按每 15 行拆成 2 片，且每片都带表头
        rows = [["姓名", "部门", "城市"]] + [[f"员工{i}", "研发部", "上海"] for i in range(1, 21)]
        (docs / "staff.xlsx").write_bytes(_xlsx_bytes("花名册", rows))

        # Plain text
        (docs / "memo.txt").write_text("周五下午三点产品评审会议。", encoding="utf-8")

        ok, err, _item = kb_index.upsert_base({"id": "mix", "name": "混合资料库", "path": str(docs)})
        assert ok, err
        res = kb_index.sync_kb("mix")
        assert res["state"] == "done"
        assert res["scanned"] == 4

        # 检查 Markdown 标题层级与代码块完整保留
        md_chunks = kb_index.chunk_markdown(md_text)
        headings = [h for h, _c in md_chunks]
        assert any(h == "架构设计 > 记忆系统" for h in headings)
        assert any(h == "架构设计 > 部署方式" for h in headings)
        assert any("fenced_code_intact" in c and "```python" in c and c.rstrip().endswith("```") for _h, c in md_chunks)

        # 检查 Excel 按 15 行分块且每片带表头
        con = kb_index._open_db()
        try:
            xlsx_rows = con.execute(
                "SELECT heading, content FROM kb_chunks WHERE kb_id='mix' AND rel_path='staff.xlsx' ORDER BY chunk_index"
            ).fetchall()
        finally:
            con.close()
        assert len(xlsx_rows) == 2
        assert xlsx_rows[0][0] == "花名册"
        assert "姓名 | 部门 | 城市" in xlsx_rows[0][1]
        assert "姓名 | 部门 | 城市" in xlsx_rows[1][1]

        # 检查各格式都能搜到
        assert kb_index.search_kb("离线知识库检索")[0]["rel_path"] == "spec.docx"
        assert kb_index.search_kb("产品评审会议")[0]["rel_path"] == "memo.txt"
        assert kb_index.search_kb("花名册 员工18")[0]["rel_path"] == "staff.xlsx"


def test_incremental_sync_add_modify_delete_and_safe_remove():
    with _isolated_kb_env() as root:
        folder = root / "inc"
        folder.mkdir()
        f1 = folder / "a.md"
        f2 = folder / "b.md"
        f1.write_text("# 第一篇\n苹果香蕉测试内容", encoding="utf-8")
        f2.write_text("# 第二篇\n橘子西瓜测试内容", encoding="utf-8")

        ok, _, _ = kb_index.upsert_base({"id": "inc", "name": "增量库", "path": str(folder)})
        assert ok
        r1 = kb_index.sync_kb("inc")
        assert r1["updated"] == 2 and r1["skipped"] == 0

        # 无变更二次同步 -> 全跳过
        r2 = kb_index.sync_kb("inc")
        assert r2["updated"] == 0 and r2["skipped"] == 2

        # 修改 f1、删除 f2、新增 f3
        time.sleep(0.02)
        f1.write_text("# 第一篇新版\n芒果菠萝全新内容", encoding="utf-8")
        st = f1.stat()
        os.utime(f1, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        f2.unlink()
        f3 = folder / "c.md"
        f3.write_text("# 第三篇\n草莓蓝莓新增内容", encoding="utf-8")

        r3 = kb_index.sync_kb("inc")
        assert r3["updated"] == 2  # f1 + f3
        assert r3["removed"] == 1  # f2
        assert kb_index.search_kb("苹果香蕉") == []
        assert kb_index.search_kb("橘子西瓜") == []
        assert kb_index.search_kb("芒果菠萝")[0]["rel_path"] == "a.md"
        assert kb_index.search_kb("草莓蓝莓")[0]["rel_path"] == "c.md"

        # remove_base 只删索引，不删原文件
        ok, err = kb_index.remove_base("inc")
        assert ok and not err
        assert f1.exists() and f3.exists()
        assert kb_index.search_kb("芒果菠萝") == []


def test_kb_read_whitelist_prevents_path_traversal():
    with _isolated_kb_env() as root:
        folder = root / "safe_kb"
        folder.mkdir()
        (root / "secret.txt").write_text("TOP_SECRET_OUTSIDE", encoding="utf-8")
        (folder / "unindexed.bin").write_bytes(b"binary")
        long_md = "\n\n".join(f"## 第{i}节\n" + f"第{i}节正文内容。" * 20 for i in range(5))
        (folder / "guide.md").write_text(long_md, encoding="utf-8")

        kb_index.upsert_base({"id": "safe", "name": "安全库", "path": str(folder)})
        kb_index.sync_kb("safe")

        # 路径穿越必须被拒
        r_bad1 = kb_index.read_kb_chunks("safe", "../secret.txt")
        assert not r_bad1["ok"]
        r_bad2 = kb_index.read_kb_chunks("safe", "..\\secret.txt")
        assert not r_bad2["ok"]
        r_bad3 = kb_index.read_kb_chunks("safe", "unindexed.bin")
        assert not r_bad3["ok"]

        # 白名单内文件正常读取相邻 3 片
        r_ok = kb_index.read_kb_chunks("safe", "guide.md", around_chunk=2)
        assert r_ok["ok"]
        idxs = [c["chunk_index"] for c in r_ok["chunks"]]
        assert idxs == [1, 2, 3]


def test_scope_persona_isolation_and_per_file_cap():
    with _isolated_kb_env() as root:
        d_global = root / "g"
        d_alice = root / "a"
        d_global.mkdir()
        d_alice.mkdir()
        # 单文件 6 个切片都含同一关键词，测试单文件最多返回 2 条
        many_sections = "\n\n".join(f"## 主题{i}\n星际跃迁引擎原理第{i}部分。" for i in range(6))
        (d_global / "warp.md").write_text(many_sections, encoding="utf-8")
        (d_alice / "diary.md").write_text("# 爱丽丝私密\n爱丽丝专属暗号：蓝月亮。", encoding="utf-8")

        kb_index.upsert_base({"id": "pub", "name": "公共库", "path": str(d_global), "scope": "global"})
        kb_index.upsert_base({"id": "alice", "name": "爱丽丝库", "path": str(d_alice), "scope": "web:alice"})
        kb_index.sync_kb("pub")
        kb_index.sync_kb("alice")

        # 单文件限流 <= 2
        hits = kb_index.search_kb("星际跃迁引擎", scope="web:main", limit=5)
        assert len(hits) == 2

        # 人格隔离：web:main 看不到 web:alice 的资料，但看得到 global
        assert kb_index.search_kb("蓝月亮", scope="web:main") == []
        alice_hits = kb_index.search_kb("蓝月亮", scope="web:alice")
        assert len(alice_hits) == 1 and alice_hits[0]["kb_id"] == "alice"
        assert len(kb_index.search_kb("星际跃迁引擎", scope="web:alice")) == 2


def test_phase2_embedding_backfill_and_hybrid_rrf():
    class _FakeEmbed:
        model = "fake-embed-v1"

        def __init__(self) -> None:
            self.calls = 0

        async def embed_texts(self, texts):
            self.calls += 1
            out = []
            for t in texts:
                if "神经网络" in t or "梯度下降" in t:
                    out.append([1.0, 0.0, 0.0])
                else:
                    out.append([0.0, 1.0, 0.0])
            return out

    with _isolated_kb_env() as root:
        folder = root / "vec"
        folder.mkdir()
        (folder / "ml.md").write_text("# 机器学习\n梯度下降用于优化神经网络参数。", encoding="utf-8")
        (folder / "cook.md").write_text("# 菜谱\n番茄炒蛋要先炒蛋再放番茄。", encoding="utf-8")

        kb_index.upsert_base({"id": "v", "name": "向量库", "path": str(folder)})
        kb_index.sync_kb("v")

        # 关闭 Embedding（settings=None）时零调用
        assert asyncio.run(kb_index.embed_pending_chunks("v", settings=None)) == 0

        # 补齐向量
        fake = _FakeEmbed()
        written = asyncio.run(kb_index.embed_pending_chunks("v", client=fake))
        assert written == 2 and fake.calls == 1
        # 断点续算：再次调用零新增
        assert asyncio.run(kb_index.embed_pending_chunks("v", client=fake)) == 0

        # 用无字面重叠但语义向量相近的查询词测试 RRF 召回
        hits = kb_index.search_kb(
            "深度学习训练方法",
            query_vec=[0.98, 0.02, 0.0],
            embed_model="fake-embed-v1",
            limit=3,
        )
        assert hits and hits[0]["rel_path"] == "ml.md"
        assert hits[0]["match_type"] in ("vector", "hybrid")


def test_kb_tools_and_http_routes():
    with _isolated_kb_env() as root:
        folder = root / "notes"
        folder.mkdir()
        (folder / "plan.md").write_text("# 季度计划\n第三季度上线本地知识库功能。", encoding="utf-8")

        # 1) POST /api/kb 挂载
        h_add = _Handler("/api/kb", method="POST", body={"id": "p1", "name": "工作笔记", "path": str(folder)})
        routes_kb.save_kb(h_add)
        assert h_add.status == 200
        d_add = json.loads(h_add.wfile.getvalue().decode("utf-8"))
        assert d_add["ok"] is True

        # 等后台同步线程结束（或直接同步一次保证确定性）
        kb_index.sync_kb("p1")

        # 2) GET /api/kb 列表
        h_list = _Handler("/api/kb", method="GET")
        routes_kb.list_kbs(h_list)
        assert h_list.status == 200
        d_list = json.loads(h_list.wfile.getvalue().decode("utf-8"))
        assert d_list["bases"][0]["file_count"] == 1

        # 3) POST /api/kb/search 试搜
        h_search = _Handler("/api/kb/search", method="POST", body={"query": "本地知识库"})
        routes_kb.search_kb(h_search)
        assert h_search.status == 200
        d_search = json.loads(h_search.wfile.getvalue().decode("utf-8"))
        assert len(d_search["hits"]) == 1

        # 4) kb_tools 调用
        rt = kb_tools.active_runtimes()[0]
        assert rt.chat_safe is True
        by_name = {t.name: t for t in rt.tools}
        search_out = asyncio.run(by_name["kb_search"].call({"query": "本地知识库"}))
        assert "工作笔记" in search_out and "plan.md" in search_out
        read_out = asyncio.run(by_name["kb_read"].call({"kb": "p1", "path": "plan.md", "around_chunk": 0}))
        assert "第三季度上线本地知识库功能" in read_out

        # 5) POST /api/kb/<id>/toggle 停用 -> 搜索不到
        h_tog = _Handler("/api/kb/p1/toggle", method="POST", body={"enabled": False})
        routes_kb.kb_action(h_tog)
        assert h_tog.status == 200
        assert kb_index.has_enabled_kb("web:main") is False

        # 6) DELETE /api/kb/<id> 移除
        h_del = _Handler("/api/kb/p1", method="DELETE")
        routes_kb.kb_action(h_del)
        assert h_del.status == 200
        assert kb_index.load_config() == []
