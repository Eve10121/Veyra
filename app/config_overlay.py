r"""界面里改的配置：存在 `data\config\` 下，覆盖 `app\.env`。

优先级（高 → 低）：

    环境变量  >  data\config\settings.json  >  app\.env

环境变量这一层由 `Settings.load()` 自己合并（既有规则，不动）；这里只负责再叠一层
**可写**的覆盖文件。三条约束：

1. 不写 `.env`——里面有真实 key，升级时也不该被程序改写；
2. 升级只换程序目录、`data\` 不动，所以设置不会丢；
3. 文件不存在时行为与以前**完全一致**（测试和其他入口不受影响）。

敏感项（api_key / vision_api_key）单独放 `data\config\secret.json`，
读出来只用于装配，永远不进日志、也不原样回给页面（只给掩码）。
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

from agent_core import proxy as net_proxy

logger = logging.getLogger("config_overlay")

SETTINGS_FILE = "settings.json"
SECRET_FILE = "secret.json"
PROFILES_FILE = "profiles.json"

# 界面能改、并且可以热切换的字段（其余字段只认 .env）
EDITABLE: dict[str, type] = {
    "model": str,
    "vision_model": str,
    "base_url": str,
    "temperature": float,
    "max_tokens": int,
    "thinking": str,
    # 上下文（Personal 面板）
    "context_window": int,
    "max_history_turns": int,
    "history_char_budget": int,
    "memory_archive_ratio": float,
    # 按条数归档（>0 时取代 token 比例判据；界面上「记忆 → 归档」改的就是它）
    "memory_summary_every": int,
    # 摘要最多留多少字（界面上「记忆 → 归档 → 摘要字数上限」）
    "summary_max_chars": int,
    # 摘要专用接口（副 API）
    "summary_base_url": str,
    "summary_model": str,
    # 联网搜索专用接口（留空 = 先用摘要那套、再退到聊天那套）
    "search_base_url": str,
    # 混合语义记忆检索（默认关闭，开启后使用 OpenAI 兼容 /v1/embeddings）
    "embedding_enabled": bool,
    "embedding_base_url": str,
    "embedding_model": str,
    # Jev 决策小模型（默认关闭，开启后走 OpenRouter / TypeSafe / 中转站 System One 接口）
    "decision_enabled": bool,
    "decision_base_url": str,
    "decision_model": str,
    "decision_threshold": float,
    "decision_timeout": float,
    # 2026-11-28：原生搜索（DeepSeek Anthropic 服务端工具）的三项开关。
    # backend 传 "no-native" 可关掉这一层；base_url/model 留空用官方默认。
    "search_tool_backend": str,
    "search_tool_base_url": str,
    "search_tool_model": str,
    # 主人怎么称呼（系统提示里那段【关于X】用的；**可以留空** —— 留空就不注入，
    # 称呼只写在人设提示词里，2026-11-22 用户要求）
    "owner_name": str,
    "owner_title": str,
    # 模型网络代理（system / direct / custom）
    "proxy_mode": str,
    "proxy_url": str,
}

# 敏感项：单独文件，永远不回显原文
SECRET_KEYS = (
    "api_key",
    "vision_api_key",
    "summary_api_key",
    "search_api_key",
    "embedding_api_key",
    "decision_api_key",
    "mirrorchyan_cdk",
)

THINKING_CHOICES = ("disabled", "enabled", "auto")

# 兼容 OpenAI Chat Completions 的常见服务商预设；仅用于开始页提示，不覆盖用户配置。
# 模型名会过期 —— 这里的每个列表都是 2026-11-15 逐个按官方文档（或接口实测）核对过的，
# 不是当年手抄的快照。改之前请先查一遍再动，别照抄旧名字：
#   DeepSeek    GET https://api.deepseek.com/v1/models（实测 200）
#   Qwen        https://www.alibabacloud.com/help/zh/model-studio/what-is-model-studio
#   Kimi        https://platform.kimi.com/docs/models
#   GLM         https://docs.bigmodel.cn/cn/guide/models/vlm/glm-5.3-flash
#   Doubao      https://docs.volcengine.com/docs/ark/responses-api-text-generation
#   MiniMax     https://platform.minimax.cn/docs/guides/text-generation
#   StepFun     https://platform.stepfun.ai/docs/en/quickstart/overview
#   千帆        https://cloud.baidu.com/doc/qianfan/s/wmh4sv6ya
#   OpenAI      https://developers.openai.com/api/docs/models/gpt-5.6-luna
#   Gemini      https://ai.google.dev/gemini-api/docs/models
#   xAI         https://docs.x.ai/developers/grok-4-7
#   OpenRouter  https://openrouter.ai/api/v1/models（实测 200）
PROVIDERS: list[dict[str, Any]] = [
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        # 2026-11-15 按官方 GET /v1/models 核对过：只剩这两个
        # （deepseek-chat / deepseek-reasoner 已下线）
        "models": ["deepseek-flash", "deepseek-v4-pro"],
    },
    {
        "id": "qwen",
        "name": "通义千问（Qwen）",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": ["qwen3.8-max", "qwen3.8-flash", "qwen3.7-plus"],
    },
    {
        "id": "kimi",
        "name": "月之暗面（Kimi）",
        "base_url": "https://api.moonshot.cn/v1",
        "models": ["kimi-k3.1-pro", "kimi-k3", "kimi-k2.7-code"],
    },
    {
        "id": "glm",
        "name": "智谱（GLM）",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "models": ["glm-5.3", "glm-5.3-flash", "glm-5.3-flashx"],
    },
    {
        "id": "doubao",
        "name": "豆包（Doubao）",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "models": ["doubao-seed-2-1-pro-260915"],
    },
    {
        "id": "minimax",
        "name": "MiniMax",
        "base_url": "https://api.minimaxi.com/v1",
        "models": ["MiniMax-M3.1-Flash", "MiniMax-M3"],
    },
    {
        "id": "stepfun",
        "name": "阶跃星辰（StepFun）",
        "base_url": "https://api.stepfun.com/v1",
        "models": ["step-3.7-flash"],
    },
    {
        "id": "qianfan",
        "name": "百度千帆",
        "base_url": "https://qianfan.baidubce.com/v2",
        "models": ["ernie-5.5-flash-preview", "ernie-light-dt-1.0"],
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        # 2026-11-15 按 https://openrouter.ai/api/v1/models 核对过
        "models": ["deepseek/deepseek-v4.1-flash", "anthropic/claude-sonnet-5.5"],
    },
    {
        "id": "opencode",
        "name": "OpenCode",
        # 订阅制 Go 额度：baseURL **必须带 /go**
        #   /inference/openai/v1     → 按量付费，扣余额（余额为 0 会 402）
        #   /inference/go/openai/v1  → 扣 Go 订阅额度（用这条）
        # DeepSeek 两个模型要求 Console › Settings › Privacy › Regions 选 Global，
        # 否则报 "This Go model requires Global regions"；GLM / Kimi 不需要。
        "base_url": "https://opencode.ai/inference/go/openai/v1",
        # 免费档（*-free / big-pickle）只在 OpenCode 客户端内可用，外部会 403，
        # 所以这里只列付费档。
        "models": ["deepseek-v4.1-flash", "glm-5.3-flash", "kimi-k3"],
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-5.6-luna", "gpt-5.6-sol"],
    },
    {
        "id": "gemini",
        "name": "Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "models": ["gemini-3.8-flash"],
    },
    {
        "id": "xai",
        "name": "xAI",
        "base_url": "https://api.x.ai/v1",
        "models": ["grok-4.7"],
    },
    {"id": "custom", "name": "自定义兼容接口", "base_url": "", "models": []},
]


def config_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "config"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict[str, Any]) -> None:
    """原子写：同目录临时文件 + os.replace，写一半断电也不会留下坏文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# —— 校验 ——


