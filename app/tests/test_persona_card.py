"""人设卡片导出/导入（白名单隐私剥离、魔数校验、超限拦截、新建隔离与覆盖快照）测试。"""

from __future__ import annotations

import base64
import io
import json
import tempfile
from contextlib import contextmanager
from pathlib import Path

import media
from server import routes_persona
from services import persona, persona_card, ui_prefs, versions

_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


@contextmanager
def _isolated_card_env():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        old_pdir = persona.SESSION_DIR
        old_avatar_dir = media.SESSION_AVATAR_DIR
        old_ui_file = ui_prefs.FILE
        old_snap = versions.snapshot

        persona.SESSION_DIR = root / "persona" / "sessions"
        media.SESSION_AVATAR_DIR = root / "media" / "avatars"
        ui_prefs.FILE = root / "config" / "ui.json"
        snapshots: list[str] = []
        versions.snapshot = lambda reason="manual", **kw: (snapshots.append(reason) or {"id": f"snap-{len(snapshots)}", "reason": reason})
        try:
            yield root, snapshots
        finally:
            persona.SESSION_DIR = old_pdir
            media.SESSION_AVATAR_DIR = old_avatar_dir
            ui_prefs.FILE = old_ui_file
            versions.snapshot = old_snap


class _Handler:
    def __init__(self, path: str, body: dict | None = None, bridge=None) -> None:
        self.path = path
        self.command = "POST"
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


def test_export_whitelist_strips_secrets_and_memory():
    with _isolated_card_env() as (root, _snaps):
        persona.save_session("web:main", "【角色名字】小汐\n温柔安静的学习搭子。")
        ui_prefs.save({"theme_light": "hearth", "bubble_style": "solid", "remote_url": "http://192.168.1.9:8765"})
        # 即使同目录存在密钥/记忆文件，白名单导出器绝不读取
        (root / ".env").write_text("API_KEY=sk-top-secret-123456", encoding="utf-8")

        card, warnings, filename = persona_card.export_card(
            "web:main",
            author="Eve10121",
            tagline="安静陪你写代码",
            tags=["学习", "陪伴"],
            include_avatar=False,
            include_appearance=True,
        )
        assert card["schema"] == persona_card.SCHEMA
        assert card["meta"]["name"] == "小汐"
        assert card["meta"]["author"] == "Eve10121"
        assert "学习" in card["meta"]["tags"]
        assert "小汐" in card["persona_text"]
        assert filename.endswith(".json")
        # 严格白名单：外观不含 remote_url，整份 JSON 不含任何密钥
        assert "remote_url" not in card["appearance"]
        assert card["appearance"]["theme_light"] == "hearth"
        dumped = json.dumps(card, ensure_ascii=False)
        assert "sk-top-secret" not in dumped
        assert "192.168.1.9" not in dumped
        assert warnings == []


