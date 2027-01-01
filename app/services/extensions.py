r"""本地扩展：`data\extensions\<名字>\manifest.json` 给 agent 加工具、事件和环境提示。

协议版本 `api: 1`。一个扩展能声明四样东西：

- `tools`    模型可调用的工具（被动）；
- `events`   扩展自己触发的时机（主动）：`on_start`、`every N 秒`；
- `envPrompt` 一段注入 system 提示词的话，告诉模型"这个能力什么时候用"；
- `config`   声明式的配置项，界面上自动出输入框，存 `data\config\extensions.json`。

工具的 `parameters` 默认**全部必填**（旧行为）；要可选参数就在工具里写
`"required": ["name"]`，没列进去的可以由模型省略（处理函数用缺省值兜住）。

开关与配置同在一份状态文件里：

    {"reminder": {"enabled": true, "config": {"max_pending": 20}}}

**启用扩展 = 允许它在本机跑代码**，只装自己信得过的。
不改 `agent\` 内核：工具注入在 `app\ext_tools.py`，事件在 `app\ext_runtime.py`。
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from paths import CONFIG_DIR, DATA_DIR, WORKSPACE

logger = logging.getLogger("extensions")

API_VERSION = 1
EXT_DIR = DATA_DIR / "extensions"
STATE_FILE = CONFIG_DIR / "extensions.json"
MANIFEST = "manifest.json"

EVENT_TYPES = {"on_start", "every"}
CONFIG_TYPES = {"string", "text", "number", "bool"}
TOOL_RISK_LEVELS = frozenset({"safe", "confirm"})


# —— 数据结构 ——


@dataclass
class LoadedEvent:
    type: str
    interval: float
    handler: Callable[..., Any]


@dataclass
class ExtensionTool:
    """一个可被模型调用的扩展工具。

    `required` 不写就是「全部必填」（旧行为）；写了就只把那几个列进 schema 的 required，
    其余参数模型可以不给。可选参数必须能用缺省值兜住 —— `call()` 只会把模型真给了的
    键传进去。
    """

    ext: str
    name: str
    description: str
    parameters: dict[str, str]
    handler: Callable[..., Any]
    ctx: Any = None
    required: list[str] | None = None
    risk: str = "safe"

    def schema(self) -> dict:
        properties = {
            key: {"type": "string", "description": str(desc)}
            for key, desc in (self.parameters or {}).items()
        }
        if self.required is None:
            wanted = list(properties)
        else:
            # 兜住写错的名字：required 里没声明的参数忽略，免得模型收到一个不存在的必填项
            wanted = [name for name in self.required if name in properties]
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": wanted,
                },
            },
        }

    async def call(self, args: dict) -> str:
        import inspect

        kwargs = {k: v for k, v in (args or {}).items() if k in self.parameters}
        try:
            function = self.handler
            if "ctx" in inspect.signature(function).parameters:
                kwargs["ctx"] = self.ctx
            result = function(**kwargs)
            if inspect.isawaitable(result):
                result = await result
        except Exception as exc:  # noqa: BLE001 - 扩展出错不能影响聊天
            logger.warning("扩展工具 %s 执行失败：%s", self.name, exc, exc_info=True)
            return f"扩展「{self.ext}」的工具 {self.name} 出错：{exc}"
        if isinstance(result, (dict, list)):
            return json.dumps(result, ensure_ascii=False)[:4000]
        if isinstance(result, str) and len(result) <= 4000:
            return result  # 保留桌面回执的状态
        if isinstance(result, tuple) and len(result) == 3:
            # (说明, png, 要不要发给主人)：原样交给 `ExtToolRegistry.run` 透传，
            # 内核「工具返回图片 → 自动交视觉模型看图」那条链路就能复用到 PC 截图（Phase 4）
            return result
        return str(result)[:4000]


@dataclass
class ExtensionRuntime:
    """一个已启用、已加载的扩展。"""

    name: str
    version: str = ""
    description: str = ""
    game: str = ""  # 非空 = 游戏脚本（「挂日常」时用来挑对那一个）
    aliases: list[str] = field(default_factory=list)
    # 界面开关没开就不暴露工具（如 "pet_enabled"）；hide_tools 里的名字直接不暴露
    requires_ui: str = ""
    hide_tools: list[str] = field(default_factory=list)
    # 对话模式（纯聊天）下也给不给这些工具。默认不给：新扩展要显式声明 chat_safe
    chat_safe: bool = False
    env_prompt: str = ""
    config: dict[str, Any] = field(default_factory=dict)
    config_spec: dict[str, dict] = field(default_factory=dict)
    data_dir: Path | None = None
    tools: list[ExtensionTool] = field(default_factory=list)
    events: list[LoadedEvent] = field(default_factory=list)

    def ctx(self, bridge=None) -> "ExtContext":
        return ExtContext(self, bridge)


def _detect_hints(raw: dict) -> dict:
    """`paths` / `folders`：配置为空时自动找安装目录。"""
    def _list(key: str) -> list[str]:
        value = raw.get(key)
        if not isinstance(value, list):
            return []
        return [str(item).strip() for item in value if str(item).strip()]

    return {"paths": _list("paths"), "folders": _list("folders")}


def _parse_install(raw: Any, name: str) -> dict:
    """manifest 的 `install` 段：从哪下、解到哪、装完怎么认。"""
    if not isinstance(raw, dict):
        return {}
    repo = str(raw.get("repo") or "").strip()
    if not repo:
        return {}
    spec = {
        "label": str(raw.get("label") or "下载安装"),
        "repo": repo,
        "asset": str(raw.get("asset") or "*.zip"),
        "target": str(raw.get("target") or f"data/tools/{name}"),
        "check": str(raw.get("check") or ""),
        "config_key": str(raw.get("config_key") or ""),
        "hint": str(raw.get("hint") or ""),
    }
    spec.update(_detect_hints(raw))
    return spec


def _parse_detect(raw: Any) -> dict:
    """manifest 的 `detect` 段：只用来判断「装没装」，不提供一键下载。"""
    if not isinstance(raw, dict):
        return {}
    key = str(raw.get("config_key") or "").strip()
    check = str(raw.get("check") or "").strip()
    if not key or not check:
        return {}
    spec = {"config_key": key, "check": check}
    spec.update(_detect_hints(raw))
    return spec


# 探测安装目录要走盘符，别每次刷新面板都扫一遍
_detect_cache: dict[tuple[str, str], tuple[float, str]] = {}
_DETECT_TTL = 30.0


def _fixed_drives() -> list[Path]:
    drives: list[Path] = []
    for letter in "CDEFGHIJ":
        drive = Path(f"{letter}:/")
        try:
            if drive.is_dir():
                drives.append(drive)
        except OSError:
            continue
    return drives


def _detect_folder(name: str, spec: dict, check: str) -> str:
    """按 install/detect 里声明的 paths / folders 找一份装了 check 的目录。"""
    if not check:
        return ""
    cache_key = (str(name or ""), check)
    now = time.time()
    hit = _detect_cache.get(cache_key)
    if hit and now - hit[0] < _DETECT_TTL:
        cached = hit[1]
        if not cached or (Path(cached) / check).is_file():
            return cached

    candidates: list[Path] = []
    target = str(spec.get("target") or "").strip()
    if target:
        candidates.append(WORKSPACE / target)
    for raw in spec.get("paths") or []:
        expanded = os.path.expandvars(os.path.expanduser(str(raw)))
        if "%" not in expanded:
            candidates.append(Path(expanded))
    for folder in candidates:
        try:
            if (folder / check).is_file():
                _detect_cache[cache_key] = (now, str(folder))
                return str(folder)
        except OSError:
            continue

    patterns = spec.get("folders") or []
    if patterns:
        for drive in _fixed_drives():
            for pattern in patterns:
                try:
                    matches = drive.glob(str(pattern))
                except (OSError, ValueError):
                    continue
                for match in matches:
                    try:
                        if (match / check).is_file():
                            _detect_cache[cache_key] = (now, str(match))
                            return str(match)
                    except OSError:
                        continue
    _detect_cache[cache_key] = (now, "")
    return ""


def _autofill_detected(ext: "Extension", folder: Path) -> None:
    """配置为空时，把自动找到的安装目录填进内存配置（工具和面板都用它）。"""
    spec = getattr(ext, "install", None) or getattr(ext, "detect", None) or {}
    check = str(spec.get("check") or "")
    key = str(spec.get("config_key") or "")
    if not key or not check:
        return
    current = ext.config.get(key)
    if current:
        return
    found = _detect_folder(ext.name, spec, check)
    if found:
        ext.config[key] = found


def _install_ok(ext: "Extension") -> bool:
    """装没装：配置里那个目录下有没有 `check` 指的那个文件。

    配置为空时按 manifest 的 paths / folders 自动找（比如 E:\\MAA、
    D:\\gamescript\\March7thAssistant_full 这种默认没填的情况）。
    """
    spec = getattr(ext, "install", None) or getattr(ext, "detect", None) or {}
    check = str(spec.get("check") or "")
    if not spec or not check:
        return False
    key = str(spec.get("config_key") or "")
    folder = ext.config.get(key) if key else ""
    if not folder and key:
        folder = _detect_folder(ext.name, spec, check)
        if folder:
            ext.config[key] = folder
    if not folder:
        return False
    try:
        return (Path(str(folder)) / check).is_file()
    except OSError:
        return False


def install_ok(ext: "Extension") -> bool:
    """公开给「游戏」面板用：这个扩展的依赖装了没有。"""
    return _install_ok(ext)


@dataclass
class Extension:
    """manifest 的解析结果（未加载处理函数）。"""

    name: str
    version: str = ""
    description: str = ""
    kind: str = "tool"
    game: str = ""  # 非空 = 这是个「游戏脚本」扩展，值同时是 game-auto.lock 里的 game 名
    aliases: list[str] = field(default_factory=list)  # 「挂日常」时用来认是哪款游戏
    # 工具按需暴露：界面开关没开就不给（requires_ui），或者直接点名隐藏（hide_tools）
    requires_ui: str = ""
    hide_tools: list[str] = field(default_factory=list)
    # 「对话」模式下也给不给：只有明确声明 chat_safe 的扩展才进纯聊天
    chat_safe: bool = False
    platforms: list[str] = field(default_factory=list)
    install: dict = field(default_factory=dict)  # 非空 = 支持一键下载安装（services/installer.py）
    homepage: str = ""  # 官方下载页（游戏面板在没装时给链接）
    detect: dict = field(default_factory=dict)  # 只用于判断装没装（无 install 的扩展）
    api: int = API_VERSION
    enabled: bool = False
    error: str = ""
    env_prompt: str = ""
    config_spec: dict[str, dict] = field(default_factory=dict)
    config: dict[str, Any] = field(default_factory=dict)
    tools: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)

    def public(self) -> dict:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "kind": self.kind,
            "game": self.game,
            "install": self.install or None,
            "installed": _install_ok(self),
            "homepage": self.homepage,
            "api": self.api,
            "enabled": self.enabled,
            "platforms": list(self.platforms),
            "error": self.error,
            "env_prompt": bool(self.env_prompt),
            "tools": [t.get("name", "") for t in self.tools],
            "events": [
                {"type": e.get("type"), "interval": e.get("interval", 0)}
                for e in self.events
            ],
            "config": [
                {
                    "key": key,
                    "label": str(spec.get("label") or key),
                    "hint": str(spec.get("hint") or ""),
                    "type": spec.get("type", "string"),
                    "default": spec.get("default"),
                    "value": self.config.get(key, spec.get("default")),
                    "hidden": bool(spec.get("hidden")),
                    "feature": bool(spec.get("feature")),
                    # 标了 game_panel 的任务参数（刷图/吃药的次数等）归「游戏」面板管，
                    # 「扩展」面板要跳过它们，否则两边出现同一批输入框（2026-11-21 用户反馈）。
                    "game_panel": bool(spec.get("game_panel")),
                }
                for key, spec in self.config_spec.items()
            ],
        }


class ExtContext:
    """交给扩展处理函数的上下文。"""

    def __init__(self, runtime: ExtensionRuntime, bridge=None) -> None:
        self.name = runtime.name
        self.config = dict(runtime.config)
        self.data_dir = runtime.data_dir
        self._bridge = bridge
        self.log = logging.getLogger(f"ext.{runtime.name}")

    def say(self, text: str) -> bool:
        """主动开口：以她的人设起一轮对话。正在回复时返回 False（事件下个周期再试）。"""
        if self._bridge is None:
            self.log.warning("没有宿主，say() 被忽略：%s", text[:40])
            return False
        return self._bridge.proactive(str(text), source=self.name)

    @property
    def bridge(self):
        """宿主 Bridge（没有宿主时是 None）。

        公开入口是给「需要问宿主一件事」的扩展用的：桌宠那几个工具要把命令推给窗口、
        等主人点选项，`say()` 那种单向能力不够。拿不到就当能力不存在，别抛异常。
        """
        return self._bridge

    def path(self, name: str) -> Path:
        """扩展自己的数据文件路径（目录自动建好）。"""
        assert self.data_dir is not None
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return self.data_dir / name


# —— 开关与配置 ——


def _read_state() -> dict[str, dict]:
    try:
        raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    state: dict[str, dict] = {}
    for key, value in raw.items():
        if isinstance(value, bool):  # 老格式：{name: true}
            state[str(key)] = {"enabled": value, "config": {}}
        elif isinstance(value, dict):
            config = value.get("config")
            state[str(key)] = {
                "enabled": bool(value.get("enabled")),
                "config": dict(config) if isinstance(config, dict) else {},
            }
    return state


def _write_state(state: dict[str, dict]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, STATE_FILE)


def is_enabled(name: str) -> bool:
    """只读扩展开关，不加载扩展代码。"""
    return bool(_read_state().get(name, {}).get("enabled"))


def extension_data_dir(name: str) -> Path:
    return EXT_DIR / name / "data"


def set_enabled(name: str, enabled: bool) -> None:
    state = _read_state()
    entry = state.setdefault(name, {"enabled": False, "config": {}})
    entry["enabled"] = bool(enabled)
    _write_state(state)
    if name == "windows_mcp":
        from services import desktop_policy

        desktop_policy.revoke()


def _clean_value(spec: dict, raw: Any) -> Any:
    kind = str(spec.get("type") or "string")
    if kind == "bool":
        if isinstance(raw, str):
            return raw.strip().lower() in {"1", "true", "yes", "on"}
        return bool(raw)
    if kind == "number":
        number = float(raw)
        low, high = spec.get("min"), spec.get("max")
        if low is not None:
            number = max(float(low), number)
        if high is not None:
            number = min(float(high), number)
        return int(number) if float(number).is_integer() else number
    text = str(raw)
    return text[: int(spec.get("max_length") or 2000)]


def set_config(name: str, values: dict, spec: dict[str, dict]) -> tuple[dict, list[str]]:
    """按 manifest 声明校验并保存；返回 (新配置, 错误)。"""
    state = _read_state()
    entry = state.setdefault(name, {"enabled": False, "config": {}})
    merged = dict(entry.get("config") or {})
    errors: list[str] = []
    for key, raw in (values or {}).items():
        declaration = spec.get(key)
        if declaration is None:
            errors.append(f"没有这个配置项：{key}")
            continue
        if declaration.get("type") not in CONFIG_TYPES:
            errors.append(f"{key} 的类型写错了")
            continue
        try:
            merged[key] = _clean_value(declaration, raw)
        except (TypeError, ValueError):
            errors.append(f"{key} 的值不对：{raw!r}")
    entry["config"] = merged
    _write_state(state)
    return merged, errors


# —— 发现 ——


def _valid_name(name: str) -> bool:
    return bool(name) and "/" not in name and "\\" not in name and name not in {".", ".."}


def _parse_features(raw: Any) -> dict[str, dict]:
    """把 manifest 的 features 转成 config_spec 条目（bool + hidden + feature）。"""
    if not isinstance(raw, list):
        return {}
    spec: dict[str, dict] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip()
        if not key:
            continue
        spec[key] = {
            "label": str(item.get("label") or key),
            "hint": str(item.get("hint") or ""),
            "type": "bool",
            "default": bool(item.get("default", True)),
            "hidden": True,
            "feature": True,
        }
    return spec


def _parse_config_spec(raw: Any) -> dict[str, dict]:
    if not isinstance(raw, dict):
        return {}
    spec: dict[str, dict] = {}
    for key, declaration in raw.items():
        if not isinstance(declaration, dict):
            continue
        spec[str(key)] = declaration
    return spec


def discover() -> list[Extension]:
    """扫描目录，返回所有扩展（含未启用的）；坏 manifest 记 error 不抛。"""
    if not EXT_DIR.is_dir():
        return []
    state = _read_state()
    found: list[Extension] = []
    for folder in sorted(EXT_DIR.iterdir()):
        if not folder.is_dir() or not _valid_name(folder.name):
            continue
        entry = state.get(folder.name, {"enabled": False, "config": {}})
        ext = Extension(name=folder.name, enabled=bool(entry.get("enabled")))
        try:
            # utf-8-sig：manifest 被人用记事本 / PowerShell Set-Content 改过会带 BOM，
            # 普通 utf-8 读会直接抛，整个扩展就"消失"了（2026-11-16 就这么踩过一次）
            data = json.loads((folder / MANIFEST).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            ext.error = f"读不到 {MANIFEST}：{exc}"
            found.append(ext)
            continue
        if not isinstance(data, dict):
            ext.error = "manifest 不是一个 JSON 对象"
            found.append(ext)
            continue
        ext.version = str(data.get("version") or "")
        ext.description = str(data.get("description") or "")
        ext.kind = str(data.get("kind") or "tool")
        ext.game = str(data.get("game") or "").strip()
        # 「挂日常」这种泛话要能认到是哪款游戏：manifest 里写 aliases（如 ["明日方舟","方舟"]）。
        # 不写也没关系——只有一个游戏脚本时照样能直接跑；有多个又说不清就让模型去问。
        raw_aliases = data.get("aliases") or []
        ext.aliases = [str(item).strip() for item in raw_aliases if str(item).strip()]
        # 工具按需暴露：requires_ui 指向 ui.json 里的一个开关（如 pet_enabled），
        # hide_tools 是直接点名的黑名单（语义打架或纯语法糖的工具）。
        ext.requires_ui = str(data.get("requires_ui") or "").strip()
        raw_hide = data.get("hide_tools") or []
        ext.hide_tools = [str(item).strip() for item in raw_hide if str(item).strip()]
        # 「对话」模式（纯聊天）要不要这些工具：只有明确写 chat_safe: true 的才进
        ext.chat_safe = bool(data.get("chat_safe"))
        raw_platforms = data.get("platforms") or []
        if isinstance(raw_platforms, list):
            ext.platforms = [str(item).strip().lower() for item in raw_platforms if str(item).strip()]
        ext.install = _parse_install(data.get("install"), ext.name)
        ext.homepage = str(data.get("homepage") or "").strip()
        ext.detect = _parse_detect(data.get("detect"))
        try:
            ext.api = int(data.get("api") or API_VERSION)
        except (TypeError, ValueError):
            ext.api = -1
        if ext.api != API_VERSION:
            ext.error = f"需要 api {API_VERSION}，这份是 {data.get('api')!r}"
            found.append(ext)
            continue
        ext.env_prompt = str(data.get("envPrompt") or "").strip()
        ext.config_spec = _parse_config_spec(data.get("config"))
        # features：面板上的开关。塞进 config_spec 但标 hidden + feature ——
        # 这样存/取/校验全都复用现有那套，只是「扩展」面板不渲染它们。
        for key, declaration in _parse_features(data.get("features")).items():
            if key not in ext.config_spec:
                ext.config_spec[key] = declaration
        stored = entry.get("config") or {}
        ext.config = {
            key: stored.get(key, spec.get("default"))
            for key, spec in ext.config_spec.items()
        }
        _autofill_detected(ext, folder)
        tools = data.get("tools") or []
        if isinstance(tools, list):
            for item in tools:
                if isinstance(item, dict) and item.get("name"):
                    ext.tools.append(item)
                else:
                    ext.error = ext.error or "tools 里有一项缺少 name"
        events = data.get("events") or []
        if isinstance(events, list):
            for item in events:
                if not isinstance(item, dict):
                    continue
                kind = str(item.get("type") or "")
                if kind not in EVENT_TYPES:
                    ext.error = ext.error or f"不认识的事件类型：{kind!r}"
                    continue
                if kind == "every" and float(item.get("interval") or 0) <= 0:
                    ext.error = ext.error or "every 事件要写 interval（秒）"
                    continue
                ext.events.append(item)
        if ext.platforms and sys.platform.lower() not in ext.platforms:
            ext.enabled = False
            ext.error = f"当前系统（{sys.platform}）不支持此扩展（仅支持 {', '.join(ext.platforms)}）"
        if not ext.tools and not ext.events:
            ext.error = ext.error or "manifest 里既没有 tools 也没有 events"
        found.append(ext)
    return found


def _load_handler(folder: Path, spec: str) -> Callable[..., Any]:
    file_part, _, func_name = spec.partition(":")
    if not file_part or not func_name:
        raise ValueError(f"handler 写法要像 'weather.py:get_weather'，实际是 {spec!r}")
    target = (folder / file_part).resolve()
    if folder.resolve() not in target.parents or not target.is_file():
        raise ValueError(f"handler 文件不存在或越界：{file_part}")
    module_name = f"mineagent_ext_{folder.name}_{abs(hash(str(target))) % 100000}"
    module_spec = importlib.util.spec_from_file_location(module_name, target)
    if module_spec is None or module_spec.loader is None:
        raise ValueError(f"加载不了 {file_part}")
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    func = getattr(module, func_name, None)
    if not callable(func):
        raise ValueError(f"{file_part} 里没有可调用的 {func_name}")
    return func


def load_runtimes() -> list[ExtensionRuntime]:
    """加载所有已启用扩展的工具和事件；单个扩展坏掉只跳过它。"""
    runtimes: list[ExtensionRuntime] = []
    seen_tools: set[str] = set()
    for ext in discover():
        if not ext.enabled or ext.error or (not ext.tools and not ext.events):
            continue
        folder = EXT_DIR / ext.name
        runtime = ExtensionRuntime(
            name=ext.name,
            version=ext.version,
            description=ext.description,
            game=ext.game,
            aliases=list(ext.aliases),
            requires_ui=ext.requires_ui,
            hide_tools=list(ext.hide_tools),
            chat_safe=bool(ext.chat_safe),
            env_prompt=ext.env_prompt,
            config=ext.config,
            config_spec=ext.config_spec,
            data_dir=extension_data_dir(ext.name),
        )
        for item in ext.tools:
            name = str(item.get("name") or "")
            if not name or name in seen_tools:
                logger.warning("扩展 %s 的工具名重复，跳过：%s", ext.name, name)
                continue
            try:
                handler = _load_handler(folder, str(item.get("handler") or ""))
            except (ValueError, OSError, ImportError) as exc:
                logger.warning("扩展 %s 的工具 %s 加载失败：%s", ext.name, name, exc)
                continue
            params = item.get("parameters")
            declared = item.get("required")
            raw_risk = str(item.get("risk") or "safe").strip().lower()
            risk = raw_risk if raw_risk in TOOL_RISK_LEVELS else "safe"
            runtime.tools.append(
                ExtensionTool(
                    ext=ext.name,
                    name=name,
                    description=str(item.get("description") or "")[:400],
                    parameters={str(k): str(v) for k, v in (params or {}).items()}
                    if isinstance(params, dict)
                    else {},
                    handler=handler,
                    # 不写 required = 旧行为（全部必填）；写了就照它来
                    required=[str(key) for key in declared]
                    if isinstance(declared, list)
                    else None,
                    risk=risk,
                )
            )
            seen_tools.add(name)
        for item in ext.events:
            try:
                handler = _load_handler(folder, str(item.get("handler") or ""))
            except (ValueError, OSError, ImportError) as exc:
                logger.warning("扩展 %s 的事件加载失败：%s", ext.name, exc)
                continue
            runtime.events.append(
                LoadedEvent(
                    type=str(item.get("type")),
                    interval=float(item.get("interval") or 0),
                    handler=handler,
                )
            )
        for tool in runtime.tools:
            tool.ctx = runtime.ctx()
        runtimes.append(runtime)
    if runtimes:
        logger.info(
            "已加载扩展：%s",
            "、".join(
                f"{r.name}({len(r.tools)} 工具/{len(r.events)} 事件)" for r in runtimes
            ),
        )
    return runtimes


def env_prompt(runtimes: list[ExtensionRuntime]) -> str:
    """把所有扩展的环境说明拼成一段，注入 system 提示词。"""
    parts = []
    for runtime in runtimes:
        if runtime.env_prompt:
            parts.append(f"### {runtime.name}\n{runtime.env_prompt}")
    if not parts:
        return ""
    header = (
        "## 你的扩展能力\n\n"
        "以「（事件·来源）」开头的消息不是 master 说的，是系统事件（到点、外部变化）。"
        "遇到这种消息，用你自己的口吻回应或提醒 master，不要当成他在提问。"
    )
    return header + "\n\n" + "\n\n".join(parts)


def bind_bridge(runtimes: list[ExtensionRuntime], bridge) -> None:
    """把宿主接进每个工具的 ctx（工具调用时要用 say）。"""
    for runtime in runtimes:
        for tool in runtime.tools:
            tool.ctx = runtime.ctx(bridge)


def overview() -> dict:
    items = [ext.public() for ext in discover()]
    return {
        "dir": str(EXT_DIR),
        "api": API_VERSION,
        "items": items,
        "enabled_count": sum(1 for i in items if i["enabled"]),
        "manifest_example": {
            "api": 1,
            "kind": "tool",
            "version": "1",
            "description": "示例扩展",
            "envPrompt": "当 master 要打招呼时，调用 hello_ext。",
            "config": {"who": {"label": "默认对象", "type": "string", "default": "master"}},
            "events": [{"type": "every", "interval": 60, "handler": "ext.py:tick"}],
            "tools": [
                {
                    "name": "hello_ext",
                    "description": "打个招呼",
                    "parameters": {"who": "对象"},
                    "handler": "ext.py:hello",
                }
            ],
        },
    }
