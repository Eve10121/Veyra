r"""剧场模式 SillyTavern 扩展安装、托管、全局设置持久化与副 API 转发。

设计原则：
- 仅作用于剧场模式（data/theater/extensions/），绝不触碰伙伴模式数据。
- 零新增 Python 依赖：标准库 subprocess / zipfile / shutil + 现有 httpx。
- 支持带代理前缀的 .git 链接（如 https://gh-proxy.org/https://github.com/user/repo.git）；
  优先 git clone --depth 1，无 git 或 clone 失败时自动降级为 zip 下载并防 Zip Slip 安全解压。
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse

import httpx

from agent_core import proxy as net_proxy
from agent_core.config import completions_url
from services import theater

logger = logging.getLogger("services.theater_extensions")

_SAFE_EXT_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,80}$")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_ZIP_BYTES = 50 * 1024 * 1024
MAX_EXTRACT_FILES = 2000

EXT_MIME_TYPES: dict[str, str] = {
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".cjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".wasm": "application/wasm",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
}


def _ext_root() -> Path:
    return theater._root() / "extensions"


def _registry_file() -> Path:
    return _ext_root() / "registry.json"


def _settings_file() -> Path:
    return _ext_root() / "extension_settings.json"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _force_unlink_handler(func, path, _exc_info) -> None:
    """Windows 下 .git/objects 等文件带只读属性会导致 rmtree 报 [WinError 5]，先清只读位再重试。"""
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass
    try:
        parent = os.path.dirname(path)
        if parent:
            os.chmod(parent, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass
    func(path)


def _rmtree_force(path: Path | str) -> None:
    """跨平台强制删除目录（兼容 Python 3.12+ onexc 与旧版 onerror，解决 Windows .git 只读报错）。"""
    target = Path(path)
    if not target.exists():
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(target, onexc=_force_unlink_handler)
    else:
        shutil.rmtree(target, onerror=_force_unlink_handler)


def _replace_dir(src: Path, dst: Path) -> None:
    """跨盘安全替换目录：使用 copytree + _rmtree_force，避免 shutil.move 删除只读 .git 时报 WinError 5。"""
    if dst.exists():
        _rmtree_force(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst)
    _rmtree_force(src)


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(raw, encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _clean_ext_id(raw: str) -> str:
    text = str(raw or "").strip()
    if not _SAFE_EXT_ID_RE.match(text):
        raise ValueError(f"非法的扩展 ID：{text!r}")
    return text


def strip_query(rel_path: str) -> str:
    """剥离 manifest.json 中 js/css 字段可能附带的 ?ver=1.3.5 查询串。"""
    return str(rel_path or "").split("?", 1)[0].split("#", 1)[0].strip()


def derive_ext_id(repo_url: str) -> str:
    """从仓库 URL 提取安全、稳定的扩展目录 ID（如 ST-BaiBai-Book -> st-baibai-book）。"""
    clean = str(repo_url or "").strip().rstrip("/")
    if clean.lower().endswith(".git"):
        clean = clean[:-4]
    tail = clean.rsplit("/", 1)[-1] if "/" in clean else clean
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", tail).strip("-").lower()
    if not slug:
        slug = f"ext-{_now_ms()}"
    return slug[:64]


def derive_zip_urls(repo_url: str, branch: str = "") -> list[str]:
    """将 .git 链接（含 gh-proxy 等代理前缀）转为候选 zip 下载地址。"""
    clean = str(repo_url or "").strip().rstrip("/")
    if not clean:
        return []
    parsed = urlparse(clean)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("扩展仓库链接必须是合法的 http:// 或 https:// 地址")
    if clean.lower().endswith(".zip"):
        return [clean]
    base = clean[:-4] if clean.lower().endswith(".git") else clean
    br = str(branch or "").strip()
    if br:
        return [f"{base}/archive/refs/heads/{br}.zip"]
    return [
        f"{base}/archive/refs/heads/main.zip",
        f"{base}/archive/refs/heads/master.zip",
    ]


def safe_extract_zip(zip_bytes: bytes, dest_dir: Path) -> None:
    """安全解压 zip 到 dest_dir：严格防 Zip Slip 路径穿越，并自动剥离单一顶层包裹目录。"""
    if len(zip_bytes) > MAX_ZIP_BYTES:
        raise ValueError("扩展压缩包超过 50 MB 上限")

    dest_dir.mkdir(parents=True, exist_ok=True)
    root = dest_dir.resolve()

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_EXTRACT_FILES:
            raise ValueError("扩展压缩包文件数量过多")

        # 检查是否所有条目都位于同一个顶层目录下（GitHub archive 标准结构）
        top_dirs: set[str] = set()
        for info in infos:
            norm = info.filename.replace("\\", "/").lstrip("/")
            if not norm:
                continue
            parts = PurePosixPath(norm).parts
            if parts:
                top_dirs.add(parts[0])
        strip_prefix = len(top_dirs) == 1

        for info in infos:
            raw_name = info.filename.replace("\\", "/")
            if raw_name.startswith("/") or ":" in raw_name.split("/")[0]:
                raise ValueError(f"压缩包包含非法绝对路径：{info.filename}")
            parts = PurePosixPath(raw_name).parts
            if any(p == ".." for p in parts):
                raise ValueError(f"压缩包包含路径穿越成员：{info.filename}")
            if strip_prefix and len(parts) >= 1:
                parts = parts[1:]
            if not parts:
                continue
            target = (root / Path(*parts)).resolve()
            if target != root and root not in target.parents:
                raise ValueError(f"压缩包目标路径越界：{info.filename}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)


def parse_and_validate_manifest(ext_dir: Path) -> dict[str, Any]:
    """解析扩展根目录 manifest.json，校验 js / css 文件存在（自动剥离 ?ver= 查询串）。"""
    manifest_path = ext_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError("仓库根目录缺少 manifest.json，不是合法的 SillyTavern 扩展")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"manifest.json 解析失败：{exc}") from exc
    if not isinstance(manifest, dict):
        raise ValueError("manifest.json 根节点必须是 JSON 对象")

    raw_js = str(manifest.get("js") or "").strip()
    if not raw_js:
        raise ValueError("manifest.json 缺少 js 入口字段")

    root = ext_dir.resolve()
    clean_js = strip_query(raw_js).lstrip("/")
    js_path = (root / clean_js).resolve()
    if root not in js_path.parents or not js_path.is_file():
        raise ValueError(f"manifest.json 声明的入口文件不存在：{clean_js}")

    raw_css = str(manifest.get("css") or "").strip()
    if raw_css:
        clean_css = strip_query(raw_css).lstrip("/")
        css_path = (root / clean_css).resolve()
        if root not in css_path.parents or not css_path.is_file():
            logger.warning("扩展 %s 声明的 css 文件不存在：%s，忽略", ext_dir.name, clean_css)
            raw_css = ""

    return {
        "display_name": str(manifest.get("display_name") or manifest.get("name") or ext_dir.name).strip()[:100],
        "version": str(manifest.get("version") or "0.0.0").strip()[:40],
        "author": str(manifest.get("author") or "").strip()[:80],
        "js": raw_js,
        "css": raw_css,
        "generate_interceptor": str(manifest.get("generate_interceptor") or "").strip()[:120],
        "loading_order": int(manifest.get("loading_order") or 100),
    }


def _try_git_clone(repo_url: str, dest_dir: Path, branch: str = "") -> tuple[bool, str]:
    git_bin = shutil.which("git")
    if not git_bin:
        return False, "未安装 git"
    cmd = [git_bin, "clone", "--depth", "1"]
    if branch:
        cmd.extend(["-b", branch])
    cmd.extend([repo_url, str(dest_dir)])
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            creationflags=_NO_WINDOW,
        )
        if res.returncode == 0:
            return True, ""
        return False, (res.stderr or res.stdout or "git clone 失败").strip()[:300]
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def _download_zip_fallback(repo_url: str, dest_dir: Path, branch: str = "") -> str:
    urls = derive_zip_urls(repo_url, branch=branch)
    last_err = "无法下载扩展压缩包"
    for zurl in urls:
        try:
            proxy_kw = net_proxy.httpx_kwargs(zurl, mode="system")
            with httpx.Client(
                timeout=httpx.Timeout(connect=15.0, read=60.0, write=15.0, pool=10.0),
                follow_redirects=True,
                **proxy_kw,
            ) as client:
                resp = client.get(zurl)
                if resp.status_code != 200:
                    last_err = f"HTTP {resp.status_code}（{zurl}）"
                    continue
                safe_extract_zip(resp.content, dest_dir)
                return zurl
        except Exception as exc:  # noqa: BLE001
            last_err = f"{exc}（{zurl}）"
    raise ValueError(f"扩展下载失败：{last_err}")


def _load_registry() -> list[dict[str, Any]]:
    data = _read_json(_registry_file(), [])
    return [x for x in data if isinstance(x, dict) and x.get("id")] if isinstance(data, list) else []


def _save_registry(items: list[dict[str, Any]]) -> None:
    _atomic_write_json(_registry_file(), items)


def list_extensions() -> list[dict[str, Any]]:
    items = _load_registry()
    items.sort(key=lambda x: (int(x.get("loading_order") or 100), str(x.get("display_name") or "")))
    return items


def install_extension(repo_url: str, branch: str = "", *, force_zip: bool = False) -> dict[str, Any]:
    url = str(repo_url or "").strip()
    if not url:
        raise ValueError("请输入扩展 Git 仓库链接")
    # 校验协议与格式
    derive_zip_urls(url, branch=branch)

    ext_id = derive_ext_id(url)
    ext_root = _ext_root()
    ext_root.mkdir(parents=True, exist_ok=True)
    final_dir = ext_root / ext_id

    staging_parent = Path(tempfile.mkdtemp(prefix="veyra_ext_"))
    staging_dir = staging_parent / ext_id
    try:
        installed_via = "zip"
        if not force_zip:
            ok, _err = _try_git_clone(url, staging_dir, branch=branch)
            if ok:
                installed_via = "git"
            else:
                _rmtree_force(staging_dir)
                _download_zip_fallback(url, staging_dir, branch=branch)
        else:
            _download_zip_fallback(url, staging_dir, branch=branch)

        meta = parse_and_validate_manifest(staging_dir)

        _replace_dir(staging_dir, final_dir)

        now = _now_ms()
        registry = _load_registry()
        existing = next((x for x in registry if x.get("id") == ext_id), None)
        entry: dict[str, Any] = {
            "id": ext_id,
            "repo_url": url,
            "branch": str(branch or "").strip(),
            "installed_via": installed_via,
            "display_name": meta["display_name"],
            "version": meta["version"],
            "author": meta["author"],
            "js": meta["js"],
            "css": meta["css"],
            "generate_interceptor": meta["generate_interceptor"],
            "loading_order": meta["loading_order"],
            "enabled": bool(existing.get("enabled", True)) if existing else True,
            "installed_at": int(existing.get("installed_at") or now) if existing else now,
            "updated_at": now,
        }
        registry = [x for x in registry if x.get("id") != ext_id]
        registry.append(entry)
        _save_registry(registry)
        return entry
    finally:
        _rmtree_force(staging_parent)


def toggle_extension(ext_id: str, enabled: bool | None = None) -> dict[str, Any]:
    cid = _clean_ext_id(ext_id)
    registry = _load_registry()
    for item in registry:
        if item.get("id") == cid:
            item["enabled"] = (not bool(item.get("enabled"))) if enabled is None else bool(enabled)
            item["updated_at"] = _now_ms()
            _save_registry(registry)
            return item
    raise ValueError(f"未找到扩展：{cid}")


def update_extension(ext_id: str) -> dict[str, Any]:
    cid = _clean_ext_id(ext_id)
    registry = _load_registry()
    found = next((x for x in registry if x.get("id") == cid), None)
    if not found:
        raise ValueError(f"未找到扩展：{cid}")
    ext_dir = _ext_root() / cid
    git_bin = shutil.which("git")
    if git_bin and (ext_dir / ".git").exists():
        try:
            res = subprocess.run(
                [git_bin, "-C", str(ext_dir), "pull", "--ff-only"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
                creationflags=_NO_WINDOW,
            )
            if res.returncode == 0:
                meta = parse_and_validate_manifest(ext_dir)
                found.update({
                    "display_name": meta["display_name"],
                    "version": meta["version"],
                    "author": meta["author"],
                    "js": meta["js"],
                    "css": meta["css"],
                    "generate_interceptor": meta["generate_interceptor"],
                    "loading_order": meta["loading_order"],
                    "updated_at": _now_ms(),
                })
                _save_registry(registry)
                return found
        except Exception:  # noqa: BLE001
            pass
    return install_extension(found["repo_url"], branch=str(found.get("branch") or ""))


def uninstall_extension(ext_id: str) -> bool:
    cid = _clean_ext_id(ext_id)
    registry = _load_registry()
    next_reg = [x for x in registry if x.get("id") != cid]
    removed = len(next_reg) != len(registry)
    _save_registry(next_reg)
    ext_dir = _ext_root() / cid
    if ext_dir.exists():
        _rmtree_force(ext_dir)
        removed = True
    return removed


def resolve_extension_file(ext_id: str, rel_path: str) -> tuple[Path, str] | None:
    """安全解析扩展静态文件路径与 MIME，拒绝任何路径穿越。"""
    cid = _clean_ext_id(ext_id)
    clean_rel = strip_query(rel_path).lstrip("/")
    if not clean_rel or "\\" in clean_rel or ".." in PurePosixPath(clean_rel).parts:
        return None
    root = (_ext_root() / cid).resolve()
    if not root.is_dir():
        return None
    target = (root / clean_rel).resolve()
    if root not in target.parents or not target.is_file():
        return None
    mime = EXT_MIME_TYPES.get(target.suffix.lower(), "application/octet-stream")
    return target, mime


# ── 离线轻量包（手机端没有 git，靠这个把扩展运行产物同步过去）─────────────────

BUNDLE_MAX_TOTAL_BYTES = 8 * 1024 * 1024
BUNDLE_MAX_FILES = 400
BUNDLE_MAX_FILE_BYTES = 2 * 1024 * 1024
BUNDLE_SKIP_DIRS = {
    ".git", ".github", ".vscode", "node_modules", "__pycache__",
    "src", "docs", "tests", "test", "examples", "backup",
}
BUNDLE_META_KEYS = (
    "id", "repo_url", "branch", "display_name", "version", "author", "js", "css",
    "generate_interceptor", "loading_order", "enabled", "updated_at",
)


def build_extension_bundle(ext_id: str) -> dict[str, Any]:
    """打包扩展离线运行所需的最小文件集（入口 js/css + 入口同目录静态资源）。"""
    cid = _clean_ext_id(ext_id)
    entry = next((x for x in _load_registry() if str(x.get("id")) == cid), None)
    if not entry:
        raise ValueError("扩展未安装")
    root = (_ext_root() / cid).resolve()
    if not root.is_dir():
        raise ValueError("扩展目录不存在")

    js_rel = strip_query(str(entry.get("js") or "")).lstrip("/")
    css_rel = strip_query(str(entry.get("css") or "")).lstrip("/")
    if not js_rel:
        raise ValueError("扩展缺少入口 js")

    wanted: list[str] = []

    def add(rel: str) -> None:
        clean = str(rel or "").lstrip("/")
        if clean and clean not in wanted:
            wanted.append(clean)

    add("manifest.json")
    add(js_rel)
    if css_rel:
        add(css_rel)

    # 入口所在目录（如 dist/）下的 .js/.mjs/.css/.json 一并带走；跳过源码/文档/依赖目录
    base_dir = root / PurePosixPath(js_rel).parent.as_posix()
    if base_dir.is_dir():
        for file in sorted(base_dir.rglob("*")):
            if len(wanted) >= BUNDLE_MAX_FILES:
                break
            if not file.is_file() or file.suffix.lower() not in {".js", ".mjs", ".css", ".json"}:
                continue
            rel = file.relative_to(root).as_posix()
            if any(part in BUNDLE_SKIP_DIRS for part in PurePosixPath(rel).parts[:-1]):
                continue
            add(rel)

    files: dict[str, str] = {}
    total = 0
    for rel in wanted:
        target = (root / rel).resolve()
        if root not in target.parents or not target.is_file():
            continue
        try:
            if target.stat().st_size > BUNDLE_MAX_FILE_BYTES:
                continue
            text = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        size = len(text.encode("utf-8"))
        if total + size > BUNDLE_MAX_TOTAL_BYTES:
            break
        total += size
        files[rel] = text

    if not files.get(js_rel):
        raise ValueError("扩展入口文件为空或不可读")

    meta = {key: entry.get(key) for key in BUNDLE_META_KEYS if key in entry}
    meta["id"] = cid
    meta["deleted"] = False
    return {"meta": meta, "files": files}


def list_extensions_meta() -> list[dict[str, Any]]:
    """给手机端同步用的扩展摘要（删除的扩展不在注册表里，靠「PC 没有」判断清理）。"""
    return [
        {
            "id": str(item.get("id")),
            "display_name": str(item.get("display_name") or ""),
            "version": str(item.get("version") or ""),
            "author": str(item.get("author") or ""),
            "enabled": bool(item.get("enabled", True)),
            "updated_at": int(item.get("updated_at") or 0),
            "deleted": False,
        }
        for item in list_extensions()
    ]


# ── 扩展全局设置持久化（extension_settings.json）─────────────────────────────


def get_extension_settings() -> dict[str, Any]:
    data = _read_json(_settings_file(), {})
    return data if isinstance(data, dict) else {}


def save_extension_settings(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("extension_settings 必须是对象")
    _atomic_write_json(_settings_file(), payload)
    return payload


# ── SillyTavern 副 API 转发兼容（POST /api/backends/chat-completions/generate）──


def proxy_st_chat_completions(
    payload: dict[str, Any],
    *,
    bridge: Any = None,
    client_factory: Any = None,
) -> dict[str, Any]:
    """兼容 ST 扩展经服务端转发调用自定义副 API（避免 404 或浏览器 CORS 拦截）。"""
    if not isinstance(payload, dict):
        raise ValueError("请求体必须是 JSON 对象")

    messages = payload.get("messages")
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages 不能为空")

    ep = theater.resolve_endpoint(bridge=bridge)
    custom_url = str(
        payload.get("custom_url")
        or payload.get("reverse_proxy")
        or payload.get("api_url")
        or ""
    ).strip()
    custom_key = str(
        payload.get("custom_api_key")
        or payload.get("api_key")
        or payload.get("proxy_password")
        or ""
    ).strip()
    base_url = custom_url or ep["base_url"]
    api_key = custom_key or ep["api_key"]
    model = str(payload.get("model") or ep["model"] or "").strip()

    if not base_url or not model:
        raise ValueError("缺少有效的副 API 地址或模型名")

    url = completions_url(base_url)
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if "opencode.ai" in base_url.lower():
        headers["x-opencode-session"] = "veyra"

    req_body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
    }
    for k in ("temperature", "top_p", "max_tokens", "presence_penalty", "frequency_penalty", "stop"):
        if k in payload and payload[k] is not None:
            req_body[k] = payload[k]

    proxy_kw = net_proxy.httpx_kwargs(url, mode=ep["proxy_mode"], proxy_url=ep["proxy_url"])
    timeout = httpx.Timeout(connect=20.0, read=120.0, write=30.0, pool=10.0)
    make_client = client_factory or (lambda: httpx.Client(timeout=timeout, **proxy_kw))
    with make_client() as client:
        resp = client.post(url, headers=headers, json=req_body)
        if resp.status_code >= 400:
            raise ValueError(f"副 API 返回错误（HTTP {resp.status_code}）：{resp.text[:300]}")
        return resp.json()
