r"""手机端 app 的发版信息与安装包下载；外加「一键重启」。

路由都在 `/api/` 下，所以走的是同一套令牌校验（`services/auth.py`）：
没有令牌就下不到包，也不会泄露版本号。

「一键重启」的做法（2026-11-22，被一次失败教训过）：

    浏览器 POST /api/restart
      → 起一个 DETACHED 的 PowerShell 助手（父进程退出后它还活着）
      → 助手等**旧进程 PID 真的消失**、再 Start-Process Veyra.exe，最多重试 3 次
      → 主进程 0.6 秒后安静退出

第一版只等「8765 不再接受连接」，实测没把窗口拉起来（大概是端口关了但进程还在、
或者启动后立刻没起来却没人知道）——所以现在改成按 PID 等，并且把每一步写进
`data\logs\restart.log`，出了问题能查。

第二版还发现**旧窗口不会自己关**：窗口宿主是「连续 2 次探活失败（≈6 秒）」才退出，
而这次重启只停机 1.5 秒，它根本没察觉，于是新旧两个窗口同时存在。
现在助手在启动前先把残留的 `runtime\webview\Veyra.exe` 进程全部杀掉（并记进日志），
保证重启后只有一个窗口。
"""

from __future__ import annotations

import base64
import os
import subprocess
import tempfile
import threading
from urllib.parse import parse_qs, urlparse

from paths import LOG_DIR, WORKSPACE
from services import app_release, app_update

from .http import json_reply, send_bytes

APK_TYPE = "application/vnd.android.package-archive"

LOG_FILE = LOG_DIR / "restart.log"

# 用 -EncodedCommand 传脚本：引号和中文都不用转义。{pid}/{exe}/{cwd}/{log} 由 Python 填。
_RESTART_SCRIPT = """
$ErrorActionPreference = 'Continue'
$log = '{{log}}'
function W($m) { "$(Get-Date -Format 'HH:mm:ss.fff') $m" | Add-Content -LiteralPath $log -Encoding UTF8 }
W "helper start (old pid={{pid}})"
$old = {{pid}}
$deadline = (Get-Date).AddSeconds(30)
while ((Get-Date) -lt $deadline) {
    if (-not (Get-Process -Id $old -ErrorAction SilentlyContinue)) { break }
    Start-Sleep -Milliseconds 300
}
W "old process gone or timeout; cleaning stale host windows"
$killed = 0
Get-CimInstance Win32_Process -Filter "Name='Veyra.exe'" | ForEach-Object {
    $exe = ''
    if ($_.ExecutablePath) { $exe = $_.ExecutablePath.ToLower() }
    if ($exe.EndsWith('runtime\\webview\\veyra.exe')) {
        try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop; $killed = $killed + 1 }
        catch { W "kill failed pid=$($_.ProcessId)" }
    }
}
W "killed stale hosts: $killed"
Start-Sleep -Milliseconds 600
for ($try = 1; $try -le 3; $try++) {
    try {
        $p = Start-Process -FilePath '{{exe}}' -WorkingDirectory '{{cwd}}' -PassThru
        W "launch #$try pid=$($p.Id)"
    } catch {
        W "launch #$try failed: $($_.Exception.Message)"
    }
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            $c = New-Object Net.Sockets.TcpClient
            $c.Connect('127.0.0.1', 8765)
            $c.Close()
            W "up after launch #$try"
            exit
        } catch { }
    }
    W "still down 20s after launch #$try"
}
W "giving up"
"""


def register(router) -> None:
    router.get("/api/app/version")(version)
    router.get("/api/app/apk")(download)
    router.get("/api/app/update")(update_info)
    router.get("/api/app/update/status")(update_status)
    router.post("/api/app/update/download")(update_download)
    router.post("/api/app/update/pause")(update_pause)
    router.post("/api/app/update/resume")(update_resume)
    router.post("/api/app/update/cancel")(update_cancel)
    router.post("/api/app/update/apply")(update_apply)
    router.post("/api/restart")(restart)


