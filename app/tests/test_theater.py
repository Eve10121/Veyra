"""剧场模式（Theater / RP）后端服务、路由、隔离性与备份回归测试。"""

from __future__ import annotations

import http.client
import json
import shutil
import subprocess
import threading
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import chat_web
from services import auth, backup, theater, theater_extensions, theater_lorebooks, theater_presets
from tests.support import test_tmp_root


def _tmp_dir(name: str) -> Path:
    base = test_tmp_root() / name
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True, exist_ok=True)
    return base


@contextmanager
def _isolated_theater(name: str):
    root = _tmp_dir(name)
    prev = theater.ROOT
    theater.ROOT = root
    try:
        yield root
    finally:
        theater.ROOT = prev


@contextmanager
def _isolated_lorebooks(name: str):
    """世界书走独立目录，测试时和角色卡/会话一起隔离。"""
    root = _tmp_dir(name)
    prev = theater_lorebooks.ROOT
    theater_lorebooks.ROOT = root
    try:
        yield root
    finally:
        theater_lorebooks.ROOT = prev


@contextmanager
def _isolated_presets(name: str):
    root = _tmp_dir(name)
    prev = theater_presets.ROOT
    theater_presets.ROOT = root
    try:
        yield root
    finally:
        theater_presets.ROOT = prev


def test_card_v2_v3_lossless_persistence_and_soft_delete():
    """Card V2/V3 的 character_book、alternate_greetings、extensions 等未知字段必须无损保留。"""
    with _isolated_theater("theater_cards"):
        saved = theater.save_card({
            "spec": "chara_card_v3",
            "spec_version": "3.0",
            "data": {
                "name": "艾琳",
                "description": "银月酒馆的调酒师",
                "first_mes": "欢迎光临，{{user}}。",
                "alternate_greetings": ["今晚喝点什么？", "雨下得真大。"],
                "character_book": {
                    "name": "银月镇设定集",
                    "entries": [{"keys": ["银月"], "content": "一座靠海的雾镇"}],
                },
                "extensions": {
                    "st_plugin_x": {"flag": True},
                    "regex_scripts": [
                        {
                            "scriptName": "AP状态栏",
                            "findRegex": "/<ap_status>([\\s\\S]*?)<\\/ap_status>/gi",
                            "replaceString": "<div class='ap'>$1</div>",
                            "placement": [2],
                            "disabled": False,
                        }
                    ],
                },
                "custom_future_field": "must-survive",
            },
        })
        cid = saved["id"]
        assert saved["spec"] == "chara_card_v3"
        assert saved["deleted"] is False

        loaded = theater.get_card(cid)
        assert loaded is not None
        assert loaded["data"]["character_book"]["entries"][0]["keys"] == ["银月"]
        assert loaded["data"]["alternate_greetings"] == ["今晚喝点什么？", "雨下得真大。"]
        assert loaded["data"]["extensions"]["st_plugin_x"]["flag"] is True
        assert len(loaded["data"]["extensions"]["regex_scripts"]) == 1
        assert loaded["data"]["extensions"]["regex_scripts"][0]["scriptName"] == "AP状态栏"
        assert loaded["data"]["custom_future_field"] == "must-survive"

        # 软删除后默认列表不可见，但墓碑记录仍保留（供 Phase 3 增量同步）
        assert theater.delete_card(cid) is True
        assert theater.list_cards() == []
        tombstones = theater.list_cards(include_deleted=True)
        assert len(tombstones) == 1
        assert tombstones[0]["deleted"] is True


def test_path_traversal_and_svg_rejected():
    """非法 ID 与 SVG 图片必须被拒绝。"""
    with _isolated_theater("theater_sec"):
        try:
            theater.save_card({"id": "../escape", "data": {"name": "bad"}})
            assert False, "应拒绝路径穿越 ID"
        except ValueError:
            pass

        try:
            theater.save_card({
                "data": {"name": "svg-test"},
                "avatar_data_url": "data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=",
            })
            assert False, "应拒绝 SVG Data URL"
        except ValueError:
            pass


def test_session_swipes_and_config_secret_isolation():
    """会话支持 swipes 候选保存；API Key 存放在 secret.json 且接口只返回掩码。"""
    with _isolated_theater("theater_sess") as root:
        card = theater.save_card({"data": {"name": "旅人"}})
        sess = theater.save_session({
            "card_id": card["id"],
            "title": "雾夜初遇",
            "messages": [
                {"role": "assistant", "content": "版1", "swipes": ["版1", "版2"], "swipe_id": 1},
                {"role": "user", "content": "你好"},
            ],
        })
        fetched = theater.get_session(sess["id"])
        assert fetched is not None
        assert fetched["messages"][0]["content"] == "版2"
        assert fetched["messages"][0]["swipe_id"] == 1

        # 会话显式选择的玩家马甲要能落盘（空值表示自动匹配）
        with_persona = theater.save_session({"id": sess["id"], "persona_id": "persona_abc"})
        assert with_persona["persona_id"] == "persona_abc"
        assert theater.get_session(sess["id"])["persona_id"] == "persona_abc"

        # 多玩家马甲 + 默认马甲：保存后读回、脏数据被过滤
        personas_cfg = theater.save_config({
            "personas": [
                {"id": "persona_abc", "name": "风早神人", "description": "高三学生", "bound_card_ids": [card["id"]]},
                {"id": "persona_blank", "name": "  ", "description": "没有名字的会被丢掉"},
                {"id": "persona_del", "name": "删掉的", "deleted": True},
            ],
            "default_persona_id": "persona_abc",
        })
        assert len(personas_cfg["personas"]) == 2
        assert personas_cfg["personas"][0]["name"] == "风早神人"
        assert personas_cfg["personas"][0]["bound_card_ids"] == [card["id"]]
        assert personas_cfg["default_persona_id"] == "persona_abc"
        assert theater.get_config()["personas"][0]["description"] == "高三学生"

        # assistant 正文里的 <think> 只从"发给模型的历史"里剥离，落盘原文保留；不含思考标签时保留原始首尾换行
        assert theater.strip_think_blocks("前<think>想</think>后") == "前后"
        assert theater.strip_think_blocks("只有<thinking>没闭合") == "只有"
        assert theater.strip_think_blocks("\n预设助手块\n") == "\n预设助手块\n"
        sanitized = theater._sanitize_messages_for_llm([
            {"role": "assistant", "content": "<think>内心</think>你好"},
            {"role": "assistant", "content": "\n保留换行\n"},
            {"role": "user", "content": "<think>用户自己写的不动</think>"},
        ])
        assert sanitized[0]["content"] == "你好"
        assert sanitized[1]["content"] == "\n保留换行\n"
        assert sanitized[2]["content"] == "<think>用户自己写的不动</think>"

        cfg = theater.save_config({
            "use_companion_api": False,
            "base_url": "https://example.com/v1",
            "model": "demo-rp",
            "api_key": "sk-secret-1234567890",
            "temperature": 1.05,
        })
        assert cfg["has_api_key"] is True
        assert "1234567890" not in cfg["api_key_masked"]
        assert "api_key" not in cfg
        assert (root / "secret.json").is_file()
        assert "sk-secret-1234567890" not in (root / "config.json").read_text(encoding="utf-8")

        # backup 跳过规则必须跳过 theater/secret.json，但允许 theater/cards/*.json
        assert backup._should_skip(Path("theater") / "secret.json") is True
        assert backup._should_skip(Path("theater") / "cards" / f"{card['id']}.json") is False


