"""HTTP 与 SSE 路由整合测试：真启 ThreadingHTTPServer + chat_web.Handler。

覆盖 `app/server/routes_*.py` 的 12 个路由模块、认证守卫（Token/Host/Origin）、
静态资源、Chat send/cancel/reset、SSE 串流、Sessions/Pet/Config/Persona/Memory/
Extensions/Games/Proactive/UI/Backup/Versions/App 路由，完全隔离在内存桩与
VEYRA_TEST_TMP 中，不触碰真实 `data/` 目录。
"""

from __future__ import annotations

import http.client
import io
import json
import os
import shutil
import tempfile
import threading
import time
import urllib.error
import wave
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch

import chat_web
from services import app_release, auth, backup, games, tts, versions
from services.event_bus import EventBus
from services.tts import synthesizer, text_cache
from tests.support import test_tmp_root


def _tmp_root() -> Path:
    base = test_tmp_root() / "http_routes_test"
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True, exist_ok=True)
    return base


class FakeHeartbeat:
    def __init__(self) -> None:
        self.pings = 0

    def touch(self) -> None:
        self.pings += 1


class FakeAgentService:
    def __init__(self) -> None:
        self.reloaded: list[str] = []

    def reload_persona(self, text: str) -> tuple[bool, str]:
        self.reloaded.append(text)
        return True, ""


