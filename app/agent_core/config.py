"""配置：只依赖标准库，从 .env 和进程环境变量读取。

优先级：进程环境变量 > .env 文件 > 代码默认值。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

DEFAULT_SYSTEM_PROMPT = (
    "你是一个在 QQ 群里聊天的助手，说话自然、简洁，像真人一样。\n"
    "要求：\n"
    "1. 不要使用 Markdown 语法（不要用 **、#、```、表格），QQ 不渲染这些符号。\n"
    "2. 回答控制在 300 字以内，除非用户明确要求详细展开。\n"
    "3. 不要重复用户的提问，直接给答案。\n"
    "4. 不知道的事情就说不知道，不要编造。\n"
    "5. 不使用「作为一个 AI 助手」这类模板化开场白。"
)


class ConfigError(RuntimeError):
    """配置缺失或非法。"""


def parse_dotenv(text: str) -> dict[str, str]:
    """解析极简 .env：支持 KEY=VALUE、注释、引号、export 前缀。"""
    data: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        # 去掉行尾注释：仅当值没有被引号包裹时
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            hash_at = value.find(" #")
            if hash_at != -1:
                value = value[:hash_at].rstrip()
        data[key] = value
    return data


def load_env(env_path: str | os.PathLike[str] | None = None) -> dict[str, str]:
    """合并 .env 与 os.environ（后者优先）。"""
    merged: dict[str, str] = {}
    if env_path is not None:
        path = Path(env_path)
        if path.is_file():
            merged.update(parse_dotenv(path.read_text(encoding="utf-8")))
    merged.update({k: str(v) for k, v in os.environ.items()})
    return merged


def _str(env: Mapping[str, str], key: str, default: str = "") -> str:
    value = env.get(key, default)
    return value.strip() if isinstance(value, str) else default


def _int(env: Mapping[str, str], key: str, default: int) -> int:
    raw = _str(env, key)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} 必须是整数，当前值：{raw!r}") from exc


def _float(env: Mapping[str, str], key: str, default: float) -> float:
    raw = _str(env, key)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} 必须是数字，当前值：{raw!r}") from exc


_TRUE = {"1", "true", "yes", "y", "on", "是"}
_FALSE = {"0", "false", "no", "n", "off", "否"}


def _bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = _str(env, key).lower()
    if not raw:
        return default
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    raise ConfigError(f"{key} 必须是布尔值（true/false），当前值：{raw!r}")


def _csv(env: Mapping[str, str], key: str) -> tuple[str, ...]:
    raw = _str(env, key)
    if not raw:
        return ()
    return tuple(part.strip() for part in raw.split(",") if part.strip())


# 聊到这些词时才给时间，避免每句话都挂时间戳
DEFAULT_TIME_KEYWORDS: tuple[str, ...] = (
    "早饭",
    "早餐",
    "午饭",
    "午餐",
    "中饭",
    "晚饭",
    "晚餐",
    "夜宵",
    "宵夜",
    "几点",
    "几号",
    "星期几",
    "现在时间",
    "什么时候",
    "几点了",
    "上课",
    "下课",
    "上班",
    "下班",
    "加班",
    "早八",
    "睡觉",
    "起床",
    "熬夜",
    "通勤",
)


def completions_url(base_url: str) -> str:
    """把用户填的地址变成真正的请求端点。

    两种写法都认：只填到 base（`https://x/v1`）就补上 `/chat/completions`；
    已经填到端点的（`https://x/v1/chat/completions`）原样用，不再重复拼。
    """
    base = (base_url or "").rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


@dataclass(frozen=True)
class Settings:
    # —— DeepSeek ——
    api_key: str
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-flash"
    vision_model: str = "deepseek-flash"
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    # disabled：不开思考（聊天场景更快更省）；enabled：开；auto：不传该参数
    thinking: str = "disabled"
    temperature: float = 1.0
    max_tokens: int = 2048
    # 开思考时给够空间，不然思考会把 token 吃光
    think_max_tokens: int = 8192
    # 模型的上下文窗口大小，/ctx 用它算剩余
    context_window: int = 128000
    request_timeout: float = 120.0
    max_retries: int = 3
    proxy_mode: str = "system"
    proxy_url: str = ""

    # —— 对话 ——
    max_history_turns: int = 40
    history_char_budget: int = 12000
    session_scope: str = "user"  # user | group
    session_persist: bool = True
    session_dir: str = "state/sessions"
    session_ttl_hours: float = 24.0
    memory_summary: bool = True
    summary_max_chars: int = 400
    # 攒够这么多条消息就压一次摘要（0 = 不按条数，只按 memory_archive_ratio 的 token 判据）
    memory_summary_every: int = 20
    # 允许她翻归档的旧对话找细节
    memory_recall: bool = True
    # 上下文用到这个比例就提前归档（0 = 只按轮数归档）
    memory_archive_ratio: float = 0.8
    # 摘要专用接口（副 API）：留空 = 用聊天那套 base_url / key / model
    summary_base_url: str = ""
    summary_model: str = ""
    summary_api_key: str = ""
    # 联网搜索专用接口：留空 = 先用摘要那套、再退到聊天那套。
    # 2026-11-24 加：聊天换成没有 /tools/search 的网关后，搜索必须能单独指一家。
    search_base_url: str = ""
    search_api_key: str = ""
    # 混合语义记忆检索（默认关闭以保持零额外成本；开启后调用 OpenAI 兼容 /v1/embeddings）
    embedding_enabled: bool = False
    embedding_base_url: str = ""
    embedding_api_key: str = ""
    embedding_model: str = "text-embedding-3-small"

    # —— 主人（创造者）——
    owner_qqs: tuple[str, ...] = ()
    owner_name: str = "饲养员"
    owner_title: str = "master"
    owner_only_tools: bool = True
    proactive_owner_only: bool = True

    max_concurrent: int = 4
    rate_limit_seconds: float = 3.0

    # —— 触发 ——
    private_enabled: bool = True
    group_enabled: bool = True
    group_trigger: str = "both"  # at | prefix | both | all
    prefixes: tuple[str, ...] = ("/ai", "ai")
    command_prefix: str = "/"
    group_whitelist: tuple[str, ...] = ()
    user_blacklist: tuple[str, ...] = ()

    # —— 输出 ——
    max_reply_chars: int = 1500
    # 按换行拆成多条消息发送，像真人一句句打出来
    multi_message: bool = True
    multi_message_max: int = 4
    multi_message_delay: float = 0.5
    strip_markdown: bool = True
    reply_ack: str = ""

    log_level: str = "INFO"

    # —— 安卓操作（可选功能）——
    android_enabled: bool = False
    adb_path: str = "adb"
    android_serial: str = ""
    vlm_api_key: str = ""
    vlm_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    vlm_model: str = "qwen-vl-max"
    vlm_timeout: float = 60.0
    vlm_image_width: int = 720
    vision_group_at_only: bool = True
    # 视觉模型只描述图片，回复交给聊天模型（避免两个模型口吻割裂）
    vision_describe: bool = True

    # —— 看图（可指向另一家供应商）——
    vision_enabled: bool = True
    vision_detail: str = "auto"
    vision_base_url: str = ""
    vision_api_key: str = ""
    # 阶段一：对话里让她自己决定什么时候看一眼屏幕
    screen_tool: bool = True
    # 群里默认不让她发截图（可能拍到隐私）
    screen_tool_group: bool = False
    # 阶段二：允许她动手（点击/滑动/开应用）
    action_tool: bool = True
    action_tool_group: bool = False
    # 让她知道现在几点（附在用户消息末尾，不影响前缀缓存）
    time_aware: bool = True
    # 允许她自己调用 get_time 看表
    time_tool: bool = True
    # 允许她看 B 站视频（抓标题/简介/评论/弹幕）
    video_tool: bool = True
    # 允许她联网搜索（DeepSeek Search API）
    search_tool: bool = True
    search_count: int = 5
    # 2026-11-28：原生搜索（DeepSeek Anthropic 服务端工具）用哪个端点/模型；
    # 留空就是官方默认。backend 传 "no-native" 可以关掉这一层。
    search_tool_backend: str = "auto"
    search_tool_base_url: str = ""
    search_tool_model: str = ""
    # B 站小号登录态（只读推荐流用）
    bili_sessdata: str = ""
    bili_jct: str = ""
    bili_buvid3: str = ""
    # 她自己刷推荐流，挑值得的发给你
    bili_browse: bool = False
    bili_check_interval_minutes: int = 180
    bili_push_max_per_day: int = 2
    bili_push_min_score: int = 13
    bili_window_start: str = "10:00"
    bili_window_end: str = "23:00"
    bili_pick_from: int = 5
    # 只有消息里出现这些词时才附带时间，免得每句话都加
    time_keywords: tuple[str, ...] = DEFAULT_TIME_KEYWORDS
    # 一次对话里最多几轮工具调用
    tool_rounds: int = 6
    # 一次对话最多给她发几张截图（模型自己仍然能看到全部）
    screen_shots_max: int = 2
    # 让你能说「开机/关机」控制整个模拟器
    emulator_tool: bool = True
    # 开机方式：manager=MuMuManager launch（能真正拉起虚拟机）
    #          adb=只连 adb；nxmain=启动多开器再连 adb
    emulator_boot_mode: str = "manager"
    mumu_manager: str = ""
    # 模拟器主程序，开机时直接拉起它
    mumu_exe: str = ""
    mumu_instance: int = 0
    op_max_steps: int = 30
    op_timeout: float = 300.0
    op_settle_seconds: float = 1.2
    op_screenshot_every: int = 3
    op_allow_packages: tuple[str, ...] = ()
    op_deny_packages: tuple[str, ...] = ()

    # —— 主动发消息 ——
    proactive_enabled: bool = False
    proactive_morning: str = "08:30"
    proactive_night: str = "23:00"
    proactive_idle_hours: float = 6.0
    proactive_gap_hours: float = 5.0
    proactive_max_per_day: int = 3
    proactive_backoff: int = 2
    proactive_window_start: str = "08:30"
    proactive_window_end: str = "23:30"
    proactive_random_chance: float = 0.12
    proactive_active_days: float = 3.0
    proactive_tick_seconds: float = 60.0

    # —— QQ 空间 ——
    qzone_enabled: bool = False
    qzone_interval_hours: float = 48.0
    qzone_jitter_hours: float = 8.0
    qzone_window_start: str = "09:00"
    qzone_window_end: str = "23:00"
    qzone_max_chars: int = 80

    @property
    def chat_completions_url(self) -> str:
        return completions_url(self.base_url)

    @property
    def has_separate_vision(self) -> bool:
        """配了独立的视觉服务商（比如豆包）就单独建一个客户端。"""
        return bool(self.vision_api_key)

    def is_owner(self, user_id: int | str) -> bool:
        return str(user_id) in self.owner_qqs

    def masked(self) -> dict[str, str]:
        key = self.api_key
        if len(key) > 8:
            shown = f"{key[:4]}…{key[-4:]}"
        elif key:
            shown = "***"
        else:
            shown = "(未设置)"
        data = {
            "DeepSeek 地址": self.chat_completions_url,
            "模型": self.model,
            "看图模型": (
                f"{self.vision_model}"
                + ("（独立服务商）" if self.has_separate_vision else "（走 DeepSeek）")
            )
            if self.vision_enabled
            else "（未启用）",
            "思考模式": {"disabled": "关闭", "enabled": "开启", "auto": "默认"}.get(
                self.thinking, self.thinking
            ),
            "API Key": shown,
            "群聊触发": self.group_trigger,
            "私聊": "开启" if self.private_enabled else "关闭",
            "上下文": f"{self.max_history_turns} 轮 / {self.history_char_budget} 字",
            "记忆": (
                f"重启保留 {self.session_ttl_hours:g} 小时（{self.session_dir}）"
                if self.session_persist
                else "只在内存，重启即忘"
            ),
            "长期记忆": (
                f"摘要 ≤{self.summary_max_chars} 字" if self.memory_summary else "关闭"
            ),
            "看图": (
                (
                    f"开启（{self.vision_detail}）"
                    + ("，群里只在她被 @ 时看" if self.vision_group_at_only else "")
                )
                if self.vision_enabled
                else "关闭"
            ),
            "限流": f"{self.rate_limit_seconds}s/次",
        }
        data["安卓操作"] = (
            f"开启（{self.vlm_model}）" if self.android_enabled else "关闭"
        )
        data["主动消息"] = (
            f"开启（{self.proactive_morning} / {self.proactive_night}）"
            if self.proactive_enabled
            else "关闭"
        )
        return data

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Settings":
        api_key = _str(env, "DEEPSEEK_API_KEY")
        if not api_key:
            raise ConfigError(
                "缺少 DEEPSEEK_API_KEY。请在 .env 里写入 DEEPSEEK_API_KEY=sk-xxx，"
                "或在启动前 export DEEPSEEK_API_KEY=sk-xxx"
            )

        trigger = _str(env, "GROUP_TRIGGER", "both").lower()
        if trigger not in {"at", "prefix", "both", "all"}:
            raise ConfigError(
                f"GROUP_TRIGGER 只能是 at / prefix / both / all，当前值：{trigger!r}"
            )

        scope = _str(env, "SESSION_SCOPE", "user").lower()
        if scope not in {"user", "group"}:
            raise ConfigError(f"SESSION_SCOPE 只能是 user / group，当前值：{scope!r}")

        prefixes = _csv(env, "PREFIXES") or ("/ai", "ai")
        system_prompt = _str(env, "SYSTEM_PROMPT") or DEFAULT_SYSTEM_PROMPT
        # 支持用 \n 字面量在单行 env 里换行
        system_prompt = system_prompt.replace("\\n", "\n")

        # 人设也可以放独立文件，改起来不用转义
        persona_file = _str(env, "PERSONA_FILE")
        if persona_file:
            path = Path(persona_file)
            if not path.is_absolute():
                path = Path.cwd() / path
            try:
                text = path.read_text(encoding="utf-8").strip()
                if text:
                    system_prompt = text
            except OSError:
                pass  # 文件不在就用 .env 里那份

        android_enabled = _bool(env, "ANDROID_ENABLED", False)
        vlm_api_key = _str(env, "VLM_API_KEY")
        vlm_model = _str(env, "VLM_MODEL", "qwen-vl-max")
        if android_enabled and not vlm_api_key:
            raise ConfigError(
                "开启了 ANDROID_ENABLED，但没有配置 VLM_API_KEY。\n"
                "手机操作需要视觉模型来判断界面，请填 VLM_API_KEY，"
                "并按需改 VLM_BASE_URL / VLM_MODEL。"
            )

        return cls(
            api_key=api_key,
            base_url=_str(env, "DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
            model=_str(env, "DEEPSEEK_MODEL", "deepseek-flash"),
            vision_model=_str(env, "DEEPSEEK_VISION_MODEL", "deepseek-flash"),
            system_prompt=system_prompt,
            thinking=_str(env, "DEEPSEEK_THINKING", "disabled").lower(),
            temperature=_float(env, "TEMPERATURE", 1.0),
            max_tokens=_int(env, "MAX_TOKENS", 2048),
            think_max_tokens=_int(env, "THINK_MAX_TOKENS", 8192),
            context_window=_int(env, "CONTEXT_WINDOW", 128000),
            request_timeout=_float(env, "REQUEST_TIMEOUT", 120.0),
            max_retries=_int(env, "MAX_RETRIES", 3),
            proxy_mode=_str(env, "MODEL_PROXY_MODE", "system").lower() or "system",
            proxy_url=_str(env, "MODEL_PROXY_URL"),
            max_history_turns=_int(env, "MAX_HISTORY_TURNS", 40),
            history_char_budget=_int(env, "HISTORY_CHAR_BUDGET", 12000),
            session_scope=scope,
            session_persist=_bool(env, "SESSION_PERSIST", True),
            session_dir=_str(env, "SESSION_DIR", "state/sessions"),
            session_ttl_hours=_float(env, "SESSION_TTL_HOURS", 24.0),
            memory_summary=_bool(env, "MEMORY_SUMMARY", True),
            memory_recall=_bool(env, "MEMORY_RECALL", True),
            memory_archive_ratio=_float(env, "MEMORY_ARCHIVE_RATIO", 0.8),
            summary_max_chars=_int(env, "SUMMARY_MAX_CHARS", 400),
            memory_summary_every=_int(env, "MEMORY_SUMMARY_EVERY", 20),
            summary_base_url=_str(env, "SUMMARY_BASE_URL"),
            summary_model=_str(env, "SUMMARY_MODEL"),
            summary_api_key=_str(env, "SUMMARY_API_KEY"),
            search_base_url=_str(env, "SEARCH_BASE_URL"),
            search_api_key=_str(env, "SEARCH_API_KEY"),
            embedding_enabled=_bool(env, "EMBEDDING_ENABLED", False),
            embedding_base_url=_str(env, "EMBEDDING_BASE_URL"),
            embedding_api_key=_str(env, "EMBEDDING_API_KEY"),
            embedding_model=_str(env, "EMBEDDING_MODEL", "text-embedding-3-small"),
            max_concurrent=_int(env, "MAX_CONCURRENT", 4),
            rate_limit_seconds=_float(env, "RATE_LIMIT_SECONDS", 3.0),
            private_enabled=_bool(env, "PRIVATE_ENABLED", True),
            group_enabled=_bool(env, "GROUP_ENABLED", True),
            group_trigger=trigger,
            prefixes=prefixes,
            command_prefix=_str(env, "COMMAND_PREFIX", "/") or "/",
            group_whitelist=_csv(env, "GROUP_WHITELIST"),
            user_blacklist=_csv(env, "USER_BLACKLIST"),
            max_reply_chars=_int(env, "MAX_REPLY_CHARS", 1500),
            multi_message=_bool(env, "MULTI_MESSAGE", True),
            multi_message_max=_int(env, "MULTI_MESSAGE_MAX", 4),
            multi_message_delay=_float(env, "MULTI_MESSAGE_DELAY", 0.5),
            strip_markdown=_bool(env, "STRIP_MARKDOWN", True),
            reply_ack=_str(env, "REPLY_ACK"),
            log_level=_str(env, "LOG_LEVEL", "INFO").upper(),
            android_enabled=android_enabled,
            adb_path=_str(env, "ADB_PATH", "adb"),
            android_serial=_str(env, "ANDROID_SERIAL"),
            vlm_api_key=vlm_api_key,
            vlm_base_url=_str(
                env, "VLM_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
            ),
            vlm_model=vlm_model,
            vlm_timeout=_float(env, "VLM_TIMEOUT", 60.0),
            vlm_image_width=_int(env, "VLM_IMAGE_WIDTH", 720),
            vision_group_at_only=_bool(env, "VISION_GROUP_AT_ONLY", True),
            vision_describe=_bool(env, "VISION_DESCRIBE", True),
            vision_enabled=_bool(env, "VISION_ENABLED", True),
            vision_detail=_str(env, "VISION_DETAIL", "auto"),
            vision_base_url=_str(env, "VISION_BASE_URL"),
            vision_api_key=_str(env, "VISION_API_KEY"),
            screen_tool=_bool(env, "SCREEN_TOOL", True),
            screen_tool_group=_bool(env, "SCREEN_TOOL_GROUP", False),
            action_tool=_bool(env, "ACTION_TOOL", True),
            action_tool_group=_bool(env, "ACTION_TOOL_GROUP", False),
            time_aware=_bool(env, "TIME_AWARE", True),
            time_tool=_bool(env, "TIME_TOOL", True),
            video_tool=_bool(env, "VIDEO_TOOL", True),
            search_tool=_bool(env, "SEARCH_TOOL", True),
            search_count=_int(env, "SEARCH_COUNT", 5),
            search_tool_backend=_str(env, "SEARCH_TOOL_BACKEND", "auto"),
            search_tool_base_url=_str(env, "SEARCH_TOOL_BASE_URL"),
            search_tool_model=_str(env, "SEARCH_TOOL_MODEL"),
            bili_sessdata=_str(env, "BILI_SESSDATA"),
            bili_jct=_str(env, "BILI_JCT"),
            bili_buvid3=_str(env, "BILI_BUVID3"),
            bili_browse=_bool(env, "BILI_BROWSE", False),
            bili_check_interval_minutes=_int(env, "BILI_CHECK_INTERVAL_MINUTES", 180),
            bili_push_max_per_day=_int(env, "BILI_PUSH_MAX_PER_DAY", 2),
            bili_push_min_score=_int(env, "BILI_PUSH_MIN_SCORE", 13),
            bili_window_start=_str(env, "BILI_WINDOW_START", "10:00"),
            bili_window_end=_str(env, "BILI_WINDOW_END", "23:00"),
            bili_pick_from=_int(env, "BILI_PICK_FROM", 5),
            time_keywords=_csv(env, "TIME_KEYWORDS") or DEFAULT_TIME_KEYWORDS,
            tool_rounds=_int(env, "TOOL_ROUNDS", 6),
            screen_shots_max=_int(env, "SCREEN_SHOTS_MAX", 2),
            emulator_tool=_bool(env, "EMULATOR_TOOL", True),
            emulator_boot_mode=_str(env, "EMULATOR_BOOT_MODE", "manager"),
            mumu_manager=_str(env, "MUMU_MANAGER"),
            mumu_exe=_str(env, "MUMU_EXE"),
            mumu_instance=_int(env, "MUMU_INSTANCE", 0),
            op_max_steps=_int(env, "OP_MAX_STEPS", 30),
            op_timeout=_float(env, "OP_TIMEOUT", 300.0),
            op_settle_seconds=_float(env, "OP_SETTLE_SECONDS", 1.2),
            op_screenshot_every=_int(env, "OP_SCREENSHOT_EVERY", 3),
            op_allow_packages=_csv(env, "OP_ALLOW_PACKAGES"),
            op_deny_packages=_csv(env, "OP_DENY_PACKAGES"),
            owner_qqs=_csv(env, "OWNER_QQ"),
            owner_name=_str(env, "OWNER_NAME", "饲养员"),
            owner_title=_str(env, "OWNER_TITLE", "master"),
            owner_only_tools=_bool(env, "OWNER_ONLY_TOOLS", True),
            proactive_owner_only=_bool(env, "PROACTIVE_OWNER_ONLY", True),
            proactive_enabled=_bool(env, "PROACTIVE_ENABLED", False),
            proactive_morning=_str(env, "PROACTIVE_MORNING", "08:30"),
            proactive_night=_str(env, "PROACTIVE_NIGHT", "23:00"),
            proactive_idle_hours=_float(env, "PROACTIVE_IDLE_HOURS", 6.0),
            proactive_gap_hours=_float(env, "PROACTIVE_GAP_HOURS", 5.0),
            proactive_max_per_day=_int(env, "PROACTIVE_MAX_PER_DAY", 3),
            proactive_backoff=_int(env, "PROACTIVE_BACKOFF", 2),
            proactive_window_start=_str(env, "PROACTIVE_WINDOW_START", "08:30"),
            proactive_window_end=_str(env, "PROACTIVE_WINDOW_END", "23:30"),
            proactive_random_chance=_float(env, "PROACTIVE_RANDOM_CHANCE", 0.12),
            proactive_active_days=_float(env, "PROACTIVE_ACTIVE_DAYS", 3.0),
            proactive_tick_seconds=_float(env, "PROACTIVE_TICK_SECONDS", 60.0),
            qzone_enabled=_bool(env, "QZONE_ENABLED", False),
            qzone_interval_hours=_float(env, "QZONE_INTERVAL_HOURS", 48.0),
            qzone_jitter_hours=_float(env, "QZONE_JITTER_HOURS", 8.0),
            qzone_window_start=_str(env, "QZONE_WINDOW_START", "09:00"),
            qzone_window_end=_str(env, "QZONE_WINDOW_END", "23:00"),
            qzone_max_chars=_int(env, "QZONE_MAX_CHARS", 80),
        )

    @classmethod
    def load(cls, env_path: str | os.PathLike[str] = ".env") -> "Settings":
        return cls.from_env(load_env(env_path))