def test_stream_completion_zero_tools_and_sse_chunks():
    """流式调用必须不传 tools，且正常产出 delta / done 事件。"""
    captured: dict[str, Any] = {}

    class FakeResp:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def iter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"星光"}}]}'
            yield 'data: {"choices":[{"delta":{"content":"落满窗台。"}}]}'
            yield "data: [DONE]"

    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method, url, headers=None, json=None):
            captured["method"] = method
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            return FakeResp()

    with _isolated_theater("theater_stream"):
        theater.save_config({
            "use_companion_api": False,
            "base_url": "https://opencode.ai/zen/v1",
            "model": "rp-model",
            "api_key": "sk-test-key",
        })
        events = list(
            theater.stream_completion(
                [{"role": "system", "content": "RP"}, {"role": "user", "content": "开始"}],
                {"temperature": 0.85},
                request_id="req_demo",
                client_factory=FakeClient,
            )
        )
        assert "tools" not in captured["json"]
        assert "tool_choice" not in captured["json"]
        assert captured["json"]["stream"] is True
        assert captured["url"] == "https://opencode.ai/zen/v1/chat/completions"
        assert captured["headers"].get("x-opencode-session") == "veyra"
        assert events[0] == ("delta", {"text": "星光"})
        assert events[1] == ("delta", {"text": "落满窗台。"})
        assert events[2][0] == "done"
        assert events[2][1]["text"] == "星光落满窗台。"
        assert events[2][1]["aborted"] is False


def test_http_routes_theater_crud():
    """验证 /api/theater/* 路由在真实 ThreadingHTTPServer 下受 Token 保护并可读写。"""
    with _isolated_theater("theater_http"):
        server = ThreadingHTTPServer(("127.0.0.1", 0), chat_web.Handler)
        port = server.server_address[1]
        prev_bridge = chat_web.Handler.bridge
        chat_web.Handler.bridge = SimpleNamespace(agent_service=None)
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        try:
            tok = auth.token()
            headers = {"X-Auth-Token": tok, "Content-Type": "application/json"}

            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            # 无令牌必须被拒
            conn.request("GET", "/api/theater/cards")
            r0 = conn.getresponse()
            r0.read()
            assert r0.status == 401

            # 保存角色卡
            conn.request(
                "POST",
                "/api/theater/cards/save",
                body=json.dumps({"data": {"name": "雾海船长", "first_mes": "起航了。"}}),
                headers=headers,
            )
            r1 = conn.getresponse()
            j1 = json.loads(r1.read().decode("utf-8"))
            assert r1.status == 200 and j1["ok"] is True
            cid = j1["card"]["id"]

            # 列表查询
            conn.request("GET", "/api/theater/cards", headers={"X-Auth-Token": tok})
            r2 = conn.getresponse()
            j2 = json.loads(r2.read().decode("utf-8"))
            assert r2.status == 200 and len(j2["cards"]) == 1 and j2["cards"][0]["id"] == cid
            conn.close()
        finally:
            server.shutdown()
            server.server_close()
            chat_web.Handler.bridge = prev_bridge


