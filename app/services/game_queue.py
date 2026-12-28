r"""多游戏日常管家：声明式目录、用户状态、通用执行器、扩展适配器桥接与日常队列。

核心原则：
1. 现有 maa / m7a 扩展作为高阶适配器保留，不丢精细参数与角色面板能力；
2. 其余脚本通过 assets/games/*.json 声明清单接入，零代码扩展；
3. 共用 services.game_lock，确保任意时刻只跑一个游戏脚本；
4. 用户本地绑定目录（linked）移除时只删配置记录，绝不删磁盘文件。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from paths import ASSETS_DIR, CONFIG_DIR, DATA_DIR, GAMES_DIR
from services import bg_tasks
from services import emulator_boot
from services import extensions as ext_assets
from services import game_lock
from services import game_reports
from services import game_tasks
from services import scheduler
from services.task_store import TaskStore

logger = logging.getLogger("game_queue")

# 队列线程正在执行某一款游戏时置位：扩展日常工具据此跳过自己的「外部运行」回写，
# 避免队列和扩展各写一条战报 / 各做一次收尾。
_QUEUE_CALL_DEPTH: ContextVar[int] = ContextVar("game_queue_internal_call_depth", default=0)


def in_queue_call() -> bool:
    """当前是否处于 game_queue 内部调用扩展工具的上下文中。"""
    try:
        return int(_QUEUE_CALL_DEPTH.get() or 0) > 0
    except Exception:  # noqa: BLE001
        return False


@contextmanager
def queue_internal_scope():
    """标记当前上下文属于队列内部执行（支持嵌套）。"""
    token = _QUEUE_CALL_DEPTH.set(int(_QUEUE_CALL_DEPTH.get() or 0) + 1)
    try:
        yield
    finally:
        _QUEUE_CALL_DEPTH.reset(token)

CATALOG_DIR: Path = ASSETS_DIR / "games"
STATE_FILE: Path = CONFIG_DIR / "games_state.json"
# 托管安装根目录：用户本地应用数据，不放工作区（见 paths.GAMES_DIR 的说明）。
MANAGED_DIR: Path = GAMES_DIR
# 旧版默认位置，只为兼容已经装在这里的目录——识别、更新、删除都还要认它。
LEGACY_MANAGED_DIR: Path = DATA_DIR / "games" / "installed"
DEFAULT_RESET_HOUR = 5


def managed_root(managed_dir: Path | str | None = None) -> Path:
    """托管安装的根目录；未指定时用默认根。"""
    return Path(managed_dir) if managed_dir else MANAGED_DIR


def managed_roots(managed_dir: Path | str | None = None) -> list[Path]:
    """所有可能装着托管程序的根目录，按优先级去重（含旧版位置）。"""
    roots: list[Path] = []
    seen: set[str] = set()
    for raw in (managed_dir, MANAGED_DIR, LEGACY_MANAGED_DIR):
        if not raw:
            continue
        try:
            resolved = Path(raw).expanduser().resolve()
        except OSError:
            continue
        key = str(resolved).lower()
        if key in seen:
            continue
        seen.add(key)
        roots.append(resolved)
    return roots

_state_lock = threading.RLock()

_FAIL_HINTS = (
    "失败",
    "未安装",
    "没装",
    "找不到",
    "不存在",
    "拒绝执行",
    "超时",
    "错误",
    "异常",
    "无法",
    "请先",
    "正在跑",
    "已停止",
    "终止",
    "缺少",
    "出错",
    "没起来",
    "没跑",
    "没完成",
    "未完成",
    "没启动",
    "没打开",
    "关掉了",
    "还没完成",
    "有一轮在跑",
    "拒绝",
    "被占用",
    "连接被拒绝",
    "跑了一半",
    "停手",
    "traceback",
    "error",
    "exception",
    "deepseek_api_key",
)

# 真实扩展成功返回的正向完成信号（核对自 maa_tools.py 与 m7a_tools.py）：
# - maa_daily 成功返回："日常跑完了，用时 ... 分钟。执行的步骤：..."
# - m7a_daily 成功返回："星铁日常跑完了，用时 ... 分钟（退出码 0）。任务：..."
_SUCCESS_HINTS = (
    "跑完了",
    "全部完成",
    "已完成",
    "执行成功",
    "退出码 0",
    "全部任务",
)


def business_date(now: datetime | None = None, reset_hour: int | None = None) -> str:
    """按每日刷新线（默认 05:00）计算业务日期 YYYY-MM-DD。"""
    hour = DEFAULT_RESET_HOUR if reset_hour is None else max(0, min(23, int(reset_hour)))
    ref = now or datetime.now()
    shifted = ref - timedelta(hours=hour)
    return shifted.strftime("%Y-%m-%d")


def load_catalog(catalog_dir: Path | None = None) -> list[dict[str, Any]]:
    """读取 assets/games/*.json 清单目录。"""
    root = Path(catalog_dir) if catalog_dir is not None else CATALOG_DIR
    if not root.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(root.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            logger.warning("游戏清单解析失败：%s", path, exc_info=True)
            continue
        if not isinstance(data, dict):
            continue
        gid = str(data.get("id") or path.stem).strip()
        name = str(data.get("name") or gid).strip()
        if not gid:
            continue
        item = dict(data)
        item["id"] = gid
        item["name"] = name
        item["aliases"] = [str(a).strip() for a in (data.get("aliases") or []) if str(a).strip()]
        item["sources"] = list(data.get("sources") or [])
        item["cli_args"] = [str(a) for a in (data.get("cli_args") or [])]
        item["cli_cwd"] = str(data.get("cli_cwd") or "").strip()
        item["setup_exe"] = str(data.get("setup_exe") or "").strip()
        item["setup_ready_check"] = str(data.get("setup_ready_check") or "").strip()
        item["setup_hint"] = str(data.get("setup_hint") or "").strip()
        item["game_processes"] = [str(p) for p in (data.get("game_processes") or [])]
        raw_emu = data.get("emulator")
        if isinstance(raw_emu, bool):
            item["emulator"] = "mumu" if raw_emu else ""
        else:
            item["emulator"] = str(raw_emu or "").strip().lower()
        item["requires_admin"] = bool(data.get("requires_admin", False))
        item["extension_adapter"] = str(data.get("extension_adapter") or "").strip()
        item["daily_tool"] = str(data.get("daily_tool") or "").strip()
        item["lock_game"] = str(data.get("lock_game") or gid).strip()
        item["encoding"] = str(data.get("encoding") or "utf-8").strip() or "utf-8"
        item["timeout_min"] = max(1, int(data.get("timeout_min") or 45))
        item["platforms"] = [str(p) for p in (data.get("platforms") or ["win32"])]
        item["detect_folders"] = [
            str(p).strip() for p in (data.get("detect_folders") or []) if str(p).strip()
        ]
        item["detect_paths"] = [
            str(p).strip() for p in (data.get("detect_paths") or []) if str(p).strip()
        ]
        items.append(item)

    def _sort_key(it: dict[str, Any]) -> tuple[int, str]:
        gid = it["id"]
        if gid == "maa":
            return (0, gid)
        if gid == "m7a":
            return (1, gid)
        if gid == "okww":
            return (2, gid)
        return (3, gid)

    items.sort(key=_sort_key)
    return items


def catalog_map(catalog_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    return {item["id"]: item for item in load_catalog(catalog_dir)}


def resolve_game_id(query: str, catalog: list[dict[str, Any]] | None = None) -> str:
    """把用户输入的游戏 ID / 名称 / 别名解析为标准 game_id。"""
    raw = str(query or "").strip().lower()
    if not raw:
        return ""
    items = catalog if catalog is not None else load_catalog()
    for item in items:
        if item["id"].lower() == raw:
            return item["id"]
    for item in items:
        candidates = [item["name"].lower(), *(a.lower() for a in item.get("aliases") or [])]
        if raw in candidates:
            return item["id"]
    for item in items:
        candidates = [item["id"].lower(), item["name"].lower(), *(a.lower() for a in item.get("aliases") or [])]
        if any(raw in cand or cand in raw for cand in candidates if cand):
            return item["id"]
    return ""


def _read_raw_state(state_file: Path | None = None) -> dict[str, Any]:
    path = Path(state_file) if state_file is not None else STATE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    reset_hour = data.get("reset_hour", DEFAULT_RESET_HOUR)
    try:
        reset_hour = max(0, min(23, int(reset_hour)))
    except (TypeError, ValueError):
        reset_hour = DEFAULT_RESET_HOUR
    games_map = data.get("games")
    if not isinstance(games_map, dict):
        games_map = {}
    auto_cleanup = data.get("auto_cleanup")
    if auto_cleanup is None:
        # 兼容旧配置 / 用户口头叫法 auto_close
        auto_cleanup = data.get("auto_close", True)
    auto_cleanup = bool(auto_cleanup)
    return {
        "reset_hour": reset_hour,
        "auto_scanned": bool(data.get("auto_scanned", False)),
        "auto_cleanup": auto_cleanup,
        "auto_close": auto_cleanup,
        "games": games_map,
    }


def _write_raw_state(state: dict[str, Any], state_file: Path | None = None) -> None:
    path = Path(state_file) if state_file is not None else STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(state)
    payload.pop("auto_close", None)  # 只落盘规范键 auto_cleanup
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _sync_extension_entries(state: dict[str, Any], catalog: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """把已存在的 maa / m7a 扩展自动纳入状态（不覆盖用户已保存的顺序与勾选）。"""
    games_map: dict[str, Any] = dict(state.get("games") or {})
    try:
        exts = {ext.name: ext for ext in ext_assets.discover() if ext.game}
    except Exception:  # noqa: BLE001
        exts = {}
    next_order = max((int(v.get("order", 0)) for v in games_map.values()), default=-1) + 1
    for gid, manifest in catalog.items():
        adapter = manifest.get("extension_adapter") or ""
        if not adapter or adapter not in exts:
            continue
        if gid in games_map:
            continue
        ext = exts[adapter]
        games_map[gid] = {
            "id": gid,
            "mode": "extension",
            "path": "",
            "version": str(ext.version or ""),
            "in_queue": bool(ext.enabled and ext_assets.install_ok(ext)),
            "order": next_order,
            "last_done_date": "",
        }
        next_order += 1
    auto_cleanup = bool(state.get("auto_cleanup", state.get("auto_close", True)))
    return {
        "reset_hour": state["reset_hour"],
        "auto_scanned": bool(state.get("auto_scanned", False)),
        "auto_cleanup": auto_cleanup,
        "auto_close": auto_cleanup,
        "games": games_map,
    }


def load_state(*, state_file: Path | None = None, catalog_dir: Path | None = None) -> dict[str, Any]:
    with _state_lock:
        raw = _read_raw_state(state_file)
        cat = catalog_map(catalog_dir)
        return _sync_extension_entries(raw, cat)


def _detect_game_in_dir(target: Path, catalog: list[dict[str, Any]]) -> str | None:
    """根据目录内可执行文件与目录名自动识别对应的内置游戏 ID。"""
    import fnmatch

    best_id: str | None = None
    best_score = 0
    folder_low = target.name.lower()
    for m in catalog:
        score = 0
        cli = str(m.get("cli_exe") or "").strip()
        gui = str(m.get("gui_exe") or "").strip()
        if cli and (target / cli).is_file():
            score += 3
        if gui and gui != cli and (target / gui).is_file():
            score += 2
        for pat in m.get("detect_folders") or []:
            leaf = str(pat).replace("\\", "/").rsplit("/", 1)[-1].lower()
            if leaf and fnmatch.fnmatch(folder_low, leaf):
                score += 1
                break
        if score > best_score:
            best_score = score
            best_id = str(m["id"])
    return best_id if best_score >= 2 else None


def add_game(
    game_id: str,
    *,
    mode: str = "link",
    path: str = "",
    in_queue: bool = True,
    version: str = "",
    managed_dir: Path | str | None = None,
    state_file: Path | None = None,
    catalog_dir: Path | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    """添加游戏到管家（支持 link 绑定本地目录，或 managed 托管目录）。"""
    cat = catalog_map(catalog_dir)
    norm_mode = str(mode or "link").strip().lower()
    if norm_mode not in ("link", "managed", "extension"):
        return False, f"不支持的安装模式：{mode}", None

    resolved_path = ""
    if norm_mode == "link":
        raw_path = str(path or "").strip()
        if not raw_path:
            return False, "请填写本地脚本目录路径。", None
        target = Path(raw_path).expanduser()
        if not target.is_dir():
            return False, f"目录不存在：{target}", None
        resolved_path = str(target.resolve())
        gid = resolve_game_id(game_id, list(cat.values())) if str(game_id or "").strip() else ""
        if not gid:
            detected = _detect_game_in_dir(target.resolve(), list(cat.values()))
            if not detected:
                return (
                    False,
                    "未在该目录内识别出内置游戏脚本，请检查目录路径，或改用「自定义本地脚本」手动填写入口。",
                    None,
                )
            gid = detected
    else:
        gid = resolve_game_id(game_id, list(cat.values()))

    if not gid or gid not in cat:
        return False, f"清单里没有这个游戏：{game_id}", None
    manifest = cat[gid]
    if norm_mode == "managed":
        target = managed_root(managed_dir) / gid
        resolved_path = str(target)

    with _state_lock:
        state = _sync_extension_entries(_read_raw_state(state_file), cat)
        games_map = state["games"]
        existing = games_map.get(gid)
        order = (
            int(existing.get("order", 0))
            if isinstance(existing, dict)
            else max((int(v.get("order", 0)) for v in games_map.values()), default=-1) + 1
        )
        entry = {
            "id": gid,
            "mode": norm_mode,
            "path": resolved_path,
            "version": str(version or (existing or {}).get("version") or ""),
            "in_queue": bool(in_queue),
            "order": order,
            "last_done_date": str((existing or {}).get("last_done_date") or ""),
        }
        games_map[gid] = entry
        _write_raw_state(state, state_file)
    return True, f"已添加 {manifest['name']}。", entry


def _manifest_for_entry(
    gid: str, entry: dict[str, Any], cat: dict[str, dict[str, Any]]
) -> dict[str, Any] | None:
    if gid in cat:
        return cat[gid]
    if str(entry.get("mode") or "") != "custom":
        return None
    name = str(entry.get("name") or gid).strip() or gid
    raw_args = entry.get("cli_args") or []
    cli_args = [str(a) for a in raw_args] if isinstance(raw_args, list) else []
    return {
        "id": gid,
        "name": name,
        "aliases": [gid, name],
        "icon": "",
        "homepage": str(entry.get("homepage") or ""),
        "sources": [],
        "gui_exe": str(entry.get("gui_exe") or "").strip(),
        "cli_exe": str(entry.get("cli_exe") or "").strip(),
        "cli_cwd": str(entry.get("cli_cwd") or "").strip(),
        "cli_args": cli_args,
        "game_processes": [],
        "emulator": str(entry.get("emulator") or "").strip().lower(),
        "requires_admin": bool(entry.get("requires_admin", False)),
        "extension_adapter": "",
        "daily_tool": "",
        "lock_game": gid,
        "encoding": str(entry.get("encoding") or "utf-8").strip() or "utf-8",
        "timeout_min": max(1, int(entry.get("timeout_min") or 45)),
        "platforms": ["win32"],
    }


def _all_manifests(
    state: dict[str, Any], cat: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = dict(cat)
    for gid, entry in (state.get("games") or {}).items():
        if gid not in merged:
            mf = _manifest_for_entry(gid, entry, cat)
            if mf is not None:
                merged[gid] = mf
    return list(merged.values())


def add_custom_game(
    name: str,
    *,
    path: str,
    cli_exe: str,
    cli_args: list[str] | str = "",
    gui_exe: str = "",
    requires_admin: bool = False,
    in_queue: bool = True,
    game_id: str = "",
    state_file: Path | None = None,
    catalog_dir: Path | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    """添加用户自定义的本地游戏脚本，无需修改内置清单。"""
    clean_name = str(name or "").strip()
    if not clean_name:
        return False, "请填写自定义游戏名称。", None
    raw_path = str(path or "").strip()
    if not raw_path:
        return False, "请填写本地脚本目录路径。", None
    folder = Path(raw_path).expanduser()
    if not folder.is_dir():
        return False, f"目录不存在：{folder}", None
    clean_cli = str(cli_exe or "").strip()
    if not clean_cli:
        return False, "请填写命令行入口文件名（如 run.cmd 或 script.exe）。", None
    if not (folder / clean_cli).is_file():
        return False, f"目录里找不到可执行文件：{folder / clean_cli}", None

    if isinstance(cli_args, str):
        parsed_args = shlex.split(cli_args, posix=False) if cli_args.strip() else []
    elif isinstance(cli_args, list):
        parsed_args = [str(a) for a in cli_args if str(a).strip()]
    else:
        parsed_args = []

    clean_gui = str(gui_exe or "").strip()
    cat = catalog_map(catalog_dir)

    with _state_lock:
        state = _sync_extension_entries(_read_raw_state(state_file), cat)
        games_map = state["games"]
        raw_id = str(game_id or "").strip()
        if raw_id:
            slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw_id).strip("-").lower()
            gid = slug if slug.startswith("custom-") else f"custom-{slug or 'game'}"
        else:
            ascii_slug = re.sub(r"[^a-zA-Z0-9]+", "-", clean_name).strip("-").lower()[:24]
            base_id = f"custom-{ascii_slug}" if ascii_slug else "custom-game"
            gid = base_id
            idx = 2
            while gid in games_map or gid in cat:
                gid = f"{base_id}-{idx}"
                idx += 1

        existing = games_map.get(gid)
        order = (
            int(existing.get("order", 0))
            if isinstance(existing, dict)
            else max((int(v.get("order", 0)) for v in games_map.values()), default=-1) + 1
        )
        entry = {
            "id": gid,
            "mode": "custom",
            "name": clean_name,
            "path": str(folder.resolve()),
            "cli_exe": clean_cli,
            "cli_args": parsed_args,
            "gui_exe": clean_gui,
            "requires_admin": bool(requires_admin),
            "version": "",
            "in_queue": bool(in_queue),
            "order": order,
            "last_done_date": str((existing or {}).get("last_done_date") or ""),
        }
        games_map[gid] = entry
        _write_raw_state(state, state_file)
    return True, f"已添加自定义脚本 {clean_name}。", entry


def _default_scan_roots() -> list[Path]:
    """返回本机常见扫描根目录：固定磁盘 + 桌面/下载/LocalAppData/ProgramFiles。"""
    roots: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        key = str(p).lower()
        if key not in seen and p.is_dir():
            seen.add(key)
            roots.append(p)

    if os.name == "nt":
        try:
            for drive in ext_assets._fixed_drives():
                _add(drive)
        except Exception:  # noqa: BLE001
            for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
                p = Path(f"{letter}:\\")
                if p.is_dir():
                    _add(p)
        home = Path.home()
        for sub in ("Desktop", "Downloads", "Documents"):
            _add(home / sub)
        for env_key in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
            val = os.environ.get(env_key, "").strip()
            if val:
                _add(Path(val))
    else:
        home = Path.home()
        _add(home)
        for sub in ("Games", "Downloads", "Desktop"):
            _add(home / sub)
    return roots


def _manifest_exe_matches(folder: Path, manifest: dict[str, Any]) -> bool:
    if not folder.is_dir():
        return False
    checks = [
        str(manifest.get("cli_exe") or "").strip(),
        str(manifest.get("gui_exe") or "").strip(),
    ]
    checks = [c for c in checks if c]
    if not checks:
        return False
    for exe in checks:
        try:
            if (folder / exe).is_file():
                return True
        except OSError:
            continue
    return False


def _detect_game_dir(
    manifest: dict[str, Any],
    *,
    search_roots: list[Path],
    managed_dir: Path | None = None,
) -> Path | None:
    gid = manifest["id"]
    # 1. 先看托管目录（默认根 + 旧版根）与 manifest 明确声明的固定路径
    direct_candidates: list[Path] = [root / gid for root in managed_roots(managed_dir)]
    for raw in manifest.get("detect_paths") or []:
        expanded = os.path.expandvars(os.path.expanduser(str(raw)))
        if "%" not in expanded:
            direct_candidates.append(Path(expanded))
    for folder in direct_candidates:
        if _manifest_exe_matches(folder, manifest):
            return folder.resolve()

    # 2. 再按 detect_folders 在常见根目录浅层匹配
    patterns = list(manifest.get("detect_folders") or [])
    if not patterns:
        patterns = [f"{gid}*", f"*/{gid}*"]
    for root in search_roots:
        for pat in patterns:
            try:
                matches = root.glob(pat)
            except (OSError, ValueError):
                continue
            for match in matches:
                try:
                    if _manifest_exe_matches(match, manifest):
                        return match.resolve()
                except OSError:
                    continue
    return None


