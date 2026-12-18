r"""窗口图标必须两条宿主路径一致（2026-11-27）。

用户看到「图标有时候卡成 figure.png（她的立绘）」：那是因为 WebView2 宿主没在 8 秒内出窗口，
回退了 Chrome `--app` —— Chrome 用**页面 favicon** 当窗口图标，而页面原来写的是
`/avatar.png`（= `assets\figure.*`，她的头像），`/favicon.ico` 还回 204。

现在 `/favicon.ico` 发 `assets\app.ico`，页面也指向它，两条路都是同一个图标。
"""

from __future__ import annotations

import io
from pathlib import Path

from server import routes_media

APP = Path(__file__).resolve().parents[1]
ICO_MAGIC = b"\x00\x00\x01\x00"


class _FakeHandler:
    """够 `send_bytes()` / `send_error()` 用的最小替身。"""

    def __init__(self) -> None:
        self.status = None
        self.headers: list[tuple[str, str]] = []
        self.wfile = io.BytesIO()

    def send_response(self, code: int) -> None:
        self.status = code

    def send_header(self, key: str, value: str) -> None:
        self.headers.append((str(key), str(value)))

    def end_headers(self) -> None:
        return None

    def send_error(self, code: int) -> None:
        self.status = code


def test_favicon_serves_the_app_icon():
    handler = _FakeHandler()
    routes_media.favicon(handler)

    assert handler.status == 200
    header = dict(handler.headers)
    assert header.get("Content-Type") == "image/x-icon"
    body = handler.wfile.getvalue()
    assert body.startswith(ICO_MAGIC), "发的必须是真的 .ico"
    assert int(header["Content-Length"]) == len(body)


def test_chat_html_points_the_tab_icon_at_favicon():
    """页面别再拿 /avatar.png 当图标 —— 那会把立绘带进 Chrome 应用窗口的标题栏。"""
    html = (APP / "web" / "chat.html").read_text(encoding="utf-8")
    assert '<link rel="icon" href="/favicon.ico"' in html
    assert '<link rel="icon" href="/avatar.png"' not in html