def test_theater_js_core_node():
    """运行 Node 纯逻辑测试：PNG tEXt (chara/ccv3) 解析、提示词管线与显示转换管道。"""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        for cand in (Path(r"C:\Program Files\nodejs\node.exe"), Path(r"C:\Program Files (x86)\nodejs\node.exe")):
            if cand.is_file():
                node = str(cand)
                break
    if not node:
        print("      （跳过：未检测到 node）")
        return
    script = Path(__file__).resolve().parent / "theater_core.test.js"
    res = subprocess.run(
        [node, str(script)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    out = (res.stdout or "") + (res.stderr or "")
    assert res.returncode == 0, "theater_core.test.js 失败：\n" + out
    assert "ok theater_core" in out


def test_sync_lww_diff_push_and_tombstones():
    """双向增量同步按 Last-Write-Wins 合并，软删除墓碑阻止旧端复活已删卡片。"""
    with _isolated_theater("theater_sync_lww"):
        # PC 端有一张较新卡 c_pc，和一张已被 PC 删除的卡 c_del
        c_pc = theater.save_card({"id": "c_pc", "data": {"name": "电脑新卡"}})
        theater.save_card({"id": "c_del", "data": {"name": "已删卡片"}})
        theater.delete_card("c_del")
        c_del_rec = theater.get_card("c_del")
        assert c_del_rec is not None and c_del_rec["deleted"] is True

        # 手机端提交摘要：c_pc 过旧，c_del 还是旧的未删除版本，另有手机新卡 c_mob
        diff = theater.compute_sync_diff({
            "cards": [
                {"id": "c_pc", "updated_at": c_pc["updated_at"] - 5000, "deleted": False},
                {"id": "c_del", "updated_at": c_del_rec["updated_at"] - 5000, "deleted": False},
                {"id": "c_mob", "updated_at": c_pc["updated_at"] + 5000, "deleted": False},
            ],
            "sessions": [],
        })
        pull_ids = {c["id"]: c for c in diff["pull"]["cards"]}
        assert "c_pc" in pull_ids
        assert "c_del" in pull_ids and pull_ids["c_del"]["deleted"] is True
        assert diff["need_push"]["cards"] == ["c_mob"]

        # 手机端推送 c_mob + 尝试用更旧时间戳覆盖 c_del（应被 LWW 拒绝）
        applied = theater.apply_sync_push({
            "cards": [
                {
                    "id": "c_mob",
                    "spec": "chara_card_v2",
                    "data": {"name": "手机离线卡"},
                    "updated_at": c_pc["updated_at"] + 5000,
                    "deleted": False,
                },
                {
                    "id": "c_del",
                    "spec": "chara_card_v2",
                    "data": {"name": "企图复活"},
                    "updated_at": c_del_rec["updated_at"] - 5000,
                    "deleted": False,
                },
            ],
            "sessions": [
                {
                    "id": "s_mob",
                    "card_id": "c_mob",
                    "title": "手机离线聊完",
                    "messages": [{"role": "user", "content": "离线消息"}],
                    "updated_at": c_pc["updated_at"] + 6000,
                    "deleted": False,
                }
            ],
        })
        assert applied == {"cards": 1, "sessions": 1, "lorebooks": 0, "presets": 0}
        assert theater.get_card("c_mob")["data"]["name"] == "手机离线卡"
        assert theater.get_card("c_del")["deleted"] is True
        assert theater.get_session("s_mob")["messages"][0]["content"] == "离线消息"


def test_http_sync_routes_and_export_api():
    """验证 /api/theater/sync/diff、/push 与 /export-api 路由受令牌保护并正常工作。"""
    with _isolated_theater("theater_sync_http"):
        theater.save_config({
            "use_companion_api": False,
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-v4-pro",
            "api_key": "sk-sync-export-test",
            "user_name": "旅人",
        })
        server = ThreadingHTTPServer(("127.0.0.1", 0), chat_web.Handler)
        port = server.server_address[1]
        prev_bridge = chat_web.Handler.bridge
        chat_web.Handler.bridge = SimpleNamespace(agent_service=None)
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        try:
            tok = auth.token()
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            # 无令牌拒绝导出 API Key
            conn.request("GET", "/api/theater/sync/export-api")
            r0 = conn.getresponse()
            r0.read()
            assert r0.status == 401

            # 带令牌成功导出
            conn.request("GET", "/api/theater/sync/export-api", headers={"X-Auth-Token": tok})
            r1 = conn.getresponse()
            j1 = json.loads(r1.read().decode("utf-8"))
            assert r1.status == 200 and j1["ok"] is True
            assert j1["config"]["api_key"] == "sk-sync-export-test"
            assert j1["config"]["model"] == "deepseek-v4-pro"
            assert j1["config"]["user_name"] == "旅人"
            conn.close()
        finally:
            server.shutdown()
            server.server_close()
            chat_web.Handler.bridge = prev_bridge


def test_extension_zip_fallback_zip_slip_and_manifest_query_string():
    """验证 gh-proxy 代理链接转 zip、Zip Slip 拦截以及 manifest.json 含 ?ver= 解析。"""
    import io
    import zipfile

    urls = theater_extensions.derive_zip_urls(
        "https://gh-proxy.org/https://github.com/baibai-git/ST-BaiBai-Book.git"
    )
    assert urls == [
        "https://gh-proxy.org/https://github.com/baibai-git/ST-BaiBai-Book/archive/refs/heads/main.zip",
        "https://gh-proxy.org/https://github.com/baibai-git/ST-BaiBai-Book/archive/refs/heads/master.zip",
    ]
    assert theater_extensions.derive_ext_id(
        "https://gh-proxy.org/https://github.com/baibai-git/ST-BaiBai-Book.git"
    ) == "st-baibai-book"

    with _isolated_theater("theater_ext_zip") as root:
        # 1. Zip Slip 必须被拒绝
        evil_buf = io.BytesIO()
        with zipfile.ZipFile(evil_buf, "w") as zf:
            zf.writestr("../evil.txt", "boom")
        try:
            theater_extensions.safe_extract_zip(evil_buf.getvalue(), root / "out_evil")
            assert False, "应拦截 Zip Slip"
        except ValueError:
            pass

        # 2. 合法 zip（含顶层包裹目录 + manifest.json 的 js 带 ?ver=1.3.5）
        good_buf = io.BytesIO()
        with zipfile.ZipFile(good_buf, "w") as zf:
            zf.writestr(
                "ST-BaiBai-Book-main/manifest.json",
                json.dumps({
                    "display_name": "柏宝书",
                    "version": "1.3.5",
                    "author": "baibai",
                    "js": "dist/index.js?ver=1.3.5",
                    "css": "dist/style.css?v=2",
                    "generate_interceptor": "bbs_generateInterceptor",
                    "loading_order": 10,
                }),
            )
            zf.writestr("ST-BaiBai-Book-main/dist/index.js", "export const ok = true;")
            zf.writestr("ST-BaiBai-Book-main/dist/style.css", "body{}")
        dest = root / "extensions" / "st-baibai-book"
        theater_extensions.safe_extract_zip(good_buf.getvalue(), dest)
        meta = theater_extensions.parse_and_validate_manifest(dest)
        assert meta["display_name"] == "柏宝书"
        assert meta["js"] == "dist/index.js?ver=1.3.5"
        assert meta["generate_interceptor"] == "bbs_generateInterceptor"

        # 3. 静态文件解析剥离 ?ver= 且防路径穿越
        resolved = theater_extensions.resolve_extension_file("st-baibai-book", "dist/index.js?ver=1.3.5")
        assert resolved is not None and resolved[0].name == "index.js"
        assert "javascript" in resolved[1]
        assert theater_extensions.resolve_extension_file("st-baibai-book", "../registry.json") is None


def test_extension_settings_session_extra_and_st_backend_proxy():
    """验证 extension_settings GET/PUT、会话 extra/chatMetadata 无损保留以及副 API 转发。"""
    with _isolated_theater("theater_ext_http"):
        # 验证会话 extra 与 chatMetadata 落盘无损保留
        card = theater.save_card({"data": {"name": "柏宝书测试卡"}})
        sess = theater.save_session({
            "card_id": card["id"],
            "title": "摘要持久化",
            "chat_metadata": {"bbs_tree": {"root": "r1"}, "variables": {"hp": 95}},
            "messages": [
                {
                    "role": "assistant",
                    "content": "剧情正文",
                    "extra": {"bbs_leaf": {"summary": "第一层摘要"}},
                    "variables": {"hp": 95},
                },
            ],
        })
        reloaded = theater.get_session(sess["id"])
        assert reloaded["chat_metadata"]["bbs_tree"]["root"] == "r1"
        assert reloaded["chat_metadata"]["variables"]["hp"] == 95
        assert reloaded["messages"][0]["extra"]["bbs_leaf"]["summary"] == "第一层摘要"
        assert reloaded["messages"][0]["variables"]["hp"] == 95

        # 验证 /api/theater/extension-settings GET / PUT
        server = ThreadingHTTPServer(("127.0.0.1", 0), chat_web.Handler)
        port = server.server_address[1]
        prev_bridge = chat_web.Handler.bridge
        chat_web.Handler.bridge = SimpleNamespace(agent_service=None)
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        try:
            tok = auth.token()
            headers = {"X-Auth-Token": tok, "Content-Type": "application/json"}
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request(
                "PUT",
                "/api/theater/extension-settings",
                body=json.dumps({"settings": {"baibai_book": {"enabled": True, "depth": 4}}}),
                headers=headers,
            )
            r1 = conn.getresponse()
            j1 = json.loads(r1.read().decode("utf-8"))
            assert r1.status == 200 and j1["settings"]["baibai_book"]["depth"] == 4

            conn.request("GET", "/api/theater/extension-settings", headers={"X-Auth-Token": tok})
            r2 = conn.getresponse()
            j2 = json.loads(r2.read().decode("utf-8"))
            assert r2.status == 200 and j2["settings"]["baibai_book"]["enabled"] is True
            conn.close()
        finally:
            server.shutdown()
            server.server_close()
            chat_web.Handler.bridge = prev_bridge


def test_rmtree_force_and_replace_dir_readonly_git_files():
    """Windows 下模拟 .git/objects 只读文件，验证 _rmtree_force 与 _replace_dir 不报 WinError 5。"""
    import os
    import stat

    with _isolated_theater("theater_ext_ro") as root:
        src = root / "staging" / "demo-ext"
        pack_dir = src / ".git" / "objects" / "pack"
        pack_dir.mkdir(parents=True, exist_ok=True)
        ro_file = pack_dir / "pack-demo.idx"
        ro_file.write_bytes(b"readonly-git-object")
        os.chmod(ro_file, stat.S_IREAD)

        dst = root / "extensions" / "demo-ext"
        theater_extensions._replace_dir(src, dst)
        assert not src.exists()
        assert (dst / ".git" / "objects" / "pack" / "pack-demo.idx").is_file()

        # 目标目录里的只读文件也能被 _rmtree_force 彻底删掉
        os.chmod(dst / ".git" / "objects" / "pack" / "pack-demo.idx", stat.S_IREAD)
        theater_extensions._rmtree_force(dst)
        assert not dst.exists()


# 官方 https://code.jquery.com/jquery-3.7.1.min.js 的 SRI（jquery.com 下载页公布的 integrity 值）
JQUERY_371_SRI = "/JqT3SQfawRcv/BIHPThkBvs0OEvtFFmqPF/lYI/Cxo="


def test_lorebook_import_st_raw_preserves_entries_and_raw():
    """导入酒馆 World Info：entries 字典转数组，整份原始 JSON 留在 raw，词条字段一个不丢。"""
    with _isolated_lorebooks("theater_lb_import"):
        st_raw = {
            "name": "银月镇",
            "description": "靠海的雾镇",
            "entries": {
                "0": {"key": ["银月"], "content": "银月镇靠海，常年有雾", "disable": True, "order": 30},
                "1": {
                    "key": ["灯塔"],
                    "keysecondary": ["夜"],
                    "content": "灯塔只在夜里亮",
                    "selective": True,
                    "selectiveLogic": 1,
                    "position": 4,
                    "depth": 2,
                },
                "2": {"keys": ["酒馆"], "content": "银月酒馆", "insertion_order": 12, "useProbability": 80},
            },
        }
        book = theater_lorebooks.save_lorebook(st_raw)

        assert book["name"] == "银月镇"
        assert book["scope"] == "global" and book["enabled"] is True
        assert book["token_budget"] == 2048 and book["recursive_scanning"] is True
        assert len(book["entries"]) == 3
        # 未知字段（useProbability）与酒馆原始写法（key/keysecondary）原样保留
        assert book["entries"][2]["useProbability"] == 80
        assert book["entries"][1]["keysecondary"] == ["夜"]
        assert book["entries"][0]["disable"] is True
        # 原始 JSON 完整保存
        assert book["raw"]["entries"]["1"]["content"] == "灯塔只在夜里亮"
        assert book["raw"]["description"] == "靠海的雾镇"

        loaded = theater_lorebooks.get_lorebook(book["id"])
        assert loaded is not None and len(loaded["entries"]) == 3
        # 再次保存（UI 会整本 PUT 回来）不能把 raw 弄丢
        again = theater_lorebooks.save_lorebook(loaded)
        assert again["raw"]["description"] == "靠海的雾镇"
        assert len(again["entries"]) == 3


def test_lorebook_crud_soft_delete_and_character_scope():
    """新书默认全局；可绑定角色卡；删除是软删除（同步要留墓碑）。"""
    with _isolated_lorebooks("theater_lb_crud"):
        book = theater_lorebooks.save_lorebook({
            "name": "角色专属世界书",
            "scope": "character",
            "character_ids": ["card_abc"],
            "source_card_id": "card_abc",
            "scan_depth": 8,
            "token_budget": 1024,
            "entries": [{"keys": ["旧宅"], "content": "废弃的旧宅", "enabled": True}],
        })
        assert book["scope"] == "character" and book["character_ids"] == ["card_abc"]
        assert book["scan_depth"] == 8 and book["token_budget"] == 1024
        # 内嵌世界书的来源角色卡 ID 必须落盘（防重复提取 / 重复注入）
        assert book["source_card_id"] == "card_abc"

        updated = theater_lorebooks.save_lorebook({"id": book["id"], "name": "改名了", "enabled": False})
        assert updated["name"] == "改名了" and updated["enabled"] is False
        assert updated["source_card_id"] == "card_abc", "没传时保留原来源卡"
        # 没传 entries 时保留原词条
        assert len(updated["entries"]) == 1

        # token_budget：0 = 不限制（不能被 `or 2048` 吞成 2048），上限放到 100 万
        zero_budget = theater_lorebooks.save_lorebook({"id": book["id"], "token_budget": 0})
        assert zero_budget["token_budget"] == 0, "0 必须是 0，不能变回 2048"
        assert theater_lorebooks.get_lorebook(book["id"])["token_budget"] == 0
        big_budget = theater_lorebooks.save_lorebook({"id": book["id"], "token_budget": 131072})
        assert big_budget["token_budget"] == 131072, "131072 不该再被截断成 32768"
        assert theater_lorebooks.apply_sync_record({
            "id": book["id"],
            "token_budget": 0,
            "updated_at": int(big_budget["updated_at"]) + 5,
        }) is True
        assert theater_lorebooks.get_lorebook(book["id"])["token_budget"] == 0

        assert theater_lorebooks.delete_lorebook(book["id"]) is True
        assert [b["id"] for b in theater_lorebooks.list_lorebooks()] == []
        tombstones = theater_lorebooks.list_lorebooks(include_deleted=True)
        assert tombstones[0]["deleted"] is True
        assert theater_lorebooks.delete_lorebook("missing") is False


def test_lorebook_sync_diff_and_push_last_write_wins():
    """lorebooks 纳入增量同步：老的拉下来、新的推上去、旧推送被丢弃。"""
    with _isolated_theater("theater_lb_sync"):
        with _isolated_lorebooks("theater_lb_sync_books"):
            local = theater_lorebooks.save_lorebook({
                "name": "本地世界书",
                "entries": [{"keys": ["本地"], "content": "本地内容"}],
            })

            diff = theater.compute_sync_diff({
                "cards": [],
                "sessions": [],
                "lorebooks": [{"id": local["id"], "updated_at": 1, "deleted": False}],
            })
            assert [b["id"] for b in diff["pull"]["lorebooks"]] == [local["id"]]
            assert diff["need_push"]["lorebooks"] == []

            # 客户端更新 → 需要上传
            diff2 = theater.compute_sync_diff({
                "lorebooks": [{"id": local["id"], "updated_at": int(local["updated_at"]) + 9999, "deleted": False}],
            })
            assert diff2["need_push"]["lorebooks"] == [local["id"]]

            # 推一条更新的 → 落盘
            newer = int(local["updated_at"]) + 9999
            applied = theater.apply_sync_push({
                "lorebooks": [{
                    "id": local["id"],
                    "name": "手机改的",
                    "entries": [{"keys": ["手机"], "content": "手机内容"}],
                    "updated_at": newer,
                    "deleted": False,
                }],
            })
            assert applied["lorebooks"] == 1
            after = theater_lorebooks.get_lorebook(local["id"])
            assert after["name"] == "手机改的"
            assert after["entries"][0]["content"] == "手机内容"
            assert int(after["updated_at"]) == newer

            # 推一条更旧的 → 被判为过期，不覆盖
            stale = theater.apply_sync_push({
                "lorebooks": [{"id": local["id"], "name": "过期的", "updated_at": 1}],
            })
            assert stale["lorebooks"] == 0
            assert theater_lorebooks.get_lorebook(local["id"])["name"] == "手机改的"


def test_http_routes_lorebooks_crud():
    """GET / POST / PUT / DELETE /api/theater/lorebooks 走真实 HTTP（Token 保护）。"""
    with _isolated_lorebooks("theater_lb_http"):
        server = ThreadingHTTPServer(("127.0.0.1", 0), chat_web.Handler)
        port = server.server_address[1]
        prev_bridge = chat_web.Handler.bridge
        chat_web.Handler.bridge = SimpleNamespace(agent_service=None)
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        try:
            tok = auth.token()
            headers = {"X-Auth-Token": tok, "Content-Type": "application/json"}
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)

            conn.request("GET", "/api/theater/lorebooks")
            r0 = conn.getresponse()
            r0.read()
            assert r0.status == 401

            conn.request(
                "POST",
                "/api/theater/lorebooks",
                body=json.dumps({"name": "雾海志", "entries": {"0": {"key": ["雾"], "content": "海上起雾"}}}),
                headers=headers,
            )
            r1 = conn.getresponse()
            j1 = json.loads(r1.read().decode("utf-8"))
            assert r1.status == 200 and j1["ok"] is True
            bid = j1["lorebook"]["id"]
            assert len(j1["lorebook"]["entries"]) == 1

            conn.request("GET", "/api/theater/lorebooks", headers={"X-Auth-Token": tok})
            r2 = conn.getresponse()
            j2 = json.loads(r2.read().decode("utf-8"))
            assert r2.status == 200 and [b["id"] for b in j2["lorebooks"]] == [bid]

            conn.request(
                "PUT",
                f"/api/theater/lorebooks/{bid}",
                body=json.dumps({"name": "雾海志（改）", "enabled": False}),
                headers=headers,
            )
            r3 = conn.getresponse()
            j3 = json.loads(r3.read().decode("utf-8"))
            assert r3.status == 200 and j3["lorebook"]["name"] == "雾海志（改）"
            assert j3["lorebook"]["enabled"] is False

            conn.request("DELETE", f"/api/theater/lorebooks/{bid}", headers={"X-Auth-Token": tok})
            r4 = conn.getresponse()
            j4 = json.loads(r4.read().decode("utf-8"))
            assert r4.status == 200 and j4["deleted"] is True

            conn.request("GET", "/api/theater/lorebooks", headers={"X-Auth-Token": tok})
            r5 = conn.getresponse()
            j5 = json.loads(r5.read().decode("utf-8"))
            assert r5.status == 200 and j5["lorebooks"] == []

            # 带 include_deleted：墓碑仍要能看到（前端靠它判断「这张卡的世界书已提取过」）
            conn.request("GET", "/api/theater/lorebooks?include_deleted=1", headers={"X-Auth-Token": tok})
            r6 = conn.getresponse()
            j6 = json.loads(r6.read().decode("utf-8"))
            assert r6.status == 200
            assert [b["id"] for b in j6["lorebooks"]] == [bid]
            assert j6["lorebooks"][0]["deleted"] is True
            conn.close()
        finally:
            server.shutdown()
            server.server_close()
            chat_web.Handler.bridge = prev_bridge


def test_preset_import_st_json_maps_sampling_and_keeps_raw():
    """导入酒馆 Chat Completion 预设：采样参数映射、prompts/prompt_order 保留、raw 完整。"""
    with _isolated_presets("theater_ps_import"):
        st_preset = {
            "temperature": 0.9,
            "top_p": 0.95,
            "openai_max_tokens": 2048,
            "openai_max_context": 32768,
            "prompts": [
                {"identifier": "main", "role": "system", "content": "主提示", "enabled": True},
                {"identifier": "chatHistory", "enabled": True},
                {
                    "identifier": "3f2a7c1e-9d4b-4a55-8e01-2b6c7d8e9f00",
                    "name": "我的文笔块",
                    "role": "assistant",
                    "content": "正文",
                    "injection_position": 1,
                    "injection_depth": 3,
                    "injection_order": 7,
                    "enabled": True,
                },
            ],
            "prompt_order": [
                {"character_id": 100001, "order": [{"identifier": "main", "enabled": True},
                                                   {"identifier": "chatHistory", "enabled": True}]}
            ],
        }
        preset = theater_presets.save_preset(st_preset)

        assert preset["name"] == "导入预设"
        assert preset["temperature"] == 0.9
        assert preset["max_tokens"] == 2048, "openai_max_tokens 要映射成 max_tokens"
        assert preset["max_context"] == 32768
        assert len(preset["prompts"]) == 3
        # 自定义块的 name / role / 注入位置必须原样保留（否则 UI 只能显示 UUID）
        custom = preset["prompts"][2]
        assert custom["identifier"] == "3f2a7c1e-9d4b-4a55-8e01-2b6c7d8e9f00"
        assert custom["name"] == "我的文笔块"
        assert custom["role"] == "assistant"
        assert custom["injection_position"] == 1
        assert custom["injection_depth"] == 3
        assert preset["prompt_order"][0]["character_id"] == 100001
        assert preset["raw"]["openai_max_context"] == 32768
        assert preset["top_k"] is None and preset["frequency_penalty"] is None

        # 「预设大全」导出格式：{ presets: { 名字: {...} } }
        bundled = theater_presets.save_preset({
            "presets": {"我的预设": {"temperature": 0.5, "prompts": [], "openai_max_tokens": 512}}
        })
        assert bundled["name"] == "我的预设"
        assert bundled["temperature"] == 0.5
        assert bundled["max_tokens"] == 512

        # 再保存一次（UI 整份 PUT 回来）不能丢 raw 与提示词
        again = theater_presets.save_preset(theater_presets.get_preset(preset["id"]))
        assert again["raw"]["openai_max_context"] == 32768
        assert len(again["prompts"]) == 3
        assert again["prompts"][2]["name"] == "我的文笔块"


def test_preset_crud_soft_delete_and_sync_record_last_write_wins():
    """预设的增删改与同步：软删除留墓碑，过期推送被丢弃。"""
    with _isolated_presets("theater_ps_crud"):
        preset = theater_presets.save_preset({
            "name": "文笔预设",
            "temperature": 0.7,
            "top_p": 0.9,
            "prompts": [{"identifier": "main", "content": "旧正文"}],
            "prompt_order": [{"identifier": "main", "enabled": True}],
        })
        assert preset["name"] == "文笔预设"

        updated = theater_presets.save_preset({"id": preset["id"], "name": "文笔预设（改）", "top_k": 40})
        assert updated["name"] == "文笔预设（改）"
        assert updated["top_k"] == 40
        assert len(updated["prompts"]) == 1, "没传 prompts 时保留原提示词块"

        newer = int(updated["updated_at"]) + 9999
        assert theater_presets.apply_sync_record({
            "id": preset["id"], "name": "手机改的", "updated_at": newer, "deleted": False,
        }) is True
        assert theater_presets.get_preset(preset["id"])["name"] == "手机改的"

        assert theater_presets.apply_sync_record({
            "id": preset["id"], "name": "过期的", "updated_at": 1,
        }) is False
        assert theater_presets.get_preset(preset["id"])["name"] == "手机改的"

        assert theater_presets.delete_preset(preset["id"]) is True
        assert [p["id"] for p in theater_presets.list_presets()] == []
        assert theater_presets.list_presets(include_deleted=True)[0]["deleted"] is True


def test_http_routes_presets_crud():
    """GET / POST / PUT / DELETE /api/theater/presets 走真实 HTTP（Token 保护）。"""
    with _isolated_presets("theater_ps_http"):
        server = ThreadingHTTPServer(("127.0.0.1", 0), chat_web.Handler)
        port = server.server_address[1]
        prev_bridge = chat_web.Handler.bridge
        chat_web.Handler.bridge = SimpleNamespace(agent_service=None)
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        try:
            tok = auth.token()
            headers = {"X-Auth-Token": tok, "Content-Type": "application/json"}
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)

            conn.request("GET", "/api/theater/presets")
            r0 = conn.getresponse()
            r0.read()
            assert r0.status == 401

            conn.request(
                "POST",
                "/api/theater/presets",
                body=json.dumps({"temperature": 0.8, "openai_max_tokens": 1500,
                                 "prompts": [{"identifier": "main", "name": "主提示词", "content": "hi"}]}),
                headers=headers,
            )
            r1 = conn.getresponse()
            j1 = json.loads(r1.read().decode("utf-8"))
            assert r1.status == 200 and j1["ok"] is True
            pid = j1["preset"]["id"]
            assert j1["preset"]["max_tokens"] == 1500
            assert j1["preset"]["prompts"][0]["name"] == "主提示词", "POST 不能弄丢 prompts[].name"

            conn.request(
                "PUT",
                f"/api/theater/presets/{pid}",
                body=json.dumps({"name": "改过的预设"}),
                headers=headers,
            )
            r2 = conn.getresponse()
            j2 = json.loads(r2.read().decode("utf-8"))
            assert r2.status == 200 and j2["preset"]["name"] == "改过的预设"

            conn.request("GET", "/api/theater/presets", headers={"X-Auth-Token": tok})
            r3 = conn.getresponse()
            j3 = json.loads(r3.read().decode("utf-8"))
            assert r3.status == 200 and [p["id"] for p in j3["presets"]] == [pid]

            conn.request("DELETE", f"/api/theater/presets/{pid}", headers={"X-Auth-Token": tok})
            r4 = conn.getresponse()
            j4 = json.loads(r4.read().decode("utf-8"))
            assert r4.status == 200 and j4["deleted"] is True
            conn.close()
        finally:
            server.shutdown()
            server.server_close()
            chat_web.Handler.bridge = prev_bridge