def scan_local_games(
    *,
    auto_bind: bool = True,
    search_roots: list[Path] | None = None,
    state_file: Path | None = None,
    catalog_dir: Path | None = None,
    managed_dir: Path | None = None,
) -> dict[str, Any]:
    """扫描本机已安装的内置游戏脚本，发现后自动以本地绑定模式加入队列（永不删用户文件）。"""
    cat = load_catalog(catalog_dir)
    roots = list(search_roots) if search_roots is not None else _default_scan_roots()
    state = load_state(state_file=state_file, catalog_dir=catalog_dir)
    existing_ids = set((state.get("games") or {}).keys())

    found: list[dict[str, Any]] = []
    added: list[dict[str, Any]] = []

    for manifest in cat:
        gid = manifest["id"]
        if manifest.get("extension_adapter"):
            continue
        if gid in existing_ids:
            continue
        hit = _detect_game_dir(manifest, search_roots=roots, managed_dir=managed_dir)
        if hit is None:
            continue
        item = {"id": gid, "name": manifest["name"], "path": str(hit)}
        found.append(item)
        if auto_bind:
            ok, _, _ = add_game(
                gid,
                mode="link",
                path=str(hit),
                in_queue=True,
                state_file=state_file,
                catalog_dir=catalog_dir,
            )
            if ok:
                added.append(item)

    with _state_lock:
        raw = _sync_extension_entries(_read_raw_state(state_file), catalog_map(catalog_dir))
        raw["auto_scanned"] = True
        _write_raw_state(raw, state_file)

    return {"found": found, "added": added}