def test_parse_rejects_svg_and_invalid_magic_avatar():
    svg_b64 = base64.b64encode(b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>').decode("ascii")
    bad_card = {
        "schema": persona_card.SCHEMA,
        "meta": {"name": "恶意卡片"},
        "persona_text": "你好",
        "avatar": {"mime": "image/png", "data_base64": svg_b64},
    }
    parsed, err = persona_card.parse_card(bad_card)
    assert parsed is None and "非法" in err

    # 合法 PNG 魔数通过
    good_card = {
        "schema": persona_card.SCHEMA,
        "meta": {"name": "正常卡片"},
        "persona_text": "【角色名字】晴空\n阳光开朗。",
        "avatar": {"mime": "image/png", "data_base64": base64.b64encode(_TINY_PNG).decode("ascii")},
        "appearance": {"theme_light": "invalid_theme_xyz", "bubble_style": "gradient"},
    }
    parsed2, err2 = persona_card.parse_card(good_card)
    assert parsed2 is not None and not err2
    assert parsed2["avatar"]["mime"] == "image/png"
    # 非法外观字段被静默忽略，合法字段保留
    assert "theme_light" not in parsed2["appearance"]
    assert parsed2["appearance"]["bubble_style"] == "gradient"


def test_parse_rejects_oversized_card_and_long_persona():
    too_big = b"x" * (persona_card.MAX_CARD_BYTES + 10)
    parsed, err = persona_card.parse_card(too_big)
    assert parsed is None and "过大" in err

    too_long = {
        "schema": persona_card.SCHEMA,
        "persona_text": "字" * (persona_card.MAX_PERSONA_CHARS + 1),
    }
    parsed2, err2 = persona_card.parse_card(too_long)
    assert parsed2 is None and "过长" in err2


def test_import_new_persona_isolates_existing_sessions():
    with _isolated_card_env():
        persona.save_session("web:main", "【角色名字】原主人格\n原有设定不可被改动。")
        card = {
            "schema": persona_card.SCHEMA,
            "meta": {"name": "新角色"},
            "persona_text": "【角色名字】新角色\n全新设定。",
            "avatar": {"mime": "image/png", "data_base64": base64.b64encode(_TINY_PNG).decode("ascii")},
        }
        ok, err, res = persona_card.import_card(card, mode="new")
        assert ok and not err
        assert res["session_key"].startswith("web:card_")
        assert res["has_avatar"] is True
        # 原有人格丝毫未动
        assert "原主人格" in persona.load_session("web:main")
        assert "新角色" in persona.load_session(res["session_key"])
        assert media.session_avatar_file(res["session_key"]) is not None


def test_import_overwrite_creates_snapshot_before_writing():
    with _isolated_card_env() as (_root, snaps):
        persona.save_session("web:main", "【角色名字】旧人设\n旧内容。")
        snaps.clear()
        card = {
            "schema": persona_card.SCHEMA,
            "meta": {"name": "覆盖人设"},
            "persona_text": "【角色名字】覆盖人设\n新内容。",
        }
        ok, err, res = persona_card.import_card(card, mode="overwrite", target_session_key="web:main")
        assert ok and not err
        assert "before-card-import" in snaps
        assert res["snapshot"]["reason"] == "before-card-import"
        assert "覆盖人设" in persona.load_session("web:main")


def test_routes_persona_card_export_preview_import():
    with _isolated_card_env():
        persona.save_session("web:main", "【角色名字】路由测试\n测试正文。")

        h_exp = _Handler("/api/persona/card/export", {"session_key": "web:main", "include_avatar": False})
        routes_persona.export_card(h_exp)
        assert h_exp.status == 200
        d_exp = json.loads(h_exp.wfile.getvalue().decode("utf-8"))
        assert d_exp["ok"] is True and d_exp["card"]["meta"]["name"] == "路由测试"

        h_prev = _Handler("/api/persona/card/preview", {"card": d_exp["card"]})
        routes_persona.preview_card(h_prev)
        assert h_prev.status == 200
        assert json.loads(h_prev.wfile.getvalue().decode("utf-8"))["ok"] is True

        h_imp = _Handler("/api/persona/card/import", {"card": d_exp["card"], "mode": "new"})
        routes_persona.import_card(h_imp)
        assert h_imp.status == 200
        d_imp = json.loads(h_imp.wfile.getvalue().decode("utf-8"))
        assert d_imp["ok"] is True and d_imp["mode"] == "new"


def test_export_pick_folder_writes_to_chosen_directory():
    with _isolated_card_env() as (root, _snaps):
        out_dir = root / "exports"
        out_dir.mkdir()
        persona.save_session("web:main", "【角色名字】导出路径测试\n正文。")
        old_pick = persona_card.pick_export_folder
        try:
            persona_card.pick_export_folder = lambda title="": str(out_dir)
            h_ok = _Handler("/api/persona/card/export", {"session_key": "web:main", "include_avatar": False, "pick_folder": True})
            routes_persona.export_card(h_ok)
            assert h_ok.status == 200
            d_ok = json.loads(h_ok.wfile.getvalue().decode("utf-8"))
            assert d_ok["ok"] is True and d_ok["saved_path"]
            saved = Path(d_ok["saved_path"])
            assert saved.is_file() and saved.parent == out_dir.resolve()

            # 用户取消选择文件夹
            persona_card.pick_export_folder = lambda title="": ""
            h_cancel = _Handler("/api/persona/card/export", {"session_key": "web:main", "include_avatar": False, "pick_folder": True})
            routes_persona.export_card(h_cancel)
            assert h_cancel.status == 200
            assert json.loads(h_cancel.wfile.getvalue().decode("utf-8"))["cancelled"] is True
        finally:
            persona_card.pick_export_folder = old_pick