def _write_fake_extension(root: Path, ext_id: str = "demo-ext") -> dict[str, Any]:
    """在隔离目录里造一个扩展（带 dist/、.git/、src/、node_modules/、docs/ 噪声）。"""
    ext_dir = root / "extensions" / ext_id
    for sub in ("dist", ".git", "src", "node_modules", "docs"):
        (ext_dir / sub).mkdir(parents=True, exist_ok=True)
    manifest = {
        "display_name": "演示扩展",
        "version": "9.9.9",
        "author": "tester",
        "js": "dist/index.js?ver=9.9.9",
        "css": "dist/index.css",
        "generate_interceptor": "demo_interceptor",
        "loading_order": 42,
    }
    (ext_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    (ext_dir / "dist" / "index.js").write_text("export const demo = 1;", encoding="utf-8")
    (ext_dir / "dist" / "index.css").write_text(".demo{}", encoding="utf-8")
    (ext_dir / "dist" / "chunk.js").write_text("var chunk = 1;", encoding="utf-8")
    (ext_dir / "dist" / "chunk.mjs").write_text("export const chunk = 1;", encoding="utf-8")
    (ext_dir / "src" / "secret.js").write_text("SECRET", encoding="utf-8")
    (ext_dir / "node_modules" / "dep.js").write_text("DEP", encoding="utf-8")
    (ext_dir / ".git" / "config").write_text("GIT", encoding="utf-8")
    (ext_dir / "docs" / "readme.md").write_text("DOC", encoding="utf-8")
    entry = {
        "id": ext_id,
        "repo_url": "https://github.com/x/y.git",
        "display_name": "演示扩展",
        "version": "9.9.9",
        "author": "tester",
        "js": manifest["js"],
        "css": manifest["css"],
        "generate_interceptor": "demo_interceptor",
        "loading_order": 42,
        "enabled": True,
        "installed_at": 1,
        "updated_at": 1790000000000,
    }
    (root / "extensions" / "registry.json").write_text(
        json.dumps([entry], ensure_ascii=False), encoding="utf-8"
    )
    return entry


def test_extension_bundle_skips_git_src_and_strips_query():
    """离线轻量包：只带入口 + 入口目录静态资源，跳过 .git / src / node_modules / docs。"""
    with _isolated_theater("theater_ext_bundle") as root:
        _write_fake_extension(root)

        bundle = theater_extensions.build_extension_bundle("demo-ext")
        files = bundle["files"]
        assert set(files.keys()) == {
            "manifest.json",
            "dist/index.js",
            "dist/index.css",
            "dist/chunk.js",
            "dist/chunk.mjs",
        }
        assert all(not path.startswith((".git/", "src/", "node_modules/", "docs/")) for path in files)
        assert "SECRET" not in "".join(files.values())
        assert files["dist/index.js"] == "export const demo = 1;"

        meta = bundle["meta"]
        assert meta["id"] == "demo-ext"
        assert meta["display_name"] == "演示扩展"
        assert meta["version"] == "9.9.9"
        assert meta["loading_order"] == 42
        assert meta["enabled"] is True
        # 注册表里带 ?ver= 的原样保留，由客户端剥（与 manifest 语义一致）
        assert meta["js"] == "dist/index.js?ver=9.9.9"

        try:
            theater_extensions.build_extension_bundle("没有这个扩展")
            assert False, "不存在的扩展应报错"
        except ValueError:
            pass


def test_sync_diff_includes_extensions_meta():
    """增量同步响应带上扩展摘要，手机端据此判断拉取/清理。"""
    with _isolated_theater("theater_ext_meta") as root:
        _write_fake_extension(root)
        diff = theater.compute_sync_diff({"cards": [], "sessions": [], "lorebooks": [], "presets": []})
        meta = diff.get("extensions_meta")
        assert isinstance(meta, list) and len(meta) == 1
        assert meta[0]["id"] == "demo-ext"
        assert meta[0]["enabled"] is True
        assert meta[0]["deleted"] is False
        assert meta[0]["updated_at"] == 1790000000000


def test_http_route_extension_bundle():
    """GET /api/theater/extensions/{id}/bundle 受 Token 保护并返回离线包。"""
    with _isolated_theater("theater_ext_bundle_http") as root:
        _write_fake_extension(root)
        server = ThreadingHTTPServer(("127.0.0.1", 0), chat_web.Handler)
        port = server.server_address[1]
        prev_bridge = chat_web.Handler.bridge
        chat_web.Handler.bridge = SimpleNamespace(agent_service=None)
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        try:
            tok = auth.token()
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)

            conn.request("GET", "/api/theater/extensions/demo-ext/bundle")
            r0 = conn.getresponse()
            r0.read()
            assert r0.status == 401

            conn.request("GET", "/api/theater/extensions/demo-ext/bundle", headers={"X-Auth-Token": tok})
            r1 = conn.getresponse()
            j1 = json.loads(r1.read().decode("utf-8"))
            assert r1.status == 200 and j1["ok"] is True
            assert "dist/index.js" in j1["files"]
            assert j1["meta"]["version"] == "9.9.9"

            conn.request("GET", "/api/theater/extensions/nope/bundle", headers={"X-Auth-Token": tok})
            r2 = conn.getresponse()
            j2 = json.loads(r2.read().decode("utf-8"))
            assert r2.status == 404 and j2["ok"] is False
            conn.close()
        finally:
            server.shutdown()
            server.server_close()
            chat_web.Handler.bridge = prev_bridge