def remove_game(
    game_id: str,
    *,
    delete_files: bool = False,
    state_file: Path | None = None,
    catalog_dir: Path | None = None,
    managed_dir: Path | None = None,
) -> tuple[bool, str]:
    """移除游戏记录；仅托管模式且显式勾选 delete_files 时清理托管目录，本地绑定永不删文件。"""
    cat = catalog_map(catalog_dir)
    gid = resolve_game_id(game_id, list(cat.values())) or str(game_id or "").strip()
    with _state_lock:
        state = _read_raw_state(state_file)
        games_map = state["games"]
        entry = games_map.get(gid)
        if not entry:
            return False, f"未在管家中找到游戏：{game_id}"
        mode = str(entry.get("mode") or "link")
        if mode == "extension":
            return False, "该游戏由内置扩展托管，请在「扩展」页停用，不能直接删除记录。"
        stored_path = str(entry.get("path") or "")
        games_map.pop(gid, None)
        _write_raw_state(state, state_file)

    deleted_dir = False
    if delete_files and mode == "managed" and stored_path:
        target = Path(stored_path).resolve()
        allowed = [root for root in managed_roots(managed_dir) if target != root]
        in_known_root = any(root in target.parents for root in allowed)
        is_custom_game_subdir = target != target.parent and target.name.lower() == gid.lower()
        if (in_known_root or is_custom_game_subdir) and target.is_dir():
            try:
                shutil.rmtree(target)
                deleted_dir = True
            except OSError:
                logger.warning("删除托管游戏目录失败：%s", target, exc_info=True)

    if deleted_dir:
        return True, f"已移除 {gid} 并清理托管目录。"
    return True, f"已移除 {gid}（未删除本地文件）。"


def save_queue_order(
    items: list[dict[str, Any]],
    *,
    reset_hour: int | None = None,
    auto_cleanup: bool | None = None,
    auto_close: bool | None = None,
    state_file: Path | None = None,
    catalog_dir: Path | None = None,
) -> tuple[bool, str]:
    """保存拖拽后的队列顺序、勾选状态、每日刷新时间与跑完自动收尾开关。"""
    cat = catalog_map(catalog_dir)
    with _state_lock:
        state = _sync_extension_entries(_read_raw_state(state_file), cat)
        if reset_hour is not None:
            try:
                state["reset_hour"] = max(0, min(23, int(reset_hour)))
            except (TypeError, ValueError):
                return False, "每日刷新小时必须是 0 到 23 的整数。"
        if auto_cleanup is None and auto_close is not None:
            auto_cleanup = auto_close
        if auto_cleanup is not None:
            state["auto_cleanup"] = bool(auto_cleanup)
        games_map = state["games"]
        for idx, raw in enumerate(items or []):
            if not isinstance(raw, dict):
                continue
            gid = str(raw.get("id") or "").strip()
            if gid not in games_map:
                continue
            games_map[gid]["order"] = idx
            if "in_queue" in raw:
                games_map[gid]["in_queue"] = bool(raw.get("in_queue"))
        _write_raw_state(state, state_file)
    return True, "队列设置已保存。"


def mark_done_today(
    game_id: str,
    *,
    now: datetime | None = None,
    state_file: Path | None = None,
    catalog_dir: Path | None = None,
) -> str:
    """记录某款游戏在当前业务日期已完成。"""
    cat = catalog_map(catalog_dir)
    with _state_lock:
        state = _sync_extension_entries(_read_raw_state(state_file), cat)
        day = business_date(now=now, reset_hour=state["reset_hour"])
        entry = state["games"].get(game_id)
        if entry is not None:
            entry["last_done_date"] = day
            _write_raw_state(state, state_file)
        return day


def _resolve_managed_game_id(
    query: str, state: dict[str, Any], cat: dict[str, dict[str, Any]]
) -> str:
    """把扩展里的锁名（arknights/starrail/...）或别名统一成管家里的 game_id。"""
    raw = str(query or "").strip()
    if not raw:
        return ""
    low = raw.lower()
    for item in cat.values():
        names = {
            str(item.get("id") or "").lower(),
            str(item.get("lock_game") or "").lower(),
            str(item.get("name") or "").lower(),
            *(str(alias).lower() for alias in item.get("aliases") or []),
        }
        if low in names:
            return str(item["id"])
    for gid, entry in (state.get("games") or {}).items():
        if str(gid).lower() == low:
            return str(gid)
        if isinstance(entry, dict) and str(entry.get("name") or "").lower() == low:
            return str(gid)
    return resolve_game_id(raw, list(cat.values())) or raw


def _time_text(value: Any, fallback: datetime) -> str:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    text = str(value or "").strip()
    return text or fallback.strftime("%Y-%m-%d %H:%M:%S")


def _time_datetime(value: Any, fallback: datetime) -> datetime:
    if isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    if not text:
        return fallback
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[:26], fmt)
        except ValueError:
            continue
    return fallback


def _queue_is_running() -> bool:
    try:
        check = getattr(QUEUE, "is_running", None)
        if callable(check):
            return bool(check())
    except Exception:  # noqa: BLE001
        pass
    try:
        status = QUEUE.status()
        if isinstance(status, dict) and status.get("running"):
            return True
    except Exception:  # noqa: BLE001
        pass
    return bool(getattr(QUEUE, "_running", False))


def _external_cleanup_fn() -> Callable[..., list[str]]:
    fn = getattr(QUEUE, "_cleanup_fn", None)
    if fn is None or fn is _DEFAULT_CLEANUP_FN:
        return _cleanup_after_game
    return fn


def record_external_run(
    game_id: str,
    *,
    ok: bool,
    summary: str,
    started_at: Any = None,
    finished_at: Any = None,
    duration_s: float = 0.0,
    exit_code: int = 0,
    tail_logs: Any = None,
    error: str = "",
    run_cleanup: bool = True,
) -> dict[str, Any]:
    """对话里直接触发扩展日常工具后的统一收口（写战报 / 标完成 / 自动收尾）。

    只在非 game_queue 内部调用时生效：队列自己已经完整写过战报、标过完成并做过
    收尾，若扩展在队列内部再调一次会重复写两条战报。
    """
    if in_queue_call():
        logger.debug("队列内部调用扩展日常，跳过外部运行回写：%s", game_id)
        return {}
    raw_id = str(game_id or "").strip()
    if not raw_id:
        return {}
    cat = catalog_map()
    state = load_state()
    gid = _resolve_managed_game_id(raw_id, state, cat)
    entry = (state.get("games") or {}).get(gid) or {}
    manifest = _manifest_for_entry(gid, entry, cat)
    name = str((manifest or {}).get("name") or entry.get("name") or gid)

    now = datetime.now()
    finished_dt = _time_datetime(finished_at, now)
    started_dt = _time_datetime(started_at, finished_dt)
    try:
        duration = float(duration_s or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0.0 and started_at is not None and finished_at is not None:
        duration = max(0.0, (finished_dt - started_dt).total_seconds())
    bdate = business_date(now=finished_dt, reset_hour=state.get("reset_hour"))

    report_path: Path | None = None
    try:
        report_path = game_reports.save_report(
            {
                "game_id": gid,
                "name": name,
                "business_date": bdate,
                "started_at": _time_text(started_dt, finished_dt),
                "finished_at": _time_text(finished_dt, finished_dt),
                "duration_s": duration,
                "ok": bool(ok),
                "exit_code": exit_code,
                "summary": summary,
                "tail_logs": tail_logs or [],
                "error": error,
            },
            now=finished_dt,
        )
    except Exception:  # noqa: BLE001 - 战报写失败不能影响对话结果
        logger.warning("记录外部游戏运行战报失败（%s）", gid, exc_info=True)

    if ok:
        try:
            mark_done_today(gid, now=finished_dt)
        except Exception:  # noqa: BLE001
            logger.warning("标记外部游戏运行完成失败（%s）", gid, exc_info=True)

    cleaned: list[str] = []
    auto_close = bool(state.get("auto_cleanup", state.get("auto_close", True)))
    if run_cleanup and auto_close and not _queue_is_running() and manifest is not None:
        try:
            emu, _adb = _effective_emulator(manifest, entry)
            cleaned = list(
                _external_cleanup_fn()(
                    manifest, entry, shutdown_emulator=bool(emu)
                )
                or []
            )
            if cleaned:
                logger.info(
                    "外部运行结束自动收尾（%s），已关闭：%s",
                    gid,
                    "、".join(cleaned),
                )
        except Exception:  # noqa: BLE001 - 收尾失败绝不能影响战报与返回
            logger.debug("外部运行自动收尾异常（%s）", gid, exc_info=True)

    return {
        "game_id": gid,
        "report": str(report_path) if report_path is not None else "",
        "marked_done": bool(ok),
        "cleaned": cleaned,
    }


def _is_entry_installed(manifest: dict[str, Any], entry: dict[str, Any], ext_map: dict[str, Any]) -> bool:
    adapter = manifest.get("extension_adapter") or ""
    if adapter and entry.get("mode") == "extension":
        ext = ext_map.get(adapter)
        return bool(ext and ext_assets.install_ok(ext))
    raw_path = str(entry.get("path") or "").strip()
    if not raw_path:
        return False
    folder = Path(raw_path)
    if not folder.is_dir():
        return False
    cli_exe = str(manifest.get("cli_exe") or "").strip()
    gui_exe = str(manifest.get("gui_exe") or "").strip()
    if cli_exe and (folder / cli_exe).is_file():
        return True
    if gui_exe and (folder / gui_exe).is_file():
        return True
    return False


def needs_setup(manifest: dict[str, Any], install_dir: Path | str | None) -> bool:
    """检查已安装的游戏脚本是否仍需执行首次环境初始化（例如一条龙的 .venv）。"""
    check = str(manifest.get("setup_ready_check") or "").strip()
    if not check or not install_dir:
        return False
    root = Path(install_dir)
    if not root.is_dir():
        return False
    return not (root / check).exists()


def launch_setup(
    game_id: str,
    *,
    state_file: Path | None = None,
    catalog_dir: Path | None = None,
) -> tuple[bool, str]:
    """启动游戏脚本自带的首次环境初始化安装器，并注入独立 TEMP/TMP 目录。"""
    cat = catalog_map(catalog_dir)
    state = load_state(state_file=state_file, catalog_dir=catalog_dir)
    gid = resolve_game_id(game_id, _all_manifests(state, cat))
    entry = state["games"].get(gid) or {}
    manifest = _manifest_for_entry(gid, entry, cat)
    if not gid or manifest is None:
        return False, f"未找到游戏：{game_id}"
    setup_exe = str(manifest.get("setup_exe") or "").strip()
    if not setup_exe:
        return False, f"{manifest['name']} 未声明独立的初始化安装器。"
    folder_str = str(entry.get("path") or "").strip()
    if not folder_str:
        return False, f"尚未配置 {manifest['name']} 的本地目录。"
    exe_path = Path(folder_str) / setup_exe
    if not exe_path.is_file():
        return False, f"找不到初始化安装器：{exe_path}"
    def _launch_setup_elevated() -> tuple[bool, str]:
        import ctypes

        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", str(exe_path), None, str(exe_path.parent), 1
        )
        if rc <= 32:
            return False, f"启动初始化安装器失败或已取消提权（返回码 {rc}）。"
        return True, f"已启动 {manifest['name']} 初始化安装器，请按向导完成环境部署。"

    try:
        if os.name == "nt" and manifest.get("requires_admin"):
            return _launch_setup_elevated()
        subprocess.Popen(
            [str(exe_path)],
            cwd=str(exe_path.parent),
            env=_prepare_child_env(Path(folder_str), exe_path),
        )
    except OSError as exc:
        if os.name == "nt" and getattr(exc, "winerror", None) == 740:
            return _launch_setup_elevated()
        return False, f"启动初始化安装器失败：{exc}"
    return True, f"已启动 {manifest['name']} 初始化安装器，请按向导完成环境部署。"


