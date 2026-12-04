"""让「加一个能力」变成「丢一个文件」。

用法：
    # skills/weather.py
    from agent_core.skill import tool

    @tool("查天气", group=True)
    async def weather(ctx, city: str) -> str:
        return f"{city} 今天晴"

放进 skills/ 目录，重启就生效，不用改 dispatcher。

处理器签名：async def handler(ctx, **参数) -> str
    ctx.event     收到的消息
    ctx.dispatcher 机器人本体（能拿到配置、会话、其他客户端）
返回值可以是字符串，也可以是 (文本, 截图bytes|None, 是否发送截图)。
"""

from __future__ import annotations

import importlib.util
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

logger = logging.getLogger("agent_core.skill")


@dataclass
class ToolContext:
    dispatcher: Any
    event: Any
    settings: Any


Handler = Callable[..., Awaitable[Any]]
Requires = Callable[[Any], bool]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict
    handler: Handler
    owner_only: bool = False
    group: bool = True
    requires: Requires | None = None
    extra: dict = field(default_factory=dict)

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters or {"type": "object", "properties": {}},
            },
        }

    def enabled(self, settings) -> bool:
        return self.requires is None or bool(self.requires(settings))


_REGISTRY: dict[str, ToolSpec] = {}


def tool(
    name: str | None = None,
    *,
    description: str | None = None,
    parameters: dict | None = None,
    owner_only: bool = False,
    group: bool = True,
    requires: Requires | None = None,
    **extra: Any,
):
    """注册一个工具。name 省略时用函数名，description 省略时用 docstring。"""

    def decorator(func: Handler) -> Handler:
        spec = ToolSpec(
            name=name or func.__name__,
            description=(description or (func.__doc__ or "")).strip(),
            parameters=parameters or {"type": "object", "properties": {}},
            handler=func,
            owner_only=owner_only,
            group=group,
            requires=requires,
            extra=extra,
        )
        if spec.name in _REGISTRY:
            logger.warning("工具 %s 被重复注册，后者覆盖前者", spec.name)
        _REGISTRY[spec.name] = spec
        return func

    return decorator


def get(name: str) -> ToolSpec | None:
    return _REGISTRY.get(name)


def all_specs() -> list[ToolSpec]:
    return list(_REGISTRY.values())


def clear() -> None:
    """测试用：清空注册表。"""
    _REGISTRY.clear()


def load(directory: str | Path) -> list[str]:
    """把目录下所有 .py 当技能加载，返回加载成功的模块名。"""
    root = Path(directory)
    if not root.is_dir():
        return []
    loaded: list[str] = []
    for path in sorted(root.glob("*.py")):
        if path.name.startswith("_"):
            continue
        module_name = f"agent_skill_{path.stem}"
        try:
            spec = importlib.util.spec_from_file_location(module_name, path)
            if spec is None or spec.loader is None:
                continue
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            loaded.append(path.stem)
        except Exception:  # noqa: BLE001 - 一个技能坏了不能拖垮别的
            logger.exception("加载技能失败：%s", path.name)
    if loaded:
        logger.info("已加载技能：%s", "、".join(loaded))
    return loaded
