r"""桌面端更新检查与应用内覆盖更新。

- 版本检查问 GitHub Releases `/releases/latest`，缓存 10 分钟；
- 按当前目录形态自动分流：
  - `installer`：目录含 `unins000.exe`，下载 `win64-setup.exe` 静默覆盖原目录；
  - `portable`：目录无 `unins000.exe` 且无 `.git`，下载 `win64-portable.zip` 解压覆盖程序文件（保留用户 data 与 .env）；
  - `git`：源码开发目录（含 `.git`），拦截自动覆盖，提示用 `git pull`；
  - `unsupported`：非 Windows 或未找到 `Veyra.exe`。
- 覆盖前尽力调用 `services.backup.create("pre-update")` 留一份快照，随后起独立 PowerShell 助手等旧进程退出、覆盖并重新拉起新版。
"""

from __future__ import annotations

import base64
import json
import logging
import os
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

import httpx
from agent_core import proxy as net_proxy
from paths import LOG_DIR, WORKSPACE
from version import APP_VERSION

logger = logging.getLogger("app_update")

REPO = os.environ.get("VEYRA_RELEASES_REPO", "Eve10121/Veyra").strip() or "Eve10121/Veyra"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
TIMEOUT = 6.0
CACHE_TTL = 600.0
UPDATE_LOG = LOG_DIR / "update.log"

_cache: dict[str, Any] = {"at": 0.0, "data": None}
_dl_lock = threading.Lock()
_pause_event = threading.Event()
_cancel_event = threading.Event()
_dl_token = 0
_active_response: Any = None
_proxy_cfg: dict[str, str] = {"mode": "system", "url": ""}
_state: dict[str, Any] = {
    "state": "idle",  # idle | downloading | paused | ready | applying | cancelled | failed
    "version": "",
    "mode": "",
    "asset_name": "",
    "downloaded": 0,
    "total": 0,
    "percent": 0,
    "file_path": "",
    "error": "",
}


def set_proxy(mode: str = "system", url: str = "") -> None:
    """由 HTTP 路由把设置页的「网络代理」传进来，下载和版本检查都走它。"""
    _proxy_cfg["mode"] = net_proxy.normalize_mode(mode)
    _proxy_cfg["url"] = str(url or "").strip()


def _proxy_kwargs(target_url: str) -> dict:
    """更新也按设置页的代理模式走：

    - system：探测到系统代理才用，没有就直连；
    - custom：只走手填代理，失败也不偷偷直连；
    - direct：永远直连。
    """
    return net_proxy.httpx_kwargs(
        target_url,
        mode=_proxy_cfg["mode"],
        proxy_url=_proxy_cfg["url"],
    )

_INSTALLER_UPDATE_SCRIPT = """
$ErrorActionPreference = 'Continue'
Set-Location -LiteralPath ([System.IO.Path]::GetTempPath())
$finalLog = '{{log}}'
$tmpLog = Join-Path ([System.IO.Path]::GetTempPath()) ("veyra-update-" + [System.Guid]::NewGuid().ToString('N') + ".log")
function W($m) { "$(Get-Date -Format 'HH:mm:ss.fff') $m" | Add-Content -LiteralPath $tmpLog -Encoding UTF8 }
function FlushLog() {
    try {
        if (Test-Path -LiteralPath $tmpLog) {
            $parent = Split-Path -Parent $finalLog
            if ($parent) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
            Get-Content -LiteralPath $tmpLog -Encoding UTF8 | Add-Content -LiteralPath $finalLog -Encoding UTF8
            Remove-Item -LiteralPath $tmpLog -Force -ErrorAction SilentlyContinue
        }
    } catch { }
}
W "installer updater start (old pid={{pid}}, target={{cwd}})"
$old = {{pid}}
$deadline = (Get-Date).AddSeconds(30)
while ((Get-Date) -lt $deadline) {
    if (-not (Get-Process -Id $old -ErrorAction SilentlyContinue)) { break }
    Start-Sleep -Milliseconds 300
}
$rootLow = '{{cwd}}'.TrimEnd('\\').ToLower() + '\\'
Get-CimInstance Win32_Process -Filter "Name='Veyra.exe' OR Name='python.exe' OR Name='pythonw.exe'" | ForEach-Object {
    $exe = ''
    if ($_.ExecutablePath) { $exe = $_.ExecutablePath.ToLower() }
    if ($exe.EndsWith('runtime\\webview\\veyra.exe') -or $exe.StartsWith($rootLow)) {
        try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch { }
    }
}
Start-Sleep -Milliseconds 600
$setup = '{{pkg}}'
$dirArg = '/DIR="' + '{{cwd}}' + '"'
W "running setup: $setup $dirArg"
try {
    $p = Start-Process -FilePath $setup -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/CLOSEAPPLICATIONS', $dirArg) -Wait -PassThru
    W "setup exit code: $($p.ExitCode)"
} catch {
    W "setup failed: $($_.Exception.Message)"
}
Remove-Item -LiteralPath $setup -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 600
for ($try = 1; $try -le 3; $try++) {
    try {
        $l = Start-Process -FilePath '{{exe}}' -WorkingDirectory '{{cwd}}' -PassThru
        W "relaunch #$try pid=$($l.Id)"
    } catch {
        W "relaunch #$try failed: $($_.Exception.Message)"
    }
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            $c = New-Object Net.Sockets.TcpClient
            $c.Connect('127.0.0.1', 8765)
            $c.Close()
            W "up after update launch #$try"
            FlushLog
            exit
        } catch { }
    }
}
W "relaunch finished without health check"
FlushLog
"""