def test_example_names_do_not_require_tools():
    for role in ('user', 'assistant'):
        named = {'role': role, 'name': 'Speaker_1', 'content': 'hello'}
        assert theater._sanitize_messages_for_llm([named]) == [named]
        assert 'name' not in theater._sanitize_messages_for_llm([{**named, 'name': 'bad name'}])[0]
    for name in ('example_user', 'example_assistant'):
        message = {'role': 'system', 'name': name, 'content': 'example'}
        assert theater._sanitize_messages_for_llm([{**message, 'tool_calls': [{}]}]) == [message]


def test_sampling_extras_passthrough_only_covers_present_fields():
    """预设带来的 top_k / 惩罚项只覆盖传了非空值的字段。"""
    body = {}
    theater._apply_sampling_extras(body, {
        "top_k": 40,
        "frequency_penalty": 0.3,
        "presence_penalty": None,
        "temperature": 0.9,
    })
    assert body == {"top_k": 40, "frequency_penalty": 0.3}
    theater._apply_sampling_extras(body, {"top_k": "", "frequency_penalty": "abc"})
    assert body == {"top_k": 40, "frequency_penalty": 0.3}
    theater._apply_sampling_extras(body, {"top_k": 34, "frequency_penalty": 0, "presence_penalty": -0.2})
    assert body == {"top_k": 34, "frequency_penalty": 0, "presence_penalty": -0.2}


