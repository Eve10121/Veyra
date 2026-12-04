r"""宿主编 spike 的探针服务：只用标准库，验三件事。

1. SSE 长连接能不能撑住（页面 EventSource 持续收到消息）
2. getUserMedia 能不能拿到麦克风（WebView2 的权限是不是真放行）
3. 页面主线程还活着（每秒 tick 一次，证明不是「窗口打开了但 JS 死了」）

页面把结果整篇 POST 回 /report，同时写进 document.title，
这样即使前端有异常，也能从窗口标题看出它走到哪一步。

    python probe.py 8899
"""

from __future__ import annotations

import json
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPORT = HERE / "reports.jsonl"
START = time.monotonic()
LOCK = threading.Lock()

PAGE = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8"><title>probe:boot</title>
<style>body{background:#111;color:#eee;font:14px/1.6 Consolas,monospace;padding:16px}</style>
</head><body>
<h3>宿主探针</h3>
<pre id="log"></pre>
<script>
const out = document.getElementById('log');
const state = {sse: 'pending', mic: 'pending', ticks: 0};
function title() {
  document.title = 'probe sse=' + state.sse + ' mic=' + state.mic + ' ticks=' + state.ticks;
}
function report(kind, text) {
  out.textContent += kind + ' ' + text + '\\n';
  fetch('/report', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({kind: kind, text: String(text), at: Date.now()})
  }).catch(function () {});
}
// 1) SSE
try {
  const es = new EventSource('/sse');
  es.onopen = function () { state.sse = 'open'; title(); report('sse_open', 'connected'); };
  es.onmessage = function (ev) {
    state.sse = 'live';
    title();
    report('sse_msg', ev.data);
  };
  es.onerror = function () { state.sse = 'error'; title(); report('sse_error', 'eventSource error'); };
} catch (e) {
  state.sse = 'throw'; title(); report('sse_throw', e);
}
// 2) 麦克风
if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
  state.mic = 'no_api'; title(); report('mic_fail', 'no mediaDevices');
} else {
  navigator.mediaDevices.getUserMedia({audio: true}).then(function (stream) {
    const tracks = stream.getAudioTracks();
    state.mic = 'ok';
    title();
    report('mic_ok', tracks.length + ' track(s): ' + (tracks[0] ? tracks[0].label : ''));
  }).catch(function (e) {
    state.mic = 'fail';
    title();
    report('mic_fail', e.name + ': ' + e.message);
  });
}
// 3) 主线程心跳
setInterval(function () { state.ticks += 1; title(); report('tick', state.ticks); }, 1000);
report('boot', navigator.userAgent);
</script>
</body></html>
"""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:  # noqa: A002 - 标准库签名
        print(f"  [http] {fmt % args}", flush=True)

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - 标准库签名
        if self.path == "/":
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            return
        if self.path == "/sse":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            print("  [sse] client connected", flush=True)
            try:
                for index in range(600):  # 10 分钟，足够撑完 spike
                    payload = f"data: msg-{index}\n\n".encode("utf-8")
                    self.wfile.write(payload)
                    self.wfile.flush()
                    time.sleep(1)
            except Exception as exc:  # noqa: BLE001 - 客户端关了就是正常结束
                print(f"  [sse] closed: {type(exc).__name__}", flush=True)
            return
        self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:  # noqa: N802 - 标准库签名
        if self.path != "/report":
            self._send(404, b"not found", "text/plain")
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001 - 探针不挑食
            data = {"kind": "unparsed", "text": raw.decode("utf-8", "replace")}
        data["t"] = round(time.monotonic() - START, 2)
        data["wall"] = datetime.now().strftime("%H:%M:%S")
        with LOCK:
            with REPORT.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(data, ensure_ascii=False) + "\n")
        if data.get("kind") not in ("tick", "sse_msg"):
            print(f"  {data['t']:>6}s  {data.get('kind')}: {data.get('text')}", flush=True)
        self._send(200, b'{"ok":true}', "application/json")


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8899
    REPORT.write_text("", encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    print(f"probe on http://127.0.0.1:{port}/  (reports -> {REPORT})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("bye", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