def clean(updates: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """挑出可改字段并做类型/范围校验，返回 (干净的值, 错误列表)。"""
    values: dict[str, Any] = {}
    errors: list[str] = []
    for key, raw in (updates or {}).items():
        if raw is None:
            continue  # null 表示「这项不改」，不是把字符串 "None" 写进去
        if key in SECRET_KEYS or key == "api_key":
            continue  # 敏感项走 save_secret，不混进来
        if key not in EDITABLE:
            errors.append(f"不支持修改这个配置：{key}")
            continue
        want = EDITABLE[key]
        try:
            if want is bool:
                if isinstance(raw, bool):
                    value = raw
                elif isinstance(raw, (int, float)):
                    value = bool(raw)
                else:
                    norm = str(raw).strip().lower()
                    if norm in {"1", "true", "yes", "on"}:
                        value = True
                    elif norm in {"0", "false", "no", "off", ""}:
                        value = False
                    else:
                        raise ValueError("invalid bool")
            elif want is float:
                value = float(raw)
            elif want is int:
                value = int(float(raw))
            else:
                value = str(raw).strip()
        except (TypeError, ValueError):
            errors.append(f"{key} 的格式不对")
            continue

        if key == "model":
            if not value or len(value) > 128 or any(ch.isspace() for ch in value):
                errors.append("模型名不能为空、不能含空格（最长 128 字）")
                continue
        elif key == "base_url":
            if not value.lower().startswith(("http://", "https://")):
                errors.append("接口地址要以 http:// 或 https:// 开头")
                continue
            value = value.rstrip("/")
        elif key == "summary_base_url":
            if value and not value.lower().startswith(("http://", "https://")):
                errors.append("摘要接口地址要以 http:// 或 https:// 开头（留空 = 用聊天那套）")
                continue
            value = value.rstrip("/")
        elif key == "summary_model":
            if len(value) > 128 or any(ch.isspace() for ch in value):
                errors.append("摘要模型名不能含空格（最长 128 字）")
                continue
        elif key == "search_base_url":
            if value and not value.lower().startswith(("http://", "https://")):
                errors.append("搜索接口地址要以 http:// 或 https:// 开头（留空 = 跟摘要/聊天那套）")
                continue
            value = value.rstrip("/")
        elif key == "embedding_base_url":
            if value and not value.lower().startswith(("http://", "https://")):
                errors.append("向量接口地址要以 http:// 或 https:// 开头（留空 = 复用摘要/聊天接口）")
                continue
            value = value.rstrip("/")
        elif key == "embedding_model":
            if len(value) > 128 or any(ch.isspace() for ch in value):
                errors.append("向量模型名不能含空格（最长 128 字）")
                continue
        elif key == "decision_base_url":
            if value and not value.lower().startswith(("http://", "https://")):
                errors.append("决策接口地址要以 http:// 或 https:// 开头（留空 = 默认 OpenRouter）")
                continue
            value = value.rstrip("/")
        elif key == "decision_model":
            if len(value) > 128 or any(ch.isspace() for ch in value):
                errors.append("决策模型名不能含空格（最长 128 字）")
                continue
        elif key == "decision_threshold":
            if not 0.1 <= value <= 0.95:
                errors.append("决策置信度阈值要在 0.1 ~ 0.95 之间")
                continue
        elif key == "decision_timeout":
            if not 0.5 <= value <= 30.0:
                errors.append("决策超时要在 0.5 ~ 30 秒之间")
                continue
        elif key == "owner_name":
            # 可以留空：留空 = 不注入「你叫 X」，称呼只在人设提示词里写
            if len(value) > 16:
                errors.append("主人名字太长了（最长 16 字）")
                continue
        elif key == "owner_title":
            # 同上：留空 = 不注入「你叫她 X」
            if len(value) > 16:
                errors.append("你对她的称呼太长了（最长 16 字）")
                continue
        elif key == "vision_model":
            if len(value) > 128:
                errors.append("看图模型名太长")
                continue
        elif key == "temperature":
            if not 0.0 <= value <= 2.0:
                errors.append("temperature 要在 0 ~ 2 之间")
                continue
        elif key == "max_tokens":
            if not 1 <= value <= 32768:
                errors.append("max_tokens 要在 1 ~ 32768 之间")
                continue
        elif key == "thinking":
            if value not in THINKING_CHOICES:
                errors.append("thinking 只能是 disabled / enabled / auto")
                continue
        elif key == "context_window":
            if not 8000 <= value <= 2000000:
                errors.append("上下文窗口要在 8000 ~ 2000000 tokens 之间")
                continue
        elif key == "max_history_turns":
            if not 1 <= value <= 10000:
                errors.append("每轮最多带的轮数要在 1 ~ 10000 之间（0 会变成只带人设、丢掉全部历史）")
                continue
        elif key == "history_char_budget":
            if not 0 <= value <= 1000000:
                errors.append("字数保险丝要在 0 ~ 1000000 之间（0 = 关闭）")
                continue
        elif key == "memory_archive_ratio":
            if not 0.05 <= value <= 0.95:
                errors.append("归档触发比例要在 5% ~ 95% 之间")
                continue
        elif key == "memory_summary_every":
            if not 2 <= value <= 1000:
                errors.append("每 N 条归档要在 2 ~ 1000 之间")
                continue
        elif key == "summary_max_chars":
            if not 80 <= value <= 8000:
                errors.append("摘要字数上限要在 80 ~ 8000 之间")
                continue
        elif key == "proxy_mode":
            value = value.lower()
            if value not in net_proxy.MODES:
                errors.append("proxy_mode 只能是 system / direct / custom")
                continue
        elif key == "proxy_url":
            clean_url, err = net_proxy.validate_proxy_url(value)
            if err:
                errors.append(err)
                continue
            value = clean_url
        values[key] = value
    return values, errors


# —— 读写 ——


def load_overrides(data_dir: Path) -> dict[str, Any]:
    """读覆盖层；坏文件/未知字段一律忽略，保证「没有文件 = 老行为」。"""
    stored, _ = clean(_read_json(config_dir(data_dir) / SETTINGS_FILE))
    return stored


def write_overrides(data_dir: Path, overrides: dict[str, Any]) -> dict[str, Any]:
    """整份替换覆盖层；空字典就把文件删掉（回到 .env）。"""
    values, errors = clean(overrides)
    if errors:
        raise ValueError("；".join(errors))
    path = config_dir(data_dir) / SETTINGS_FILE
    if values:
        _write_json(path, values)
    else:
        try:
            path.unlink()
        except OSError:
            pass
    return values


def load_secret(data_dir: Path) -> dict[str, str]:
    raw = _read_json(config_dir(data_dir) / SECRET_FILE)
    return {
        key: str(raw[key])
        for key in SECRET_KEYS
        if isinstance(raw.get(key), str) and raw.get(key)
    }


def save_secret(data_dir: Path, updates: dict[str, Any]) -> dict[str, str]:
    """空字符串 = 删掉这一项，回退到 .env 里的值。"""
    path = config_dir(data_dir) / SECRET_FILE
    data = dict(_read_json(path))
    for key in SECRET_KEYS:
        if key not in (updates or {}):
            continue
        value = str(updates[key] or "").strip()
        if value:
            data[key] = value
        else:
            data.pop(key, None)
    if data:
        _write_json(path, data)
    else:
        try:
            path.unlink()
        except OSError:
            pass
    return load_secret(data_dir)


def write_secret(data_dir: Path, secret: dict[str, Any]) -> dict[str, str]:
    """整份替换敏感项；空字典就把文件删掉。"""
    data = {
        key: str(value).strip()
        for key, value in (secret or {}).items()
        if key in SECRET_KEYS and str(value).strip()
    }
    path = config_dir(data_dir) / SECRET_FILE
    if data:
        _write_json(path, data)
    else:
        try:
            path.unlink()
        except OSError:
            pass
    return data


# —— 服务商档案：每家一套「地址 / 模型 / key」，切来切去不用重填 ——
#
# 存在 data\config\profiles.json（data\ 已 gitignore，和 secret.json 同级同风险）：
#   {"profiles": {"<地址>": {"base_url","model","updated"}}, "keys": {"<地址>": "<key>"}}
# 键是接口地址去掉尾部斜杠 —— 同一家就是同一个档案，换端口/换中转站各自独立。


def profile_key(base_url: str) -> str:
    return (base_url or "").strip().rstrip("/")


def mask_key(key: str) -> str:
    key = key or ""
    if len(key) > 8:
        return f"{key[:4]}…{key[-4:]}"
    return "***" if key else "(未设置)"


def _load_profile_store(data_dir: Path) -> dict[str, dict]:
    raw = _read_json(config_dir(data_dir) / PROFILES_FILE)
    profiles = raw.get("profiles")
    keys = raw.get("keys")
    return {
        "profiles": dict(profiles) if isinstance(profiles, dict) else {},
        "keys": dict(keys) if isinstance(keys, dict) else {},
    }


def load_profiles(data_dir: Path) -> dict[str, dict[str, Any]]:
    """给页面看的档案表：key 只给掩码，绝不下发明文。"""
    store = _load_profile_store(data_dir)
    out: dict[str, dict[str, Any]] = {}
    for name, item in store["profiles"].items():
        if not isinstance(item, dict):
            continue
        base = str(item.get("base_url") or name or "").strip()
        if not base:
            continue
        key = str(store["keys"].get(name) or "")
        out[profile_key(base)] = {
            "base_url": base,
            "model": str(item.get("model") or ""),
            "has_key": bool(key),
            "masked_key": mask_key(key),
            "updated": str(item.get("updated") or ""),
        }
    return out


def profile_key_for(data_dir: Path, base_url: str) -> str:
    """这一家档案里存的 key（明文，只在服务端用，不进 API 响应）。"""
    return str(_load_profile_store(data_dir)["keys"].get(profile_key(base_url)) or "")


def save_profile(
    data_dir: Path, base_url: str, model: str, api_key: str | None = None
) -> dict[str, Any]:
    """记下这一家的地址 / 模型 /（可选）key；api_key 为空表示沿用档案里原来的。"""
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return {}
    name = profile_key(base)
    store = _load_profile_store(data_dir)
    item = store["profiles"].get(name)
    item = dict(item) if isinstance(item, dict) else {}
    item.update(
        {
            "base_url": base,
            "model": (model or "").strip(),
            "updated": datetime.now().isoformat(timespec="seconds"),
        }
    )
    store["profiles"][name] = item
    key = (api_key or "").strip()
    if key:
        store["keys"][name] = key
    _write_json(config_dir(data_dir) / PROFILES_FILE, store)
    return item


def seed_active_profile(data_dir: Path, settings) -> None:
    """把「当前正在用」的这套配置记成一份档案（没有才写）。

    否则升级上来的第一次，当前这套（比如某个中转站）不在档案里 ——
    切到别家再切回来就得重填 key。写失败只记日志，不影响启动。
    """
    base = (settings.base_url or "").strip().rstrip("/")
    model = (settings.model or "").strip()
    if not base or not model:
        return
    if profile_key(base) in load_profiles(data_dir):
        return
    try:
        save_profile(data_dir, base, model, settings.api_key)
    except OSError as exc:
        logger.warning("启动时没能记住当前配置：%s", exc)


def pick_key(
    data_dir: Path,
    *,
    base_url: str,
    current_base_url: str,
    current_key: str = "",
    provided: str = "",
) -> tuple[str, str]:
    """决定这次保存之后「生效的 key」，返回 (key, 错误文案)。

    - 页面填了 key：用它（保存时会顺手记进这一家的档案）
    - 地址没变：沿用当前 key（页面上「留空 = 不修改」的语义）
    - 地址变了：用**这家档案里存过的** key；没有就报错，
      免得拿上一家的 key 去打新地址（§20 那个安全阀的服务端版本）
    """
    provided = (provided or "").strip()
    if provided:
        return provided, ""
    if profile_key(base_url) == profile_key(current_base_url):
        return current_key or "", ""
    saved = profile_key_for(data_dir, base_url)
    if saved:
        return saved, ""
    return "", "换了服务商，请填这一家的 API Key"



# —— 应用 ——


def apply(settings, overrides: dict[str, Any], secret: dict[str, str] | None = None):
    """把覆盖层 + 敏感项叠到 Settings 上，返回新的 Settings（不改原对象）。"""
    changes: dict[str, Any] = {}
    for key, value in (overrides or {}).items():
        if key in EDITABLE and getattr(settings, key, None) != value:
            changes[key] = value
    for key, value in (secret or {}).items():
        if key in SECRET_KEYS and hasattr(settings, key) and getattr(settings, key, None) != value:
            changes[key] = value
    return replace(settings, **changes) if changes else settings


def apply_for_workspace(settings, workspace: Path):
    """各个入口（chat_web / chat_local / main）统一的用法：读 <workspace>\\data 再应用。"""
    data_dir = Path(workspace) / "data"
    return apply(settings, load_overrides(data_dir), load_secret(data_dir))


def describe(settings, data_dir: Path) -> dict[str, Any]:
    """给页面看的配置（不含任何密钥原文）。"""
    overrides = load_overrides(data_dir)
    secret = load_secret(data_dir)
    key = settings.api_key or ""
    masked_key = mask_key(key)
    return {
        "model": settings.model,
        "vision_model": settings.vision_model,
        "base_url": settings.base_url,
        "temperature": settings.temperature,
        "max_tokens": settings.max_tokens,
        "thinking": settings.thinking,
        # 上下文（Personal 面板用）
        "context_window": settings.context_window,
        "max_history_turns": settings.max_history_turns,
        "history_char_budget": settings.history_char_budget,
        "memory_archive_ratio": settings.memory_archive_ratio,
        "memory_summary_every": settings.memory_summary_every,
        "summary_max_chars": settings.summary_max_chars,
        "api_key": masked_key,
        "has_key": bool(settings.api_key),
        "key_source": "data\\config" if "api_key" in secret else ".env",
        # 摘要专用接口（副 API）；地址留空 = 用聊天那套
        "summary_base_url": settings.summary_base_url,
        "summary_model": settings.summary_model,
        "summary_api_key": mask_key(settings.summary_api_key),
        "has_summary_key": bool(settings.summary_api_key),
        # 混合语义记忆检索（默认关闭）
        "embedding_enabled": bool(getattr(settings, "embedding_enabled", False)),
        "embedding_base_url": str(getattr(settings, "embedding_base_url", "") or ""),
        "embedding_model": str(getattr(settings, "embedding_model", "text-embedding-3-small") or ""),
        "embedding_api_key": mask_key(str(getattr(settings, "embedding_api_key", "") or "")),
        "has_embedding_key": bool(getattr(settings, "embedding_api_key", "")),
        # Jev 决策小模型（默认关闭）
        "decision_enabled": bool(getattr(settings, "decision_enabled", False)),
        "decision_base_url": str(
            getattr(settings, "decision_base_url", "https://openrouter.ai/api/v1") or ""
        ),
        "decision_model": str(
            getattr(settings, "decision_model", "typesafe/jev-1.14") or ""
        ),
        "decision_threshold": float(getattr(settings, "decision_threshold", 0.65) or 0.65),
        "decision_timeout": float(getattr(settings, "decision_timeout", 3.0) or 3.0),
        "decision_api_key": mask_key(str(getattr(settings, "decision_api_key", "") or "")),
        "has_decision_key": bool(getattr(settings, "decision_api_key", "")),
        # 主人怎么称呼（系统提示里【关于X】那一段）
        "owner_name": settings.owner_name,
        "owner_title": settings.owner_title,
        # 哪些字段是被 data\config 覆盖的（排查时一眼看出「跟 .env 不一样」的原因）
        "overridden": sorted(overrides),
        "config_path": str(config_dir(data_dir)),
        # 每家存过的地址/模型/key 掩码：点 chip 时页面用这份还原，不用重填
        "profiles": load_profiles(data_dir),
        # 网络代理设置与探测到的系统代理
        "proxy_mode": net_proxy.normalize_mode(getattr(settings, "proxy_mode", "system")),
        "proxy_url": str(getattr(settings, "proxy_url", "") or ""),
        "detected_system_proxy": net_proxy.detect_system_proxy(),
    }
