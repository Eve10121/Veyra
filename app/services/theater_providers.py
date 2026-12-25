"""剧场多协议模型适配：OpenAI 兼容、Anthropic Messages、Gemini GenerateContent。

只负责纯请求构造与响应解析，不参与文件存储、伙伴模式或工具执行。
"""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote, urlsplit

ALLOWED_PROTOCOLS = ("auto", "openai", "anthropic", "gemini")
ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_ANTHROPIC_MAX_TOKENS = 4096


def normalize_protocol(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text if text in ALLOWED_PROTOCOLS else "auto"


def resolve_protocol(base_url: str = "", provider: str = "", api_protocol: str = "") -> str:
    """auto 仅识别官方 host（且排除 OpenAI 兼容路径），不按旧 provider 标签强行切原生协议。"""
    chosen = normalize_protocol(api_protocol)
    if chosen in ("openai", "anthropic", "gemini"):
        return chosen
    parsed = urlsplit(str(base_url or "").strip())
    host = (parsed.hostname or "").lower()
    path = parsed.path.lower()
    if host == "anthropic.com" or host.endswith(".anthropic.com"):
        return "anthropic"
    if host == "generativelanguage.googleapis.com" and not re.search(r"/openai(?:/|$)", path):
        return "gemini"
    return "openai"


def _clean_base(base_url: str) -> str:
    return str(base_url or "").strip().rstrip("/")


def anthropic_messages_url(base_url: str) -> str:
    base = _clean_base(base_url) or "https://api.anthropic.com"
    if re.search(r"/v1/messages/?$", base, re.IGNORECASE):
        return base
    if re.search(r"/v1/?$", base, re.IGNORECASE):
        return f"{base}/messages"
    return f"{base}/v1/messages"


def anthropic_models_url(base_url: str) -> str:
    base = _clean_base(base_url) or "https://api.anthropic.com"
    if re.search(r"/v1/messages/?$", base, re.IGNORECASE):
        base = re.sub(r"/messages/?$", "", base, flags=re.IGNORECASE)
    if re.search(r"/v1/?$", base, re.IGNORECASE):
        return f"{base}/models"
    return f"{base}/v1/models"


def gemini_url(base_url: str, model: str, stream: bool) -> str:
    base = _clean_base(base_url) or "https://generativelanguage.googleapis.com"
    base = re.sub(r"/models/[^/]+:.*$", "", base, flags=re.IGNORECASE)
    if not re.search(r"/v1(?:beta)?/?$", base, re.IGNORECASE):
        base = f"{base}/v1beta"
    model_name = quote(str(model or "").strip(), safe=".-_")
    action = "streamGenerateContent?alt=sse" if stream else "generateContent"
    return f"{base}/models/{model_name}:{action}"


def gemini_models_url(base_url: str) -> str:
    base = _clean_base(base_url) or "https://generativelanguage.googleapis.com"
    if not re.search(r"/v1(?:beta)?/?$", base, re.IGNORECASE):
        base = f"{base}/v1beta"
    return f"{base}/models"


def json_parse(text: Any, fallback: Any = None) -> Any:
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(str(text))
    except (TypeError, ValueError):
        return fallback


def _text_content(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") in (None, "text"))
    return str(content)


def _anthropic_tools(tools: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(tools, list):
        return out
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        if tool.get("type") == "function" and isinstance(tool.get("function"), dict):
            fn = tool["function"]
            name = str(fn.get("name") or "").strip()
            if not name:
                continue
            out.append({
                "name": name,
                "description": str(fn.get("description") or ""),
                "input_schema": fn.get("parameters") if isinstance(fn.get("parameters"), dict)
                else {"type": "object", "properties": {}},
            })
        elif tool.get("name") and ("input_schema" in tool or "description" in tool):
            item = dict(tool)
            if not isinstance(item.get("input_schema"), dict):
                item["input_schema"] = {"type": "object", "properties": {}}
            out.append(item)
    return out


def _anthropic_tool_choice(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, str):
        return {
            "auto": {"type": "auto"},
            "required": {"type": "any"},
            "any": {"type": "any"},
            "none": {"type": "none"},
        }.get(raw.strip().lower())
    if isinstance(raw, dict):
        if raw.get("type") == "function" and isinstance(raw.get("function"), dict):
            name = str(raw["function"].get("name") or "").strip()
            return {"type": "tool", "name": name} if name else None
        if raw.get("type") in ("auto", "any", "none"):
            return {"type": raw["type"]}
        if raw.get("type") == "tool" and raw.get("name"):
            return {"type": "tool", "name": str(raw["name"])}
    return None


def _name_prefix(content: str, name: Any) -> str:
    name = str(name or "").strip()
    if not name or name.startswith("example_"):
        return content
    return f"{name}: {content}"


def convert_anthropic_messages(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    system: list[dict[str, Any]] = []
    remaining = list(messages or [])
    index = 0
    while index < len(remaining) and str(remaining[index].get("role") or "") == "system":
        text = _text_content(remaining[index].get("content"))
        if text:
            system.append({"type": "text", "text": text})
        index += 1
    remaining = remaining[index:]
    if not remaining:
        remaining = [{"role": "user", "content": "Continue."}]

    converted: list[dict[str, Any]] = []
    for item in remaining:
        role = str(item.get("role") or "user").strip().lower()
        name = item.get("name")
        content = _text_content(item.get("content"))
        if role == "assistant" and isinstance(item.get("tool_calls"), list) and item["tool_calls"]:
            blocks: list[dict[str, Any]] = []
            if content:
                blocks.append({"type": "text", "text": content})
            for tc in item["tool_calls"]:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                args = json_parse(fn.get("arguments"), {})
                if not isinstance(args, dict):
                    args = {}
                blocks.append({
                    "type": "tool_use",
                    "id": str(tc.get("id") or f"toolu_{len(converted)}"),
                    "name": str(fn.get("name") or ""),
                    "input": args,
                })
            role = "assistant"
        elif role == "tool":
            blocks = [{
                "type": "tool_result",
                "tool_use_id": str(item.get("tool_call_id") or ""),
                "content": content,
            }]
            role = "user"
        else:
            if role == "system":
                role = "user"
            role = "assistant" if role == "assistant" else "user"
            text = _name_prefix(content, name)
            blocks = [{"type": "text", "text": text if text else "\u200b"}]
        if converted and converted[-1]["role"] == role:
            converted[-1]["content"].extend(blocks)
        else:
            converted.append({"role": role, "content": blocks})

    if converted and converted[0]["role"] != "user":
        converted.insert(0, {"role": "user", "content": [{"type": "text", "text": "Continue."}]})
    return converted, system


def _claude_thinking_requested(model: str, sampling: dict[str, Any]) -> dict[str, Any] | None:
    effort = str(sampling.get("reasoning_effort") or "").strip().lower()
    raw_think = sampling.get("thinking")
    if not effort and not isinstance(raw_think, dict):
        return None
    mdl = str(model or "").lower()
    thinking_model = bool(re.search(r"claude-(?:3[-.]?7|[4-9])", mdl)) or bool(re.search(r"claude-(?:opus|sonnet|haiku)-(?:4|5)", mdl))
    if not thinking_model:
        return None
    max_tokens = int(sampling.get("__max_tokens") or DEFAULT_ANTHROPIC_MAX_TOKENS)
    if isinstance(raw_think, dict) and raw_think.get("type") == "enabled":
        budget = int(raw_think.get("budget_tokens") or 1024)
    else:
        budget = {"low": 1024, "medium": 2048, "high": 4096}.get(effort, 1024)
    budget = max(1024, min(budget, max(1024, max_tokens - 1)))
    return {"type": "enabled", "budget_tokens": budget}


def build_anthropic_request(
    ep: dict[str, Any],
    messages: list[dict[str, Any]],
    sampling: dict[str, Any] | None,
    *,
    stream: bool = True,
    model: str = "",
) -> dict[str, Any]:
    samp = sampling if isinstance(sampling, dict) else {}
    mdl = str(model or ep.get("model") or "").strip()
    converted, system = convert_anthropic_messages(messages)
    raw_mt = samp.get("max_tokens", ep.get("max_tokens", DEFAULT_ANTHROPIC_MAX_TOKENS))
    try:
        max_tokens = int(raw_mt) if raw_mt not in (None, "") else 0
    except (TypeError, ValueError):
        max_tokens = 0
    if max_tokens <= 0:
        max_tokens = DEFAULT_ANTHROPIC_MAX_TOKENS
    body: dict[str, Any] = {
        "model": mdl,
        "messages": converted,
        "max_tokens": max(1, max_tokens),
        "stream": bool(stream),
    }
    if system:
        body["system"] = system
    if "temperature" in samp and samp.get("temperature") is not None:
        try:
            body["temperature"] = max(0.0, min(2.0, float(samp["temperature"])))
        except (TypeError, ValueError):
            pass
    if "top_p" in samp and samp.get("top_p") is not None:
        try:
            body["top_p"] = max(0.01, min(1.0, float(samp["top_p"])))
        except (TypeError, ValueError):
            pass
    if "top_k" in samp and samp.get("top_k") not in (None, ""):
        try:
            body["top_k"] = max(1, int(samp["top_k"]))
        except (TypeError, ValueError):
            pass
    stops = samp.get("stop_sequences", samp.get("stop_strings", samp.get("stop")))
    if isinstance(stops, str) and stops.strip():
        stops = [s.strip() for s in re.split(r"[\r\n,]+", stops) if s.strip()]
    if isinstance(stops, list):
        clean = [str(s).strip() for s in stops if str(s or "").strip()][:16]
        if clean:
            body["stop_sequences"] = clean
    tools = _anthropic_tools(samp.get("tools"))
    if tools:
        body["tools"] = tools
        choice = _anthropic_tool_choice(samp.get("tool_choice"))
        if choice:
            body["tool_choice"] = choice
    thinking = _claude_thinking_requested(mdl, {**samp, "__max_tokens": body["max_tokens"]})
    if thinking:
        if body["max_tokens"] <= thinking["budget_tokens"]:
            body["max_tokens"] = thinking["budget_tokens"] + 1024
        body["thinking"] = thinking
        # Anthropic extended thinking 要求不使用自定义 temperature/top_p/top_k
        body.pop("temperature", None)
        body.pop("top_p", None)
        body.pop("top_k", None)
    headers = {
        "Content-Type": "application/json",
        "x-api-key": str(ep.get("api_key") or ""),
        "anthropic-version": ANTHROPIC_VERSION,
    }
    if stream:
        headers["Accept"] = "text/event-stream"
    return {"url": anthropic_messages_url(str(ep.get("base_url") or "")), "headers": headers, "body": body}


_GEMINI_NO_SAMPLING = re.compile(r"gemini-3\.[67]-flash|gemini-3\.5-flash-lite")


def _gemini_tools(tools: Any) -> list[dict[str, Any]]:
    declarations: list[dict[str, Any]] = []
    if not isinstance(tools, list):
        return []
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        fn = tool.get("function") if tool.get("type") == "function" and isinstance(tool.get("function"), dict) else None
        if fn:
            name = str(fn.get("name") or "").strip()
            if not name:
                continue
            params = fn.get("parameters") if isinstance(fn.get("parameters"), dict) else {"type": "object", "properties": {}}
            params = dict(params)
            params.pop("$schema", None)
            declarations.append({
                "name": name,
                "description": str(fn.get("description") or ""),
                "parameters": params,
            })
        elif tool.get("name") and tool.get("parameters"):
            declarations.append(dict(tool))
    return [{"functionDeclarations": declarations}] if declarations else []


def _gemini_tool_choice(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, str):
        mapping = {"none": "NONE", "required": "ANY", "any": "ANY", "auto": "AUTO"}
        mode = mapping.get(raw.strip().lower())
        return {"mode": mode} if mode else None
    if isinstance(raw, dict):
        if raw.get("type") == "function" and isinstance(raw.get("function"), dict):
            name = str(raw["function"].get("name") or "").strip()
            return {"mode": "ANY", "allowedFunctionNames": [name]} if name else {"mode": "ANY"}
        if raw.get("type") == "auto":
            return {"mode": "AUTO"}
        if raw.get("type") in ("any", "required"):
            return {"mode": "ANY"}
        if raw.get("type") == "none":
            return {"mode": "NONE"}
    return None


def _gemini_generation_config(model: str, sampling: dict[str, Any], ep: dict[str, Any]) -> dict[str, Any]:
    config: dict[str, Any] = {}
    no_sampling = bool(_GEMINI_NO_SAMPLING.search(str(model or "").lower()))
    if not no_sampling:
        if sampling.get("temperature") is not None:
            try:
                config["temperature"] = max(0.0, min(2.0, float(sampling["temperature"])))
            except (TypeError, ValueError):
                pass
        if sampling.get("top_p") is not None:
            try:
                config["topP"] = max(0.01, min(1.0, float(sampling["top_p"])))
            except (TypeError, ValueError):
                pass
        if sampling.get("top_k") not in (None, ""):
            try:
                config["topK"] = max(1, int(sampling["top_k"]))
            except (TypeError, ValueError):
                pass
    raw_mt = sampling.get("max_tokens", ep.get("max_tokens"))
    try:
        max_tokens = int(raw_mt) if raw_mt not in (None, "") else 0
    except (TypeError, ValueError):
        max_tokens = 0
    if max_tokens > 0:
        config["maxOutputTokens"] = max(64, min(1_000_000, max_tokens))
    if sampling.get("seed") not in (None, ""):
        try:
            config["seed"] = int(sampling["seed"])
        except (TypeError, ValueError):
            pass
    stops = sampling.get("stop_strings", sampling.get("stop"))
    if isinstance(stops, str) and stops.strip():
        stops = [s.strip() for s in re.split(r"[\r\n,]+", stops) if s.strip()]
    if isinstance(stops, list):
        clean = [str(s).strip() for s in stops if str(s or "").strip()][:16]
        if clean:
            config["stopSequences"] = clean
    mdl = str(model or "").lower()
    is_thinking = bool(re.search(r"gemini-2\.5-(flash|pro)", mdl) or re.search(r"gemini-3(?:\.\d+)?-(flash|pro)", mdl))
    if is_thinking:
        include = sampling.get("include_reasoning")
        if include is None:
            include = True if sampling.get("reasoning_effort") else False
        thinking: dict[str, Any] = {"includeThoughts": bool(include)}
        effort = str(sampling.get("reasoning_effort") or "").strip().lower()
        if effort in ("low", "medium", "high"):
            budget = {"low": 1024, "medium": 2048, "high": 8192}[effort]
            if config.get("maxOutputTokens"):
                budget = max(512, min(budget, max(512, int(config["maxOutputTokens"]) - 1)))
            thinking["thinkingBudget"] = budget
        config["thinkingConfig"] = thinking
    return config


def convert_gemini_messages(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    system_parts: list[dict[str, Any]] = []
    remaining = list(messages or [])
    index = 0
    while index < len(remaining) and str(remaining[index].get("role") or "") == "system" and not remaining[index].get("tool_calls"):
        text = _text_content(remaining[index].get("content"))
        if text:
            system_parts.append({"text": text})
        index += 1
    remaining = remaining[index:]
    contents: list[dict[str, Any]] = []
    tool_names: dict[str, str] = {}
    for item in remaining:
        role = str(item.get("role") or "user").strip().lower()
        content = _text_content(item.get("content"))
        parts: list[dict[str, Any]] = []
        if role == "assistant" and isinstance(item.get("tool_calls"), list) and item["tool_calls"]:
            if content:
                parts.append({"text": content})
            for tc in item["tool_calls"]:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                name = str(fn.get("name") or "")
                args = json_parse(fn.get("arguments"), {})
                parts.append({"functionCall": {"name": name, "args": args if isinstance(args, dict) else {}}})
                if tc.get("id"):
                    tool_names[str(tc["id"])] = name
            role = "model"
        elif role == "tool":
            name = tool_names.get(str(item.get("tool_call_id") or ""), str(item.get("name") or "tool"))
            parts.append({"functionResponse": {"name": name, "response": {"name": name, "content": content}}})
            role = "user"
        else:
            if role == "assistant":
                role = "model"
            else:
                role = "user"
            text = _name_prefix(content, item.get("name"))
            parts.append({"text": text if text else "\u200b"})
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": role, "parts": parts})
    if not contents:
        contents = [{"role": "user", "parts": [{"text": "Continue."}]}]
    return contents, ["\n\n".join(p["text"] for p in system_parts)] if system_parts else []


def build_gemini_request(
    ep: dict[str, Any],
    messages: list[dict[str, Any]],
    sampling: dict[str, Any] | None,
    *,
    stream: bool = True,
    model: str = "",
) -> dict[str, Any]:
    samp = sampling if isinstance(sampling, dict) else {}
    mdl = str(model or ep.get("model") or "").strip()
    contents, system_texts = convert_gemini_messages(messages)
    body: dict[str, Any] = {"contents": contents}
    if system_texts:
        body["systemInstruction"] = {"parts": [{"text": text} for text in system_texts]}
    config = _gemini_generation_config(mdl, samp, ep)
    if config:
        body["generationConfig"] = config
    tools = _gemini_tools(samp.get("tools"))
    if tools:
        body["tools"] = tools
        choice = _gemini_tool_choice(samp.get("tool_choice"))
        if choice:
            body["toolConfig"] = {"functionCallingConfig": choice}
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": str(ep.get("api_key") or ""),
    }
    if stream:
        headers["Accept"] = "text/event-stream"
    return {"url": gemini_url(str(ep.get("base_url") or ""), mdl, bool(stream)), "headers": headers, "body": body}


def build_request(
    protocol: str,
    ep: dict[str, Any],
    messages: list[dict[str, Any]],
    sampling: dict[str, Any] | None,
    *,
    stream: bool = True,
    model: str = "",
) -> dict[str, Any]:
    if protocol == "anthropic":
        return build_anthropic_request(ep, messages, sampling, stream=stream, model=model)
    if protocol == "gemini":
        return build_gemini_request(ep, messages, sampling, stream=stream, model=model)
    raise ValueError(f"unsupported native protocol: {protocol}")


def _anthropic_stream_events(chunk: Any) -> list[tuple[str, dict[str, Any]]]:
    if not isinstance(chunk, dict):
        return []
    typ = str(chunk.get("type") or "")
    index = chunk.get("index", 0)
    events: list[tuple[str, dict[str, Any]]] = []
    if typ == "content_block_start":
        block = chunk.get("content_block") if isinstance(chunk.get("content_block"), dict) else {}
        if block.get("type") == "tool_use":
            events.append(("tool_calls", {"tool_calls": [{
                "index": index,
                "id": str(block.get("id") or ""),
                "type": "function",
                "function": {"name": str(block.get("name") or ""), "arguments": ""},
            }]}))
        elif block.get("type") == "text" and block.get("text"):
            events.append(("delta", {"text": str(block["text"])}))
        elif block.get("type") == "thinking" and block.get("thinking"):
            events.append(("reasoning", {"text": str(block["thinking"])}))
    elif typ == "content_block_delta":
        delta = chunk.get("delta") if isinstance(chunk.get("delta"), dict) else {}
        dtype = str(delta.get("type") or "")
        if dtype == "text_delta" and delta.get("text"):
            events.append(("delta", {"text": str(delta["text"])}))
        elif dtype == "thinking_delta" and delta.get("thinking"):
            events.append(("reasoning", {"text": str(delta["thinking"])}))
        elif dtype == "input_json_delta" and delta.get("partial_json"):
            events.append(("tool_calls", {"tool_calls": [{
                "index": index,
                "function": {"arguments": str(delta["partial_json"])},
            }]}))
    elif typ == "error":
        err = chunk.get("error") if isinstance(chunk.get("error"), dict) else {}
        events.append(("error", {"error": str(err.get("message") or "Claude 返回错误")[:400]}))
    return events


def _gemini_stream_events(chunk: Any) -> list[tuple[str, dict[str, Any]]]:
    if not isinstance(chunk, dict):
        return []
    events: list[tuple[str, dict[str, Any]]] = []
    if isinstance(chunk.get("error"), dict):
        return [("error", {"error": str(chunk["error"].get("message") or "Gemini 返回错误")[:400]})]
    candidates = chunk.get("candidates")
    if not isinstance(candidates, list):
        return []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        content = candidate.get("content") if isinstance(candidate.get("content"), dict) else {}
        parts = content.get("parts")
        if isinstance(parts, list):
            tool_index = 0
            for part in parts:
                if not isinstance(part, dict):
                    continue
                if part.get("thought") is True and part.get("text"):
                    events.append(("reasoning", {"text": str(part["text"])}))
                    continue
                if part.get("text"):
                    events.append(("delta", {"text": str(part["text"])}))
                if isinstance(part.get("functionCall"), dict):
                    fc = part["functionCall"]
                    args = fc.get("args")
                    if not isinstance(args, (dict, list)):
                        args = {}
                    events.append(("tool_calls", {"tool_calls": [{
                        "index": tool_index,
                        "id": str(fc.get("id") or f"call_{tool_index}"),
                        "type": "function",
                        "function": {"name": str(fc.get("name") or ""), "arguments": json.dumps(args, ensure_ascii=False)},
                    }]}))
                    tool_index += 1
    return events


def parse_stream_data(protocol: str, data: Any) -> list[tuple[str, dict[str, Any]]]:
    """解析单条 SSE data 的 JSON，返回标准事件列表。"""
    if protocol == "anthropic":
        return _anthropic_stream_events(data)
    if protocol == "gemini":
        return _gemini_stream_events(data)
    return []


def parse_response(protocol: str, data: Any) -> dict[str, Any]:
    """解析非流式响应。"""
    if not isinstance(data, dict):
        return {"text": "", "reasoning": "", "tool_calls": []}
    if protocol == "anthropic":
        texts: list[str] = []
        reasoning: list[str] = []
        tools: list[dict[str, Any]] = []
        for block in data.get("content", []) if isinstance(data.get("content"), list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                texts.append(str(block.get("text") or ""))
            elif block.get("type") == "thinking":
                reasoning.append(str(block.get("thinking") or ""))
            elif block.get("type") == "tool_use":
                tools.append({
                    "id": str(block.get("id") or ""),
                    "type": "function",
                    "function": {
                        "name": str(block.get("name") or ""),
                        "arguments": json.dumps(block.get("input") if isinstance(block.get("input"), dict) else {}, ensure_ascii=False),
                    },
                })
        return {"text": "\n".join(t for t in texts if t), "reasoning": "".join(reasoning), "tool_calls": tools}
    if protocol == "gemini":
        texts: list[str] = []
        reasoning: list[str] = []
        tools: list[dict[str, Any]] = []
        candidates = data.get("candidates") if isinstance(data.get("candidates"), list) else []
        for candidate in candidates[:1]:
            if not isinstance(candidate, dict):
                continue
            content = candidate.get("content") if isinstance(candidate.get("content"), dict) else {}
            for part in content.get("parts", []) if isinstance(content.get("parts"), list) else []:
                if not isinstance(part, dict):
                    continue
                if part.get("thought") is True and part.get("text"):
                    reasoning.append(str(part["text"]))
                elif part.get("text"):
                    texts.append(str(part["text"]))
                if isinstance(part.get("functionCall"), dict):
                    fc = part["functionCall"]
                    tools.append({
                        "id": str(fc.get("id") or f"call_{len(tools)}"),
                        "type": "function",
                        "function": {
                            "name": str(fc.get("name") or ""),
                            "arguments": json.dumps(fc.get("args") if isinstance(fc.get("args"), dict) else {}, ensure_ascii=False),
                        },
                    })
        return {"text": "".join(texts), "reasoning": "".join(reasoning), "tool_calls": tools}
    return {"text": "", "reasoning": "", "tool_calls": []}


def models_url_and_headers(protocol: str, base_url: str, api_key: str) -> tuple[str, dict[str, str]]:
    if protocol == "anthropic":
        return anthropic_models_url(base_url), {
            "x-api-key": api_key,
            "anthropic-version": ANTHROPIC_VERSION,
            "Accept": "application/json",
        }
    if protocol == "gemini":
        return gemini_models_url(base_url), {
            "x-goog-api-key": api_key,
            "Accept": "application/json",
        }
    return f"{_clean_base(base_url)}/models", {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }


def parse_models(protocol: str, data: Any) -> list[str]:
    items: list[Any] = []
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        for key in ("data", "models", "result"):
            if isinstance(data.get(key), list):
                items = data[key]
                break
    models: list[str] = []
    seen: set[str] = set()
    for item in items:
        if protocol == "gemini":
            raw = item.get("name") if isinstance(item, dict) else item
            name = str(raw or "").strip()
            if name.startswith("models/"):
                name = name[len("models/"):]
        elif protocol == "anthropic":
            name = str(item.get("id") if isinstance(item, dict) else item or "").strip()
        else:
            if isinstance(item, dict):
                name = str(item.get("id") or item.get("model") or item.get("name") or "").strip()
            else:
                name = str(item or "").strip()
        if name and name not in seen:
            seen.add(name)
            models.append(name)
    models.sort(key=str.lower)
    return models