_PORTABLE_UPDATE_SCRIPT = """
$ErrorActionPreference = 'Continue'
Set-Location -LiteralPath ([System.IO.Path]::GetTempPath())
$finalLog = '{{log}}'
$tmpLog = Join-Path ([System.IO.Path]::GetTempPath()) ("veyra-update-" + [System.Guid]::NewGuid().ToString('N') + ".log")
function W($m) { "$(Get-Date -Format 'HH:mm:ss.fff') $m" | Add-Content -LiteralPath $tmpLog -Encoding UTF8 }
function FlushLog() {
    try {
        if (Test-Path -LiteralPath $tmpLog) {
            $parent = Split-Path -Parent $finalLog
            if ($parent) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
            Get-Content -LiteralPath $tmpLog -Encoding UTF8 | Add-Content -LiteralPath $finalLog -Encoding UTF8
            Remove-Item -LiteralPath $tmpLog -Force -ErrorAction SilentlyContinue
        }
    } catch { }
}
function MergeDir($src, $dst) {
    New-Item -ItemType Directory -Force -Path $dst | Out-Null
    & robocopy $src $dst /E /IS /IT /R:2 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) {
        throw "robocopy failed ($LASTEXITCODE): $src -> $dst"
    }
}
W "portable updater start (old pid={{pid}}, target={{cwd}})"
$old = {{pid}}
$deadline = (Get-Date).AddSeconds(30)
while ((Get-Date) -lt $deadline) {
    if (-not (Get-Process -Id $old -ErrorAction SilentlyContinue)) { break }
    Start-Sleep -Milliseconds 300
}
$rootLow = '{{cwd}}'.TrimEnd('\\').ToLower() + '\\'
Get-CimInstance Win32_Process -Filter "Name='Veyra.exe' OR Name='python.exe' OR Name='pythonw.exe'" | ForEach-Object {
    $exe = ''
    if ($_.ExecutablePath) { $exe = $_.ExecutablePath.ToLower() }
    if ($exe.EndsWith('runtime\\webview\\veyra.exe') -or $exe.StartsWith($rootLow)) {
        try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch { }
    }
}
Start-Sleep -Milliseconds 600
$zip = '{{pkg}}'
$stage = Join-Path ([System.IO.Path]::GetTempPath()) ("veyra-stage-" + [System.Guid]::NewGuid().ToString('N'))
try {
    Expand-Archive -LiteralPath $zip -DestinationPath $stage -Force
    $dst = '{{cwd}}'
    Get-ChildItem -LiteralPath $stage -Force | ForEach-Object {
        if ($_.Name -eq '.env') { return }
        if ($_.Name -eq 'data') {
            $extSrc = Join-Path $_.FullName 'extensions'
            if (Test-Path -LiteralPath $extSrc) {
                MergeDir $extSrc (Join-Path $dst 'data\\extensions')
            }
            return
        }
        $target = Join-Path $dst $_.Name
        if ($_.PSIsContainer) {
            MergeDir $_.FullName $target
        } else {
            Copy-Item -LiteralPath $_.FullName -Destination $target -Force
        }
    }
    W "portable files updated"
} catch {
    W "portable update failed: $($_.Exception.Message)"
} finally {
    Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Milliseconds 600
for ($try = 1; $try -le 3; $try++) {
    try {
        $l = Start-Process -FilePath '{{exe}}' -WorkingDirectory '{{cwd}}' -PassThru
        W "relaunch #$try pid=$($l.Id)"
    } catch {
        W "relaunch #$try failed: $($_.Exception.Message)"
    }
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            $c = New-Object Net.Sockets.TcpClient
            $c.Connect('127.0.0.1', 8765)
            $c.Close()
            W "up after portable update #$try"
            FlushLog
            exit
        } catch { }
    }
}
W "portable relaunch finished without health check"
FlushLog
"""