def _sync_update_proxy(handler) -> None:
    """把设置页的「网络代理」交给更新模块：检查版本和下载都走它。"""
    bridge = getattr(handler, "bridge", None)
    settings = getattr(bridge, "settings", None)
    if settings is None:
        return
    app_update.set_proxy(
        getattr(settings, "proxy_mode", "system"),
        getattr(settings, "proxy_url", ""),
    )


def version(handler) -> None:
    json_reply(handler, app_release.release())


def update_info(handler) -> None:
    """设置 → 版本与更新：跟 GitHub Releases 的最新 tag 比一次（?refresh=1 跳过缓存）。"""
    _sync_update_proxy(handler)
    query = parse_qs(urlparse(handler.path).query)
    refresh = str((query.get("refresh") or [""])[0]).strip().lower() in ("1", "true", "yes")
    json_reply(handler, app_update.check(refresh))


def update_status(handler) -> None:
    json_reply(handler, app_update.update_state())


def update_download(handler) -> None:
    _sync_update_proxy(handler)
    ok, error, st = app_update.start_download()
    if not ok:
        json_reply(handler, {"ok": False, "error": error, "state": st}, 400)
        return
    json_reply(handler, {"ok": True, "state": st})


def update_pause(handler) -> None:
    ok, error, st = app_update.pause_download()
    json_reply(handler, {"ok": ok, "error": error, "state": st}, 200 if ok else 400)


def update_resume(handler) -> None:
    ok, error, st = app_update.resume_download()
    json_reply(handler, {"ok": ok, "error": error, "state": st}, 200 if ok else 400)


def update_cancel(handler) -> None:
    ok, error, st = app_update.cancel_download()
    json_reply(handler, {"ok": ok, "error": error, "state": st}, 200 if ok else 400)


def update_apply(handler) -> None:
    ok, error = app_update.apply_update()
    if not ok:
        json_reply(handler, {"ok": False, "error": error}, 400)
        return
    json_reply(handler, {"ok": True, "applying": True})
    bridge = getattr(handler, "bridge", None)
    if bridge is not None:
        threading.Timer(0.6, bridge.request_shutdown).start()


def download(handler) -> None:
    data = app_release.apk_bytes()
    if data is None:
        json_reply(
            handler,
            {"error": "还没有打包过 APK（mobile\\dist\\veyra-debug.apk 不存在）"},
            404,
        )
        return
    send_bytes(handler, data, APK_TYPE)


def _spawn_restarter() -> bool:
    """拉一个「等旧进程死了就重新启动」的助手；成功返回 True。"""
    if os.name != "nt":
        return False
    exe = WORKSPACE / "Veyra.exe"
    if not exe.is_file():
        return False
    script = (
        _RESTART_SCRIPT.replace("{{pid}}", str(os.getpid()))
        .replace("{{exe}}", str(exe))
        .replace("{{cwd}}", str(WORKSPACE))
        .replace("{{log}}", str(LOG_FILE))
    )
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-EncodedCommand", encoded],
            cwd=tempfile.gettempdir(),
            # 不能用 DETACHED_PROCESS：这台机器上 powershell.exe 带着它会「退出码 0、
            # 但一行脚本都没执行」（2026-11-22 实测，三种写法全这样）。
            # CREATE_NO_WINDOW 同样不开窗，而且父进程退出后子进程照活。
            creationflags=0x08000000 | 0x00000200,  # CREATE_NO_WINDOW | NEW_PROCESS_GROUP
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
        return True
    except OSError:
        return False


def restart(handler) -> None:
    """保存类操作之后的「一键重启」：先回 200，再安排助手，0.6 秒后安静退出。

    注意别在这条路上做耗时的事：响应必须赶在进程退出前发完。
    """
    scheduled = _spawn_restarter()
    fallback_note = "当前平台请手动重启服务" if os.name != "nt" else "没找到 Veyra.exe，请手动重启"
    json_reply(
        handler,
        {
            "ok": True,
            "restarting": scheduled,
            "note": "" if scheduled else fallback_note,
        },
    )
    bridge = getattr(handler, "bridge", None)
    if scheduled and bridge is not None:
        threading.Timer(0.6, bridge.request_shutdown).start()
