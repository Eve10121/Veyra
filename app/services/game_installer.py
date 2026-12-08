r"""多游戏一键安装与自动更新服务。

能力：
1. 复用 agent_core.proxy 代理配置（读取设置页 proxy_mode / proxy_url），支持超时重试、取消与实时进度；
2. 双下载源：默认 GitHub Releases（支持竖线分隔的多模式匹配），可选 Mirror酱高速源（CDK 存在 secret.json）；
3. 安全解压：.zip 带 Zip-Slip 防穿越校验，.7z 自动探测 7z.exe / 7zr.exe；更新前自动保留脚本目录内用户配置；
4. 版本检测：check_updates() 一键比对所有已托管游戏的远端最新版本。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import fnmatch
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode, urlsplit

import httpx
from agent_core import proxy as net_proxy
import config_overlay
from paths import DATA_DIR
from services import game_queue

logger = logging.getLogger("game_installer")

UA = "Veyra-GameInstaller/1.0"
GITHUB_LATEST_API = "https://api.github.com/repos/{repo}/releases/latest"
MIRRORCHYAN_LATEST_API = "https://mirrorchyan.com/api/resources/{resource_id}/latest"
GITHUB_MIRRORS: tuple[str, ...] = (
    "https://ghfast.top/",
    "https://gh-proxy.com/",
)
CHUNK_WORKERS = 6
MULTIPART_MIN_SIZE = 4 * 1024 * 1024
READ_CHUNK_SIZE = 256 * 1024

PRESERVE_DIRS = frozenset({"config", "configs", "user", "users", "data", "profiles", "cache"})
PRESERVE_FILES = frozenset({"config.yaml", "config.yml", "config.json", "settings.json", "gui.json"})

_state_lock = threading.RLock()
_cancel_event = threading.Event()
_active_responses: set[Any] = set()
_active_extract_proc: Any = None
_state: dict[str, Any] = {
    "state": "idle",  # idle | checking | downloading | extracting | done | cancelled | failed
    "game_id": "",
    "game_name": "",
    "source": "",
    "version": "",
    "asset_name": "",
    "downloaded": 0,
    "total": 0,
    "speed_bps": 0,
    "percent": 0,
    "message": "",
    "error": "",
    "target": "",
}
_update_cache: dict[str, dict[str, Any]] = {}


def _fmt_size(num: float) -> str:
    val = max(0.0, float(num or 0))
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024.0 or unit == "GB":
            return f"{val:.0f} {unit}" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{val:.1f} GB"


def _fmt_speed(bps: float) -> str:
    val = max(0.0, float(bps or 0))
    if val >= 1024 * 1024:
        return f"{val / (1024 * 1024):.1f} MB/s"
    if val >= 1024:
        return f"{val / 1024:.0f} KB/s"
    return f"{val:.0f} B/s"


def _build_download_candidates(url: str, *, has_proxy: bool) -> list[tuple[str, str]]:
    """构造下载候选地址：GitHub 资源在无代理时优先尝试加速镜像，有代理时优先直走代理并在失败后回退镜像。"""
    if not url.startswith("https://github.com/"):
        return [("直连", url)]
    mirrors = [
        (f"镜像 {urlsplit(prefix).hostname or 'mirror'}", prefix + url)
        for prefix in GITHUB_MIRRORS
    ]
    if has_proxy:
        return [("GitHub", url), *mirrors]
    return [*mirrors, ("GitHub 直连", url)]


def status() -> dict[str, Any]:
    with _state_lock:
        return dict(_state)


def cached_updates() -> dict[str, dict[str, Any]]:
    with _state_lock:
        return {k: dict(v) for k, v in _update_cache.items()}


def _set_state(**kwargs: Any) -> None:
    with _state_lock:
        _state.update(kwargs)


def _proxy_kwargs(target_url: str, *, data_dir: Path | None = None) -> dict[str, Any]:
    root = Path(data_dir) if data_dir is not None else DATA_DIR
    overrides = config_overlay.load_overrides(root)
    mode = net_proxy.normalize_mode(str(overrides.get("proxy_mode") or "system"))
    url = str(overrides.get("proxy_url") or "").strip()
    return net_proxy.httpx_kwargs(target_url, mode=mode, proxy_url=url)


def get_mirrorchyan_cdk(*, data_dir: Path | None = None) -> str:
    root = Path(data_dir) if data_dir is not None else DATA_DIR
    secret = config_overlay.load_secret(root)
    return str(secret.get("mirrorchyan_cdk") or "").strip()


def set_mirrorchyan_cdk(cdk: str, *, data_dir: Path | None = None) -> dict[str, Any]:
    root = Path(data_dir) if data_dir is not None else DATA_DIR
    cleaned = str(cdk or "").strip()
    config_overlay.save_secret(root, {"mirrorchyan_cdk": cleaned})
    return mirrorchyan_status(data_dir=root)


def mirrorchyan_status(*, data_dir: Path | None = None) -> dict[str, Any]:
    cdk = get_mirrorchyan_cdk(data_dir=data_dir)
    masked = ""
    if len(cdk) >= 8:
        masked = f"{cdk[:4]}****{cdk[-4:]}"
    elif cdk:
        masked = "****"
    return {"configured": bool(cdk), "masked": masked}


def normalize_version(raw: str) -> str:
    return str(raw or "").strip().lstrip("vV")


def is_newer_version(current: str, remote: str) -> bool:
    cur = normalize_version(current)
    rem = normalize_version(remote)
    if not rem:
        return False
    if not cur:
        return True
    if cur == rem:
        return False

    def _parts(ver: str) -> list[tuple[int, str]]:
        tokens = re.split(r"[.\-_+]+", ver)
        out: list[tuple[int, str]] = []
        for tok in tokens:
            if tok.isdigit():
                out.append((0, f"{int(tok):012d}"))
            else:
                out.append((1, tok.lower()))
        return out

    return _parts(rem) > _parts(cur)


def match_github_asset(assets: list[dict[str, Any]], pattern: str) -> dict[str, Any] | None:
    """按竖线分隔的 glob 模式匹配附件，匹配不到时退一步找 win .zip/.7z。"""
    patterns = [p.strip() for p in str(pattern or "").split("|") if p.strip()]
    for pat in patterns:
        for asset in assets:
            name = str(asset.get("name") or "")
            if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(name.lower(), pat.lower()):
                return asset

    for asset in assets:
        name = str(asset.get("name") or "").lower()
        if (name.endswith(".zip") or name.endswith(".7z")) and "win" in name and not any(
            bad in name for bad in ("arm64", "linux", "macos", "darwin")
        ):
            return asset
    return None


def _http_get_json(url: str, *, timeout: float = 15.0, data_dir: Path | None = None) -> dict[str, Any]:
    headers = {"User-Agent": UA, "Accept": "application/vnd.github+json, application/json"}
    kwargs = _proxy_kwargs(url, data_dir=data_dir)
    last_err: Exception | None = None
    for attempt in range(2):
        try:
            with httpx.Client(timeout=timeout, follow_redirects=True, **kwargs) as client:
                resp = client.get(url, headers=headers)
                resp.raise_for_status()
                data = resp.json()
                return data if isinstance(data, dict) else {}
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt == 0:
                time.sleep(0.6)
    raise RuntimeError(f"请求失败（{url}）：{last_err}")


def resolve_github_release(
    source: dict[str, Any],
    *,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    repo = str(source.get("repo") or "").strip()
    if not repo:
        raise RuntimeError("清单中的 github_release 缺少 repo 字段。")
    data = _http_get_json(GITHUB_LATEST_API.format(repo=repo), data_dir=data_dir)
    assets = data.get("assets") or []
    pattern = str(source.get("asset_pattern") or "*.zip|*.7z")
    picked = match_github_asset(assets, pattern)
    if picked is None:
        seen = "、".join(str(a.get("name") or "") for a in assets[:8]) or "无附件"
        raise RuntimeError(f"未在 {repo} 最新版本里找到匹配 {pattern} 的安装包（现有：{seen}）。")
    return {
        "source": "github_release",
        "version": str(data.get("tag_name") or "").strip(),
        "name": str(picked.get("name") or "").strip(),
        "url": str(picked.get("browser_download_url") or "").strip(),
        "size": int(picked.get("size") or 0),
        "strip_top_dir": bool(source.get("strip_top_dir", False)),
    }


def resolve_mirrorchyan(
    source: dict[str, Any],
    *,
    current_version: str = "",
    cdk: str = "",
    data_dir: Path | None = None,
) -> dict[str, Any]:
    key = str(cdk or get_mirrorchyan_cdk(data_dir=data_dir)).strip()
    if not key:
        raise RuntimeError("未配置 Mirror酱 CDK。")
    resource_id = str(source.get("resource_id") or "").strip()
    if not resource_id:
        raise RuntimeError("清单中的 mirrorchyan 缺少 resource_id。")
    channel = str(source.get("channel") or "stable").strip()
    params = {
        "current_version": current_version or "0.0.0",
        "cdk": key,
        "channel": channel,
        "os": "win",
        "arch": "x64",
    }
    url = MIRRORCHYAN_LATEST_API.format(resource_id=resource_id) + "?" + urlencode(params)
    payload = _http_get_json(url, data_dir=data_dir)
    if int(payload.get("code") or -1) != 0:
        raise RuntimeError(str(payload.get("msg") or "Mirror酱接口返回错误"))
    body = payload.get("data") or {}
    dl_url = str(body.get("url") or "").strip()
    version = str(body.get("version_name") or "").strip()
    if not dl_url:
        raise RuntimeError("Mirror酱未返回下载地址（可能已是最新版本）。")
    filename = Path(dl_url.split("?", 1)[0]).name or f"{resource_id}.zip"
    return {
        "source": "mirrorchyan",
        "version": version,
        "name": filename,
        "url": dl_url,
        "size": int(body.get("filesize") or 0),
        "strip_top_dir": bool(source.get("strip_top_dir", False)),
    }


def resolve_download(
    manifest: dict[str, Any],
    *,
    current_version: str = "",
    source_pref: str = "auto",
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """按偏好解析下载地址：有 Mirror酱 CDK 时优先尝试 Mirror酱，失败自动回退 GitHub Releases。"""
    sources = list(manifest.get("sources") or [])
    if not sources:
        raise RuntimeError(f"{manifest.get('name') or manifest.get('id')} 未配置在线下载源。")

    mc_src = next((s for s in sources if s.get("type") == "mirrorchyan"), None)
    gh_src = next((s for s in sources if s.get("type") == "github_release"), None)
    cdk = get_mirrorchyan_cdk(data_dir=data_dir)

    if source_pref == "mirrorchyan" and mc_src:
        return resolve_mirrorchyan(mc_src, current_version=current_version, cdk=cdk, data_dir=data_dir)

    if source_pref in ("auto", "") and mc_src and cdk:
        try:
            return resolve_mirrorchyan(mc_src, current_version=current_version, cdk=cdk, data_dir=data_dir)
        except Exception as exc:  # noqa: BLE001
            logger.info("Mirror酱源不可用，回退 GitHub Releases：%s", exc)

    if gh_src:
        return resolve_github_release(gh_src, data_dir=data_dir)
    if mc_src:
        return resolve_mirrorchyan(mc_src, current_version=current_version, cdk=cdk, data_dir=data_dir)
    raise RuntimeError("清单中没有受支持的下载源类型。")


def find_7z_executable() -> Path | None:
    """探测系统 7z.exe 或随目录放置的轻量 7zr.exe。"""
    for cmd in ("7z", "7zr"):
        found = shutil.which(cmd)
        if found:
            return Path(found)
    candidates = [
        DATA_DIR / "tools" / "7zr.exe",
        DATA_DIR / "tools" / "7z.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "7-Zip" / "7z.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "7-Zip" / "7z.exe",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def safe_extract_zip(
    archive: Path,
    dest: Path,
    *,
    on_progress: Callable[[int, int], None] | None = None,
) -> None:
    """安全解压 .zip，拦截任何 Zip-Slip 路径穿越条目，并支持按文件回调进度。"""
    dest_root = dest.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive, "r") as zf:
        infos = zf.infolist()
        for info in infos:
            member_path = Path(info.filename)
            if member_path.is_absolute() or ".." in member_path.parts:
                raise RuntimeError(f"压缩包包含非法路径（Zip-Slip 拦截）：{info.filename}")
            target = (dest_root / member_path).resolve()
            if target != dest_root and dest_root not in target.parents:
                raise RuntimeError(f"压缩包路径越界（Zip-Slip 拦截）：{info.filename}")
        total = len(infos)
        last_report = 0.0
        for idx, info in enumerate(infos, start=1):
            if _cancel_event.is_set():
                raise InterruptedError("已取消解压")
            zf.extract(info, dest_root)
            if on_progress is not None:
                now = time.monotonic()
                if idx == total or (idx % 40 == 0 and now - last_report >= 0.2):
                    last_report = now
                    on_progress(idx, total)


def find_7z_extractors() -> list[tuple[str, Path]]:
    """按优先级探测可用的 .7z 解压工具：7-Zip → WinRAR → Bandizip → 系统 tar（bsdtar）。"""
    found: list[tuple[str, Path]] = []
    seen: set[str] = set()

    def _add(kind: str, path: Path | str | None) -> None:
        if not path:
            return
        p = Path(path)
        if not p.is_file():
            return
        key = str(p).lower()
        if key in seen:
            return
        seen.add(key)
        found.append((kind, p))

    exe_7z = find_7z_executable()
    if exe_7z is not None:
        _add("7z", exe_7z)

    pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    pf86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))

    _add("winrar", shutil.which("WinRAR"))
    _add("winrar", pf / "WinRAR" / "WinRAR.exe")
    _add("winrar", pf86 / "WinRAR" / "WinRAR.exe")

    _add("bandizip", shutil.which("bz"))
    _add("bandizip", pf / "Bandizip" / "bz.exe")
    _add("bandizip", pf86 / "Bandizip" / "bz.exe")

    _add("tar", shutil.which("tar"))
    return found


def _build_7z_command(kind: str, exe: Path, archive: Path, dest: Path) -> list[str]:
    if kind == "7z":
        return [str(exe), "x", "-y", f"-o{dest}", str(archive)]
    if kind == "winrar":
        dest_dir = str(dest).rstrip("\\/") + os.sep
        return [str(exe), "x", "-ibck", "-y", str(archive), dest_dir]
    if kind == "bandizip":
        return [str(exe), "x", "-y", f"-o:{dest}", str(archive)]
    if kind == "tar":
        return [str(exe), "-xf", str(archive), "-C", str(dest)]
    raise RuntimeError(f"不支持的解压器类型：{kind}")


def _scan_dir_stats(root: Path) -> tuple[int, int]:
    """快速统计目录内已解压的文件数量与总字节数（忽略写入中的瞬态错误）。"""
    files = 0
    total_bytes = 0
    stack = [root]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            files += 1
                            total_bytes += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return files, total_bytes


def safe_extract_7z(
    archive: Path,
    dest: Path,
    *,
    on_7z_progress: Callable[[int, int], None] | None = None,
) -> None:
    """自动使用 7-Zip / WinRAR / Bandizip / 系统 tar 解压 .7z，支持实时进度轮询与取消终止。"""
    global _active_extract_proc
    extractors = find_7z_extractors()
    if not extractors:
        raise RuntimeError(
            "该游戏安装包为 .7z 格式，未检测到 7-Zip / WinRAR / Bandizip / 系统 tar。"
            "请安装 7-Zip 或 WinRAR，或将 7zr.exe 放到 data/tools/7zr.exe 后重试。"
        )
    dest.mkdir(parents=True, exist_ok=True)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    errors: list[str] = []
    for kind, exe in extractors:
        if _cancel_event.is_set():
            raise InterruptedError("已取消解压")
        cmd = _build_7z_command(kind, exe, archive, dest)
        proc: Any = None
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creationflags,
            )
            with _state_lock:
                _active_extract_proc = proc
            deadline = time.monotonic() + 600.0
            last_report = 0.0
            while proc.poll() is None:
                if _cancel_event.is_set():
                    try:
                        proc.terminate()
                        proc.wait(timeout=3)
                    except Exception:  # noqa: BLE001
                        try:
                            proc.kill()
                        except Exception:  # noqa: BLE001
                            pass
                    raise InterruptedError("已取消解压")
                now = time.monotonic()
                if now >= deadline:
                    try:
                        proc.kill()
                    except Exception:  # noqa: BLE001
                        pass
                    errors.append(f"{kind}（解压超时）")
                    proc = None
                    break
                if on_7z_progress is not None and now - last_report >= 0.8:
                    last_report = now
                    files, nbytes = _scan_dir_stats(dest)
                    on_7z_progress(files, nbytes)
                time.sleep(0.35)
            if proc is None:
                continue
            stdout, stderr = proc.communicate(timeout=5)
            if proc.returncode == 0:
                if on_7z_progress is not None:
                    files, nbytes = _scan_dir_stats(dest)
                    on_7z_progress(files, nbytes)
                return
            detail = (stderr or stdout or "").strip()[:160]
            errors.append(f"{kind}（退出码 {proc.returncode}）：{detail}")
        except InterruptedError:
            raise
        except OSError as exc:
            errors.append(f"{kind}: {exc}")
            continue
        finally:
            with _state_lock:
                if _active_extract_proc is proc:
                    _active_extract_proc = None
    raise RuntimeError(f".7z 解压失败（已尝试 {len(extractors)} 个工具）：{'；'.join(errors)}")


def _unwrap_top_dir(extracted_dir: Path, *, strip_top_dir: bool) -> Path:
    if not strip_top_dir:
        return extracted_dir
    entries = [p for p in extracted_dir.iterdir() if p.name != "__MACOSX"]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return extracted_dir


def _is_preserved(rel_path: Path) -> bool:
    if not rel_path.parts:
        return False
    first = rel_path.parts[0].lower()
    if first in PRESERVE_DIRS:
        return True
    if len(rel_path.parts) == 1:
        name = rel_path.name.lower()
        if name in PRESERVE_FILES or name.endswith(".ini"):
            return True
    return False


def _move_or_copy(src: Path, dest: Path) -> None:
    try:
        os.replace(src, dest)
    except OSError:
        shutil.copy2(src, dest)


def apply_extracted_directory(src_root: Path, target_dir: Path) -> None:
    """把解压产物写入托管目录；优先同盘原子移动，目标已存在时保留用户配置文件与目录。"""
    if not target_dir.exists():
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(src_root, target_dir)
            return
        except OSError:
            pass

    target_dir.mkdir(parents=True, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(src_root, topdown=True):
        cur_src = Path(dirpath)
        rel_dir = cur_src.relative_to(src_root)
        keep_dirs: list[str] = []
        for dname in dirnames:
            sub_src = cur_src / dname
            sub_rel = rel_dir / dname if rel_dir != Path(".") else Path(dname)
            sub_dest = target_dir / sub_rel
            if not sub_dest.exists() and not _is_preserved(sub_rel):
                sub_dest.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.replace(sub_src, sub_dest)
                    continue
                except OSError:
                    pass
            sub_dest.mkdir(parents=True, exist_ok=True)
            keep_dirs.append(dname)
        dirnames[:] = keep_dirs

        for fname in filenames:
            file_src = cur_src / fname
            file_rel = rel_dir / fname if rel_dir != Path(".") else Path(fname)
            file_dest = target_dir / file_rel
            if file_dest.exists() and _is_preserved(file_rel):
                continue
            file_dest.parent.mkdir(parents=True, exist_ok=True)
            _move_or_copy(file_src, file_dest)


def extract_archive_to_target(
    archive: Path,
    target_dir: Path,
    *,
    strip_top_dir: bool = False,
    on_progress: Callable[[int, int], None] | None = None,
    on_7z_progress: Callable[[int, int], None] | None = None,
) -> None:
    """根据扩展名在目标盘同级临时目录安全解压并快速应用到托管目标目录。"""
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=f".veyra-ext-{target_dir.name}-",
        dir=str(target_dir.parent),
    ) as td:
        stage = Path(td) / "payload"
        stage.mkdir(parents=True, exist_ok=True)
        lower = archive.name.lower()
        if lower.endswith(".zip"):
            safe_extract_zip(archive, stage, on_progress=on_progress)
        elif lower.endswith(".7z"):
            safe_extract_7z(archive, stage, on_7z_progress=on_7z_progress)
        else:
            raise RuntimeError(f"暂不支持的压缩包格式：{archive.name}")
        content_root = _unwrap_top_dir(stage, strip_top_dir=strip_top_dir)
        apply_extracted_directory(content_root, target_dir)


def _register_response(resp: Any) -> None:
    with _state_lock:
        _active_responses.add(resp)


def _unregister_response(resp: Any) -> None:
    with _state_lock:
        _active_responses.discard(resp)


def _probe_range(
    url: str,
    *,
    kwargs: dict[str, Any],
    headers: dict[str, str],
) -> tuple[bool, int, str]:
    """探测目标地址是否支持 Range 分片下载，返回 (是否支持分片, 总字节数, 最终跳转地址)。"""
    probe_headers = {**headers, "Range": "bytes=0-0"}
    with httpx.Client(timeout=httpx.Timeout(15.0, read=20.0), follow_redirects=True, **kwargs) as client:
        with client.stream("GET", url, headers=probe_headers) as resp:
            _register_response(resp)
            try:
                resp.raise_for_status()
                final_url = str(resp.url)
                if resp.status_code == 206:
                    cr = str(resp.headers.get("Content-Range") or "")
                    m = re.search(r"/(\d+)$", cr)
                    if m:
                        return True, int(m.group(1)), final_url
                total = int(resp.headers.get("Content-Length") or 0)
                return False, total, final_url
            finally:
                _unregister_response(resp)


def _make_progress_updater(dest_name: str, total: int, label: str) -> Callable[[int, bool], None]:
    lock = threading.Lock()
    state = {
        "done": 0,
        "last_t": time.monotonic(),
        "last_bytes": 0,
        "speed": 0.0,
    }
    tag = f" · {label}" if label and label not in ("GitHub", "直连") else ""

    def _update(delta: int, force: bool = False) -> None:
        with lock:
            state["done"] += delta
            now = time.monotonic()
            dt = now - state["last_t"]
            if not force and dt < 0.25:
                return
            if dt > 0:
                inst = (state["done"] - state["last_bytes"]) / dt
                state["speed"] = inst if state["speed"] <= 0 else state["speed"] * 0.65 + inst * 0.35
                state["last_t"] = now
                state["last_bytes"] = state["done"]
            done = state["done"]
            speed = state["speed"]
        pct = min(100, int(done * 100 / total)) if total > 0 else 0
        size_part = f"{_fmt_size(done)}/{_fmt_size(total)}" if total > 0 else _fmt_size(done)
        speed_part = f" · {_fmt_speed(speed)}" if speed > 0 else ""
        _set_state(
            downloaded=done,
            total=total,
            speed_bps=int(speed),
            percent=pct,
            message=f"正在下载 {dest_name}（{pct}% · {size_part}{speed_part}{tag}）",
        )

    return _update


def _download_multipart(
    url: str,
    dest: Path,
    total: int,
    *,
    kwargs: dict[str, Any],
    headers: dict[str, str],
    label: str,
    workers: int = CHUNK_WORKERS,
) -> None:
    """多线程 HTTP Range 分片并发下载，支持分片断点重试与即时取消。"""
    n_workers = max(2, min(workers, total // (2 * 1024 * 1024)))
    part_size = (total + n_workers - 1) // n_workers
    ranges: list[tuple[int, int]] = []
    pos = 0
    while pos < total:
        end = min(total - 1, pos + part_size - 1)
        ranges.append((pos, end))
        pos = end + 1

    with open(dest, "wb") as f:
        f.truncate(total)

    _set_state(state="downloading", downloaded=0, total=total, speed_bps=0, percent=0)
    report = _make_progress_updater(dest.name, total, label)

    def _fetch_part(start: int, end: int) -> None:
        cur = start
        last_err: Exception | None = None
        for attempt in range(3):
            if _cancel_event.is_set():
                raise InterruptedError("已取消下载")
            try:
                part_headers = {**headers, "Range": f"bytes={cur}-{end}"}
                with httpx.Client(timeout=httpx.Timeout(30.0, read=60.0), follow_redirects=True, **kwargs) as client:
                    with client.stream("GET", url, headers=part_headers) as resp:
                        _register_response(resp)
                        try:
                            resp.raise_for_status()
                            if resp.status_code != 206:
                                raise RuntimeError(f"分片请求返回非 206 状态码（{resp.status_code}）")
                            with open(dest, "r+b") as out:
                                out.seek(cur)
                                for chunk in resp.iter_bytes(READ_CHUNK_SIZE):
                                    if _cancel_event.is_set():
                                        raise InterruptedError("已取消下载")
                                    if not chunk:
                                        continue
                                    remaining = end - cur + 1
                                    if len(chunk) > remaining:
                                        chunk = chunk[:remaining]
                                    out.write(chunk)
                                    cur += len(chunk)
                                    report(len(chunk), False)
                                    if cur > end:
                                        break
                        finally:
                            _unregister_response(resp)
                if cur > end:
                    return
                raise RuntimeError(f"分片提前结束（{cur - start}/{end - start + 1}）")
            except InterruptedError:
                raise
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                if attempt < 2 and not _cancel_event.is_set():
                    time.sleep(0.8 * (attempt + 1))
        raise RuntimeError(f"分片下载失败：{last_err}")

    with ThreadPoolExecutor(max_workers=len(ranges), thread_name_prefix="game-dl") as pool:
        futures = [pool.submit(_fetch_part, s, e) for s, e in ranges]
        first_err: Exception | None = None
        for fut in as_completed(futures):
            try:
                fut.result()
            except Exception as exc:  # noqa: BLE001
                if first_err is None:
                    first_err = exc
        if first_err is not None:
            raise first_err

    report(0, True)


def _download_single_stream(
    url: str,
    dest: Path,
    expected_size: int,
    *,
    kwargs: dict[str, Any],
    headers: dict[str, str],
    label: str,
) -> None:
    with httpx.Client(timeout=httpx.Timeout(30.0, read=60.0), follow_redirects=True, **kwargs) as client:
        with client.stream("GET", url, headers=headers) as resp:
            _register_response(resp)
            try:
                resp.raise_for_status()
                total = int(resp.headers.get("Content-Length") or expected_size or 0)
                _set_state(state="downloading", downloaded=0, total=total, speed_bps=0, percent=0)
                report = _make_progress_updater(dest.name, total, label)
                with open(dest, "wb") as out:
                    for chunk in resp.iter_bytes(READ_CHUNK_SIZE):
                        if _cancel_event.is_set():
                            raise InterruptedError("已取消下载")
                        if not chunk:
                            continue
                        out.write(chunk)
                        report(len(chunk), False)
                report(0, True)
            finally:
                _unregister_response(resp)


def _download_file(url: str, dest: Path, expected_size: int, *, data_dir: Path | None = None) -> None:
    kwargs = _proxy_kwargs(url, data_dir=data_dir)
    headers = {"User-Agent": UA}
    candidates = _build_download_candidates(url, has_proxy=bool(kwargs.get("proxy")))
    last_err: Exception | None = None

    for label, candidate_url in candidates:
        if _cancel_event.is_set():
            raise InterruptedError("已取消下载")
        cand_kwargs = _proxy_kwargs(candidate_url, data_dir=data_dir)
        for attempt in range(2):
            if _cancel_event.is_set():
                raise InterruptedError("已取消下载")
            try:
                supports_range, probed_total, final_url = _probe_range(
                    candidate_url,
                    kwargs=cand_kwargs,
                    headers=headers,
                )
                total = probed_total or expected_size
                if supports_range and total >= MULTIPART_MIN_SIZE:
                    final_kwargs = _proxy_kwargs(final_url, data_dir=data_dir)
                    try:
                        _download_multipart(
                            final_url,
                            dest,
                            total,
                            kwargs=final_kwargs,
                            headers=headers,
                            label=label,
                        )
                        return
                    except InterruptedError:
                        raise
                    except Exception as mp_exc:  # noqa: BLE001
                        logger.info("多线程分片下载失败，回退单连接（%s）：%s", label, mp_exc)
                _download_single_stream(
                    candidate_url,
                    dest,
                    total,
                    kwargs=cand_kwargs,
                    headers=headers,
                    label=label,
                )
                return
            except InterruptedError:
                raise
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                logger.info("下载候选 %s 第 %d 次失败：%s", label, attempt + 1, exc)
                if attempt == 0 and not _cancel_event.is_set():
                    time.sleep(0.8)
    raise RuntimeError(f"下载失败：{last_err}")


def cancel() -> tuple[bool, str]:
    with _state_lock:
        if _state["state"] not in ("checking", "downloading", "extracting"):
            return False, "当前没有进行中的安装或更新任务。"
        _cancel_event.set()
        resps = list(_active_responses)
        ext_proc = _active_extract_proc
    for resp in resps:
        try:
            resp.close()
        except Exception:  # noqa: BLE001
            pass
    if ext_proc is not None:
        try:
            ext_proc.terminate()
        except Exception:  # noqa: BLE001
            pass
    return True, "已请求取消当前安装任务。"


def start_install(
    game_id: str,
    *,
    source_pref: str = "auto",
    in_queue: bool = True,
    managed_dir: Path | None = None,
    state_file: Path | None = None,
    catalog_dir: Path | None = None,
    data_dir: Path | None = None,
) -> tuple[bool, str]:
    """异步启动游戏的一键在线安装或覆盖更新。"""
    cat = game_queue.catalog_map(catalog_dir)
    gid = game_queue.resolve_game_id(game_id, list(cat.values()))
    if not gid or gid not in cat:
        return False, f"清单中未找到游戏：{game_id}"
    manifest = cat[gid]
    if not manifest.get("sources"):
        return False, f"{manifest['name']} 未配置在线下载源，请改用绑定本地目录。"

    with _state_lock:
        if _state["state"] in ("checking", "downloading", "extracting"):
            return False, f"已有安装任务在进行（{_state['game_name'] or _state['game_id']}），请稍候。"
        _cancel_event.clear()
        _state.update(
            {
                "state": "checking",
                "game_id": gid,
                "game_name": manifest["name"],
                "source": "",
                "version": "",
                "asset_name": "",
                "downloaded": 0,
                "total": 0,
                "speed_bps": 0,
                "percent": 0,
                "message": f"正在查询 {manifest['name']} 最新版本…",
                "error": "",
                "target": "",
            }
        )

    def _worker() -> None:
        base_managed = game_queue.managed_root(managed_dir)
        target_dir = base_managed / gid
        cur_state = game_queue.load_state(state_file=state_file, catalog_dir=catalog_dir)
        cur_entry = cur_state["games"].get(gid) or {}
        cur_ver = str(cur_entry.get("version") or "")
        work_dir = (Path(data_dir) if data_dir is not None else DATA_DIR) / "games" / "downloads"
        work_dir.mkdir(parents=True, exist_ok=True)
        archive_path: Path | None = None
        try:
            info = resolve_download(
                manifest,
                current_version=cur_ver,
                source_pref=source_pref,
                data_dir=data_dir,
            )
            archive_path = work_dir / f"{gid}-{Path(info['name']).name}"
            _set_state(
                source=info["source"],
                version=info["version"],
                asset_name=info["name"],
                message=f"开始下载 {info['name']}（{info['version'] or '最新版'}）…",
            )
            _download_file(info["url"], archive_path, int(info.get("size") or 0), data_dir=data_dir)
            if _cancel_event.is_set():
                raise InterruptedError("已取消下载")
            archive_size = archive_path.stat().st_size if archive_path.is_file() else int(info.get("size") or 0)
            _set_state(state="extracting", speed_bps=0, percent=5, message=f"正在安全解压 {info['name']}…")

            def _on_extract(done_files: int, total_files: int) -> None:
                pct = min(100, int(done_files * 100 / total_files)) if total_files > 0 else 100
                _set_state(
                    percent=pct,
                    message=f"正在解压 {info['name']}（{pct}% · {done_files}/{total_files} 个文件）",
                )

            def _on_7z_extract(file_count: int, extracted_bytes: int) -> None:
                est_total = max(archive_size * 3.5, 1.0)
                pct = min(96, max(5, int(extracted_bytes * 100 / est_total))) if archive_size > 0 else 50
                _set_state(
                    percent=pct,
                    message=f"正在解压 {info['name']}（已解压 {file_count} 个文件 · {_fmt_size(extracted_bytes)}）",
                )

            extract_archive_to_target(
                archive_path,
                target_dir,
                strip_top_dir=bool(info.get("strip_top_dir", False)),
                on_progress=_on_extract,
                on_7z_progress=_on_7z_extract,
            )
            game_queue.add_game(
                gid,
                mode="managed",
                path=str(target_dir),
                in_queue=in_queue if not cur_entry else bool(cur_entry.get("in_queue", True)),
                version=info["version"],
                managed_dir=base_managed,
                state_file=state_file,
                catalog_dir=catalog_dir,
            )
            with _state_lock:
                _update_cache[gid] = {
                    "game_id": gid,
                    "current_version": info["version"],
                    "latest_version": info["version"],
                    "has_update": False,
                    "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "error": "",
                }
            ver_label = info["version"] or "最新版"
            if game_queue.needs_setup(manifest, target_dir):
                done_msg = (
                    f"{manifest['name']} 下载解压完成（{ver_label}）。"
                    "下一步：请点卡片上的「初始化环境」完成首次部署，再点「启动 GUI」配置游戏路径。"
                )
            else:
                done_msg = (
                    f"{manifest['name']} 安装/更新完成（{ver_label}）。"
                    "首次使用请先点卡片上的「启动 GUI」配置游戏路径与日常项。"
                )
            _set_state(
                state="done",
                speed_bps=0,
                percent=100,
                target=str(target_dir),
                message=done_msg,
            )
        except InterruptedError:
            _set_state(state="cancelled", speed_bps=0, message="已取消下载。", error="")
        except Exception as exc:  # noqa: BLE001
            logger.warning("游戏安装/更新失败（%s）：%s", gid, exc)
            _set_state(state="failed", speed_bps=0, error=str(exc), message=f"安装失败：{exc}")
        finally:
            if archive_path is not None:
                try:
                    archive_path.unlink(missing_ok=True)
                except OSError:
                    pass

    threading.Thread(target=_worker, name=f"game-install-{gid}", daemon=True).start()
    return True, f"已开始在线安装/更新 {manifest['name']}。"


def start_update(
    game_id: str,
    *,
    source_pref: str = "auto",
    managed_dir: Path | None = None,
    state_file: Path | None = None,
    catalog_dir: Path | None = None,
    data_dir: Path | None = None,
) -> tuple[bool, str]:
    state = game_queue.load_state(state_file=state_file, catalog_dir=catalog_dir)
    cat = game_queue.catalog_map(catalog_dir)
    gid = game_queue.resolve_game_id(game_id, list(cat.values()))
    entry = state["games"].get(gid)
    if not entry:
        return False, f"尚未添加游戏：{game_id}"
    if entry.get("mode") != "managed":
        return False, "仅托管安装的游戏支持应用内覆盖更新，本地绑定目录请自行更新以免覆盖您的文件。"
    if managed_dir is None:
        # 就地更新：目标根取已安装目录的父目录，这样旧版位置（data/games/installed）
        # 和用户自定义目录都不会被“更新”到别处去。
        stored = str(entry.get("path") or "").strip()
        if stored:
            managed_dir = Path(stored).parent
    return start_install(
        gid,
        source_pref=source_pref,
        in_queue=bool(entry.get("in_queue", True)),
        managed_dir=managed_dir,
        state_file=state_file,
        catalog_dir=catalog_dir,
        data_dir=data_dir,
    )


def check_updates(
    game_ids: list[str] | None = None,
    *,
    state_file: Path | None = None,
    catalog_dir: Path | None = None,
    data_dir: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """比对已托管游戏的本地版本与远端最新版本。"""
    cat = game_queue.catalog_map(catalog_dir)
    state = game_queue.load_state(state_file=state_file, catalog_dir=catalog_dir)
    results: dict[str, dict[str, Any]] = {}
    now_str = time.strftime("%Y-%m-%d %H:%M:%S")

    for gid, entry in (state.get("games") or {}).items():
        if game_ids and gid not in game_ids:
            continue
        if entry.get("mode") != "managed":
            continue
        manifest = cat.get(gid)
        if not manifest or not manifest.get("sources"):
            continue
        cur_ver = str(entry.get("version") or "")
        try:
            info = resolve_download(manifest, current_version=cur_ver, data_dir=data_dir)
            remote_ver = str(info.get("version") or "")
            item = {
                "game_id": gid,
                "current_version": cur_ver,
                "latest_version": remote_ver,
                "has_update": is_newer_version(cur_ver, remote_ver),
                "source": info.get("source") or "",
                "checked_at": now_str,
                "error": "",
            }
        except Exception as exc:  # noqa: BLE001
            item = {
                "game_id": gid,
                "current_version": cur_ver,
                "latest_version": "",
                "has_update": False,
                "source": "",
                "checked_at": now_str,
                "error": str(exc),
            }
        results[gid] = item

    with _state_lock:
        _update_cache.update(results)
    return results