def parse_version(text: str) -> tuple[int, ...]:
    """`v0.1.10` / `0.1.9-beta` → `(0, 1, 10)`；认不出来返回空元组。"""
    raw = str(text or "").strip().lstrip("vV")
    parts: list[int] = []
    for chunk in raw.split("."):
        digits = ""
        for char in chunk:
            if not char.isdigit():
                break
            digits += char
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def is_newer(latest: str, current: str) -> bool:
    """按数字段比较版本；任一侧认不出来就当「不是新版」。"""
    new, old = parse_version(latest), parse_version(current)
    if not new or not old:
        return False
    width = max(len(new), len(old))
    return new + (0,) * (width - len(new)) > old + (0,) * (width - len(old))


def install_mode(root: Path | None = None) -> str:
    """识别当前运行目录形态：installer / portable / git / unsupported。"""
    if os.name != "nt":
        return "unsupported"
    base = root if root is not None else WORKSPACE
    if (base / ".git").exists():
        return "git"
    if (base / "unins000.exe").is_file():
        return "installer"
    if (base / "Veyra.exe").is_file():
        return "portable"
    return "unsupported"


def _pick_asset(assets: Any, mode: str) -> dict[str, Any]:
    if not isinstance(assets, list):
        return {}
    suffix = "-win64-setup.exe" if mode == "installer" else "-win64-portable.zip"
    if mode not in ("installer", "portable"):
        return {}
    for item in assets:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        url = str(item.get("browser_download_url") or "")
        if name.lower().endswith(suffix) and url.startswith("https://"):
            return {
                "name": name,
                "url": url,
                "size": int(item.get("size") or 0),
            }
    return {}


def update_state() -> dict[str, Any]:
    with _dl_lock:
        return dict(_state)


def _set_state(**fields: Any) -> None:
    with _dl_lock:
        _state.update(fields)


def _set_state_for(token: int, **fields: Any) -> None:
    """只允许当前这一轮下载改状态；取消后旧线程的收尾不能覆盖新状态。"""
    with _dl_lock:
        if token != _dl_token:
            return
        _state.update(fields)


def _fetch() -> dict:
    headers = {
        "User-Agent": f"Veyra/{APP_VERSION}",
        "Accept": "application/vnd.github+json",
    }
    with httpx.Client(
        timeout=TIMEOUT, follow_redirects=True, **_proxy_kwargs(API)
    ) as client:
        response = client.get(API, headers=headers)
        response.raise_for_status()
        return response.json()


def check(refresh: bool = False) -> dict:
    now = time.time()
    cached = _cache.get("data")
    if not refresh and isinstance(cached, dict) and now - float(_cache.get("at") or 0) < CACHE_TTL:
        out = dict(cached)
        out["state"] = update_state()
        return out

    mode = install_mode()
    result: dict[str, Any] = {
        "ok": True,
        "current": APP_VERSION,
        "latest": "",
        "has_update": False,
        "url": "",
        "published_at": "",
        "notes": "",
        "error": "",
        "install_mode": mode,
        "can_apply": False,
        "asset_name": "",
        "asset_url": "",
        "asset_size": 0,
        "state": update_state(),
    }
    try:
        data = _fetch()
    except (httpx.HTTPError, TimeoutError, OSError, ValueError) as exc:
        result["ok"] = False
        result["error"] = str(exc) or "网络不可用"
        return result

    if not isinstance(data, dict):
        result["ok"] = False
        result["error"] = "GitHub 返回格式不对"
        return result

    tag = str(data.get("tag_name") or "")
    result["latest"] = tag.lstrip("vV")
    result["url"] = str(data.get("html_url") or "")
    result["published_at"] = str(data.get("published_at") or "")
    result["notes"] = str(data.get("body") or "").strip()[:600]
    result["has_update"] = bool(result["latest"]) and is_newer(tag, APP_VERSION)

    asset = _pick_asset(data.get("assets"), mode)
    if asset:
        result["asset_name"] = asset["name"]
        result["asset_url"] = asset["url"]
        result["asset_size"] = asset["size"]
    result["can_apply"] = bool(result["has_update"] and mode in ("installer", "portable") and result["asset_url"])
    _cache.update({"at": now, "data": dict(result)})
    result["state"] = update_state()
    return result


