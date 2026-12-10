"""Jev System One 决策模型客户端（复用 httpx，零额外依赖）。

默认关闭（settings.decision_enabled == False）。开启后在每轮对话前发起一次
轻量的 System One / Decisions 批量判定，替代关键词词表决定：
- needs_thinking：本轮是否临时开启思考模式
- wants_search：本轮是否需要联网搜索
- wants_power：本轮是否在要求开关机/模拟器
- wants_action：本轮是否在要求操作手机或屏幕

兼容 OpenRouter（/api/v1/systemone 或 /api/alpha/decisions）、TypeSafe 官方
（https://api.typesafe.ai/v1/systemone）及自定义中转网关；超时或报错时自动
返回 None，由调用方无缝回退到原有关键词规则。
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx

from . import proxy as net_proxy

logger = logging.getLogger("agent_core.decision")

DEFAULT_DECISION_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_DECISION_MODEL = "typesafe/jev-1.14"
DEFAULT_DECISION_THRESHOLD = 0.65
DEFAULT_DECISION_TIMEOUT = 3.0
MAX_STATE_CHARS = 1500

TURN_QUESTIONS: dict[str, dict[str, str]] = {
    "needs_thinking": {
        "type": "noul",
        "instructions": (
            "Does this user message require deep multi-step reasoning, complex coding, "
            "math, planning, or careful analysis rather than a quick casual reply?"
        ),
    },
    "wants_search": {
        "type": "noul",
        "instructions": (
            "Does answering this user message require searching the web for current, "
            "real-time, recent, or external factual information such as weather, news, "
            "prices, schedules, or facts outside conversation memory?"
        ),
    },
    "wants_power": {
        "type": "noul",
        "instructions": (
            "Is the user asking to power on, boot, start, shut down, or turn off a "
            "phone or Android emulator?"
        ),
    },
    "wants_action": {
        "type": "noul",
        "instructions": (
            "Is the user asking the assistant to directly operate a phone, desktop, "
            "app, or screen such as opening an app, tapping, swiping, taking a "
            "screenshot, or inspecting what is currently on screen?"
        ),
    },
}


class DecisionError(RuntimeError):
    """调用 Jev 决策接口失败。"""


@dataclass(frozen=True)
class TurnDecision:
    """单轮路由决策结果。"""

    needs_thinking: bool
    wants_search: bool
    wants_power: bool
    wants_action: bool
    scores: dict[str, float]
    source: str = "jev"


@dataclass(frozen=True)
class DecisionResult:
    """通用 System 1 单题结构化判定结果（choice / noul / score 统一形状）。"""

    value: Any
    confidence: float
    probabilities: dict[str, float]
    raw: dict[str, Any]


def endpoint_for(base_url: str) -> str:
    """把基础地址解析为 System One / Decisions 端点。

    - 已填到 /systemone 或 /decisions：原样使用
    - 以 /alpha 结尾（如 OpenRouter alpha 前缀）：补 /decisions
    - 以 /v1 结尾（如 https://openrouter.ai/api/v1 或 https://api.typesafe.ai/v1）：补 /systemone
    - 其他基础地址：补 /v1/systemone
    """
    base = str(base_url or "").strip().rstrip("/")
    if not base:
        return ""
    lower = base.lower()
    if lower.endswith("/systemone") or lower.endswith("/decisions"):
        return base
    if lower.endswith("/alpha"):
        return f"{base}/decisions"
    if lower.endswith("/v1"):
        return f"{base}/systemone"
    return f"{base}/v1/systemone"


def _extract_noul_score(raw: Any) -> float | None:
    """从单题 answer 中提取 [0, 1] 概率值。"""
    val: Any = None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
    elif isinstance(raw, dict):
        for key in ("noul", "probability", "yes", "score"):
            cand = raw.get(key)
            if isinstance(cand, (int, float)) and not isinstance(cand, bool):
                val = float(cand)
                break
    if val is None:
        return None
    if val < 0.0 or val > 1.0:
        return None
    return val


def _extract_probabilities(raw: Any) -> dict[str, float]:
    """兼容 dict ({k: p}) 与 list ([{value, probability}]) 两种概率分布格式。"""
    out: dict[str, float] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[str(k)] = float(v)
    elif isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            k = item.get("value")
            v = item.get("probability")
            if k is not None and isinstance(v, (int, float)) and not isinstance(v, bool):
                out[str(k)] = float(v)
    return out


def _normalize_state(state: str | dict[str, Any]) -> str | dict[str, Any]:
    if isinstance(state, dict):
        if not state:
            raise DecisionError("决策输入状态为空")
        return state
    cleaned = str(state or "").strip()[:MAX_STATE_CHARS]
    if not cleaned:
        raise DecisionError("决策输入状态为空")
    return cleaned


class JevDecisionClient:
    """面向 Jev / System One 接口的异步决策客户端。"""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_DECISION_BASE_URL,
        api_key: str = "",
        model: str = DEFAULT_DECISION_MODEL,
        threshold: float = DEFAULT_DECISION_THRESHOLD,
        timeout: float = DEFAULT_DECISION_TIMEOUT,
        proxy_mode: str = "system",
        proxy_url: str = "",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = str(base_url or DEFAULT_DECISION_BASE_URL).strip().rstrip("/")
        self.endpoint = endpoint_for(self.base_url)
        self.api_key = str(api_key or "").strip()
        self.model = str(model or DEFAULT_DECISION_MODEL).strip() or DEFAULT_DECISION_MODEL
        self.threshold = min(0.99, max(0.01, float(threshold)))
        self.timeout = max(0.5, float(timeout))
        self._proxy_mode = proxy_mode
        self._proxy_url = proxy_url
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._client_loop: asyncio.AbstractEventLoop | None = None

    def _client_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"timeout": self.timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
            return kwargs
        kwargs["limits"] = httpx.Limits(
            max_keepalive_connections=4,
            max_connections=8,
            keepalive_expiry=60.0,
        )
        kwargs.update(
            net_proxy.httpx_kwargs(
                self.endpoint,
                mode=self._proxy_mode,
                proxy_url=self._proxy_url,
            )
        )
        return kwargs

    def _get_async_client(self) -> httpx.AsyncClient:
        """按当前事件循环复用持久 AsyncClient（Keep-Alive 连接池）。"""
        loop = asyncio.get_running_loop()
        if (
            self._client is None
            or self._client.is_closed
            or self._client_loop is not loop
        ):
            self._client = httpx.AsyncClient(**self._client_kwargs())
            self._client_loop = loop
        return self._client

    async def aclose(self) -> None:
        """关闭底层持久连接池。"""
        client = self._client
        self._client = None
        self._client_loop = None
        if client is not None and not client.is_closed:
            await client.aclose()

    async def decide_raw(
        self, state: str | dict[str, Any], questions: dict[str, dict[str, Any]]
    ) -> dict[str, Any]:
        """向 System One / Decisions 端点发送单次批量判定请求，返回 answers 字典。"""
        if not self.endpoint or not self.api_key:
            raise DecisionError("未配置 Jev 决策接口地址或 API Key")
        normalized_state = _normalize_state(state)

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "state": normalized_state,
            "questions": questions,
        }
        client = self._get_async_client()
        try:
            resp = await client.post(self.endpoint, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise DecisionError(f"Jev 决策请求失败：{exc}") from exc
        if resp.status_code >= 400:
            detail = resp.text[:200].strip()
            raise DecisionError(f"Jev 决策 HTTP {resp.status_code}：{detail}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise DecisionError("Jev 决策返回不是合法 JSON") from exc
        answers = data.get("answers") if isinstance(data, dict) else None
        if not isinstance(answers, dict):
            raise DecisionError("Jev 决策返回缺少 answers 字段")
        return answers

    async def decide_turn(
        self, text: str, *, recent_context: str = ""
    ) -> TurnDecision | None:
        """评估当前用户消息的路由决策；失败时记日志并返回 None 触发回退。"""
        cleaned = str(text or "").strip()
        if not cleaned:
            return None
        state = (
            f"Recent context:\n{recent_context.strip()[:600]}\n\nUser message:\n{cleaned}"
            if recent_context and recent_context.strip()
            else cleaned
        )
        try:
            answers = await self.decide_raw(state, TURN_QUESTIONS)
        except DecisionError as exc:
            logger.info("Jev 决策调用失败（回退关键词规则）：%s", exc)
            return None

        scores: dict[str, float] = {}
        for key in TURN_QUESTIONS:
            score = _extract_noul_score(answers.get(key))
            if score is not None:
                scores[key] = score
        if not scores:
            logger.info("Jev 决策未返回有效概率（回退关键词规则）")
            return None

        t = self.threshold
        return TurnDecision(
            needs_thinking=scores.get("needs_thinking", 0.0) >= t,
            wants_search=scores.get("wants_search", 0.0) >= t,
            wants_power=scores.get("wants_power", 0.0) >= t,
            wants_action=scores.get("wants_action", 0.0) >= t,
            scores=scores,
            source="jev",
        )

    async def choice(
        self,
        state: str | dict[str, Any],
        instructions: str,
        criteria: dict[str, str],
    ) -> DecisionResult:
        """调用 System One 的 choice 原语，从合法选项中择一并返回置信度与分布。"""
        if not criteria:
            raise DecisionError("choice 缺少候选 criteria")
        answers = await self.decide_raw(
            state,
            {
                "action": {
                    "type": "choice",
                    "instructions": str(instructions or "").strip(),
                    "criteria": dict(criteria),
                }
            },
        )
        ans = answers.get("action")
        if not isinstance(ans, dict):
            raise DecisionError("choice 返回缺少 action 结果")
        probs = _extract_probabilities(ans.get("probabilities"))
        chosen = ans.get("choice")
        if chosen is None and probs:
            chosen = max(probs, key=lambda k: probs[k])
        if chosen is None:
            raise DecisionError("choice 返回缺少 choice 字段")
        raw_conf = ans.get("confidence")
        if isinstance(raw_conf, (int, float)) and not isinstance(raw_conf, bool):
            confidence = float(raw_conf)
        else:
            confidence = float(probs.get(str(chosen), 0.0))
        return DecisionResult(
            value=str(chosen),
            confidence=confidence,
            probabilities=probs,
            raw=ans,
        )

    async def noul(
        self, state: str | dict[str, Any], instructions: str
    ) -> DecisionResult:
        """调用 System One 的 noul 原语，返回 [0, 1] 成立概率与置信度。"""
        answers = await self.decide_raw(
            state,
            {
                "answer": {
                    "type": "noul",
                    "instructions": str(instructions or "").strip(),
                }
            },
        )
        ans = answers.get("answer")
        prob = _extract_noul_score(ans)
        if prob is None:
            raise DecisionError("noul 返回缺少有效概率值")
        return DecisionResult(
            value=prob,
            confidence=max(prob, 1.0 - prob),
            probabilities={"yes": prob, "no": round(1.0 - prob, 6)},
            raw=ans if isinstance(ans, dict) else {"noul": prob},
        )

    async def score(
        self,
        state: str | dict[str, Any],
        instructions: str,
        criteria: list[str] | dict[str, str],
    ) -> DecisionResult:
        """调用 System One 的 score 原语，返回有序量表评分、置信度与分布。"""
        if not criteria:
            raise DecisionError("score 缺少评分 criteria")
        answers = await self.decide_raw(
            state,
            {
                "rating": {
                    "type": "score",
                    "instructions": str(instructions or "").strip(),
                    "criteria": criteria,
                }
            },
        )
        ans = answers.get("rating")
        if not isinstance(ans, dict):
            raise DecisionError("score 返回缺少 rating 结果")
        raw_score = ans.get("score")
        if not isinstance(raw_score, (int, float)) or isinstance(raw_score, bool):
            raise DecisionError("score 返回缺少有效数值")
        probs = _extract_probabilities(ans.get("probabilities"))
        raw_conf = ans.get("confidence")
        confidence = (
            float(raw_conf)
            if isinstance(raw_conf, (int, float)) and not isinstance(raw_conf, bool)
            else (max(probs.values()) if probs else 0.0)
        )
        return DecisionResult(
            value=float(raw_score),
            confidence=confidence,
            probabilities=probs,
            raw=ans,
        )


DecisionClient = JevDecisionClient


def decision_client(settings) -> JevDecisionClient | None:
    """按 Settings 构造 JevDecisionClient；未开启或缺少凭据时返回 None。"""
    if not getattr(settings, "decision_enabled", False):
        return None
    base = (
        (getattr(settings, "decision_base_url", "") or "").strip()
        or DEFAULT_DECISION_BASE_URL
    ).rstrip("/")
    if not base:
        return None
    key = (getattr(settings, "decision_api_key", "") or "").strip()
    if not key:
        if base == (getattr(settings, "base_url", "") or "").strip().rstrip("/"):
            key = (getattr(settings, "api_key", "") or "").strip()
        if not key and base == (getattr(settings, "summary_base_url", "") or "").strip().rstrip("/"):
            key = (getattr(settings, "summary_api_key", "") or "").strip()
    if not key:
        logger.warning("Jev 决策模型已开启但未配置可用 API Key，暂退回关键词规则")
        return None
    model = (
        (getattr(settings, "decision_model", "") or "").strip()
        or DEFAULT_DECISION_MODEL
    )
    threshold = float(
        getattr(settings, "decision_threshold", DEFAULT_DECISION_THRESHOLD)
        or DEFAULT_DECISION_THRESHOLD
    )
    timeout = float(
        getattr(settings, "decision_timeout", DEFAULT_DECISION_TIMEOUT)
        or DEFAULT_DECISION_TIMEOUT
    )
    return JevDecisionClient(
        base_url=base,
        api_key=key,
        model=model,
        threshold=threshold,
        timeout=timeout,
        proxy_mode=str(getattr(settings, "proxy_mode", "system") or "system"),
        proxy_url=str(getattr(settings, "proxy_url", "") or ""),
    )


DEFAULT_PROBE_TEXT = "帮我分析一下今天国际金价走势"

_PROBE_LOCK = threading.Lock()
_PROBE_CLIENTS: dict[tuple[str, str, str, float], httpx.Client] = {}


def _get_probe_client(
    endpoint: str, *, proxy_mode: str, proxy_url: str, timeout: float
) -> httpx.Client:
    """复用同步 Keep-Alive 连接池，便于连续点击测试时验证持久连接延迟。"""
    key = (endpoint, proxy_mode, proxy_url, round(timeout, 2))
    with _PROBE_LOCK:
        client = _PROBE_CLIENTS.get(key)
        if client is not None and not client.is_closed:
            return client
        if len(_PROBE_CLIENTS) >= 4:
            old_key = next(iter(_PROBE_CLIENTS))
            old = _PROBE_CLIENTS.pop(old_key, None)
            if old is not None and not old.is_closed:
                try:
                    old.close()
                except Exception:  # noqa: BLE001
                    pass
        kwargs: dict[str, Any] = {
            "timeout": timeout,
            "limits": httpx.Limits(
                max_keepalive_connections=2,
                max_connections=4,
                keepalive_expiry=60.0,
            ),
        }
        kwargs.update(
            net_proxy.httpx_kwargs(endpoint, mode=proxy_mode, proxy_url=proxy_url)
        )
        client = httpx.Client(**kwargs)
        _PROBE_CLIENTS[key] = client
        return client


class _TimingTrace:
    """通过 httpcore trace 拆分单次请求的建连（TCP+TLS）与服务端响应耗时。"""

    def __init__(self) -> None:
        self.saw_event = False
        self._connect_start: float | None = None
        self._connect_end: float | None = None
        self._send_start: float | None = None

    def __call__(self, event_name: str, info: dict[str, Any]) -> None:
        now = time.monotonic()
        self.saw_event = True
        if event_name in (
            "connection.connect_tcp.started",
            "connection.start_tls.started",
        ):
            if self._connect_start is None:
                self._connect_start = now
        elif event_name in (
            "connection.connect_tcp.complete",
            "connection.start_tls.complete",
        ):
            self._connect_end = now
        elif event_name.endswith(".send_request_headers.started"):
            if self._send_start is None:
                self._send_start = now

    def summary(self, started: float, finished: float) -> tuple[int, int, bool]:
        total_ms = max(0, int(round((finished - started) * 1000)))
        if not self.saw_event:
            return 0, total_ms, False
        if self._connect_start is not None and self._connect_end is not None:
            connect_ms = max(0, int(round((self._connect_end - self._connect_start) * 1000)))
            reused = False
        else:
            connect_ms = 0
            reused = True
        if self._send_start is not None:
            server_ms = max(0, int(round((finished - self._send_start) * 1000)))
        else:
            server_ms = max(0, total_ms - connect_ms)
        return connect_ms, server_ms, reused


def test_payload(
    settings,
    payload: dict[str, Any] | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """用页面当前表单里的地址/模型/Key 临时测试 Jev 决策接口（不改动已保存配置）。"""
    data = payload if isinstance(payload, dict) else {}
    base = (
        str(data.get("decision_base_url") or "").strip()
        or str(getattr(settings, "decision_base_url", "") or "").strip()
        or DEFAULT_DECISION_BASE_URL
    ).rstrip("/")
    if not base.lower().startswith(("http://", "https://")):
        return {"ok": False, "message": "决策接口地址要以 http:// 或 https:// 开头"}

    model = (
        str(data.get("decision_model") or "").strip()
        or str(getattr(settings, "decision_model", "") or "").strip()
        or DEFAULT_DECISION_MODEL
    )
    if len(model) > 128 or any(ch.isspace() for ch in model):
        return {"ok": False, "message": "决策模型名不能含空格（最长 128 字）"}

    try:
        threshold = float(
            data.get("decision_threshold")
            if data.get("decision_threshold") not in (None, "")
            else getattr(settings, "decision_threshold", DEFAULT_DECISION_THRESHOLD)
        )
    except (TypeError, ValueError):
        return {"ok": False, "message": "置信度阈值格式不对"}
    if not 0.1 <= threshold <= 0.95:
        return {"ok": False, "message": "置信度阈值要在 0.1 ~ 0.95 之间"}

    try:
        timeout = float(
            data.get("decision_timeout")
            if data.get("decision_timeout") not in (None, "")
            else getattr(settings, "decision_timeout", DEFAULT_DECISION_TIMEOUT)
        )
    except (TypeError, ValueError):
        return {"ok": False, "message": "超时秒数格式不对"}
    if not 0.5 <= timeout <= 30.0:
        return {"ok": False, "message": "超时秒数要在 0.5 ~ 30 秒之间"}

    proxy_mode = str(
        data.get("proxy_mode") or getattr(settings, "proxy_mode", "system") or "system"
    ).strip().lower()
    if proxy_mode not in net_proxy.MODES:
        return {"ok": False, "message": "proxy_mode 只能是 system / direct / custom"}
    proxy_url = str(
        data.get("proxy_url")
        if "proxy_url" in data and data.get("proxy_url") is not None
        else getattr(settings, "proxy_url", "")
    ).strip()
    if proxy_mode == "custom" and not proxy_url:
        return {"ok": False, "message": "自定义代理模式下请填写代理地址"}

    key = str(data.get("decision_api_key") or "").strip()
    if not key:
        saved_base = (
            str(getattr(settings, "decision_base_url", "") or "").strip().rstrip("/")
            or DEFAULT_DECISION_BASE_URL
        )
        if base == saved_base:
            key = str(getattr(settings, "decision_api_key", "") or "").strip()
        if not key and base == str(getattr(settings, "base_url", "") or "").strip().rstrip("/"):
            key = str(getattr(settings, "api_key", "") or "").strip()
        if not key and base == str(getattr(settings, "summary_base_url", "") or "").strip().rstrip("/"):
            key = str(getattr(settings, "summary_api_key", "") or "").strip()
    if not key:
        return {"ok": False, "message": "请填写决策 API Key"}

    sample = str(data.get("sample") or "").strip() or DEFAULT_PROBE_TEXT
    endpoint = endpoint_for(base)
    trace = _TimingTrace()
    started = time.monotonic()

    if transport is not None:
        client = JevDecisionClient(
            base_url=base,
            api_key=key,
            model=model,
            threshold=threshold,
            timeout=timeout,
            proxy_mode=proxy_mode,
            proxy_url=proxy_url,
            transport=transport,
        )
        try:
            answers = asyncio.run(client.decide_raw(sample, TURN_QUESTIONS))
        except DecisionError as exc:
            return {
                "ok": False,
                "message": str(exc),
                "endpoint": client.endpoint,
                "model": client.model,
            }
    else:
        sync_client = _get_probe_client(
            endpoint,
            proxy_mode=proxy_mode,
            proxy_url=proxy_url,
            timeout=timeout,
        )
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }
        req_body = {
            "model": model,
            "state": sample[:MAX_STATE_CHARS],
            "questions": TURN_QUESTIONS,
        }
        try:
            resp = sync_client.post(
                endpoint,
                headers=headers,
                json=req_body,
                extensions={"trace": trace},
            )
        except httpx.HTTPError as exc:
            return {
                "ok": False,
                "message": f"Jev 决策请求失败：{exc}",
                "endpoint": endpoint,
                "model": model,
            }
        if resp.status_code >= 400:
            detail = resp.text[:200].strip()
            return {
                "ok": False,
                "message": f"Jev 决策 HTTP {resp.status_code}：{detail}",
                "endpoint": endpoint,
                "model": model,
            }
        try:
            body = resp.json()
        except ValueError:
            return {
                "ok": False,
                "message": "Jev 决策返回不是合法 JSON",
                "endpoint": endpoint,
                "model": model,
            }
        answers = body.get("answers") if isinstance(body, dict) else None
        if not isinstance(answers, dict):
            return {
                "ok": False,
                "message": "Jev 决策返回缺少 answers 字段",
                "endpoint": endpoint,
                "model": model,
            }

    finished = time.monotonic()
    elapsed_ms = int(round((finished - started) * 1000))
    connect_ms, server_ms, reused = trace.summary(started, finished)

    scores: dict[str, float] = {}
    for qkey in TURN_QUESTIONS:
        score = _extract_noul_score(answers.get(qkey))
        if score is not None:
            scores[qkey] = round(score, 3)
    if not scores:
        return {
            "ok": False,
            "message": "接口已返回，但未解析出有效概率字段",
            "endpoint": endpoint,
            "model": model,
        }

    decision = {
        "needs_thinking": scores.get("needs_thinking", 0.0) >= threshold,
        "wants_search": scores.get("wants_search", 0.0) >= threshold,
        "wants_power": scores.get("wants_power", 0.0) >= threshold,
        "wants_action": scores.get("wants_action", 0.0) >= threshold,
    }
    summary = (
        f"思考 {scores.get('needs_thinking', 0.0):.2f} / "
        f"搜索 {scores.get('wants_search', 0.0):.2f} / "
        f"电源 {scores.get('wants_power', 0.0):.2f} / "
        f"操作 {scores.get('wants_action', 0.0):.2f}"
    )
    if trace.saw_event:
        if reused:
            timing_label = f"{elapsed_ms}ms，复用连接 · 服务端 {server_ms}ms"
        else:
            timing_label = f"{elapsed_ms}ms，建连 {connect_ms}ms + 服务端 {server_ms}ms"
    else:
        timing_label = f"{elapsed_ms}ms"
    return {
        "ok": True,
        "message": f"连接正常（{timing_label}）· {summary}",
        "elapsed_ms": elapsed_ms,
        "connect_ms": connect_ms,
        "server_ms": server_ms,
        "reused": reused,
        "endpoint": endpoint,
        "model": model,
        "scores": scores,
        "decision": decision,
    }