def launch_gui(
    game_id: str,
    *,
    state_file: Path | None = None,
    catalog_dir: Path | None = None,
) -> tuple[bool, str]:
    """启动游戏脚本的图形界面（用于首次配置）。"""
    cat = catalog_map(catalog_dir)
    state = load_state(state_file=state_file, catalog_dir=catalog_dir)
    gid = resolve_game_id(game_id, _all_manifests(state, cat))
    entry = state["games"].get(gid) or {}
    manifest = _manifest_for_entry(gid, entry, cat)
    if not gid or manifest is None:
        return False, f"未找到游戏：{game_id}"
    gui_exe = str(manifest.get("gui_exe") or "").strip()
    if not gui_exe:
        return False, f"{manifest['name']} 未声明图形界面程序。"

    folder_str = str(entry.get("path") or "").strip()
    if not folder_str and manifest.get("extension_adapter"):
        ext = next((e for e in ext_assets.discover() if e.name == manifest["extension_adapter"]), None)
        if ext:
            for key in ("maa_dir", "m7a_dir", "okww_dir"):
                val = str(ext.config.get(key) or "").strip()
                if val:
                    folder_str = val
                    break
    if not folder_str:
        return False, f"尚未配置 {manifest['name']} 的本地目录。"
    exe_path = Path(folder_str) / gui_exe
    if not exe_path.is_file():
        return False, f"找不到程序：{exe_path}"

    try:
        if os.name == "nt" and manifest.get("requires_admin"):
            import ctypes

            rc = ctypes.windll.shell32.ShellExecuteW(
                None, "runas", str(exe_path), "", str(exe_path.parent), 1
            )
            if rc <= 32:
                return False, f"启动失败或已取消提权（返回码 {rc}）。"
        else:
            subprocess.Popen(
                [str(exe_path)],
                cwd=str(exe_path.parent),
                env=_prepare_child_env(Path(folder_str), exe_path),
            )
    except OSError as exc:
        return False, f"启动失败：{exc}"
    return True, f"已启动 {manifest['name']} 图形界面。"


_SHOT_EXTS = {".png", ".jpg", ".jpeg"}
_MAX_SHOT_BYTES = 8 * 1024 * 1024


def _latest_run_screenshot(
    install_dir: Path, cli_cwd: str, started_epoch: float
) -> bytes | None:
    """优先取本轮运行期间脚本写入 screenshots/debug 目录的最新截图。"""
    dirs: list[Path] = []
    if cli_cwd:
        dirs.append(install_dir / cli_cwd / "screenshots")
    dirs.append(install_dir / "screenshots")
    dirs.append(install_dir / "debug")

    best_path: Path | None = None
    best_mtime = started_epoch - 2.0
    seen: set[str] = set()
    for folder in dirs:
        key = str(folder).lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            if not folder.is_dir():
                continue
            for cand in folder.iterdir():
                if not cand.is_file() or cand.suffix.lower() not in _SHOT_EXTS:
                    continue
                st = cand.stat()
                if st.st_size <= 0 or st.st_size > _MAX_SHOT_BYTES:
                    continue
                if st.st_mtime >= best_mtime:
                    best_mtime = st.st_mtime
                    best_path = cand
        except OSError:
            continue
    if best_path is None:
        return None
    try:
        return best_path.read_bytes()
    except OSError:
        return None


def _capture_window_screenshot(pids: set[int] | list[int]) -> bytes | None:
    """按游戏进程 PID 集合截取主窗口画面（优先 PrintWindow，黑屏时裁剪窗口区）。"""
    if os.name != "nt" or not pids:
        return None
    try:
        from services import cua_win32

        shot = cua_win32.CuaEngine().screenshot_process_window(
            pids, max_width=1280, max_height=720
        )
        if not shot or shot.get("dark"):
            return None
        png = shot.get("png")
        return png if isinstance(png, (bytes, bytearray)) and png else None
    except Exception:  # noqa: BLE001 - 截图失败绝不影响战报
        logger.debug("捕获游戏进程窗口截图失败", exc_info=True)
        return None


def _matching_game_pids(manifest: dict[str, Any]) -> list[int]:
    """根据清单声明的 game_processes 查找当前运行中的游戏进程 PID。"""
    names = {
        Path(str(p)).name.lower()
        for p in (manifest.get("game_processes") or [])
        if str(p).strip()
    }
    if not names:
        return []
    try:
        procs = _list_running_processes()
    except Exception:  # noqa: BLE001
        return []
    return [pid for pid, exe_name, _ in procs if pid > 0 and exe_name.lower() in names]


def _capture_live_screenshot() -> bytes | None:
    """回退截取当前桌面画面（不带 CUA 红圈），失败时返回 None。"""
    if os.name != "nt":
        return None
    try:
        from services import cua_win32

        shot = cua_win32.CuaEngine().screenshot(
            max_width=1280, max_height=720, show_cursor=False
        )
        if shot.get("dark"):
            return None
        png = shot.get("png")
        return png if isinstance(png, (bytes, bytearray)) and png else None
    except Exception:  # noqa: BLE001 - 截图失败绝不影响战报
        logger.debug("捕获游戏完成桌面截图失败", exc_info=True)
        return None


def _collect_game_screenshot(
    manifest: dict[str, Any], entry: dict[str, Any], started_epoch: float
) -> bytes | None:
    """三级策略收集游戏跑完时的截图：
    1. 模拟器游戏：优先通过 adb screencap 抓取纯净模拟器画面；
    2. PC 端游戏：按 game_processes 查找游戏主窗口，用 PrintWindow 抓取游戏窗口；
    3. 兜底：若游戏进程已退，尝试读取脚本目录最新截图，最后回退整屏桌面截图。
    """
    gid = str(manifest.get("id") or "")
    emu, adb_path = _effective_emulator(manifest, entry)
    if emu:
        address = ""
        if str(manifest.get("extension_adapter") or "").strip() == "maa":
            try:
                ext = next((e for e in ext_assets.discover() if e.name == "maa"), None)
                if ext is not None:
                    address = str(ext.config.get("address") or "").strip()
            except Exception:  # noqa: BLE001
                pass
        adb_png = emulator_boot.capture_adb_screenshot(
            gid, adb_path=adb_path, address=address, emulator=emu
        )
        if adb_png:
            return adb_png

    game_pids = _matching_game_pids(manifest)
    if game_pids:
        win_png = _capture_window_screenshot(game_pids)
        if win_png:
            return win_png

    raw_path = str(entry.get("path") or "").strip()
    if raw_path:
        folder = Path(raw_path)
        if folder.is_dir():
            data = _latest_run_screenshot(
                folder, str(manifest.get("cli_cwd") or "").strip(), started_epoch
            )
            if data:
                return data
    return _capture_live_screenshot()


def _pick_meaningful_line(tail: list[str], *, ok: bool) -> str:
    """从子进程尾部日志里提炼最有信息量的一行，避开空行和分隔线。"""
    cleaned = [
        " ".join(str(line or "").split())
        for line in (tail or [])
        if str(line or "").strip() and not re.fullmatch(r"[-=*_~.#\s]{3,}", str(line or "").strip())
    ]
    if not cleaned:
        return "运行完成" if ok else ""
    if not ok:
        err_tokens = (
            "error",
            "exception",
            "failed",
            "not found",
            "denied",
            "timeout",
            "失败",
            "错误",
            "异常",
            "超时",
            "找不到",
            "无法",
            "拒绝",
        )
        for line in reversed(cleaned):
            low = line.lower()
            if any(tok in low for tok in err_tokens):
                return line[:160]
        return " / ".join(cleaned[-2:])[:160]
    return cleaned[-1][:120]


def _format_duration(seconds: float) -> str:
    sec = max(0.0, float(seconds or 0.0))
    if sec >= 60.0:
        return f"{sec / 60.0:.1f} 分钟"
    return f"{sec:.1f} 秒"


@dataclass
class RunResult:
    ok: bool
    exit_code: int | None
    summary: str
    tail_logs: list[str]
    error: str = ""


def _infer_adapter_ok(text: str) -> bool:
    clean = str(text or "").strip()
    if not clean:
        return False
    lowered = clean.lower()
    if any(hint in lowered for hint in _FAIL_HINTS):
        return False
    return any(hint in clean for hint in _SUCCESS_HINTS)


def _should_use_extension_adapter(manifest: dict[str, Any], entry: dict[str, Any]) -> bool:
    """判断该游戏是否应走内置扩展适配器（扩展已启用时，即使关联了本地目录也优先走无头扩展）。"""
    adapter = str(manifest.get("extension_adapter") or "").strip()
    if not adapter:
        return False
    if entry.get("mode") == "extension":
        return True
    try:
        return any(ext.name == adapter and ext.game and ext.enabled for ext in ext_assets.discover())
    except Exception:  # noqa: BLE001
        return False


def _run_extension_adapter(manifest: dict[str, Any]) -> RunResult:
    """委托现有 maa / m7a 扩展工具执行，内部自行管理 game_lock。"""
    adapter = str(manifest.get("extension_adapter") or "").strip()
    tool_name = str(manifest.get("daily_tool") or f"{adapter}_daily").strip()
    runtimes = ext_assets.load_runtimes()
    target_tool = None
    for rt in runtimes:
        if rt.name != adapter:
            continue
        for tool in rt.tools:
            if tool.name == tool_name:
                target_tool = tool
                break
    if target_tool is None:
        return RunResult(
            ok=False,
            exit_code=-1,
            summary=f"扩展 {adapter} 未启用或缺少工具 {tool_name}",
            tail_logs=[],
            error=f"extension_unavailable:{adapter}",
        )

    try:
        with queue_internal_scope():
            raw = asyncio.run(target_tool.call({}))
    except Exception as exc:  # noqa: BLE001
        return RunResult(
            ok=False,
            exit_code=-1,
            summary=f"调用 {tool_name} 异常：{exc}",
            tail_logs=[],
            error=str(exc),
        )

    text = str(raw[0] if isinstance(raw, tuple) and raw else raw or "").strip()
    ok = _infer_adapter_ok(text)
    lines = text.splitlines()[-game_reports.MAX_TAIL_LINES :]
    return RunResult(
        ok=ok,
        exit_code=0 if ok else 1,
        summary=text[:240] if text else ("执行完成" if ok else "执行失败"),
        tail_logs=lines,
        error="" if ok else (text[:240] or "扩展返回失败"),
    )