def test_theater_bundles_local_jquery_371_vendor_asset():
    """剧场自带官方压缩版 jQuery 3.7.1：内容与官方 SRI 逐字节一致、伙伴页不静态引入。"""
    import base64
    import hashlib

    app = Path(__file__).resolve().parents[1]
    web = app / "web"
    vendor = web / "static" / "theater" / "vendor" / "jquery-3.7.1.min.js"
    assert vendor.is_file(), "剧场静态目录缺少 vendor/jquery-3.7.1.min.js"

    raw = vendor.read_bytes()
    assert raw.startswith(b"/*! jQuery v3.7.1 |")
    assert b"jquery.org/license" in raw[:200]
    digest = base64.b64encode(hashlib.sha256(raw).digest()).decode()
    assert digest == JQUERY_371_SRI, f"本地 jQuery 与官方发布不一致：sha256-{digest}"

    chat = (web / "chat.html").read_text(encoding="utf-8")
    # 伙伴模式的页面只挂加载器，绝不静态引入 jQuery 本体
    assert "/static/theater/jquery-loader.js" in chat
    assert "jquery-3.7.1.min.js" not in chat
    assert "code.jquery.com" not in chat
    # 加载器必须早于剧场渲染/扩展加载脚本
    loader_pos = chat.index("jquery-loader.js")
    assert loader_pos < chat.index("/static/theater/regex-renderer.js")
    assert loader_pos < chat.index("/static/theater/theater-extensions.js")
    assert loader_pos < chat.index("/static/theater/theater-ui.js")

    loader = (web / "static" / "theater" / "jquery-loader.js").read_text(encoding="utf-8")
    assert "vendor/jquery-3.7.1.min.js" in loader
    assert "'3.7.1'" in loader
    assert "code.jquery.com" not in loader, "不要退回外网 CDN"


def test_theater_jquery_loads_only_inside_theater_mode():
    """前端只在剧场链路里调 ensure()：伙伴模式（app.js 的 companion 分支）不加载 jQuery。"""
    app = Path(__file__).resolve().parents[1]
    theater_dir = app / "web" / "static" / "theater"

    chat = (app / "web" / "chat.html").read_text(encoding="utf-8")
    # 页面级只加载加载器，不加载 jQuery 本体
    assert chat.count("jquery-3.7.1.min.js") == 0

    app_js = (app / "web" / "static" / "app.js").read_text(encoding="utf-8")
    theater_branch = app_js[app_js.index("if (mode === 'theater')") :]
    theater_branch = theater_branch[: theater_branch.index("}\n")]
    assert "VeyraTheater.jquery" in theater_branch and "ensure(" in theater_branch

    ui_js = (theater_dir / "theater-ui.js").read_text(encoding="utf-8")
    assert "ensureTheaterJQuery" in ui_js
    # 进剧场渲染时先挂 jQuery，再铺开第三方扩展
    assert ui_js.index("await ensureTheaterJQuery();") < ui_js.index("extLoader.bootOnce(")

    ext_js = (theater_dir / "theater-extensions.js").read_text(encoding="utf-8")
    # 扩展模块 import 之前必须等 jQuery（bootOnce 与单个扩展两条入口都要）
    assert ext_js.index("await ensureJQuery();") < ext_js.index("await import(modUrl);")
    boot_only = ext_js[ext_js.index("async function bootOnce") :]
    assert boot_only.index("await ensureJQuery();") < boot_only.index("await loadSettingsFirst();")

    # 沙盒 iframe（状态栏 / tavern_helper 脚本）按需注入，不在主页面全局挂载
    renderer = (theater_dir / "regex-renderer.js").read_text(encoding="utf-8")
    assert "function referencesJQuery" in renderer
    assert "data-veyra-jquery" in renderer
    runner = (theater_dir / "tavern-script-runner.js").read_text(encoding="utf-8")
    assert "jqueryTag" in runner and "buildJQueryScriptTag" in runner


