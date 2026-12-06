r"""多游戏一键安装与自动更新服务。

能力：
1. 复用 agent_core.proxy 代理配置（读取设置页 proxy_mode / proxy_url），支持超时重试、取消与实时进度；
2. 双下载源：默认 GitHub Releases（支持竖线分隔的多模式匹配），可选 Mirror酱高速源（CDK 存在 secret.json）；
3. 安全解压：.zip 带 Zip-Slip 防穿越校验，.7z 自动探测 7z.exe / 7zr.exe；更新前自动保留脚本目录内用户配置；
4. 版本检测：check_updates() 一键比对所有已托管游戏的远端最新版本。
"""

from __future__ import annotations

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
from typing import Any
from urllib.parse import urlencode

import httpx
from agent_core import proxy as net_proxy
import config_overlay
from paths import DATA_DIR
from services import game_queue

logger = logging.getLogger("game_installer")

UA = "Veyra-GameInstaller/1.0"
GITHUB_LATEST_API = "https://api.github.com/repos/{repo}/releases/latest"
MIRRORCHYAN_LATEST_API = "https://mirrorchyan.com/api/resources/{resource_id}/latest"

PRESERVE_DIRS = frozenset({"config", "configs", "user", "users", "data", "profiles", "cache"})
PRESERVE_FILES = frozenset({"config.yaml", "config.yml", "config.json", "settings.json", "gui.json"})

_state_lock = threading.RLock()
_cancel_event = threading.Event()
_active_response: Any = None
_state: dict[str, Any] = {
    "state": "idle",  # idle | checking | downloading | extracting | done | cancelled | failed
    "game_id": "",
    "game_name": "",
    "source": "",
    "version": "",
    "asset_name": "",
    "downloaded": 0,
    "total": 0,
    "percent": 0,
    "message": "",
    "error": "",
    "target": "",
}
_update_cache: dict[str, dict[str, Any]] = {}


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


def safe_extract_zip(archive: Path, dest: Path) -> None:
    """安全解压 .zip，拦截任何 Zip-Slip 路径穿越条目。"""
    dest_root = dest.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive, "r") as zf:
        for info in zf.infolist():
            member_path = Path(info.filename)
            if member_path.is_absolute() or ".." in member_path.parts:
                raise RuntimeError(f"压缩包包含非法路径（Zip-Slip 拦截）：{info.filename}")
            target = (dest_root / member_path).resolve()
            if target != dest_root and dest_root not in target.parents:
                raise RuntimeError(f"压缩包路径越界（Zip-Slip 拦截）：{info.filename}")
        zf.extractall(dest_root)


def safe_extract_7z(archive: Path, dest: Path) -> None:
    """调用 7z.exe / 7zr.exe 解压 .7z。"""
    exe = find_7z_executable()
    if exe is None:
        raise RuntimeError(
            "该游戏安装包为 .7z 格式，未检测到 7-Zip。请安装 7-Zip 或将 7zr.exe 放到 data/tools/7zr.exe 后重试。"
        )
    dest.mkdir(parents=True, exist_ok=True)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.run(
        [str(exe), "x", "-y", f"-o{dest}", str(archive)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
        timeout=600,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[:200]
        raise RuntimeError(f"7z 解压失败（退出码 {proc.returncode}）：{detail}")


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


def apply_extracted_directory(src_root: Path, target_dir: Path) -> None:
    """把解压产物写入托管目录；若目标已存在，保留其中的用户配置文件与配置目录。"""
    target_dir.mkdir(parents=True, exist_ok=True)
    for item in src_root.rglob("*"):
        rel = item.relative_to(src_root)
        dest = target_dir / rel
        if item.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
            continue
        if dest.exists() and _is_preserved(rel):
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, dest)


def extract_archive_to_target(
    archive: Path,
    target_dir: Path,
    *,
    strip_top_dir: bool = False,
) -> None:
    """根据扩展名安全解压并应用到托管目标目录。"""
    with tempfile.TemporaryDirectory(prefix="veyra-game-ext-") as td:
        stage = Path(td)
        lower = archive.name.lower()
        if lower.endswith(".zip"):
            safe_extract_zip(archive, stage)
        elif lower.endswith(".7z"):
            safe_extract_7z(archive, stage)
        else:
            raise RuntimeError(f"暂不支持的压缩包格式：{archive.name}")
        content_root = _unwrap_top_dir(stage, strip_top_dir=strip_top_dir)
        apply_extracted_directory(content_root, target_dir)


def _download_file(url: str, dest: Path, expected_size: int, *, data_dir: Path | None = None) -> None:
    global _active_response
    kwargs = _proxy_kwargs(url, data_dir=data_dir)
    headers = {"User-Agent": UA}
    last_err: Exception | None = None
    for attempt in range(2):
        if _cancel_event.is_set():
            raise InterruptedError("已取消下载")
        done = 0
        try:
            with httpx.Client(timeout=httpx.Timeout(30.0, read=60.0), follow_redirects=True, **kwargs) as client:
                with client.stream("GET", url, headers=headers) as resp:
                    resp.raise_for_status()
                    with _state_lock:
                        _active_response = resp
                    total = int(resp.headers.get("Content-Length") or expected_size or 0)
                    _set_state(state="downloading", downloaded=0, total=total, percent=0)
                    with open(dest, "wb") as out:
                        for chunk in resp.iter_bytes(256 * 1024):
                            if _cancel_event.is_set():
                                raise InterruptedError("已取消下载")
                            if not chunk:
                                continue
                            out.write(chunk)
                            done += len(chunk)
                            pct = int(done * 100 / total) if total > 0 else 0
                            _set_state(
                                downloaded=done,
                                total=total,
                                percent=min(100, pct),
                                message=f"正在下载 {dest.name}（{pct}%）",
                            )
            return
        except InterruptedError:
            raise
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt == 0 and not _cancel_event.is_set():
                time.sleep(1.0)
        finally:
            with _state_lock:
                _active_response = None
    raise RuntimeError(f"下载失败：{last_err}")


def cancel() -> tuple[bool, str]:
    with _state_lock:
        if _state["state"] not in ("checking", "downloading", "extracting"):
            return False, "当前没有进行中的安装或更新任务。"
        _cancel_event.set()
        resp = _active_response
    if resp is not None:
        try:
            resp.close()
        except Exception:  # noqa: BLE001
            pass
    return True, "已请求取消当前下载。"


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
                "percent": 0,
                "message": f"正在查询 {manifest['name']} 最新版本…",
                "error": "",
                "target": "",
            }
        )

    def _worker() -> None:
        base_managed = Path(managed_dir) if managed_dir is not None else game_queue.MANAGED_DIR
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
            _set_state(state="extracting", percent=100, message=f"正在安全解压 {info['name']}…")
            extract_archive_to_target(
                archive_path,
                target_dir,
                strip_top_dir=bool(info.get("strip_top_dir", False)),
            )
            game_queue.add_game(
                gid,
                mode="managed",
                path=str(target_dir),
                in_queue=in_queue if not cur_entry else bool(cur_entry.get("in_queue", True)),
                version=info["version"],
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
            _set_state(
                state="done",
                percent=100,
                target=str(target_dir),
                message=f"{manifest['name']} 安装/更新完成（{info['version'] or '最新版'}）。",
            )
        except InterruptedError:
            _set_state(state="cancelled", message="已取消下载。", error="")
        except Exception as exc:  # noqa: BLE001
            logger.warning("游戏安装/更新失败（%s）：%s", gid, exc)
            _set_state(state="failed", error=str(exc), message=f"安装失败：{exc}")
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