def _prepare_child_env(install_dir: Path, exe_path: Path) -> dict[str, str]:
    """为游戏子进程准备独立 TEMP/TMP 目录，避免 PyInstaller 等程序受系统 Temp 拦截或权限异常影响。"""
    proc_env = os.environ.copy()
    tmp_dir = install_dir / ".veyra_tmp"
    try:
        tmp_dir.mkdir(parents=True, exist_ok=True)
        if tmp_dir.is_dir():
            tmp_str = str(tmp_dir)
            proc_env["TEMP"] = tmp_str
            proc_env["TMP"] = tmp_str
    except OSError:
        pass
    if exe_path.name.lower() in ("python.exe", "pythonw.exe"):
        for var in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "PYTHONUSERBASE", "PYTHONSTARTUP"):
            proc_env.pop(var, None)
        proc_env["PYTHONNOUSERSITE"] = "1"
        proc_env["PYTHONIOENCODING"] = "utf-8"
        proc_env["PYTHONUNBUFFERED"] = "1"
    return proc_env


def _diagnose_failure(
    tail: list[str],
    code: int,
    manifest: dict[str, Any],
    install_dir: Path,
) -> str | None:
    """将常见晦涩错误翻译成面向首次用户的可执行排查提示。"""
    blob = "\n".join(tail)
    low = blob.lower()
    if "could not create temporary directory" in low:
        return (
            f"启动器创建临时目录失败（常见于 Windows 安全中心拦截加壳程序）："
            f"请将 {install_dir} 加入安全中心排除项后重试。"
        )
    if "获取 uv 路径失败" in low or "请运行安装程序" in blob or ("uv" in low and "安装程序" in blob):
        setup_name = str(manifest.get("setup_exe") or "").strip()
        btn = f"「初始化环境」（{setup_name}）" if setup_name else "「初始化环境」"
        return f"脚本运行环境尚未初始化：请先点击游戏卡片上的{btn}完成环境部署，再跑日常。"
    return None


_GENERIC_SHELL_EXES = frozenset(
    {
        "python.exe",
        "pythonw.exe",
        "cmd.exe",
        "powershell.exe",
        "pwsh.exe",
        "conhost.exe",
        "wscript.exe",
        "cscript.exe",
    }
)


def _list_running_processes() -> list[tuple[int, str, str]]:
    """返回当前运行的进程列表 [(pid, exe_name, full_path)]（仅 Windows 枚举）。"""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    TH32CS_SNAPPROCESS = 0x00000002
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.OpenProcess.restype = wintypes.HANDLE

    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return []

    results: list[tuple[int, str, str]] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            return []
        while True:
            pid = int(entry.th32ProcessID)
            name = str(entry.szExeFile or "")
            full_path = ""
            if pid > 0:
                hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                if hproc:
                    try:
                        buf = ctypes.create_unicode_buffer(1024)
                        size = wintypes.DWORD(1024)
                        if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
                            full_path = buf.value
                    finally:
                        kernel32.CloseHandle(hproc)
            results.append((pid, name, full_path))
            if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snap)
    return results


def _select_cleanup_pids(
    manifest: dict[str, Any],
    entry: dict[str, Any],
    processes: list[tuple[int, str, str]],
    *,
    protected_pids: set[int] | None = None,
) -> list[tuple[int, str]]:
    """精准筛选需要收尾关闭的脚本窗口进程与游戏进程，绝不误杀 Veyra 自身或外部通用解释器。"""
    protected = set(protected_pids or ())
    protected.add(os.getpid())
    try:
        ppid = os.getppid()
        if ppid > 0:
            protected.add(ppid)
    except Exception:  # noqa: BLE001
        pass

    raw_path = str(entry.get("path") or "").strip()
    install_prefix = ""
    if raw_path:
        norm = raw_path.replace("/", "\\").rstrip("\\").lower()
        if norm:
            install_prefix = norm + "\\"

    game_names = {
        Path(str(p)).name.lower()
        for p in (manifest.get("game_processes") or [])
        if str(p).strip()
    }
    script_names_any: set[str] = set()
    script_names_dir_only: set[str] = set()
    for key in ("gui_exe", "cli_exe"):
        raw = str(manifest.get(key) or "").strip()
        if not raw:
            continue
        leaf = Path(raw.replace("\\", "/")).name.lower()
        if not leaf:
            continue
        if leaf in _GENERIC_SHELL_EXES:
            script_names_dir_only.add(leaf)
        else:
            script_names_any.add(leaf)

    selected: list[tuple[int, str]] = []
    seen_pids: set[int] = set()
    for pid, name, full_path in processes:
        if pid <= 0 or pid in protected or pid in seen_pids:
            continue
        low_name = Path(str(name or "").replace("\\", "/")).name.lower()
        if not low_name:
            continue
        low_path = str(full_path or "").replace("/", "\\").lower()
        in_install_dir = bool(install_prefix and low_path.startswith(install_prefix))

        hit = False
        if low_name in game_names:
            hit = True
        elif low_name in script_names_dir_only and in_install_dir:
            hit = True
        elif low_name in script_names_any and (in_install_dir or not install_prefix or not low_path):
            hit = True

        if hit:
            seen_pids.add(pid)
            selected.append((pid, Path(str(name)).name or low_name))
    return selected