class FakeBridge:
    """实现 routes_*.py 调用的全部 Bridge 接口，全部跑在内存里。"""

    def __init__(self) -> None:
        self.bus = EventBus()
        self.active_key = "web:main"
        self.agent_service = FakeAgentService()
        self.submitted: list[dict[str, Any]] = []
        self.cancelled_calls = 0
        self.reset_calls = 0
        self.shutdown_calls = 0
        self.mode = "chat"
        self.sessions = [
            {"key": "web:main", "title": "主会话", "mode": "chat", "active": True},
        ]
        self.config_state = {"provider": "openai", "model": "gpt-4o-mini"}
        self.persona_text = "你是测试助手"
        self.proactive_state = {"enabled": False, "idle_minutes": 10}
        self.extensions = [{"name": "websearch", "enabled": True, "config": {}}]

    # —— SSE / Chat ——
    def listen(self):
        return self.bus.listen()

    def unlisten(self, channel) -> None:
        self.bus.unlisten(channel)

    def meta(self) -> dict[str, Any]:
        return {"bot_name": "Veyra", "active_key": self.active_key, "mode": self.mode}

    def history(self) -> list[dict[str, Any]]:
        return [{"role": "user", "text": "hi"}, {"role": "assistant", "text": "hello"}]

    def tools_view(self) -> dict[str, Any]:
        return {"categories": [{"name": "基础", "tools": ["web_search"]}]}

    def submit(
        self,
        text: str,
        *,
        images: list[dict] | None = None,
        image_refs: list[dict] | None = None,
        display: str | None = None,
        call_id: str = "",
    ) -> tuple[bool, str]:
        self.submitted.append(
            {
                "text": text,
                "images": list(images or []),
                "image_refs": list(image_refs or []),
                "display": display,
                "call_id": call_id,
            }
        )
        return True, ""

    def cancel(self) -> dict[str, Any]:
        self.cancelled_calls += 1
        return {"ok": True, "cancelled": True}

    def regenerate(self, text: str | None = None) -> tuple[bool, str, dict, int]:
        if text == "__busy__":
            return False, "正在回复中", {}, 409
        if text == "__empty__":
            return False, "没有可重试的对话", {}, 400
        next_text = (text or "").strip() or "原提问"
        return True, "", {"ok": True, "text": next_text, "history": [], "removed": 2}, 200

    def reset(self) -> None:
        self.reset_calls += 1

    def request_shutdown(self) -> None:
        self.shutdown_calls += 1

    def delete_messages(self, ids) -> dict[str, Any]:
        return {"ok": True, "deleted": len(ids or [])}

    # —— Sessions ——
    def sessions_view(self) -> dict[str, Any]:
        return {"active": self.active_key, "items": list(self.sessions)}

    def new_session(self, payload: dict[str, Any]) -> tuple[bool, str, dict, int]:
        title = str(payload.get("title") or "新会话")
        key = f"web:s{len(self.sessions)}"
        self.sessions.append({"key": key, "title": title, "mode": "chat", "active": False})
        return True, "", self.sessions_view(), 200

    def switch_session(self, payload: dict[str, Any]) -> tuple[bool, str, dict, int]:
        key = str(payload.get("key") or "")
        if not any(item["key"] == key for item in self.sessions):
            return False, "会话不存在", self.sessions_view(), 404
        self.active_key = key
        for item in self.sessions:
            item["active"] = item["key"] == key
        return True, "", self.sessions_view(), 200

    def rename_session(self, payload: dict[str, Any]) -> tuple[bool, str, dict, int]:
        key = str(payload.get("key") or "")
        title = str(payload.get("title") or "")
        for item in self.sessions:
            if item["key"] == key:
                item["title"] = title or key
                return True, "", self.sessions_view(), 200
        return False, "会话不存在", self.sessions_view(), 404

    def set_session_mode(self, payload: dict[str, Any]) -> tuple[bool, str, dict, int]:
        mode = str(payload.get("mode") or "")
        if mode not in ("chat", "work"):
            return False, "无效模式", self.sessions_view(), 400
        self.mode = mode
        return True, "", self.sessions_view(), 200

    def delete_session(self, payload: dict[str, Any]) -> tuple[bool, str, dict, int]:
        key = str(payload.get("key") or "")
        if key == "web:main":
            return False, "主会话不能删", self.sessions_view(), 400
        self.sessions = [item for item in self.sessions if item["key"] != key]
        return True, "", self.sessions_view(), 200

    # —— Pet ——
    def pet_state_view(self) -> tuple[int, str, str]:
        return 7, "测试气泡", "thinking"

    def pet_cmd_view(self) -> tuple[str, int, str]:
        return "act", 3, "aGFwcHk"

    def pet_action(self, action: str) -> dict[str, Any]:
        if action not in ("happy", "sleep", "type"):
            return {"ok": False, "error": "未知动作"}
        return {"ok": True, "action": action}

    def note_pet_event(self, kind: str) -> dict[str, Any]:
        return {"ok": True, "kind": kind}

    def note_pet_answer(self, ask_id: str, index: Any) -> dict[str, Any]:
        return {"ok": True, "id": ask_id, "index": index}

    def pet_act(self, action: str, seconds: float) -> dict[str, Any]:
        return {"ok": True, "action": action, "seconds": seconds}

    def pet_move_to(self, target: str, x: float | None, y: float | None) -> dict[str, Any]:
        return {"ok": True, "target": target, "x": x, "y": y}

    def pet_mouth(self, ms: float, source: str = "manual") -> dict[str, Any]:
        return {"ok": True, "ms": ms, "source": source}

    def pet_ask(self, question: str, options: list[str], timeout: float = 15.0) -> dict[str, Any]:
        return {"ok": True, "question": question, "options": options}

    def note_cua_confirm(self, cid: str, allow: bool) -> dict[str, Any]:
        return {"ok": True, "id": cid, "allow": allow}

    # —— Config / Onboarding / Persona ——
    def config_view(self) -> dict[str, Any]:
        return dict(self.config_state)

    def update_config(self, payload: dict[str, Any]) -> tuple[bool, str, dict, int]:
        if payload.get("provider") == "bad":
            return False, "不支持的 provider", self.config_view(), 400
        self.config_state.update({k: v for k, v in payload.items() if k in ("provider", "model")})
        return True, "", self.config_view(), 200

    def fetch_models(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not payload.get("base_url"):
            return {"ok": False, "error": "缺少地址"}
        return {"ok": True, "models": ["model-a", "model-b"]}

    def onboarding_view(self) -> dict[str, Any]:
        return {"configured": True, "provider": self.config_state["provider"]}

    def test_connection(self, payload: dict[str, Any]) -> dict[str, Any]:
        if payload.get("fail"):
            return {"ok": False, "error": "连接失败"}
        return {"ok": True, "latency_ms": 12}

    def persona_view(self) -> dict[str, Any]:
        return {"text": self.persona_text, "source": "memory"}

    def update_persona(self, payload: dict[str, Any]) -> tuple[bool, str, dict, int]:
        text = str(payload.get("text") or "").strip()
        if not text:
            return False, "人设不能为空", self.persona_view(), 400
        self.persona_text = text
        return True, "", self.persona_view(), 200

    # —— Proactive / UI / Cache ——
    def proactive_view(self) -> dict[str, Any]:
        return dict(self.proactive_state)

    def set_proactive(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.proactive_state.update(payload)
        return {"ok": True, **self.proactive_state}

    def tray_notice(self, since: int) -> dict[str, Any]:
        return {"latest": since + 1, "items": [{"id": since + 1, "text": "主动消息"}]}

    def cache_stats(self) -> dict[str, Any]:
        return {"images": {"count": 1, "bytes": 42}, "text": {"count": 2}, "tts": {"count": 0}}

    def clear_image_cache(self) -> dict[str, Any]:
        return {"ok": True, "cleared": 1}

    def clear_text_cache(self) -> dict[str, Any]:
        return {"ok": True, "cleared": 2}

    def clear_tts_cache(self) -> dict[str, Any]:
        return {"ok": True, "cleared": 0}

    def set_pet_enabled(self, enabled: bool) -> bool:
        return bool(enabled)

    def apply_pet_style(self) -> bool:
        return True

    # —— Extensions / Memory ——
    def extensions_view(self) -> dict[str, Any]:
        return {"items": list(self.extensions), "dir": "data/extensions"}

    def toggle_extension(self, payload: dict[str, Any]) -> tuple[bool, str, dict, int]:
        name = str(payload.get("name") or "")
        for item in self.extensions:
            if item["name"] == name:
                item["enabled"] = bool(payload.get("enabled"))
                return True, "", self.extensions_view(), 200
        return False, "没有这个扩展", self.extensions_view(), 404

    def update_extension_config(self, payload: dict[str, Any]) -> tuple[bool, str, dict, int]:
        name = str(payload.get("name") or "")
        for item in self.extensions:
            if item["name"] == name:
                item["config"].update(payload.get("values") or {})
                return True, "", self.extensions_view(), 200
        return False, "没有这个扩展", self.extensions_view(), 404

    def memory_preview(self, text: str, key: str) -> dict[str, Any]:
        if not text:
            return {"ok": False, "error": "text 不能为空"}
        return {"ok": True, "text": text, "key": key or self.active_key, "hits": ["条目1"]}

    def summary_test(self) -> dict[str, Any]:
        return {"ok": True, "summary": "测试摘要结果"}

    def set_summary(self, key: str, text: str) -> dict[str, Any]:
        if not key:
            return {"ok": False, "error": "缺少 key"}
        return {"ok": True, "key": key, "text": text}


@contextmanager
def _live_server():
    tmp = _tmp_root()
    old_token_file = auth.TOKEN_FILE
    old_token_cache = auth._token
    auth.TOKEN_FILE = tmp / "server.token"
    auth._token = None
    bridge = FakeBridge()
    heartbeat = FakeHeartbeat()

    class _TestHandler(chat_web.Handler):
        pass

    _TestHandler.bridge = bridge
    _TestHandler.heartbeat = heartbeat
    server = ThreadingHTTPServer(("127.0.0.1", 0), _TestHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield port, auth.token(), bridge, heartbeat
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        auth.TOKEN_FILE = old_token_file
        auth._token = old_token_cache


def _req(
    port: int,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        hdrs = dict(headers or {})
        raw = b""
        if body is not None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json; charset=utf-8")
        conn.request(method, path, body=raw if body is not None else None, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, data
    finally:
        conn.close()


def _json(data: bytes) -> dict[str, Any]:
    return json.loads(data.decode("utf-8"))


def test_http_auth_guard_enforces_token_host_and_origin():
    with _live_server() as (port, tok, _bridge, _hb):
        # 1. /api/health 免令牌
        status, headers, body = _req(port, "GET", "/api/health")
        assert status == 200
        assert _json(body) == {"ok": True, "app": "Veyra"}
        assert headers.get("cross-origin-opener-policy") == "same-origin"
        assert headers.get("cross-origin-embedder-policy") == "credentialless"

        # 2. 受保护接口无令牌返回 401
        status, _, body = _req(port, "GET", "/api/meta")
        assert status == 401
        assert "缺少访问令牌" in _json(body)["error"]

        # 3. 支持 ?t= / X-Auth-Token / Cookie 三种方式
        s1, _, _ = _req(port, "GET", f"/api/meta?t={tok}")
        s2, _, _ = _req(port, "GET", "/api/meta", headers={"X-Auth-Token": tok})
        s3, _, _ = _req(port, "GET", "/api/meta", headers={"Cookie": f"ma_token={tok}"})
        assert (s1, s2, s3) == (200, 200, 200)

        # 4. 非法 Host / Origin 拦截 403
        s_host, _, _ = _req(port, "GET", "/api/health", headers={"Host": "evil.example.com"})
        s_origin, _, _ = _req(
            port,
            "POST",
            f"/api/ping?t={tok}",
            headers={"Origin": "https://evil.example.com"},
        )
        assert s_host == 403
        assert s_origin == 403


def test_http_static_index_and_404():
    with _live_server() as (port, tok, _bridge, _hb):
        s_page, hdrs_page, html = _req(port, "GET", "/")
        assert s_page == 200
        assert "text/html" in hdrs_page.get("content-type", "")
        assert b"<html" in html.lower()

        s_css, hdrs_css, css = _req(port, "GET", "/static/styles/base.css")
        assert s_css == 200
        assert hdrs_css.get("cache-control") == "no-store"
        assert len(css) > 100

        s_js, hdrs_js, js = _req(port, "GET", "/static/panels/start.js")
        assert s_js == 200
        assert hdrs_js.get("cache-control") == "no-store"
        assert b"VeyraPanels" in js

        s_manifest, _, _ = _req(port, "GET", "/manifest.webmanifest")
        s_sw, _, _ = _req(port, "GET", "/sw.js")
        assert (s_manifest, s_sw) == (200, 200)

        # 目录穿越与未知路径返回 404
        s_trav, _, _ = _req(port, "GET", "/static/../../chat_web.py")
        s_404, _, _ = _req(port, "GET", f"/api/does-not-exist?t={tok}")
        assert s_trav == 404
        assert s_404 == 404


def test_http_chat_send_cancel_reset_and_history():
    with _live_server() as (port, tok, bridge, hb):
        h = {"X-Auth-Token": tok}

        s_meta, _, b_meta = _req(port, "GET", "/api/meta", headers=h)
        assert s_meta == 200
        assert _json(b_meta)["bot_name"] == "Veyra"

        s_hist, _, b_hist = _req(port, "GET", "/api/history", headers=h)
        assert s_hist == 200
        assert len(_json(b_hist)["items"]) == 2

        s_tools, _, b_tools = _req(port, "GET", "/api/tools", headers=h)
        assert s_tools == 200
        assert _json(b_tools)["categories"][0]["name"] == "基础"

        s_ping, _, _ = _req(port, "POST", "/api/ping", headers=h)
        assert s_ping == 200 and hb.pings == 1

        s_empty, _, _ = _req(port, "POST", "/api/send", body={"text": "   "}, headers=h)
        assert s_empty == 400

        s_send, _, b_send = _req(port, "POST", "/api/send", body={"text": "hello"}, headers=h)
        assert s_send == 200 and _json(b_send)["ok"] is True
        assert bridge.submitted[-1]["text"] == "hello"
        call = {"text": "语音消息", "call_id": "turn42", "session_key": bridge.active_key}
        assert _req(port, "POST", "/api/send", body=call, headers=h)[0] == 200
        assert bridge.submitted[-1]["call_id"] == "turn42"
        other = {**call, "session_key": "web:other"}
        assert _req(port, "POST", "/api/send", body=other, headers=h)[0] == 409
        assert len(bridge.submitted) == 2

        s_cancel, _, b_cancel = _req(port, "POST", "/api/cancel", headers=h)
        assert s_cancel == 200 and _json(b_cancel)["cancelled"] is True
        assert bridge.cancelled_calls == 1

        s_reg_def, _, b_reg_def = _req(port, "POST", "/api/regenerate", body={}, headers=h)
        s_reg_edit, _, b_reg_edit = _req(
            port, "POST", "/api/regenerate", body={"text": "改写后的提问"}, headers=h
        )
        s_reg_busy, _, _ = _req(port, "POST", "/api/regenerate", body={"text": "__busy__"}, headers=h)
        s_reg_empty, _, _ = _req(port, "POST", "/api/regenerate", body={"text": "__empty__"}, headers=h)
        assert s_reg_def == 200 and _json(b_reg_def)["text"] == "原提问"
        assert s_reg_edit == 200 and _json(b_reg_edit)["text"] == "改写后的提问"
        assert (s_reg_busy, s_reg_empty) == (409, 400)

        s_reset, _, b_reset = _req(port, "POST", "/api/reset", headers=h)
        assert s_reset == 200 and _json(b_reset)["ok"] is True
        assert bridge.reset_calls == 1


def test_http_sse_events_streams_delta_and_reply():
    with _live_server() as (port, tok, bridge, _hb):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request("GET", f"/api/events?t={tok}")
            resp = conn.getresponse()
            assert resp.status == 200
            assert "text/event-stream" in (resp.getheader("Content-Type") or "")

            hello_line = resp.fp.readline().decode("utf-8")
            blank_line = resp.fp.readline().decode("utf-8")
            assert hello_line.startswith(": hello")
            assert blank_line == "\n" or blank_line == "\r\n"

            bridge.bus.emit({"type": "delta", "text": "你好"})
            bridge.bus.emit({"type": "reply", "text": "你好呀"})

            received: list[dict[str, Any]] = []
            deadline = time.monotonic() + 3.0
            while len(received) < 2 and time.monotonic() < deadline:
                line = resp.fp.readline().decode("utf-8").strip()
                if line.startswith("data: "):
                    received.append(json.loads(line[6:]))

            assert received == [
                {"type": "delta", "text": "你好", "_seq": 1},
                {"type": "reply", "text": "你好呀", "_seq": 2},
            ]
        finally:
            conn.close()


def test_http_sessions_and_pet_state_routes():
    with _live_server() as (port, tok, bridge, _hb):
        h = {"X-Auth-Token": tok}

        s_list, _, b_list = _req(port, "GET", "/api/sessions", headers=h)
        assert s_list == 200 and _json(b_list)["active"] == "web:main"

        s_new, _, b_new = _req(port, "POST", "/api/sessions/new", body={"title": "工作区"}, headers=h)
        assert s_new == 200
        new_key = _json(b_new)["sessions"]["items"][-1]["key"]

        s_sw, _, b_sw = _req(port, "POST", "/api/sessions/switch", body={"key": new_key}, headers=h)
        assert s_sw == 200 and _json(b_sw)["sessions"]["active"] == new_key

        s_ren, _, b_ren = _req(
            port, "POST", "/api/sessions/rename", body={"key": new_key, "title": "新名字"}, headers=h
        )
        assert s_ren == 200
        assert any(i["title"] == "新名字" for i in _json(b_ren)["sessions"]["items"])

        s_mode_ok, _, _ = _req(port, "POST", "/api/sessions/mode", body={"mode": "work"}, headers=h)
        s_mode_bad, _, _ = _req(port, "POST", "/api/sessions/mode", body={"mode": "invalid"}, headers=h)
        assert (s_mode_ok, s_mode_bad) == (200, 400)

        s_del, _, _ = _req(port, "POST", "/api/sessions/delete", body={"key": new_key}, headers=h)
        assert s_del == 200 and len(bridge.sessions) == 1

        # /api/pet/state 按协议走头部 + 纯文本气泡
        s_pet, hdrs_pet, body_pet = _req(port, "GET", "/api/pet/state", headers=h)
        assert s_pet == 200
        assert hdrs_pet.get("x-pet-seq") == "7"
        assert hdrs_pet.get("x-pet-status") == "thinking"
        assert hdrs_pet.get("x-pet-cmd") == "act"
        assert body_pet.decode("utf-8") == "测试气泡"

        s_act_ok, _, _ = _req(port, "POST", "/api/pet/action", body={"action": "happy"}, headers=h)
        s_act_bad, _, _ = _req(port, "POST", "/api/pet/action", body={"action": "nope"}, headers=h)
        assert (s_act_ok, s_act_bad) == (200, 400)


def _check_cloud_tts(port, headers, bridge):
    """使用真实配置、合成和缓存路由，只替换上游 HTTP，不读写用户的密钥和语音。"""
    root = auth.TOKEN_FILE.parent
    audio = io.BytesIO()
    with wave.open(audio, "wb") as wav:
        wav.setparams((1, 2, 24000, 0, "NONE", ""))
        wav.writeframes(bytes(1024))

    def post(path, body, expected=200):
        status, _, data = _req(port, "POST", "/api/tts" + path, body=body, headers=headers)
        assert status == expected, data
        assert b"brz_test" not in data and b"other-secret" not in data
        return _json(data)

    with (
        patch.object(tts, "CONFIG_FILE", root / "tts.json"),
        patch.object(tts, "CACHE_DIR", root),
        patch.object(synthesizer, "CACHE_DIR", root),
        patch.object(text_cache, "CACHE_DIR", root),
        patch.object(bridge, "pet_mouth_for_text", create=True),
        patch("urllib.request.urlopen") as send,
    ):
        post("/config", {"backend": "cloud", "cloud_api_key": "other-secret-9999",
                         "emotion_voices": {"happy": "other-voice"}})
        breeze = {"cloud_style": "breezeblue"}
        key = "brz_test_12345678"
        post("/config", breeze, 400)
        post("/config", {**breeze, "breezeblue_api_key": key}, 400)
        assert not send.called
        send.return_value = io.BytesIO(b'{"voices":[{"voice_id":"voc_1","name":"Blue"}]}')
        result = post("/voices", {**breeze, "breezeblue_api_key": key, "voice_type": "default"})
        assert result["voices"] == [{"id": "voc_1", "name": "Blue"}]
        request = send.call_args.args[0]
        assert request.get_method() == "GET" and request.get_header("Xi-api-key") == key
        assert request.full_url == "https://api.breeze.blue/v1/voices?voice_type=default&page_size=100"
        assert not tts.load_config()["breezeblue_api_key"]
        cfg = post("/config", {**breeze, "breezeblue_api_key": key, "breezeblue_voice": "voc_1"})["config"]
        assert cfg["breezeblue_api_key"] == "…5678" and cfg["cloud_api_key"] == "…9999"
        status, _, saved = _req(port, "GET", "/api/tts/config", headers=headers)
        assert status == 200 and _json(saved) == cfg
        post("/clone", {}, 400)
        send.return_value = io.BytesIO(audio.getvalue())
        sample = {"text": "你好呀。", "emotion": "happy"}
        url = post("", sample)["url"]
        request = send.call_args.args[0]
        assert request.full_url == "https://api.breeze.blue/v1/text-to-speech/voc_1?output_format=wav_24000"
        assert request.get_method() == "POST" and request.get_header("Xi-api-key") == key
        assert not request.has_header("Authorization")
        assert json.loads(request.data) == {"text": "你好呀。"}
        status, _, body = _req(port, "GET", url, headers=headers)
        assert status == 200 and body == audio.getvalue()
        assert post("", sample)["url"] == url and send.call_count == 2
        post("/config", {"breezeblue_api_key": cfg["breezeblue_api_key"],
                         "breezeblue_model": "breeze-tts-2.6", "breezeblue_instructions": "轻声"})
        send.return_value = io.BytesIO(audio.getvalue())
        assert post("", sample)["url"] != url
        assert json.loads(send.call_args.args[0].data) == {
            "text": "你好呀。", "model_id": "breeze-tts-2.6", "instructions": "轻声",
        }
        send.return_value = io.BytesIO(b'{"voices":[]}')
        assert post("/voices", {**breeze, "search": "Blue & Sky"})["voices"] == []
        request = send.call_args.args[0]
        assert request.get_header("Xi-api-key") == key
        assert request.full_url.endswith("voice_type=personal&page_size=100&search=Blue+%26+Sky")
        send.side_effect = urllib.error.HTTPError("https://api.breeze.blue", 401, "error", {}, io.BytesIO(key.encode()))
        assert "401" in post("", {"text": "另一句话"}, 502)["error"]
        post("/config", {"cloud_style": "openai"})
        assert tts.load_config()["cloud_api_key"] == "other-secret-9999"
        send.side_effect = None
        send.return_value = io.BytesIO(audio.getvalue())
        post("", sample)
        assert send.call_args.args[0].get_header("Authorization") == "Bearer other-secret-9999"
        post("/config", {"cloud_style": "qwen"})
        send.side_effect = [
            io.BytesIO(b'{"output":{"audio":{"url":"https://example.test/audio.wav"}}}'),
            io.BytesIO(audio.getvalue()),
        ]
        post("", sample)
        assert send.call_args.args[0] == "https://example.test/audio.wav"


def test_http_config_onboarding_and_persona_routes():
    with _live_server() as (port, tok, _bridge, _hb):
        h = {"X-Auth-Token": tok}

        s_cfg, _, b_cfg = _req(port, "GET", "/api/config", headers=h)
        assert s_cfg == 200 and "providers" in _json(b_cfg)
        _check_cloud_tts(port, h, _bridge)

        s_upd_ok, _, b_upd = _req(port, "POST", "/api/config", body={"model": "gpt-4.1"}, headers=h)
        s_upd_bad, _, _ = _req(port, "POST", "/api/config", body={"provider": "bad"}, headers=h)
        assert s_upd_ok == 200 and _json(b_upd)["config"]["model"] == "gpt-4.1"
        assert s_upd_bad == 400

        s_mod_ok, _, b_mod = _req(
            port, "POST", "/api/models", body={"base_url": "https://api.example.com"}, headers=h
        )
        s_mod_bad, _, _ = _req(port, "POST", "/api/models", body={}, headers=h)
        assert s_mod_ok == 200 and _json(b_mod)["models"] == ["model-a", "model-b"]
        assert s_mod_bad == 400

        s_onb, _, b_onb = _req(port, "GET", "/api/onboarding", headers=h)
        s_test_ok, _, _ = _req(port, "POST", "/api/onboarding/test", body={}, headers=h)
        s_test_bad, _, _ = _req(port, "POST", "/api/onboarding/test", body={"fail": True}, headers=h)
        assert s_onb == 200 and _json(b_onb)["configured"] is True
        assert (s_test_ok, s_test_bad) == (200, 400)

        s_p1, _, b_p1 = _req(port, "GET", "/api/persona", headers=h)
        s_p2, _, b_p2 = _req(port, "POST", "/api/persona", body={"text": "新人设"}, headers=h)
        s_p3, _, _ = _req(port, "POST", "/api/persona", body={"text": "   "}, headers=h)
        assert s_p1 == 200 and _json(b_p1)["text"] == "你是测试助手"
        assert s_p2 == 200 and _json(b_p2)["persona"]["text"] == "新人设"
        assert s_p3 == 400


def test_http_proactive_ui_i18n_and_cache_routes():
    with _live_server() as (port, tok, _bridge, _hb):
        h = {"X-Auth-Token": tok}

        s_pro_get, _, b_pro = _req(port, "GET", "/api/proactive", headers=h)
        assert s_pro_get == 200 and _json(b_pro)["enabled"] is False
        s_pro_set, _, b_pro2 = _req(port, "POST", "/api/proactive", body={"enabled": True}, headers=h)
        assert s_pro_set == 200 and _json(b_pro2)["enabled"] is True

        s_notice, _, b_notice = _req(port, "GET", "/api/host/notice?since=4", headers=h)
        assert s_notice == 200 and _json(b_notice)["latest"] == 5

        s_cache, _, b_cache = _req(port, "GET", "/api/cache", headers=h)
        assert s_cache == 200 and _json(b_cache)["images"]["count"] == 1

        s_clr_ok, _, b_clr = _req(port, "POST", "/api/cache/clear", body={"kind": "images"}, headers=h)
        s_clr_bad, _, _ = _req(port, "POST", "/api/cache/clear", body={"kind": "unknown"}, headers=h)
        assert s_clr_ok == 200 and _json(b_clr)["cleared"] == 1
        assert s_clr_bad == 400

        s_i18n_ok, _, b_i18n = _req(port, "GET", "/api/i18n/ja", headers=h)
        s_i18n_404, _, _ = _req(port, "GET", "/api/i18n/not-a-lang", headers=h)
        assert s_i18n_ok == 200 and "strings" in _json(b_i18n)
        assert s_i18n_404 == 404


def test_http_extensions_games_and_memory_routes():
    old_games_view = games.view
    games.view = lambda: {"items": [{"name": "maa", "running": False}]}
    try:
        with _live_server() as (port, tok, _bridge, _hb):
            h = {"X-Auth-Token": tok}

            s_ext, _, b_ext = _req(port, "GET", "/api/extensions", headers=h)
            assert s_ext == 200 and _json(b_ext)["items"][0]["name"] == "websearch"

            s_tog, _, b_tog = _req(
                port, "POST", "/api/extensions/toggle", body={"name": "websearch", "enabled": False}, headers=h
            )
            assert s_tog == 200 and _json(b_tog)["extensions"]["items"][0]["enabled"] is False

            s_ecfg, _, b_ecfg = _req(
                port,
                "POST",
                "/api/extensions/config",
                body={"name": "websearch", "values": {"timeout": 15}},
                headers=h,
            )
            assert s_ecfg == 200 and _json(b_ecfg)["extensions"]["items"][0]["config"]["timeout"] == 15

            s_games, _, b_games = _req(port, "GET", "/api/games", headers=h)
            assert s_games == 200 and _json(b_games)["items"][0]["name"] == "maa"

            s_prev, _, b_prev = _req(
                port, "POST", "/api/memory/preview", body={"text": "今天吃什么"}, headers=h
            )
            assert s_prev == 200 and _json(b_prev)["hits"] == ["条目1"]

            s_sum_test, _, b_sum_test = _req(port, "POST", "/api/memory/summary-test", headers=h)
            assert s_sum_test == 200 and _json(b_sum_test)["summary"] == "测试摘要结果"

            s_sum_save, _, b_sum_save = _req(
                port, "POST", "/api/memory/summary", body={"key": "web:main", "text": "摘要"}, headers=h
            )
            assert s_sum_save == 200 and _json(b_sum_save)["text"] == "摘要"
    finally:
        games.view = old_games_view


def test_http_versions_backup_and_app_version_routes():
    old_v_hist = versions.history
    old_v_stat = versions.status
    old_b_desc = backup.describe
    old_app_rel = app_release.release
    versions.history = lambda limit=20: [{"id": "snap-1", "ts": 1000}]
    versions.status = lambda: {"count": 1, "limit": 20}
    backup.describe = lambda: {"items": [{"id": "bak-1", "size": 10}], "dir": "mock"}
    app_release.release = lambda: {"version": "1.0.0", "has_apk": False}
    try:
        with _live_server() as (port, tok, _bridge, _hb):
            h = {"X-Auth-Token": tok}

            s_v, _, b_v = _req(port, "GET", "/api/versions", headers=h)
            assert s_v == 200 and _json(b_v)["snapshots"][0]["id"] == "snap-1"

            s_b, _, b_b = _req(port, "GET", "/api/backup", headers=h)
            assert s_b == 200 and _json(b_b)["items"][0]["id"] == "bak-1"

            s_a, _, b_a = _req(port, "GET", "/api/app/version", headers=h)
            assert s_a == 200 and _json(b_a)["version"] == "1.0.0"
    finally:
        versions.history = old_v_hist
        versions.status = old_v_stat
        backup.describe = old_b_desc
        app_release.release = old_app_rel