def test_offline_theater_page_ships_local_jquery_for_apk():
    """手机离线剧场页也走同一份本地 jQuery，且 build-apk.ps1 会把它同步进 APK。"""
    root = Path(__file__).resolve().parents[2]
    mobile_www = root / "mobile" / "www" / "theater"
    index = (mobile_www / "index.html").read_text(encoding="utf-8")
    assert './jquery-loader.js' in index
    assert index.index("jquery-loader.js") < index.index("regex-renderer.js")
    # 离线页 <body> 必须带 mode-theater：否则 theater.css 的 body:not(.mode-theater)
    # 规则会把 ST 扩展挂点（#top-settings-holder / #extensionsMenu）整块 display:none
    assert '<body class="mode-theater">' in index
    # mobile/www/theater/* 为 build-apk.ps1 打包产物（.gitignore 忽略），CI 干净检出时校验源文件与打包脚本
    static_theater = root / "app" / "web" / "static" / "theater"
    assert (static_theater / "jquery-loader.js").is_file()
    assert (static_theater / "vendor" / "jquery-3.7.1.min.js").is_file()
    build_ps1 = (root / "mobile" / "build-apk.ps1").read_text(encoding="utf-8")
    assert "jquery-loader.js" in build_ps1 or "static\\theater" in build_ps1 or "static/theater" in build_ps1
    if (mobile_www / "theater-ui.js").is_file():
        assert (mobile_www / "jquery-loader.js").is_file()
        assert (mobile_www / "vendor" / "jquery-3.7.1.min.js").is_file()

    # 680px 手机端：扩展入口在「更多」下拉里占满整行、与其它按钮同高
    css = (root / "app" / "web" / "static" / "theater" / "theater.css").read_text(encoding="utf-8")
    mobile_start = css.index("@media (max-width: 680px)")
    mobile_block = css[mobile_start:css.index("@media (max-width: 640px)")]
    assert ".th-topbar-actions .th-st-anchors" in mobile_block
    assert ".th-topbar-actions .th-st-ext-menu" in mobile_block
    assert "height: 52px" in mobile_block
    # 手机端「⋯」变成底部抽屉：遮罩 + 固定贴底 + 圆角 + 手柄
    assert ".th-sheet-mask {" in mobile_block
    assert "position: fixed" in mobile_block
    assert "border-radius: 20px 20px 0 0" in mobile_block
    assert ".th-sheet-handle" in mobile_block
    assert ".th-sheet-grid {" in mobile_block and "repeat(3, 1fr)" in mobile_block
    # 阅读区：收窄留白 + 隐藏重复的 AI 名字
    assert ".th-row.is-char .th-row-speaker" in mobile_block
    assert ".th-row.is-char .th-bubble-body" in mobile_block
    # 保险：离线存储模块里也有补 class 的兜底函数与键盘检测
    offline_js = (root / "app" / "web" / "static" / "theater" / "theater-offline.js").read_text(encoding="utf-8")
    assert "ensureTheaterModeClass" in offline_js
    assert "classList.add('mode-theater')" in offline_js
    assert "installKeyboardInsetWatcher" in offline_js

    # 手机离线页：底部 4 Tab 带内联 SVG 图标 + 键盘弹起收起
    assert "keyboard-open" in index
    assert index.count("<svg viewBox=\"0 0 24 24\"") >= 4
    assert "installKeyboardInsetWatcher" in index

    # 剧场模式会藏掉伙伴顶栏；窄屏必须留一条只放汉堡键的细栏，否则其它剧场面板的侧栏没法打开。
    # 注意必须限定在 PC 壳（.app > header）：离线页自己的 .m-header 不能被一起藏掉，否则顶部空一块。
    assert "body.mode-theater .app > header" in css
    assert "body.mode-theater header {" not in css, "不能用裸 header 选择器，会误伤离线页 .m-header"
    assert "body.mode-theater .rail-open" in css
    narrow_start = css.index("@media (max-width: 600px)")
    narrow_block = css[narrow_start:narrow_start + 900]
    assert "body.mode-theater .app > header" in narrow_block
    assert "min-height: 46px" in narrow_block

    # 输入条单层胶囊 / 卡库图标按钮不被 .panel button 的内边距挤扁
    assert ".panel .th-card-icon-btn" in css
    assert "padding: 0 !important" in css
    assert "min-width: 34px" in css
    assert ".panel .th-card-icon-btn svg" in css

    # 抽屉切面板自动关闭：三个渲染入口 + destroyRunners 都要兜底
    ui_src = (root / "app" / "web" / "static" / "theater" / "theater-ui.js").read_text(encoding="utf-8")
    assert "function disposeTheaterSheet" in ui_src
    assert "function closeTheaterSheet" in ui_src
    for fn in ("async function renderTheaterCards() {", "async function renderTheaterLorebooks() {", "async function renderTheaterSettings() {"):
        idx = ui_src.index(fn)
        assert "disposeTheaterSheet();" in ui_src[idx:idx + 120], f"{fn} 入口要关闭抽屉"
    assert "destroyRunners: () => {\n        disposeTheaterSheet();" in ui_src

    # 预设导入用文件名命名
    preset_src = (root / "app" / "web" / "static" / "theater" / "preset-engine.js").read_text(encoding="utf-8")
    assert "applyImportFileName" in preset_src
    assert "applyImportFileName" in ui_src

    # COEP 必须是 credentialless，否则外链图床立绘被拦成 NotSameOriginAfterDefaultedToSameOriginByCoep
    web = (root / "app" / "chat_web.py").read_text(encoding="utf-8")
    assert 'Cross-Origin-Embedder-Policy", "credentialless"' in web
    assert 'Cross-Origin-Embedder-Policy", "require-corp"' not in web

    # 沙盒 iframe 桥接：window.SillyTavern.getContext() + 脚本按钮桩
    rr_self = (root / "app" / "web" / "static" / "theater" / "regex-renderer.js").read_text(encoding="utf-8")
    assert "window.SillyTavern=new Proxy({getContext:stContext}" in rr_self or "window.SillyTavern={getContext:stContext}" in rr_self
    assert "appendInexistentScriptButtons" in rr_self
    assert "replaceScriptButtons" in rr_self
    # 同卡脚本共用一个 runner iframe
    runner_src = (root / "app" / "web" / "static" / "theater" / "tavern-script-runner.js").read_text(encoding="utf-8")
    assert "Array.isArray(script)" in runner_src
    assert "scriptIds" in runner_src
    vue_vendor = root / "app" / "web" / "static" / "theater" / "vendor" / "vue.global.prod.js"
    assert vue_vendor.is_file(), "缺少 vendor/vue.global.prod.js"
    assert vue_vendor.stat().st_size > 100_000

    rr_src = (root / "app" / "web" / "static" / "theater" / "regex-renderer.js").read_text(encoding="utf-8")
    assert "referencesVue" in rr_src
    assert "buildVueScriptTag" in rr_src
    assert "data-veyra-vue" in rr_src
    assert 'name="referrer" content="no-referrer"' in rr_src
    assert "buildCardErrorTrapScript" in rr_src
    assert "Window.prototype" in rr_src
    assert "[theater-card-iframe-err]" in rr_src
    assert ".th-topbar .th-rail-toggle" in css
    # 手机空舞台与加载失败也会带 panel-theater-stage，此时顶栏是唯一的返回入口。
    assert ".app:has(> #panel.panel-theater-stage .th-rail-toggle) > header" in css
    assert ".app:has(> #panel.panel-theater-stage) > header" not in css
    assert "@media (max-width: 768px)" in css
    ui_js = (root / "app" / "web" / "static" / "theater" / "theater-ui.js").read_text(encoding="utf-8")
    assert "thRailToggle" in ui_js
    assert 'id="thRailToggle"' in ui_js
    # 离线独立剧场走底部 Tab、没有侧栏，不该出现汉堡键
    assert "offlineMode" in ui_js

    # 共享目录才是源：mobile/www/theater 由 build-apk.ps1 整目录覆盖同步
    build = (root / "mobile" / "build-apk.ps1").read_text(encoding="utf-8-sig")
    assert "Copy-Item (Join-Path $sharedTheater '*') $wwwTheater -Recurse -Force" in build
    assert "Copy-Item (Join-Path $wwwTheater '*') $publicTheater -Recurse -Force" in build


