r"""把她的回复念出来。

朗读后端：
- `cloud`：OpenAI 兼容、千问 DashScope 或 BreezeBlue
- `gpt_sovits`：本地 GPT-SoVITS 的 api_v2.py（http://127.0.0.1:9880），音色靠参考音频克隆
- `system`：浏览器 speechSynthesis（零依赖、离线，但机械音）

这里只做后端能做的：拿文本换 wav 字节、做响度归一化、按内容缓存。
怎么播（<audio> 还是 speechSynthesis）由页面决定。

**不引入任何第三方库**：HTTP 用 urllib，wav 操作用标准库 wave/audioop。
"""

from __future__ import annotations

from .process_mgr import (
    _BACKENDS,
    _CLICK_SCOPES,
    _CLOUD_STYLES,
    _LOCK,
    _MODES,
    _SERVER,
    _SHELL_MARKER,
    _YAML_VERSION,
    _YAML_VITS,
    CONFIG_FILE,
    DEFAULTS,
    LAUNCH_TIMEOUT,
    SHELL_FALLBACK_AFTER,
    _endpoint_port,
    _kill_pid_tree,
    _pid_listening,
    _restart,
    _shell_launch,
    _shell_script,
    _spawn,
    ensure_started,
    list_variants,
    load_config,
    mark_starting,
    save_config,
    server_state,
    status,
    stop_server,
    voice_for,
)
from .synthesizer import (
    clone_voice,
    health,
    list_voices,
    synthesize,
    synthesize_cloud,
)
from .text_cache import (
    _EMOJI,
    _SENTENCE,
    _STRIP,
    CACHE_DIR,
    MAX_CHARS,
    TARGET_PEAK,
    TTSError,
    _cache_key,
    _emoji_re,
    cached,
    logger,
    normalize_wav,
    speakable,
    to_url,
)

__all__ = [
    "CACHE_DIR",
    "CONFIG_FILE",
    "DEFAULTS",
    "LAUNCH_TIMEOUT",
    "MAX_CHARS",
    "SHELL_FALLBACK_AFTER",
    "TARGET_PEAK",
    "TTSError",
    "_BACKENDS",
    "_CLICK_SCOPES",
    "_CLOUD_STYLES",
    "_EMOJI",
    "_LOCK",
    "_MODES",
    "_SENTENCE",
    "_SERVER",
    "_SHELL_MARKER",
    "_STRIP",
    "_YAML_VERSION",
    "_YAML_VITS",
    "_cache_key",
    "_emoji_re",
    "_endpoint_port",
    "_kill_pid_tree",
    "_pid_listening",
    "_restart",
    "_shell_launch",
    "_shell_script",
    "_spawn",
    "cached",
    "clone_voice",
    "ensure_started",
    "health",
    "list_variants",
    "list_voices",
    "load_config",
    "logger",
    "mark_starting",
    "normalize_wav",
    "save_config",
    "server_state",
    "speakable",
    "status",
    "stop_server",
    "synthesize",
    "synthesize_cloud",
    "to_url",
    "voice_for",
]
