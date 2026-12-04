r"""静态资源自动版本号（防缓存）测试。

验证：
1. chat.html 与 pet.html 源文件不再手写 ?v=；
2. 后端返回 HTML 时自动给 /static/ 资源注入 8 位内容哈希 ?v=<hash>；
3. 文件修改后哈希自动刷新，不存在文件与目录穿越保持原样；
4. 静态资源带匹配哈希时返回长缓存 immutable，不带或过期时退回 no-store。
"""

from __future__ import annotations

import io
import os
import re
from pathlib import Path

from server import http as server_http
from server import routes_chat, routes_pet
from tests.support import temp_dir

APP = Path(__file__).resolve().parents[1]
WEB_DIR = APP / "web"
STATIC_DIR = WEB_DIR / "static"


class _FakeHandler:
    def __init__(self, path: str = "/") -> None:
        self.path = path
        self.status: int | None = None
        self.headers: list[tuple[str, str]] = []
        self.wfile = io.BytesIO()

    def send_response(self, code: int) -> None:
        self.status = code

    def send_header(self, key: str, value: str) -> None:
        self.headers.append((str(key), str(value)))

    def end_headers(self) -> None:
        return None

    def send_error(self, code: int, message: str | None = None) -> None:
        self.status = code


def test_html_sources_have_no_manual_version_params():
    for name in ("chat.html", "pet.html"):
        raw = (WEB_DIR / name).read_text(encoding="utf-8")
        assert "?v=" not in raw, f"{name} 不应保留手写 ?v= 版本号"


def test_chat_page_injects_hashes_for_static_assets():
    handler = _FakeHandler("/")
    routes_chat.page(handler)

    assert handler.status == 200
    headers = dict(handler.headers)
    assert headers.get("Cache-Control") == "no-store"
    body = handler.wfile.getvalue().decode("utf-8")

    app_ver = server_http.static_asset_version(STATIC_DIR / "app.js")
    css_ver = server_http.static_asset_version(STATIC_DIR / "styles" / "base.css")
    assert re.fullmatch(r"[0-9a-f]{8}", app_ver)
    assert re.fullmatch(r"[0-9a-f]{8}", css_ver)
    assert f'src="/static/app.js?v={app_ver}"' in body
    assert f'href="/static/styles/base.css?v={css_ver}"' in body


def test_pet_page_injects_hashes_for_static_assets():
    handler = _FakeHandler("/pet")
    routes_pet.pet_page(handler)

    assert handler.status == 200
    body = handler.wfile.getvalue().decode("utf-8")
    css_ver = server_http.static_asset_version(STATIC_DIR / "pet.css")
    js_ver = server_http.static_asset_version(STATIC_DIR / "pet.js")
    assert f'href="/static/pet.css?v={css_ver}"' in body
    assert f'src="/static/pet.js?v={js_ver}"' in body


def test_inject_static_versions_refreshes_on_edit_and_ignores_invalid_paths():
    with temp_dir() as tmp:
        root = Path(tmp)
        js = root / "demo.js"
        js.write_text("console.log(1);\n", encoding="utf-8")
        template = (
            '<script src="/static/demo.js?foo=1&v=old"></script>'
            '<script src="/static/missing.js"></script>'
            '<script src="/static/../secret.js"></script>'
        )
        first = server_http.inject_static_versions(template, root)
        ver1 = server_http.static_asset_version(js)
        assert f'src="/static/demo.js?foo=1&v={ver1}"' in first
        assert 'src="/static/missing.js"' in first
        assert 'src="/static/../secret.js"' in first

        js.write_text("console.log(222);\n", encoding="utf-8")
        stat = js.stat()
        os.utime(js, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
        second = server_http.inject_static_versions(template, root)
        ver2 = server_http.static_asset_version(js)
        assert ver2 != ver1
        assert f'src="/static/demo.js?foo=1&v={ver2}"' in second


def test_static_route_sets_immutable_cache_only_for_matching_version():
    ver = server_http.static_asset_version(STATIC_DIR / "app.js")

    matched = _FakeHandler(f"/static/app.js?v={ver}")
    routes_chat.static(matched)
    assert matched.status == 200
    assert dict(matched.headers).get("Cache-Control") == "public, max-age=31536000, immutable"

    unversioned = _FakeHandler("/static/app.js")
    routes_chat.static(unversioned)
    assert unversioned.status == 200
    assert dict(unversioned.headers).get("Cache-Control") == "no-store"

    stale = _FakeHandler("/static/app.js?v=00000000")
    routes_chat.static(stale)
    assert stale.status == 200
    assert dict(stale.headers).get("Cache-Control") == "no-store"
