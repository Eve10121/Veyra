"""扩展自带的安装器：从 GitHub Releases 拉官方包，解压到本地目录。

原则：
- **只在用户点按钮时跑**，不主动联网；
- 从官方仓库下载，我们不打包、不改写对方的代码（AGPL 那边干净）；
- 装到 `data/tools/<名字>`（data/ 在 .gitignore 里，不会进仓库）。

一个安装任务同时只跑一个；进度放在模块级 `state` 里由 HTTP 轮询。
"""

from __future__ import annotations

import fnmatch
import json
import shutil
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from paths import DATA_DIR

UA = "Veyra-installer/1.0"
API_LATEST = "https://api.github.com/repos/{repo}/releases/latest"

_state_lock = threading.Lock()
_state: dict = {
    "state": "idle",  # idle / running / done / error
    "name": "",
    "message": "",
    "done": 0,
    "total": 0,
    "percent": 0,
    "target": "",
    "applied": False,
}


def status() -> dict:
    with _state_lock:
        return dict(_state)


def _update(**kw) -> None:
    with _state_lock:
        _state.update(kw)


def _http_json(url: str) -> dict:
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept": "application/vnd.github+json"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def find_asset(repo: str, pattern: str) -> dict:
    """在最新 release 里挑一个名字匹配 pattern 的资源。

    匹配不到时退一步猜：名字里有 win + .zip、且不是 arm64/linux/macos。
    （MAA 的包名换过几次，写死一个格式迟早失效。）
    """
    data = _http_json(API_LATEST.format(repo=repo))
    assets = data.get("assets") or []

    def _pick(asset) -> dict:
        return {
            "name": str(asset.get("name") or ""),
            "url": str(asset.get("browser_download_url") or ""),
            "size": int(asset.get("size") or 0),
            "tag": str(data.get("tag_name") or ""),
        }

    for asset in assets:
        if fnmatch.fnmatch(str(asset.get("name") or ""), pattern):
            return _pick(asset)

    for asset in assets:
        name = str(asset.get("name") or "").lower()
        if name.endswith(".zip") and "win" in name and not any(
            bad in name for bad in ("arm64", "linux", "macos", "darwin")
        ):
            return _pick(asset)

    seen = "、".join(str(a.get("name")) for a in assets[:10]) or "（一个资源都没有）"
    raise RuntimeError(f"最新版本里没有匹配 {pattern} 的包。看到的有：{seen}")


def _resolve_target(raw: str) -> Path:
    path = Path(raw)
    if not path.is_absolute():
        path = DATA_DIR.parent / path  # 相对路径按仓库根算
    return path


def _work_root() -> Path:
    """下载/解压用的工作目录。放仓库里（data/tools），别用系统临时目录：
    一是同盘搬移快，二是封装成 exe 后临时目录权限经常出幺蛾子。"""
    root = DATA_DIR / "tools"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _download(url: str, dest: Path, total: int) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    done = 0
    with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as out:
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            percent = int(done * 100 / total) if total else 0
            _update(
                done=done,
                total=total,
                percent=percent,
                message=f"下载中… {done / 2**20:.0f} MB"
                + (f" / {total / 2**20:.0f} MB" if total else ""),
            )


def _extract(zip_path: Path, target: Path, check_file: str) -> None:
    unpack = target.parent / ".unpack"
    shutil.rmtree(unpack, ignore_errors=True)
    unpack.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(unpack)
        root = unpack if (unpack / check_file).is_file() else None
        if root is None:
            for hit in unpack.rglob(check_file):
                root = hit.parent
                break
        if root is None:
            raise RuntimeError(f"解压完了但没找到 {check_file}，包的结构可能变了")

        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            # 不删旧的：改成 .old-时间戳，出问题还能退回去
            old = target.with_name(f"{target.name}.old-{time.strftime('%Y%m%d%H%M%S')}")
            target.rename(old)
            _update(message=f"旧的挪到了 {old.name}")
        target.mkdir(parents=True, exist_ok=True)
        for item in root.iterdir():
            shutil.move(str(item), str(target / item.name))
    finally:
        shutil.rmtree(unpack, ignore_errors=True)


def _run(name: str, spec: dict) -> None:
    try:
        pattern = str(spec.get("asset") or "*.zip")
        target = _resolve_target(str(spec.get("target") or f"data/tools/{name}"))
        check = str(spec.get("check") or "")
        t0 = time.time()

        _update(message="正在查最新版本…")
        asset = find_asset(str(spec.get("repo") or ""), pattern)
        _update(message=f"找到 {asset['name']}（{asset['size'] / 2**20:.0f} MB），开始下载…")

        work = _work_root() / ".download"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True, exist_ok=True)
        try:
            zip_path = work / asset["name"]
            _download(asset["url"], zip_path, asset["size"])
            _update(state="running", message="下载完了，正在解压…", percent=100)
            _extract(zip_path, target, check)
        finally:
            shutil.rmtree(work, ignore_errors=True)

        _update(
            state="done",
            message=f"装好了：{target}（用时 {time.time() - t0:.0f} 秒）",
            target=str(target),
            applied=False,
        )
    except Exception as exc:  # noqa: BLE001 - 失败要原样告诉用户
        _update(state="error", message=f"{type(exc).__name__}: {exc}")


def start(name: str, spec: dict) -> tuple[bool, str]:
    """开始装。返回 (是否启动, 原因)。"""
    with _state_lock:
        if _state["state"] == "running":
            return False, "已经有一个安装任务在跑了，等它结束"
        _state.update(
            state="running",
            name=name,
            message="准备中…",
            done=0,
            total=0,
            percent=0,
            target="",
            applied=False,
        )
    threading.Thread(target=_run, args=(name, spec), daemon=True).start()
    return True, ""


def reset() -> None:
    with _state_lock:
        _state.update(state="idle", name="", message="", done=0, total=0, percent=0,
                      target="", applied=False)


def mark_applied() -> None:
    with _state_lock:
        _state["applied"] = True
