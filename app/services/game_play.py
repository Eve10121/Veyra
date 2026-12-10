"""L1 多游戏游玩服务：持有 GamePlayEngine 单例并对接 DecisionClient、人设解说、game_lock 与桌宠气泡。"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
import threading
from typing import Any, Callable

import httpx

from agent_core import proxy as net_proxy
from agent_core.config import completions_url
from agent_core.decision import (
    DEFAULT_DECISION_BASE_URL,
    DEFAULT_DECISION_MODEL,
    DecisionClient,
)
from paths import DATA_DIR
from services import game_lock

logger = logging.getLogger("services.game_play")

_LOCK = threading.Lock()
_ENGINE = None
_LAST_CLIENT_KEY: tuple[Any, ...] | None = None
_LAST_NARRATOR_KEY: tuple[Any, ...] | None = None

NARRATOR_TIMEOUT = 5.0
MEMO_MILESTONES = frozenset({"boss_relic", "user_hint", "combat_start"})
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


def _ensure_ext_path() -> None:
    ext_root = str(DATA_DIR / "extensions")
    if ext_root not in sys.path:
        sys.path.insert(0, ext_root)


def _resolve_decision_params(settings) -> tuple[str, str, str, str, str, float]:
    """解析有效的决策接口参数（含复用主 Key / 摘要 Key 后的最终生效 Key）。"""
    base = (
        str(getattr(settings, "decision_base_url", "") or "").strip()
        or DEFAULT_DECISION_BASE_URL
    ).rstrip("/")
    key = str(getattr(settings, "decision_api_key", "") or "").strip()
    if not key and base == str(getattr(settings, "base_url", "") or "").strip().rstrip("/"):
        key = str(getattr(settings, "api_key", "") or "").strip()
    if not key and base == str(getattr(settings, "summary_base_url", "") or "").strip().rstrip("/"):
        key = str(getattr(settings, "summary_api_key", "") or "").strip()
    model = (
        str(getattr(settings, "decision_model", "") or "").strip()
        or DEFAULT_DECISION_MODEL
    )
    timeout = max(
        10.0,
        float(getattr(settings, "decision_timeout", 10.0) or 10.0),
    )
    proxy_mode = str(getattr(settings, "proxy_mode", "system") or "system")
    proxy_url = str(getattr(settings, "proxy_url", "") or "")
    return base, key, model, proxy_mode, proxy_url, timeout


def _build_decision_client(settings) -> DecisionClient | None:
    if settings is None:
        return None
    base, key, model, proxy_mode, proxy_url, timeout = _resolve_decision_params(settings)
    if not key:
        return None
    return DecisionClient(
        base_url=base,
        api_key=key,
        model=model,
        timeout=timeout,
        proxy_mode=proxy_mode,
        proxy_url=proxy_url,
    )


def _resolve_narrator_params(settings) -> tuple[str, str, str, str, str, str]:
    """解析人设解说用的轻量模型参数：优先摘要副 API，否则回落主聊天模型。"""
    sum_base = str(getattr(settings, "summary_base_url", "") or "").strip().rstrip("/")
    sum_model = str(getattr(settings, "summary_model", "") or "").strip()
    sum_key = str(getattr(settings, "summary_api_key", "") or "").strip()
    main_base = str(getattr(settings, "base_url", "") or "").strip().rstrip("/")
    main_model = str(getattr(settings, "model", "") or "").strip()
    main_key = str(getattr(settings, "api_key", "") or "").strip()

    if sum_base:
        base = sum_base
        model = sum_model or main_model
        key = sum_key or (main_key if sum_base == main_base else "")
    else:
        base = main_base
        model = sum_model or main_model
        key = main_key

    proxy_mode = str(getattr(settings, "proxy_mode", "system") or "system")
    proxy_url = str(getattr(settings, "proxy_url", "") or "")
    persona = str(getattr(settings, "system_prompt", "") or "").strip()[:300]
    return base, key, model, proxy_mode, proxy_url, persona


def _parse_narrator_json(text: str) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    m = _JSON_FENCE_RE.search(raw)
    if m:
        raw = m.group(1).strip()
    if not raw.startswith("{"):
        start = raw.find("{")
        end = raw.rfind("}")
        if start != -1 and end > start:
            raw = raw[start : end + 1]
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _build_narrator(settings) -> Callable[[dict[str, Any]], dict[str, Any] | None] | None:
    if settings is None:
        return None
    base, key, model, proxy_mode, proxy_url, persona = _resolve_narrator_params(settings)
    if not base or not key or not model:
        return None
    url = completions_url(base)
    client_kwargs = {
        "timeout": NARRATOR_TIMEOUT,
        "limits": httpx.Limits(
            max_keepalive_connections=2,
            max_connections=4,
            keepalive_expiry=60.0,
        ),
        **net_proxy.httpx_kwargs(url, mode=proxy_mode, proxy_url=proxy_url),
    }
    # 复用 Keep-Alive 持久连接，避免每次解说重新走代理隧道和 TLS 握手
    client_lock = threading.Lock()
    client_holder: dict[str, httpx.Client | None] = {"client": None}

    def _get_client() -> httpx.Client:
        with client_lock:
            c = client_holder["client"]
            if c is None or c.is_closed:
                c = httpx.Client(**client_kwargs)
                client_holder["client"] = c
            return c

    short_persona = persona[:150]

    def _narrate(payload: dict[str, Any]) -> dict[str, Any] | None:
        milestone = str(payload.get("milestone") or "")
        need_memo = milestone in MEMO_MILESTONES
        memo_rule = (
            "同时输出 strategy_memo（不超过 80 字的本局简短打法备忘）。"
            if need_memo
            else "strategy_memo 留空字符串即可。"
        )
        sys_msg = (
            "现在是你自己正在替主人托管打游戏（出牌、选牌、走图全是你自己在操作，主人在旁边观战并随时指挥你；"
            "打好了可以小得意，打翻车了自己认账别甩锅）。保持人设口吻，只输出严格 JSON，不要额外文字。\n"
            f"人设摘要：{short_persona or '自然、活泼、简短口语'}\n"
            'JSON 格式：{"bubble": "不超过24字的简短口语反应", "strategy_memo": "..."}\n'
            f"{memo_rule}"
        )
        facts = payload.get("facts") if isinstance(payload.get("facts"), dict) else {}
        combat = facts.get("combat") if isinstance(facts.get("combat"), dict) else {}
        compact_facts = {
            "floor": facts.get("floor"),
            "hp": facts.get("hp"),
            "incoming": combat.get("incoming_damage"),
            "block": combat.get("block"),
        }
        user_msg = json.dumps(
            {
                "milestone": milestone,
                "screen": payload.get("screen_type"),
                "facts": compact_facts,
                "action": str(payload.get("chosen_desc") or "")[:60],
                "user_hint": payload.get("user_hint"),
            },
            ensure_ascii=False,
        )
        body: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": user_msg},
            ],
            "max_tokens": 130 if need_memo else 70,
            "temperature": 0.7,
            "thinking": {"type": "disabled"},
        }
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }
        if "opencode.ai" in url.lower():
            headers["x-opencode-session"] = "veyra"
        client = _get_client()
        resp = client.post(url, headers=headers, json=body)
        if resp.status_code == 400 and "thinking" in body:
            # 某些第三方网关不认 thinking 字段，去掉重试一次
            body.pop("thinking", None)
            resp = client.post(url, headers=headers, json=body)
        if resp.status_code >= 400:
            logger.info("人设解说请求失败 HTTP %s：%s", resp.status_code, resp.text[:160].strip())
            return None
        data = resp.json()
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            return None
        content = (choices[0].get("message") or {}).get("content") or ""
        return _parse_narrator_json(str(content))

    return _narrate


def get_engine(
    *,
    settings=None,
    bubble_sink: Callable[[str], None] | None = None,
):
    """返回全局 GamePlayEngine 单例；按最新 settings 同步 DecisionClient 与人设解说器。"""
    global _ENGINE, _LAST_CLIENT_KEY, _LAST_NARRATOR_KEY
    with _LOCK:
        if _ENGINE is None:
            _ensure_ext_path()
            from game_player.adapters.slay_the_spire import SlayTheSpireAdapter
            from game_player.coach import GameCoach
            from game_player.engine import GamePlayEngine

            coach = GameCoach(bubble_sink=bubble_sink)
            eng = GamePlayEngine(coach=coach, lock_module=game_lock)
            eng.register(SlayTheSpireAdapter())
            _ENGINE = eng
        elif bubble_sink is not None and _ENGINE.coach._bubble_sink is None:
            _ENGINE.coach._bubble_sink = bubble_sink

        if settings is not None:
            client_key = _resolve_decision_params(settings)
            if client_key != _LAST_CLIENT_KEY:
                _ENGINE.set_decision_client(_build_decision_client(settings))
                _LAST_CLIENT_KEY = client_key

            narrator_key = _resolve_narrator_params(settings)
            if narrator_key != _LAST_NARRATOR_KEY:
                _ENGINE.coach.set_narrator(_build_narrator(settings))
                _LAST_NARRATOR_KEY = narrator_key
        return _ENGINE


def reset_engine() -> None:
    """仅用于单元测试重置单例。"""
    global _ENGINE, _LAST_CLIENT_KEY, _LAST_NARRATOR_KEY
    with _LOCK:
        _ENGINE = None
        _LAST_CLIENT_KEY = None
        _LAST_NARRATOR_KEY = None


def step(
    game_id: str,
    raw: dict[str, Any],
    *,
    settings=None,
    bubble_sink: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    eng = get_engine(settings=settings, bubble_sink=bubble_sink)
    return asyncio.run(eng.step(game_id, raw))


def set_mode(game_id: str, mode: str) -> tuple[bool, str]:
    eng = get_engine()
    return eng.set_mode(game_id, mode)


def set_hint(hint: str, game_id: str = "") -> tuple[bool, str]:
    eng = get_engine()
    gid = str(game_id or "").strip()
    if not gid:
        st = eng.status()
        gid = str(st.get("active_game") or "slay_the_spire")
    if eng.get_adapter(gid) is None:
        return False, f"未注册的游戏适配器：{gid}"
    cleaned = eng.coach.set_user_hint(gid, hint)
    if not cleaned:
        return True, f"已清空 {gid} 的实时策略指导"
    return True, f"已注入 {gid} 策略指导：{cleaned}"


def status(game_id: str = "") -> dict[str, Any]:
    eng = get_engine()
    return eng.status(game_id)
