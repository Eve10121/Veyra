r"""扩展路由：列表 + 启停 + 配置 + 一键安装。

安装是从官方 GitHub Releases 现下的（见 services/installer.py）：
我们不打包别人的软件，只在你点按钮时去官方仓库取一份解压到 data\tools\。
"""

from __future__ import annotations

import logging

from services import extensions as ext_assets
from services import installer

from .http import json_reply, read_json

logger = logging.getLogger(__name__)


def register(router) -> None:
    router.get("/api/extensions")(list_extensions)
    router.post("/api/extensions/toggle")(toggle)
    router.post("/api/extensions/config")(config)
    router.post("/api/extensions/install")(install)
    router.get("/api/extensions/install")(install_status)


def list_extensions(handler) -> None:
    json_reply(handler, handler.bridge.extensions_view())


def _reply(handler, result) -> None:
    ok, error, view, status = result
    if ok:
        json_reply(handler, {"ok": True, "extensions": view})
    else:
        json_reply(handler, {"error": error}, status)


def toggle(handler) -> None:
    _reply(handler, handler.bridge.toggle_extension(read_json(handler)))


def config(handler) -> None:
    _reply(handler, handler.bridge.update_extension_config(read_json(handler)))


# —— 一键安装 ——


def install(handler) -> None:
    payload = read_json(handler)
    name = str(payload.get("name") or "")
    found = next((item for item in ext_assets.discover() if item.name == name), None)
    if found is None:
        json_reply(handler, {"error": f"没有这个扩展：{name}"}, 404)
        return
    if not found.install:
        json_reply(handler, {"error": f"{name} 没有声明安装方式（manifest 缺 install 段）"}, 400)
        return
    ok, why = installer.start(name, found.install)
    if not ok:
        json_reply(handler, {"error": why, "status": installer.status()}, 409)
        return
    logger.info("开始安装扩展依赖：%s（%s）", name, found.install.get("repo"))
    json_reply(handler, {"ok": True, "status": installer.status()})


def install_status(handler) -> None:
    state = installer.status()
    if state.get("state") == "done" and not state.get("applied"):
        _apply(handler, state)
    json_reply(handler, {"status": installer.status()})


def _apply(handler, state: dict) -> None:
    """装完把路径写进扩展配置并重建 agent（只做一次）。"""
    name = str(state.get("name") or "")
    target = str(state.get("target") or "")
    found = next((item for item in ext_assets.discover() if item.name == name), None)
    key = str((found.install or {}).get("config_key") or "") if found else ""
    if not found or not key or not target:
        installer.mark_applied()
        return
    bridge = getattr(handler, "bridge", None)
    try:
        if bridge is not None:
            bridge.update_extension_config({"name": name, "values": {key: target}})
        else:
            ext_assets.set_config(name, {key: target}, found.config_spec)
    except Exception:  # noqa: BLE001 - 配置没写进去也不能谎报"已装好"
        logger.warning("安装完成但配置没写进去：%s", name, exc_info=True)
        return
    logger.info("安装完成：%s -> %s", name, target)
    installer.mark_applied()