def _terminate_pids(targets: list[tuple[int, str]], *, grace_s: float = 3.0) -> list[str]:
    """两阶段退出：先温和请求关闭并最多等 grace_s 秒，仍存活的再强制结束进程树。"""
    if not targets or os.name != "nt":
        return []
    taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    # 第一阶段：不带 /F，向目标进程发正常关闭信号
    for pid, _ in targets:
        try:
            subprocess.run(
                [taskkill, "/PID", str(pid)],
                capture_output=True,
                timeout=8,
                creationflags=creationflags,
            )
        except (OSError, subprocess.SubprocessError):
            pass

    deadline = time.monotonic() + max(0.0, float(grace_s))
    while time.monotonic() < deadline:
        if not any(game_lock.alive(pid) for pid, _ in targets):
            break
        time.sleep(0.25)

    # 第二阶段：超时仍存活的强制结束进程树
    for pid, _ in targets:
        if not game_lock.alive(pid):
            continue
        try:
            subprocess.run(
                [taskkill, "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                timeout=10,
                creationflags=creationflags,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        if game_lock.alive(pid):
            game_lock.kill(pid)

    closed: list[str] = []
    for _, name in targets:
        if name not in closed:
            closed.append(name)
    return closed


def _effective_emulator(manifest: dict[str, Any], entry: dict[str, Any]) -> tuple[str, str]:
    """返回该游戏实际使用的 (模拟器类型, adb_path)；不需要模拟器时返回 ('', '')。"""
    emu = str(manifest.get("emulator") or "").strip().lower()
    adapter = str(manifest.get("extension_adapter") or "").strip()
    adb_path = ""
    if adapter:
        if not emu:
            emu = emulator_boot.manifest_emulator(adapter)
        if adapter == "maa":
            try:
                ext = next((e for e in ext_assets.discover() if e.name == "maa"), None)
                cfg = dict(ext.config) if ext is not None else {}
            except Exception:  # noqa: BLE001
                cfg = {}
            if str(cfg.get("mode") or "pc").strip().lower() != "adb":
                return "", ""
            adb_path = str(cfg.get("adb_path") or "").strip()
    return emu, adb_path


def _cleanup_after_game(
    manifest: dict[str, Any],
    entry: dict[str, Any],
    *,
    shutdown_emulator: bool = False,
) -> list[str]:
    """单款游戏跑完后的安全收尾：关闭残留脚本 GUI 与游戏本体，按需关闭模拟器。"""
    closed: list[str] = []
    try:
        procs = _list_running_processes()
        targets = _select_cleanup_pids(manifest, entry, procs)
        if targets:
            closed.extend(_terminate_pids(targets))
    except Exception:  # noqa: BLE001 - 收尾失败绝不阻断后续队列与战报
        logger.debug("清理游戏进程异常（%s）", manifest.get("id"), exc_info=True)

    if shutdown_emulator:
        try:
            emu, adb_path = _effective_emulator(manifest, entry)
            if emu:
                ok, _ = emulator_boot.shutdown(
                    str(manifest.get("id") or ""), adb_path=adb_path, emulator=emu
                )
                if ok:
                    closed.append(f"{emu} 模拟器")
        except Exception:  # noqa: BLE001
            logger.debug("关闭模拟器异常（%s）", manifest.get("id"), exc_info=True)

    if closed:
        logger.info("游戏 %s 跑完自动收尾，已关闭：%s", manifest.get("id"), "、".join(closed))
    return closed


_DEFAULT_CLEANUP_FN = _cleanup_after_game


class GenericGameRunner:
    """通用 CLI 执行器：抢占 game_lock、实时抓日志、支持超时与强停。"""

    def run(
        self,
        manifest: dict[str, Any],
        install_dir: Path,
        *,
        cancel_event: threading.Event,
        on_log: Callable[[str], None] | None = None,
        timeout_s: float | None = None,
    ) -> RunResult:
        gid = manifest["id"]
        lock_name = str(manifest.get("lock_game") or gid)
        cli_exe = str(manifest.get("cli_exe") or "").strip()
        gui_exe = str(manifest.get("gui_exe") or "").strip()
        if not cli_exe and not gui_exe:
            return RunResult(
                ok=False,
                exit_code=-1,
                summary="清单未配置命令行入口 cli_exe",
                tail_logs=[],
                error="missing_cli_exe",
            )
        exe_path = install_dir / (cli_exe or gui_exe)
        used_fallback_gui = False
        if not exe_path.is_file() and gui_exe and gui_exe != cli_exe:
            fallback_path = install_dir / gui_exe
            if fallback_path.is_file():
                logger.info("游戏 %s 的 cli_exe 不存在（%s），回退使用 gui_exe：%s", gid, exe_path, fallback_path)
                exe_path = fallback_path
                used_fallback_gui = True
        if not exe_path.is_file():
            return RunResult(
                ok=False,
                exit_code=-1,
                summary=f"找不到可执行文件：{exe_path}",
                tail_logs=[],
                error="cli_exe_not_found",
            )
        if needs_setup(manifest, install_dir):
            setup_name = str(manifest.get("setup_exe") or "安装程序").strip()
            return RunResult(
                ok=False,
                exit_code=-1,
                summary=f"尚未完成首次环境初始化：请先点击游戏卡片上的「初始化环境」（{setup_name}）完成部署，再跑日常。",
                tail_logs=[],
                error="needs_setup",
            )

        ok_lock, reason = game_lock.claim(lock_name, f"game_queue:{gid}")
        if not ok_lock:
            return RunResult(
                ok=False,
                exit_code=-1,
                summary=reason or "另一个游戏脚本正在运行",
                tail_logs=[],
                error="lock_busy",
            )

        args = [str(a) for a in (manifest.get("cli_args") or [])]
        if used_fallback_gui and args and args[0].lower().endswith(".py"):
            args = args[1:]
        if os.name == "nt" and exe_path.suffix.lower() in (".cmd", ".bat"):
            cmd = ["cmd.exe", "/c", str(exe_path), *args]
        else:
            cmd = [str(exe_path), *args]

        run_cwd = install_dir
        cli_cwd = str(manifest.get("cli_cwd") or "").strip()
        if cli_cwd and not used_fallback_gui:
            cand_cwd = install_dir / cli_cwd
            if cand_cwd.is_dir():
                run_cwd = cand_cwd

        proc_env = _prepare_child_env(install_dir, exe_path)

        encoding = str(manifest.get("encoding") or "utf-8")
        limit_s = float(timeout_s if timeout_s is not None else int(manifest.get("timeout_min") or 45) * 60)
        logs: deque[str] = deque(maxlen=game_reports.MAX_TAIL_LINES)
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc: subprocess.Popen | None = None

        try:
            emulator = str(manifest.get("emulator") or "").strip().lower()
            if emulator:
                if on_log is not None:
                    try:
                        on_log(f"检查模拟器状态（{emulator}）…")
                    except Exception:  # noqa: BLE001
                        pass
                boot_err = emulator_boot.ensure(gid, emulator=emulator)
                if boot_err:
                    logger.warning("启动游戏 %s 前拉起模拟器失败：%s", gid, boot_err)
                    logs.append(boot_err)
                    if on_log is not None:
                        try:
                            on_log(boot_err)
                        except Exception:  # noqa: BLE001
                            pass
                    game_lock.cancel_run(lock_name)
                    return RunResult(
                        ok=False,
                        exit_code=-1,
                        summary=boot_err,
                        tail_logs=list(logs),
                        error="emulator_boot_failed",
                    )

            started = time.monotonic()
            proc = subprocess.Popen(
                cmd,
                cwd=str(run_cwd),
                env=proc_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
            game_lock.set_pid(lock_name, proc.pid)

            def _reader() -> None:
                assert proc is not None and proc.stdout is not None
                for raw_line in iter(proc.stdout.readline, b""):
                    line = raw_line.decode(encoding, errors="replace").rstrip("\r\n")
                    logs.append(line)
                    if on_log is not None:
                        try:
                            on_log(line)
                        except Exception:  # noqa: BLE001
                            pass

            reader = threading.Thread(target=_reader, daemon=True)
            reader.start()

            deadline = time.monotonic() + limit_s
            timed_out = False
            cancelled = False
            while proc.poll() is None:
                if cancel_event.is_set():
                    cancelled = True
                    game_lock.kill(proc.pid)
                    break
                if time.monotonic() >= deadline:
                    timed_out = True
                    game_lock.kill(proc.pid)
                    break
                time.sleep(0.2)

            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            reader.join(timeout=2)

            tail = list(logs)
            if cancelled:
                elapsed_s = time.monotonic() - started
                game_lock.finish_run(
                    lock_name,
                    exit_code=proc.returncode,
                    summary="已手动停止或跳过当前游戏",
                    elapsed_s=elapsed_s,
                    status="cancelled",
                    tool=f"game_queue:{gid}",
                )
                return RunResult(
                    ok=False,
                    exit_code=proc.returncode,
                    summary="已手动停止或跳过当前游戏",
                    tail_logs=tail,
                    error="cancelled",
                )
            if timed_out:
                elapsed_s = time.monotonic() - started
                game_lock.finish_run(
                    lock_name,
                    exit_code=proc.returncode,
                    summary=f"执行超时（超过 {int(limit_s)} 秒），已强行终止",
                    elapsed_s=elapsed_s,
                    status="timeout",
                    tool=f"game_queue:{gid}",
                )
                return RunResult(
                    ok=False,
                    exit_code=proc.returncode,
                    summary=f"执行超时（超过 {int(limit_s)} 秒），已强行终止",
                    tail_logs=tail,
                    error="timeout",
                )
            code = int(proc.returncode or 0)
            elapsed_s = time.monotonic() - started
            if code == 0:
                if elapsed_s < 8.0 and not any(line.strip() for line in tail):
                    summary = (
                        f"进程在 {elapsed_s:.1f}s 内退出且无日志输出，"
                        "疑似启动器闪退、缺少首次初始化或需要管理员提权，未标记为已完成"
                    )
                    game_lock.finish_run(
                        lock_name,
                        exit_code=0,
                        summary=summary,
                        elapsed_s=elapsed_s,
                        status="failed",
                        tool=f"game_queue:{gid}",
                    )
                    return RunResult(
                        ok=False,
                        exit_code=0,
                        summary=summary,
                        tail_logs=tail,
                        error="exited_too_fast",
                    )
                last_line = _pick_meaningful_line(tail, ok=True)
                summary = f"执行成功（退出码 0）：{last_line}"
                game_lock.finish_run(
                    lock_name,
                    exit_code=0,
                    summary=summary,
                    elapsed_s=elapsed_s,
                    status="success",
                    tool=f"game_queue:{gid}",
                )
                return RunResult(
                    ok=True,
                    exit_code=0,
                    summary=summary,
                    tail_logs=tail,
                )
            diag = _diagnose_failure(tail, code, manifest, install_dir)
            err_line = _pick_meaningful_line(tail, ok=False)
            summary = diag or f"执行失败（退出码 {code}）{('：' + err_line) if err_line else ''}"
            game_lock.finish_run(
                lock_name,
                exit_code=code,
                summary=summary,
                elapsed_s=elapsed_s,
                status="failed",
                tool=f"game_queue:{gid}",
            )
            return RunResult(
                ok=False,
                exit_code=code,
                summary=summary,
                tail_logs=tail,
                error=f"exit_code_{code}",
            )
        except OSError as exc:
            game_lock.cancel_run(lock_name)
            winerr = getattr(exc, "winerror", None)
            if winerr == 740:
                msg = "该脚本需要管理员权限，当前普通权限无法直接拉起。请先为其配置免 UAC 计划任务或手动以管理员启动。"
                return RunResult(ok=False, exit_code=-1, summary=msg, tail_logs=list(logs), error="requires_admin")
            return RunResult(ok=False, exit_code=-1, summary=f"启动进程失败：{exc}", tail_logs=list(logs), error=str(exc))
        finally:
            if proc is not None and proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass
            game_lock.release(lock_name)


class GameQueueManager:
    """多游戏顺序执行队列，带每日刷新线跳过、容错隔离与战报推送。"""

    def __init__(
        self,
        *,
        catalog_dir: Path | None = None,
        state_file: Path | None = None,
        reports_dir: Path | None = None,
        runner: GenericGameRunner | None = None,
        adapter_runner: Callable[[dict[str, Any]], RunResult] | None = None,
        cleanup_fn: Callable[..., list[str]] | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._catalog_dir = catalog_dir
        self._state_file = state_file
        self._reports_dir = reports_dir
        self._runner = runner or GenericGameRunner()
        self._adapter_runner = adapter_runner or _run_extension_adapter
        self._cleanup_fn = cleanup_fn or _cleanup_after_game
        self._now = now_fn or datetime.now

        self._lock = threading.RLock()
        self._worker: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._skip_event = threading.Event()
        self._running = False
        self._current_id = ""
        self._current_name = ""
        self._pending_ids: list[str] = []
        self._default_proactive: Any = None
        self._default_bridge: Any = None
        self._execution: game_tasks.GameExecution | None = None
        self._queue_owner = ""
        self._bg_id = ""
        self._completed_ids: list[str] = []
        self._failed_ids: list[str] = []
        self._skipped_ids: list[str] = []
        self._started_at = ""
        self._live_logs: deque[str] = deque(maxlen=game_reports.MAX_TAIL_LINES)
        self._last_summary = ""

    def _ordered_entries(self, state: dict[str, Any], cat: dict[str, dict[str, Any]]) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
        rows: list[tuple[int, str, dict[str, Any], dict[str, Any]]] = []
        for gid, entry in (state.get("games") or {}).items():
            manifest = _manifest_for_entry(gid, entry, cat)
            if not manifest:
                continue
            rows.append((int(entry.get("order", 999)), gid, entry, manifest))
        rows.sort(key=lambda item: (item[0], item[1]))
        return [(gid, entry, manifest) for _, gid, entry, manifest in rows]

    def start(
        self,
        games: list[str] | None = None,
        *,
        force: bool = False,
        proactive: Any = None,
        sync: bool = False,
        source: str = "chat",
        retry: game_tasks.Retry | None = None,
        plan_game: game_tasks.PlanGame | None = None,
    ) -> tuple[bool, str]:
        cat = catalog_map(self._catalog_dir)
        state = load_state(state_file=self._state_file, catalog_dir=self._catalog_dir)
        now = self._now()
        today = business_date(now=now, reset_hour=state["reset_hour"])
        # 从发起方（通常是对话回合）带上回合 ID，队列线程里也要能识别同回合护栏
        turn_id = game_lock.current_turn_id()

        with self._lock:
            bridge = self._default_bridge
            manager = None
            manual_owner = ""
            store = getattr(bridge, "task_store", False)
            if not sync and isinstance(store, TaskStore):
                if store.settings()["enabled"]:
                    manager = bridge.personal_tasks(manual_game=source in ("manager", "retry"))
                elif retry or plan_game or scheduler.current_call.get():
                    return False, "伙伴委托已关闭，不能执行委托、重试或定时队列。"
                else:
                    # 原聊天和游戏管家仍可手动启动，保留人格隔离，不创建委托或授权。
                    manual_owner = bridge.active_key
            elif retry or plan_game or (not sync and store is None):
                return False, "任务存储尚未就绪，未启动队列。"

            targets: list[str] = []
            already_done: list[str] = []
            all_mf = _all_manifests(state, cat)
            mf_by_id = {m["id"]: m for m in all_mf}

            def reject(reason: str, *, skipped: bool = False) -> tuple[bool, str]:
                if manager and not plan_game:
                    try:
                        names = {gid: mf_by_id[gid]["name"] for gid in targets + already_done}
                        manager.begin_queue(names, source=source, rejection=reason, skipped=skipped)
                    except (PermissionError, ValueError) as exc:
                        return False, str(exc)
                return False, reason

            if retry:
                games = manager.retry_games(retry)
                force = False
            if plan_game:
                games = [manager.next_step(plan_game.task_id, plan_game.version, "game_queue_run")["target"]]
                force = False

            if games:
                for raw in games:
                    gid = resolve_game_id(raw, all_mf)
                    if not gid or gid not in state["games"]:
                        return reject(f"未在管家中添加游戏：{raw}")
                    if gid in targets:
                        continue
                    entry = state["games"][gid]
                    if not force and str(entry.get("last_done_date") or "") == today:
                        already_done.append(gid)
                    else:
                        targets.append(gid)
            else:
                for gid, entry, _ in self._ordered_entries(state, cat):
                    if not entry.get("in_queue"):
                        continue
                    if not force and str(entry.get("last_done_date") or "") == today:
                        already_done.append(gid)
                    else:
                        targets.append(gid)

            if not targets:
                if already_done:
                    return reject(f"今日（{today}）队列里的游戏已全部完成，无需重复运行。", skipped=True)
                return reject("队列里没有勾选待执行的游戏。")

            if self._running:
                return reject("日常队列正在运行，请等待收尾。")
            lock_info = game_lock.current()
            lock_pid = int(lock_info.get("pid") or 0)
            if lock_pid and game_lock.alive(lock_pid):
                holder = str(lock_info.get("game") or "未知游戏")
                return reject(f"当前已有游戏脚本在运行（{holder}，pid={lock_pid}），请等它结束或先停止。")

            # 同回合防重入：本回合已经真实执行过的游戏，绝不绕道队列再启动一遍
            blocked_messages: list[str] = []
            for gid in targets:
                mf = mf_by_id.get(gid) or {}
                lock_game = str(mf.get("lock_game") or gid)
                blocked = game_lock.reentry_block(lock_game, "game_queue_run")
                if blocked and blocked not in blocked_messages:
                    blocked_messages.append(blocked)
            if blocked_messages:
                return reject("\n".join(blocked_messages))

            execution = None
            if manager:
                try:
                    names = {gid: mf_by_id[gid]["name"] for gid in targets}
                    if plan_game:
                        execution = manager.begin_game_step(plan_game, names)
                    else:
                        execution = manager.begin_queue(names, source=source, retry=retry)
                except PermissionError as exc:
                    return reject(str(exc))
                except ValueError as exc:
                    return False, str(exc)
            self._execution = execution
            self._queue_owner = execution.owner if execution else manual_owner
            self._queue_token = token = object()
            self._bg_id = ""
            self._stop_event.clear()
            self._skip_event.clear()
            self._running = True
            self._current_id = ""
            self._current_name = ""
            self._pending_ids = list(targets)
            self._completed_ids = []
            self._failed_ids = []
            self._skipped_ids = list(already_done)
            self._started_at = now.strftime("%Y-%m-%d %H:%M:%S")
            self._live_logs.clear()
            self._last_summary = ""

            effective_proactive = proactive if proactive is not None else self._default_proactive

        if sync:
            self._run_loop(targets, proactive=effective_proactive)
            return True, self._last_summary or "队列执行完成。"

        names = [mf_by_id[g]["name"] for g in targets]

        def cancel_current():
            with self._lock:
                if self._running and self._queue_token is token:
                    return self.stop()
                return False, "这次队列已经结束。"

        task_id = bg_tasks.register_external(
            "game_queue",
            f"日常队列（{' / '.join(names)}）",
            game=targets[0] if len(targets) == 1 else "",
            cancel_fn=(lambda: self.stop(run_id=execution.run_id)) if execution else cancel_current,
            bridge=bridge,
            owner=self._queue_owner,
            run_id=execution.run_id if execution else "",
        )
        worker = threading.Thread(
            target=self._run_loop_with_turn,
            args=(turn_id, targets, task_id),
            kwargs={"proactive": effective_proactive, "execution": execution},
            name="game-queue-worker",
            daemon=True,
        )
        with self._lock:
            self._worker = worker
            self._bg_id = task_id
            if execution and self._stop_event.is_set():
                bg_tasks.update(task_id, "已请求停止，等待队列收尾", stopping=True)
        try:
            worker.start()
        except RuntimeError as exc:
            with self._lock:
                self._running = False
                self._pending_ids = []
                self._worker = None
                self._execution = None
            message = f"日常队列启动失败：{exc}"
            if execution:
                execution.finish(error=message, not_started=True)
            bg_tasks.finish_external(task_id, ok=False, summary=message)
            return False, message
        return True, f"已开始日常队列（共 {len(targets)} 款：{'、'.join(names)}）。"

    def set_default_proactive(self, proactive: Any, *, bridge: Any = None) -> None:
        """为对话工具和游戏管家共用的队列绑定战报与后台任务事件通道。"""
        with self._lock:
            self._default_proactive = proactive
            self._default_bridge = bridge

    def is_running(self) -> bool:
        with self._lock:
            return self._running

    @contextmanager
    def idle_for_restore(self):
        with self._lock:
            if self._running:
                raise RuntimeError("日常队列正在运行，请等待结束或停止后再恢复")
            yield

    def run_single(self, game_id: str, *, force: bool = True, proactive: Any = None, sync: bool = False) -> tuple[bool, str]:
        return self.start([game_id], force=force, proactive=proactive, sync=sync, source="manager")

    def visible(self) -> bool:
        return not self._queue_owner or self._queue_owner == self.active_owner()

    def active_owner(self) -> str:
        call = scheduler.current_call.get()
        if call:
            return call.owner
        return getattr(self._default_bridge, "active_key", "") or ""

    @property
    def reports_dir(self) -> Path | None:
        return self._reports_dir

    def skip_current(self) -> tuple[bool, str]:
        with self._lock:
            if not self._running or not self.visible():
                return False, "当前没有运行中的队列。"
            cur = self._current_name or self._current_id or "当前游戏"
            self._skip_event.set()
            self._kill_active_lock_process()
        return True, f"已请求跳过 {cur}，将自动继续下一款。"

    def stop(self, *, run_id: str = "") -> tuple[bool, str]:
        with self._lock:
            if run_id and (not self._execution or self._execution.run_id != run_id):
                return False, "这次队列已经结束。"
            if self._running and not self.visible():
                return False, "当前人格没有运行中的队列。"
            if self._running and self._stop_event.is_set():
                return True, "已请求停止，等待队列收尾"
            was_running = self._running
            if self._execution:
                self._execution.request_stop()
                bg_tasks.update(self._bg_id, "已请求停止，等待队列收尾", stopping=True)
            self._stop_event.set()
            self._skip_event.set()
            killed_msg = self._kill_active_lock_process()
        if was_running:
            return True, f"已发出停止队列信号。{killed_msg}".strip()
        if killed_msg:
            return True, killed_msg
        return False, "当前没有运行中的队列或游戏脚本。"

    def _kill_active_lock_process(self) -> str:
        info = game_lock.current()
        pid = int(info.get("pid") or 0)
        holder = str(info.get("game") or "")
        if pid and game_lock.alive(pid):
            game_lock.kill(pid)
            if not game_lock.alive(pid):
                game_lock.release(holder)
                return f"已终止 {holder or '运行中脚本'}（pid={pid}）。"
            return f"已向 pid={pid} 发送终止信号。"
        if holder:
            game_lock.release(holder)
        return ""

    def _run_loop_with_turn(
        self, turn_id: str, targets: list[str], task_id: str, *, proactive: Any = None,
        execution: game_tasks.GameExecution | None = None,
    ) -> None:
        """把发起回合的 ID 带进后台队列线程（ContextVar 不会自动跨线程）。"""
        token = game_lock.set_turn_id(turn_id) if turn_id else None
        owner_token = game_tasks.notification_owner.set(self._queue_owner)
        try:
            self._run_loop(targets, proactive=proactive, task_id=task_id, execution=execution)
        finally:
            game_tasks.notification_owner.reset(owner_token)
            if token is not None:
                game_lock.reset_turn_id(token)

    def _run_loop(self, targets: list[str], *, proactive: Any = None, task_id: str = "",
                  execution: game_tasks.GameExecution | None = None) -> None:
        run_summaries: list[str] = []
        notified_count = 0
        failure = ""
        owner = self._queue_owner

        def can_notify() -> bool:
            return proactive is not None and (not owner or self._default_bridge.active_key == owner)

        try:
            cat = catalog_map(self._catalog_dir)
            for idx, gid in enumerate(targets):
                if self._stop_event.is_set():
                    break
                state = load_state(state_file=self._state_file, catalog_dir=self._catalog_dir)
                entry = state["games"].get(gid) or {}
                manifest = _manifest_for_entry(gid, entry, cat)
                if not manifest:
                    continue
                bdate = business_date(now=self._now(), reset_hour=state["reset_hour"])

                with self._lock:
                    if self._stop_event.is_set():
                        break
                    self._skip_event.clear()
                    self._current_id = gid
                    self._current_name = manifest["name"]
                    self._pending_ids = list(targets[idx + 1 :])
                    self._live_logs.clear()
                    if execution:
                        execution.start_item(gid)
                    if task_id:
                        bg_tasks.update(task_id, f"正在执行 {idx + 1}/{len(targets)}：{manifest['name']}")
                start_dt = self._now()
                started_epoch = time.time()
                t0 = time.monotonic()
                if can_notify() and not _should_use_extension_adapter(manifest, entry):
                    self._emit_event(
                        proactive,
                        f"开始跑 {manifest['name']}，跑完我把结果和截图发给你",
                        source=gid,
                    )
                lock_game = str(manifest.get("lock_game") or gid)
                blocked = game_lock.reentry_block(lock_game, "game_queue_run")
                if blocked:
                    result = RunResult(
                        ok=False,
                        exit_code=-1,
                        summary=blocked,
                        tail_logs=[],
                        error="reentry_blocked",
                    )
                else:
                    with queue_internal_scope():
                        result = self._execute_one(manifest, entry)
                elapsed = round(time.monotonic() - t0, 1)
                end_dt = self._now()

                shot: bytes | None = None
                preflight_err = str(result.error or "")
                is_preflight_skip = preflight_err.startswith("extension_unavailable:") or preflight_err in (
                    "lock_busy",
                    "missing_install_dir",
                    "needs_setup",
                    "cli_exe_not_found",
                    "missing_cli_exe",
                    "reentry_blocked",
                )
                if can_notify() and not is_preflight_skip:
                    shot = _collect_game_screenshot(manifest, entry, started_epoch)

                if state.get("auto_cleanup", True):
                    cur_emu, _ = _effective_emulator(manifest, entry)
                    need_emu_later = False
                    if cur_emu and not self._stop_event.is_set():
                        for next_gid in targets[idx + 1 :]:
                            next_entry = state["games"].get(next_gid) or {}
                            next_mf = _manifest_for_entry(next_gid, next_entry, cat)
                            if next_mf:
                                next_emu, _ = _effective_emulator(next_mf, next_entry)
                                if next_emu == cur_emu:
                                    need_emu_later = True
                                    break
                    try:
                        cleaned = self._cleanup_fn(
                            manifest,
                            entry,
                            shutdown_emulator=bool(cur_emu and not need_emu_later),
                        )
                        if cleaned:
                            note = "自动收尾已关闭：" + "、".join(cleaned)
                            result.tail_logs = [*result.tail_logs, note][-game_reports.MAX_TAIL_LINES :]
                    except Exception:  # noqa: BLE001 - 收尾异常绝不影响战报与下一款游戏
                        logger.debug("执行自动收尾回调异常（%s）", gid, exc_info=True)

                report_path = game_reports.save_report(
                    {
                        "game_id": gid,
                        "run_id": execution.run_id if execution else "",
                        "owner": owner,
                        "name": manifest["name"],
                        "business_date": bdate,
                        "started_at": start_dt.strftime("%Y-%m-%d %H:%M:%S"),
                        "finished_at": end_dt.strftime("%Y-%m-%d %H:%M:%S"),
                        "duration_s": elapsed,
                        "ok": result.ok,
                        "exit_code": result.exit_code,
                        "summary": result.summary,
                        "tail_logs": result.tail_logs,
                        "error": result.error,
                    },
                    now=end_dt,
                    base_dir=self._reports_dir,
                )
                if execution:
                    execution.save_item(gid, report_path)

                with self._lock:
                    dur = _format_duration(elapsed)
                    if result.ok:
                        self._completed_ids.append(gid)
                        item_summary = f"{manifest['name']}完成（用时 {dur}）"
                    else:
                        self._failed_ids.append(gid)
                        item_summary = f"{manifest['name']}失败（用时 {dur}，{result.summary[:80]}）"
                    run_summaries.append(item_summary)

                if result.ok:
                    mark_done_today(
                        gid,
                        now=end_dt,
                        state_file=self._state_file,
                        catalog_dir=self._catalog_dir,
                    )

                # 每跑完一款游戏立刻回报结果并附上该游戏截图，不必等整条队列结束
                if can_notify():
                    remaining = len(targets) - idx - 1
                    item_msg = (
                        f"{item_summary}（队列还剩 {remaining} 款）"
                        if remaining > 0 and not self._stop_event.is_set()
                        else item_summary
                    )
                    self._notify_proactive(
                        proactive,
                        item_msg,
                        images=[shot] if shot else None,
                    )
                    notified_count += 1
        except Exception as exc:
            if not execution:
                raise
            failure = f"日常队列中断：{exc}"
            logger.exception("日常队列中断 %s", execution.run_id)
        finally:
            with self._lock:
                done_cnt = len(self._completed_ids)
                fail_cnt = len(self._failed_ids)
                stopped = self._stop_event.is_set()
                if execution:
                    try:
                        execution.finish(stopped=stopped, error=failure)
                    except Exception:
                        logger.exception("队列结果未能写入，留待重启核对 %s", execution.run_id)
                        failure = "队列记录写入失败，请核对战报"
                    self._execution = None
                self._running = False
                self._current_id = ""
                self._current_name = ""
                self._pending_ids = []
                prefix = "日常队列已手动停止" if stopped else "日常队列已跑完"
                if failure:
                    prefix = failure
                detail = "；".join(run_summaries) if run_summaries else "无执行项"
                self._last_summary = f"{prefix}（成功 {done_cnt}，失败 {fail_cnt}）：{detail}"
                summary_text = self._last_summary
            if task_id:
                bg_tasks.finish_external(
                    task_id,
                    ok=not failure and done_cnt == len(targets),
                    summary=summary_text,
                    status="stopped" if stopped else "finished",
                )

        if can_notify():
            if notified_count == 0:
                self._notify_proactive(proactive, summary_text)
            elif notified_count > 1 or stopped:
                self._emit_event(proactive, summary_text, source="游戏日常")

    def _execute_one(self, manifest: dict[str, Any], entry: dict[str, Any]) -> RunResult:
        if _should_use_extension_adapter(manifest, entry):
            return self._adapter_runner(manifest)

        raw_path = str(entry.get("path") or "").strip()
        if not raw_path or not Path(raw_path).is_dir():
            return RunResult(
                ok=False,
                exit_code=-1,
                summary="尚未绑定有效的本地安装目录",
                tail_logs=[],
                error="missing_install_dir",
            )

        def _on_log(line: str) -> None:
            with self._lock:
                self._live_logs.append(line)

        return self._runner.run(
            manifest,
            Path(raw_path),
            cancel_event=self._skip_event,
            on_log=_on_log,
        )

    @staticmethod
    def _emit_event(proactive: Any, text: str, *, source: str = "游戏日常") -> None:
        if proactive is None or not text:
            return
        fn = getattr(proactive, "emit_event", None)
        if callable(fn):
            try:
                fn(text, source=source)
            except Exception:  # noqa: BLE001
                logger.debug("推送游戏事件条失败", exc_info=True)

    @staticmethod
    def _notify_proactive(
        proactive: Any, summary_text: str, *, images: list[bytes] | None = None
    ) -> None:
        if proactive is None or not summary_text:
            return
        try:
            if images:
                try:
                    sent = proactive.trigger(summary_text, source="游戏日常", post_images=images)
                except TypeError:
                    sent = proactive.trigger(summary_text, source="游戏日常")
            else:
                sent = proactive.trigger(summary_text, source="游戏日常")
            if not sent:
                emit_img = getattr(proactive, "emit_image", None)
                if callable(emit_img) and images:
                    for raw_img in images:
                        if raw_img:
                            try:
                                emit_img(raw_img)
                            except Exception:  # noqa: BLE001
                                logger.debug("兜底推送战报截图失败", exc_info=True)
                GameQueueManager._emit_event(proactive, summary_text, source="游戏日常")
                proactive.set_tray_notice(summary_text, source="游戏日常")
        except Exception:  # noqa: BLE001
            logger.debug("推送游戏日常战报失败", exc_info=True)

    def status(self) -> dict[str, Any]:
        cat = catalog_map(self._catalog_dir)
        state = load_state(state_file=self._state_file, catalog_dir=self._catalog_dir)
        today = business_date(now=self._now(), reset_hour=state["reset_hour"])

        total_in_queue = 0
        done_today = 0
        for gid, entry, _ in self._ordered_entries(state, cat):
            if entry.get("in_queue"):
                total_in_queue += 1
                if str(entry.get("last_done_date") or "") == today:
                    done_today += 1

        with self._lock:
            visible = self.visible()
            return {
                "running": visible and self._running,
                "current_id": self._current_id if visible else "",
                "current_name": self._current_name if visible else "",
                "pending_ids": list(self._pending_ids) if visible else [],
                "completed_ids": list(self._completed_ids) if visible else [],
                "failed_ids": list(self._failed_ids) if visible else [],
                "skipped_ids": list(self._skipped_ids) if visible else [],
                "started_at": self._started_at if visible else "",
                "business_date": today,
                "reset_hour": state["reset_hour"],
                "auto_scanned": bool(state.get("auto_scanned", False)),
                "auto_cleanup": bool(state.get("auto_cleanup", True)),
                "auto_close": bool(state.get("auto_cleanup", True)),
                "done_today": done_today,
                "total_in_queue": total_in_queue,
                "live_logs": list(self._live_logs) if visible else [],
                "last_summary": self._last_summary if visible else "",
            }

    def catalog_view(self) -> list[dict[str, Any]]:
        cat = load_catalog(self._catalog_dir)
        state = load_state(state_file=self._state_file, catalog_dir=self._catalog_dir)
        games_map = state.get("games") or {}
        try:
            ext_map = {ext.name: ext for ext in ext_assets.discover() if ext.game}
        except Exception:  # noqa: BLE001
            ext_map = {}

        result: list[dict[str, Any]] = []
        for manifest in cat:
            gid = manifest["id"]
            entry = games_map.get(gid)
            added = entry is not None
            installed = _is_entry_installed(manifest, entry, ext_map) if entry else False
            result.append(
                {
                    "id": gid,
                    "name": manifest["name"],
                    "aliases": manifest["aliases"],
                    "homepage": manifest.get("homepage") or "",
                    "requires_admin": manifest["requires_admin"],
                    "extension_adapter": manifest["extension_adapter"],
                    "gui_exe": manifest.get("gui_exe") or "",
                    "cli_exe": manifest.get("cli_exe") or "",
                    "added": added,
                    "installed": installed,
                    "mode": str(entry.get("mode") or "") if entry else "",
                    "path": str(entry.get("path") or "") if entry else "",
                    "version": str(entry.get("version") or "") if entry else "",
                }
            )
        return result

    def manager_items(self) -> list[dict[str, Any]]:
        """给「游戏」面板用的卡片列表：合并声明式游戏与现有 maa / m7a 扩展详情。"""
        cat = catalog_map(self._catalog_dir)
        state = load_state(state_file=self._state_file, catalog_dir=self._catalog_dir)
        today = business_date(now=self._now(), reset_hour=state["reset_hour"])
        latest_reports = game_reports.latest_by_game(base_dir=self._reports_dir, owner=self.active_owner())

        try:
            ext_map = {ext.name: ext for ext in ext_assets.discover() if ext.game}
        except Exception:  # noqa: BLE001
            ext_map = {}

        lock_info = game_lock.current()
        lock_pid = int(lock_info.get("pid") or 0)
        lock_alive = bool(lock_pid and game_lock.alive(lock_pid))
        lock_holder = str(lock_info.get("game") or "") if lock_alive else ""

        with self._lock:
            q_running = self._running and self.visible()
            if self._running and not q_running:
                lock_alive = False
            q_current = self._current_id

        items: list[dict[str, Any]] = []
        for gid, entry, manifest in self._ordered_entries(state, cat):
            adapter = manifest.get("extension_adapter") or ""
            ext = ext_map.get(adapter) if adapter else None
            installed = _is_entry_installed(manifest, entry, ext_map)
            item_needs_setup = installed and needs_setup(manifest, entry.get("path"))
            is_running = (q_running and q_current == gid) or (
                lock_alive and lock_holder == str(manifest.get("lock_game") or gid)
            )
            last_report = latest_reports.get(gid)
            done_today = str(entry.get("last_done_date") or "") == today

            if is_running:
                status_badge = "running"
            elif done_today:
                status_badge = "done"
            elif not installed:
                status_badge = "not_installed"
            elif item_needs_setup:
                status_badge = "needs_setup"
            elif last_report and not last_report.get("ok"):
                status_badge = "failed"
            else:
                status_badge = "pending"

            features = []
            config_fields = []
            tools = []
            description = ""
            enabled = True
            error = ""
            if ext is not None:
                enabled = bool(ext.enabled)
                error = str(ext.error or "")
                description = str(ext.description or "")
                tools = [t.get("name", "") for t in ext.tools]
                features = [
                    {
                        "key": key,
                        "label": str(spec.get("label") or key),
                        "hint": str(spec.get("hint") or ""),
                        "value": bool(ext.config.get(key, spec.get("default"))),
                    }
                    for key, spec in ext.config_spec.items()
                    if spec.get("feature")
                ]
                config_fields = [
                    {
                        "key": key,
                        "label": str(spec.get("label") or key),
                        "type": str(spec.get("type") or "string"),
                        "hint": str(spec.get("hint") or ""),
                        "value": ext.config.get(key, spec.get("default")),
                    }
                    for key, spec in ext.config_spec.items()
                    if spec.get("game_panel") and not spec.get("hidden")
                ]

            items.append(
                {
                    "id": gid,
                    "name": manifest["name"],
                    "ext_name": ext.name if ext is not None else "",
                    "game": manifest["lock_game"],
                    "description": description or f"通用脚本（{manifest.get('cli_exe') or '未配置入口'}）",
                    "homepage": manifest.get("homepage") or "",
                    "mode": str(entry.get("mode") or "link"),
                    "path": str(entry.get("path") or ""),
                    "version": str(entry.get("version") or ""),
                    "in_queue": bool(entry.get("in_queue")),
                    "order": int(entry.get("order", 0)),
                    "last_done_date": str(entry.get("last_done_date") or ""),
                    "done_today": done_today,
                    "status": status_badge,
                    "requires_admin": manifest["requires_admin"],
                    "extension_adapter": adapter,
                    "has_gui": bool(manifest.get("gui_exe")),
                    "has_setup": bool(manifest.get("setup_exe")),
                    "needs_setup": item_needs_setup,
                    "setup_hint": str(manifest.get("setup_hint") or ""),
                    "installed": installed,
                    "enabled": enabled,
                    "error": error,
                    "tools": tools,
                    "features": features,
                    "config": config_fields,
                    "running": is_running,
                    "pid": lock_pid if is_running and lock_alive else 0,
                    "started": str(lock_info.get("started") or "") if is_running and lock_alive else "",
                    "last_report": last_report,
                }
            )
        return items


QUEUE = GameQueueManager()