def test_save_card_assets_and_security_validation():
    """验证后端 save_card 保留安全位图 card_assets、拒绝 SVG 与超限资源。"""
    tiny_png_b64 = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a8X8AAAAASUVORK5CYII="
    )
    png_url = f"data:image/png;base64,{tiny_png_b64}"
    with _isolated_theater("theater_card_assets"):
        saved = theater.save_card({
            "spec": "chara_card_v3",
            "spec_version": "3.0",
            "data": {"name": "资源卡"},
            "avatar_data_url": png_url,
            "card_assets": [
                {
                    "key": "emotion:happy",
                    "type": "emotion",
                    "name": "happy",
                    "mime": "image/png",
                    "bytes": 68,
                    "uri": "embedded://assets/happy.png",
                    "zip_path": "assets/happy.png",
                    "data_url": png_url,
                }
            ],
            "asset_report": {"source": "charx", "importedCount": 1, "missing": []},
            "import_meta": {"source_format": "charx", "source_hash": "0123456789abcdef"},
        })
        loaded = theater.get_card(saved["id"])
        assert loaded is not None
        assert len(loaded["card_assets"]) == 1
        assert loaded["card_assets"][0]["key"] == "emotion:happy"
        assert loaded["asset_report"]["source"] == "charx"
        assert loaded["import_meta"]["source_hash"] == "0123456789abcdef"

        # 拒绝 SVG 脚本 Data URL
        try:
            theater.save_card({
                "spec": "chara_card_v3",
                "data": {"name": "恶意卡"},
                "card_assets": [
                    {"key": "icon:x", "data_url": "data:image/svg+xml;base64,PHN2Zz48L3N2Zz4="}
                ],
            })
            assert False, "应拒绝 SVG 资源"
        except ValueError as exc:
            assert "仅支持" in str(exc)

        # 拒绝超过 MAX_CARD_ASSETS 数量上限
        try:
            theater.save_card({
                "spec": "chara_card_v3",
                "data": {"name": "超限卡"},
                "card_assets": [{"key": f"k{i}", "data_url": png_url} for i in range(theater.MAX_CARD_ASSETS + 1)],
            })
            assert False, "应拒绝超过数量上限的资源"
        except ValueError as exc:
            assert "超过上限" in str(exc)


def test_list_models_uses_saved_secret_and_proxy():
    """独立剧场 API 未重填 Key 时应读取 _load_secret() 并透传代理配置，不再抛 NameError。"""
    with _isolated_theater("theater_list_models"):
        theater.save_config({
            "use_companion_api": False,
            "base_url": "https://opencode.ai/inference/go/openai/v1/chat/completions",
            "api_key": "sk-test-saved-key",
            "proxy_mode": "custom",
            "proxy_url": "http://127.0.0.1:7890",
        })
        captured: dict[str, Any] = {}

        class _FakeResp:
            status_code = 200
            text = ""

            def json(self):
                return {"result": [{"model": "deepseek-v4.1-flash"}, {"id": "gpt-4o"}]}

        class _FakeClient:
            def __init__(self, **kwargs):
                captured["client_kwargs"] = kwargs

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def get(self, url, headers=None):
                captured["url"] = url
                captured["headers"] = dict(headers or {})
                return _FakeResp()

        prev_client = theater.httpx.Client
        theater.httpx.Client = _FakeClient
        try:
            res = theater.list_models({"use_companion_api": False, "base_url": "", "api_key": ""})
        finally:
            theater.httpx.Client = prev_client
        assert res["ok"] is True
        assert res["models"] == ["deepseek-v4.1-flash", "gpt-4o"]
        assert captured["url"] == "https://opencode.ai/inference/go/openai/v1/models"
        assert captured["headers"]["Authorization"] == "Bearer sk-test-saved-key"
        assert captured["headers"]["x-opencode-session"] == "veyra"
        assert captured["client_kwargs"].get("proxy") == "http://127.0.0.1:7890"



def test_world_info_config_validation_and_sync_fields():
    with _isolated_theater("theater_wi_cfg") as root:
        cfg = theater.get_config()
        assert cfg["world_info_use_global_budget"] is False
        assert cfg["world_info_budget"] == 25
        assert cfg["world_info_budget_cap"] == 0
        assert cfg["world_info_recursive"] is True
        assert cfg["world_info_character_strategy"] == 1

        cfg = theater.save_config({
            "world_info_use_global_budget": True,
            "world_info_budget": 150,
            "world_info_budget_cap": 4096,
            "world_info_min_activations": 3,
            "world_info_min_activations_depth_max": 12,
            "world_info_max_recursion_steps": 2,
            "world_info_recursive": False,
            "world_info_case_sensitive": True,
            "world_info_match_whole_words": True,
            "world_info_use_group_scoring": True,
            "world_info_include_names": False,
            "world_info_character_strategy": 9,
            "world_info_overflow_alert": True,
        })
        assert cfg["world_info_use_global_budget"] is True
        assert cfg["world_info_budget"] == 100
        assert cfg["world_info_budget_cap"] == 4096
        assert cfg["world_info_min_activations"] == 3
        assert cfg["world_info_min_activations_depth_max"] == 12
        assert cfg["world_info_max_recursion_steps"] == 2
        assert cfg["world_info_recursive"] is False
        assert cfg["world_info_character_strategy"] == 2
        assert cfg["world_info_overflow_alert"] is True

        diff = theater.compute_sync_diff({})
        pc_cfg = diff["pc_config"]
        assert pc_cfg["world_info_use_global_budget"] is True
        assert pc_cfg["world_info_budget"] == 100
        assert pc_cfg["world_info_budget_cap"] == 4096
        assert pc_cfg["world_info_recursive"] is False
        assert pc_cfg["world_info_character_strategy"] == 2

        exported = theater.export_mobile_api_config()
        assert exported["world_info_budget"] == 100
        assert exported["world_info_use_global_budget"] is True

        theater.save_config({"api_key": "sk-main-key"})
        cfg = theater.save_config({
            "mvu_settings": {
                "更新方式": "额外模型解析",
                "额外模型解析配置": {
                    "模型来源": "自定义",
                    "api地址": "https://example.com/v1",
                    "接口协议": "gemini",
                    "模型名称": "mvu-model",
                    "启用自动请求": False,
                    "请求次数": 99,
                },
            },
            "mvu_api_key": "sk-mvu-secret",
        })
        assert cfg["mvu_settings"]["更新方式"] == "额外模型解析"
        extra = cfg["mvu_settings"]["额外模型解析配置"]
        assert extra["模型来源"] == "自定义"
        assert extra["api地址"] == "https://example.com/v1"
        assert extra["接口协议"] == "gemini"
        assert extra["模型名称"] == "mvu-model"
        assert extra["启用自动请求"] is False
        assert extra["请求次数"] == 10
        assert cfg["has_mvu_api_key"] is True
        assert "mvu_api_key" not in cfg
        assert "sk-mvu-secret" not in json.dumps(cfg, ensure_ascii=False)
        secrets = theater._load_secret()
        assert secrets["api_key"] == "sk-main-key"
        assert secrets["mvu_api_key"] == "sk-mvu-secret"
        diff = theater.compute_sync_diff({})
        assert diff["pc_config"]["mvu_settings"]["更新方式"] == "额外模型解析"
        exported = theater.export_mobile_api_config()
        assert exported["mvu_settings"]["额外模型解析配置"]["模型名称"] == "mvu-model"
        assert exported["mvu_api_key"] == "sk-mvu-secret"