def _validate_package(path: Path, mode: str) -> tuple[bool, str]:
    if not path.is_file():
        return False, "下载文件不存在"
    size = path.stat().st_size
    if size < 100 * 1024:
        return False, "下载文件不完整"
    if mode == "installer":
        with path.open("rb") as fh:
            head = fh.read(2)
        if head != b"MZ":
            return False, "安装包格式校验失败"
        return True, ""
    if mode == "portable":
        if not zipfile.is_zipfile(path):
            return False, "便携包 zip 格式校验失败"
        with zipfile.ZipFile(path, "r") as zf:
            names = {n.replace("\\", "/") for n in zf.namelist()}
            if "Veyra.exe" not in names:
                return False, "便携包缺少 Veyra.exe"
        return True, ""
    return False, "当前安装方式不支持覆盖更新"


class _DownloadCancelled(Exception):
    pass


def _download_worker(
    token: int,
    version: str,
    mode: str,
    asset_name: str,
    asset_url: str,
    expected_size: int,
) -> None:
    global _active_response
    dl_dir = Path(tempfile.gettempdir()) / "veyra-update"
    dl_dir.mkdir(parents=True, exist_ok=True)
    target = dl_dir / Path(asset_name).name
    # 每轮用自己的 .part，取消/重开时旧线程不会把新线程的文件删掉
    part = target.with_name(f"{target.name}.{token}.part")
    try:
        headers = {"User-Agent": f"Veyra/{APP_VERSION}"}
        with httpx.stream(
            "GET",
            asset_url,
            headers=headers,
            follow_redirects=True,
            timeout=60.0,
            **_proxy_kwargs(asset_url),
        ) as resp:
            _active_response = resp
            if resp.status_code >= 400:
                raise RuntimeError(f"下载返回 HTTP {resp.status_code}")
            total = int(resp.headers.get("Content-Length") or expected_size or 0)
            downloaded = 0
            _set_state_for(token, total=total, downloaded=0, percent=0)
            with part.open("wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=128 * 1024):
                    if _cancel_event.is_set():
                        raise _DownloadCancelled
                    was_paused = False
                    while _pause_event.is_set():
                        if _cancel_event.is_set() or token != _dl_token:
                            raise _DownloadCancelled
                        was_paused = True
                        _set_state_for(token, state="paused")
                        time.sleep(0.2)
                    if was_paused:
                        _set_state_for(token, state="downloading")
                    if token != _dl_token:
                        raise _DownloadCancelled
                    if not chunk:
                        continue
                    fh.write(chunk)
                    downloaded += len(chunk)
                    pct = int(downloaded * 100 / total) if total > 0 else 0
                    _set_state_for(
                        token, downloaded=downloaded, total=total, percent=min(pct, 99)
                    )
        if token != _dl_token:
            raise _DownloadCancelled
        part.replace(target)
        ok, err = _validate_package(target, mode)
        if not ok:
            target.unlink(missing_ok=True)
            raise RuntimeError(err)
        _set_state_for(
            token,
            state="ready",
            downloaded=target.stat().st_size,
            total=target.stat().st_size,
            percent=100,
            file_path=str(target),
            error="",
        )
    except _DownloadCancelled:
        part.unlink(missing_ok=True)
        _set_state_for(token, state="cancelled", downloaded=0, percent=0, error="", file_path="")
    except Exception as exc:  # noqa: BLE001
        part.unlink(missing_ok=True)
        if _cancel_event.is_set() or token != _dl_token:
            _set_state_for(token, state="cancelled", downloaded=0, percent=0, error="", file_path="")
        else:
            logger.warning("下载桌面端更新包失败：%s", exc)
            _set_state_for(token, state="failed", error=str(exc) or "下载失败")
    finally:
        _active_response = None


def pause_download() -> tuple[bool, str, dict[str, Any]]:
    with _dl_lock:
        if _state["state"] != "downloading":
            return False, "当前没有正在进行的下载", dict(_state)
        _pause_event.set()
        _state.update(state="paused")
        return True, "", dict(_state)


def resume_download() -> tuple[bool, str, dict[str, Any]]:
    with _dl_lock:
        if _state["state"] != "paused":
            return False, "当前下载没有暂停", dict(_state)
        _pause_event.clear()
        _state.update(state="downloading")
        return True, "", dict(_state)


def cancel_download() -> tuple[bool, str, dict[str, Any]]:
    global _dl_token, _active_response
    with _dl_lock:
        if _state["state"] not in ("downloading", "paused"):
            return False, "当前没有正在进行的下载", dict(_state)
        _cancel_event.set()
        _dl_token += 1
        _state.update(state="cancelled", downloaded=0, percent=0, error="", file_path="")
        resp = _active_response
    if resp is not None:
        try:
            resp.close()  # 打断阻塞在 socket 上的 iter_bytes
        except Exception:  # noqa: BLE001
            pass
    return True, "", update_state()


def start_download() -> tuple[bool, str, dict[str, Any]]:
    info = check(refresh=False)
    if not info.get("ok"):
        return False, str(info.get("error") or "无法获取最新版本"), update_state()
    mode = str(info.get("install_mode") or "unsupported")
    if mode == "git":
        return False, "当前为源码开发目录，请使用 git pull 更新", update_state()
    if mode not in ("installer", "portable"):
        return False, "当前运行环境不支持应用内覆盖更新，请手动下载", update_state()
    if not info.get("has_update"):
        return False, f"当前已是最新版本（v{info.get('current') or APP_VERSION}）", update_state()
    asset_url = str(info.get("asset_url") or "")
    asset_name = str(info.get("asset_name") or "")
    if not asset_url or not asset_name:
        return False, "最新 Release 未找到对应 Windows 安装包", update_state()

    global _dl_token
    with _dl_lock:
        if _state["state"] in ("downloading", "paused"):
            return True, "", dict(_state)
        if (
            _state["state"] == "ready"
            and _state["version"] == info["latest"]
            and _state["file_path"]
            and Path(_state["file_path"]).is_file()
        ):
            return True, "", dict(_state)
        _pause_event.clear()
        _cancel_event.clear()
        _dl_token += 1
        token = _dl_token
        _state.update(
            state="downloading",
            version=str(info["latest"]),
            mode=mode,
            asset_name=asset_name,
            downloaded=0,
            total=int(info.get("asset_size") or 0),
            percent=0,
            file_path="",
            error="",
        )
    threading.Thread(
        target=_download_worker,
        args=(
            token,
            str(info["latest"]),
            mode,
            asset_name,
            asset_url,
            int(info.get("asset_size") or 0),
        ),
        name="veyra-app-update-dl",
        daemon=True,
    ).start()
    return True, "", update_state()


def _ps_quote(value: str) -> str:
    return value.replace("'", "''")


def _build_apply_script(mode: str, pkg_path: Path, workspace: Path, log_file: Path, pid: int) -> str:
    template = _INSTALLER_UPDATE_SCRIPT if mode == "installer" else _PORTABLE_UPDATE_SCRIPT
    exe = workspace / "Veyra.exe"
    return (
        template.replace("{{pid}}", str(pid))
        .replace("{{pkg}}", _ps_quote(str(pkg_path)))
        .replace("{{exe}}", _ps_quote(str(exe)))
        .replace("{{cwd}}", _ps_quote(str(workspace)))
        .replace("{{log}}", _ps_quote(str(log_file)))
    )


def apply_update() -> tuple[bool, str]:
    """备份当前数据并拉起独立更新助手，调用方随后退出主进程。"""
    st = update_state()
    if st["state"] != "ready" or not st["file_path"]:
        return False, "更新包尚未下载完成"
    mode = str(st.get("mode") or "")
    if mode not in ("installer", "portable") or os.name != "nt":
        return False, "当前环境不支持自动覆盖更新"
    pkg = Path(st["file_path"])
    ok, err = _validate_package(pkg, mode)
    if not ok:
        _set_state(state="failed", error=err)
        return False, err

    # 更新前自动留一份数据快照，失败不阻断更新
    try:
        from services import backup

        backup.create("pre-update")
    except Exception:  # noqa: BLE001
        logger.warning("更新前自动备份失败（继续更新）", exc_info=True)

    script = _build_apply_script(mode, pkg, WORKSPACE, UPDATE_LOG, os.getpid())
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-EncodedCommand", encoded],
            cwd=tempfile.gettempdir(),
            creationflags=0x08000000 | 0x00000200,  # CREATE_NO_WINDOW | NEW_PROCESS_GROUP
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    except OSError as exc:
        logger.warning("拉起覆盖更新助手失败：%s", exc)
        return False, f"启动更新助手失败：{exc}"

    _set_state(state="applying", error="")
    return True, ""
