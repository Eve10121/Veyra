// 剧场多协议模型适配（纯 JS，PC 离线页面与 Android 离线剧场共用）
// OpenAI 兼容请求继续由 theater-offline.js 构建；这里负责 Anthropic / Gemini 原生协议。
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) (root.VeyraTheater = root.VeyraTheater || {}).providerAdapters = api;
})(typeof globalThis === 'undefined' ? this : globalThis, function () {
  'use strict';
  const ALLOWED_PROTOCOLS = ['auto', 'openai', 'anthropic', 'gemini'];
  const ANTHROPIC_VERSION = '2023-06-01';
  const DEFAULT_ANTHROPIC_MAX_TOKENS = 4096;

  function normalizeProtocol(value) {
    const text = String(value || '').trim().toLowerCase();
    return ALLOWED_PROTOCOLS.includes(text) ? text : 'auto';
  }

  function resolveProtocol(baseUrl, provider, apiProtocol) {
    const chosen = normalizeProtocol(apiProtocol);
    if (chosen !== 'auto') return chosen;
    let host = '';
    let path = '';
    try {
      const parsed = new URL(String(baseUrl || '').trim());
      host = parsed.hostname.toLowerCase();
      path = parsed.pathname.toLowerCase();
    } catch (_) { /* invalid URL falls back to OpenAI compatible */ }
    if (host === 'anthropic.com' || host.endsWith('.anthropic.com')) return 'anthropic';
    if (host === 'generativelanguage.googleapis.com' && !/\/openai(?:\/|$)/.test(path)) return 'gemini';
    return 'openai';
  }

  function cleanBase(baseUrl) {
    return String(baseUrl || '').trim().replace(/\/+$/, '');
  }
  function anthropicMessagesUrl(baseUrl) {
    let base = cleanBase(baseUrl) || 'https://api.anthropic.com';
    if (/\/v1\/messages\/?$/i.test(base)) return base;
    if (/\/v1\/?$/i.test(base)) return `${base}/messages`;
    return `${base}/v1/messages`;
  }
  function anthropicModelsUrl(baseUrl) {
    let base = cleanBase(baseUrl) || 'https://api.anthropic.com';
    if (/\/v1\/messages\/?$/i.test(base)) base = base.replace(/\/messages\/?$/i, '');
    if (/\/v1\/?$/i.test(base)) return `${base}/models`;
    return `${base}/v1/models`;
  }
  function geminiUrl(baseUrl, model, stream) {
    let base = cleanBase(baseUrl) || 'https://generativelanguage.googleapis.com';
    base = base.replace(/\/models\/[^/]+:.*$/i, '');
    if (!/\/v1(?:beta)?\/?$/i.test(base)) base = `${base}/v1beta`;
    const modelName = encodeURIComponent(String(model || '').trim());
    const action = stream ? 'streamGenerateContent?alt=sse' : 'generateContent';
    return `${base}/models/${modelName}:${action}`;
  }
  function geminiModelsUrl(baseUrl) {
    let base = cleanBase(baseUrl) || 'https://generativelanguage.googleapis.com';
    if (!/\/v1(?:beta)?\/?$/i.test(base)) base = `${base}/v1beta`;
    return `${base}/models`;
  }

  function textContent(content) {
    if (content === undefined || content === null) return '';
    if (typeof content === 'string') return content;
    if (Array.isArray(content)) return content.map((p) => (p && typeof p.text === 'string' ? p.text : '')).join('');
    return String(content);
  }
  function parseJson(text, fallback) {
    if (text && typeof text === 'object') return text;
    try { return JSON.parse(String(text)); } catch (_) { return fallback; }
  }
  function namePrefix(content, name) {
    const value = String(name || '').trim();
    if (!value || value.startsWith('example_')) return content;
    return `${value}: ${content}`;
  }
  function anthropicTools(tools) {
    const out = [];
    if (!Array.isArray(tools)) return out;
    for (const tool of tools) {
      if (!tool || typeof tool !== 'object') continue;
      if (tool.type === 'function' && tool.function && typeof tool.function === 'object') {
        const fn = tool.function;
        if (!fn.name) continue;
        out.push({
          name: String(fn.name),
          description: String(fn.description || ''),
          input_schema: (fn.parameters && typeof fn.parameters === 'object')
            ? fn.parameters : { type: 'object', properties: {} },
        });
      } else if (tool.name && (tool.input_schema || tool.description)) {
        out.push(Object.assign({}, tool, {
          input_schema: (tool.input_schema && typeof tool.input_schema === 'object')
            ? tool.input_schema : { type: 'object', properties: {} },
        }));
      }
    }
    return out;
  }
  function anthropicToolChoice(raw) {
    if (typeof raw === 'string') {
      return { auto: { type: 'auto' }, required: { type: 'any' }, any: { type: 'any' }, none: { type: 'none' } }[raw.trim().toLowerCase()] || null;
    }
    if (raw && typeof raw === 'object') {
      if (raw.type === 'function' && raw.function && raw.function.name) return { type: 'tool', name: String(raw.function.name) };
      if (['auto', 'any', 'none'].includes(raw.type)) return { type: raw.type };
      if (raw.type === 'tool' && raw.name) return { type: 'tool', name: String(raw.name) };
    }
    return null;
  }
  function convertAnthropicMessages(messages) {
    const system = [];
    let remaining = Array.isArray(messages) ? messages.slice() : [];
    let index = 0;
    while (index < remaining.length && String(remaining[index].role || '') === 'system') {
      const text = textContent(remaining[index].content);
      if (text) system.push({ type: 'text', text });
      index += 1;
    }
    remaining = remaining.slice(index);
    if (!remaining.length) remaining = [{ role: 'user', content: 'Continue.' }];
    const converted = [];
    for (const item of remaining) {
      let role = String(item.role || 'user').trim().toLowerCase();
      const content = textContent(item.content);
      let blocks;
      if (role === 'assistant' && Array.isArray(item.tool_calls) && item.tool_calls.length) {
        blocks = [];
        if (content) blocks.push({ type: 'text', text: content });
        for (const tc of item.tool_calls) {
          if (!tc || typeof tc !== 'object') continue;
          const fn = (tc.function && typeof tc.function === 'object') ? tc.function : {};
          let args = parseJson(fn.arguments, {});
          if (!args || typeof args !== 'object' || Array.isArray(args)) args = {};
          blocks.push({
            type: 'tool_use',
            id: String(tc.id || `toolu_${converted.length}`),
            name: String(fn.name || ''),
            input: args,
          });
        }
        role = 'assistant';
      } else if (role === 'tool') {
        blocks = [{
          type: 'tool_result',
          tool_use_id: String(item.tool_call_id || ''),
          content,
        }];
        role = 'user';
      } else {
        if (role === 'system') role = 'user';
        role = role === 'assistant' ? 'assistant' : 'user';
        const text = namePrefix(content, item.name);
        blocks = [{ type: 'text', text: text || '\u200b' }];
      }
      if (converted.length && converted[converted.length - 1].role === role) {
        converted[converted.length - 1].content.push(...blocks);
      } else {
        converted.push({ role, content: blocks });
      }
    }
    if (converted.length && converted[0].role !== 'user') {
      converted.unshift({ role: 'user', content: [{ type: 'text', text: 'Continue.' }] });
    }
    return { messages: converted, system };
  }
  function claudeThinkingRequested(model, sampling, maxTokens) {
    const effort = String(sampling.reasoning_effort || '').trim().toLowerCase();
    const rawThink = sampling.thinking;
    if (!effort && !(rawThink && typeof rawThink === 'object')) return null;
    const mdl = String(model || '').toLowerCase();
    if (!/claude-(?:3[-.]?7|[4-9])/.test(mdl) && !/claude-(?:opus|sonnet|haiku)-(?:4|5)/.test(mdl)) return null;
    let budget;
    if (rawThink && typeof rawThink === 'object' && rawThink.type === 'enabled') budget = Number(rawThink.budget_tokens) || 1024;
    else budget = ({ low: 1024, medium: 2048, high: 4096 })[effort] || 1024;
    budget = Math.max(1024, Math.min(budget, Math.max(1024, Number(maxTokens) - 1)));
    return { type: 'enabled', budget_tokens: budget };
  }
  function buildAnthropicRequest(cfg, apiKey, messages, sampling, stream, model) {
    const samp = (sampling && typeof sampling === 'object') ? sampling : {};
    const mdl = String(model || samp.model || cfg.model || '').trim();
    const converted = convertAnthropicMessages(messages);
    const rawMt = samp.max_tokens !== undefined ? samp.max_tokens : cfg.max_tokens;
    let maxTokens = Math.trunc(Number(rawMt));
    if (!Number.isFinite(maxTokens) || maxTokens <= 0) maxTokens = DEFAULT_ANTHROPIC_MAX_TOKENS;
    const body = { model: mdl, messages: converted.messages, max_tokens: Math.max(1, maxTokens), stream: Boolean(stream) };
    if (converted.system.length) body.system = converted.system;
    if (samp.temperature !== undefined && samp.temperature !== null && samp.temperature !== '') {
      body.temperature = Math.max(0, Math.min(2, Number(samp.temperature)));
    }
    if (samp.top_p !== undefined && samp.top_p !== null && samp.top_p !== '') {
      body.top_p = Math.max(0.01, Math.min(1, Number(samp.top_p)));
    }
    if (samp.top_k !== undefined && samp.top_k !== null && samp.top_k !== '') {
      body.top_k = Math.max(1, Math.trunc(Number(samp.top_k)));
    }
    const stopsRaw = samp.stop_sequences !== undefined ? samp.stop_sequences
      : (samp.stop_strings !== undefined ? samp.stop_strings : samp.stop);
    if (stopsRaw !== undefined && stopsRaw !== null && stopsRaw !== '') {
      const stops = (Array.isArray(stopsRaw) ? stopsRaw : String(stopsRaw).split(/[\r\n,]+/))
        .map((s) => String(s || '').trim()).filter(Boolean).slice(0, 16);
      if (stops.length) body.stop_sequences = stops;
    }
    const tools = anthropicTools(samp.tools);
    if (tools.length) {
      body.tools = tools;
      const choice = anthropicToolChoice(samp.tool_choice);
      if (choice) body.tool_choice = choice;
    }
    const thinking = claudeThinkingRequested(mdl, samp, body.max_tokens);
    if (thinking) {
      if (body.max_tokens <= thinking.budget_tokens) body.max_tokens = thinking.budget_tokens + 1024;
      body.thinking = thinking;
      delete body.temperature;
      delete body.top_p;
      delete body.top_k;
    }
    const headers = {
      'Content-Type': 'application/json',
      'x-api-key': String(apiKey || ''),
      'anthropic-version': ANTHROPIC_VERSION,
    };
    if (stream) headers.Accept = 'text/event-stream';
    return { url: anthropicMessagesUrl(cfg.base_url), headers, body };
  }
  const GEMINI_NO_SAMPLING = /gemini-3\.[67]-flash|gemini-3\.5-flash-lite/;
  function geminiTools(tools) {
    const declarations = [];
    if (!Array.isArray(tools)) return [];
    for (const tool of tools) {
      if (!tool || typeof tool !== 'object') continue;
      if (tool.type === 'function' && tool.function && typeof tool.function === 'object') {
        const fn = tool.function;
        if (!fn.name) continue;
        const params = Object.assign({}, (fn.parameters && typeof fn.parameters === 'object') ? fn.parameters : { type: 'object', properties: {} });
        delete params.$schema;
        declarations.push({ name: String(fn.name), description: String(fn.description || ''), parameters: params });
      } else if (tool.name && tool.parameters) {
        declarations.push(Object.assign({}, tool));
      }
    }
    return declarations.length ? [{ functionDeclarations: declarations }] : [];
  }
  function geminiToolChoice(raw) {
    if (typeof raw === 'string') {
      const mode = { none: 'NONE', required: 'ANY', any: 'ANY', auto: 'AUTO' }[raw.trim().toLowerCase()];
      return mode ? { mode } : null;
    }
    if (raw && typeof raw === 'object') {
      if (raw.type === 'function' && raw.function && raw.function.name) return { mode: 'ANY', allowedFunctionNames: [String(raw.function.name)] };
      if (raw.type === 'auto') return { mode: 'AUTO' };
      if (raw.type === 'any' || raw.type === 'required') return { mode: 'ANY' };
      if (raw.type === 'none') return { mode: 'NONE' };
    }
    return null;
  }
  function convertGeminiMessages(messages) {
    const systemParts = [];
    let remaining = Array.isArray(messages) ? messages.slice() : [];
    let index = 0;
    while (index < remaining.length && String(remaining[index].role || '') === 'system'
      && !(Array.isArray(remaining[index].tool_calls) && remaining[index].tool_calls.length)) {
      const text = textContent(remaining[index].content);
      if (text) systemParts.push({ text });
      index += 1;
    }
    remaining = remaining.slice(index);
    const contents = [];
    const toolNames = new Map();
    for (const item of remaining) {
      let role = String(item.role || 'user').trim().toLowerCase();
      const content = textContent(item.content);
      const parts = [];
      if (role === 'assistant' && Array.isArray(item.tool_calls) && item.tool_calls.length) {
        if (content) parts.push({ text: content });
        for (const tc of item.tool_calls) {
          if (!tc || typeof tc !== 'object') continue;
          const fn = (tc.function && typeof tc.function === 'object') ? tc.function : {};
          let args = parseJson(fn.arguments, {});
          if (!args || typeof args !== 'object') args = {};
          parts.push({ functionCall: { name: String(fn.name || ''), args } });
          if (tc.id) toolNames.set(String(tc.id), String(fn.name || ''));
        }
        role = 'model';
      } else if (role === 'tool') {
        const toolName = toolNames.get(String(item.tool_call_id || '')) || String(item.name || 'tool');
        parts.push({ functionResponse: { name: toolName, response: { name: toolName, content } } });
        role = 'user';
      } else {
        role = role === 'assistant' ? 'model' : 'user';
        const text = namePrefix(content, item.name);
        parts.push({ text: text || '\u200b' });
      }
      if (contents.length && contents[contents.length - 1].role === role) {
        contents[contents.length - 1].parts.push(...parts);
      } else {
        contents.push({ role, parts });
      }
    }
    return { contents: contents.length ? contents : [{ role: 'user', parts: [{ text: 'Continue.' }] }], systemParts };
  }
  function buildGeminiRequest(cfg, apiKey, messages, sampling, stream, model) {
    const samp = (sampling && typeof sampling === 'object') ? sampling : {};
    const mdl = String(model || samp.model || cfg.model || '').trim();
    const converted = convertGeminiMessages(messages);
    const body = { contents: converted.contents };
    if (converted.systemParts.length) body.systemInstruction = { parts: converted.systemParts };
    const cfgGen = {};
    const noSampling = GEMINI_NO_SAMPLING.test(mdl.toLowerCase());
    if (!noSampling) {
      if (samp.temperature !== undefined && samp.temperature !== null && samp.temperature !== '') {
        cfgGen.temperature = Math.max(0, Math.min(2, Number(samp.temperature)));
      }
      if (samp.top_p !== undefined && samp.top_p !== null && samp.top_p !== '') {
        cfgGen.topP = Math.max(0.01, Math.min(1, Number(samp.top_p)));
      }
      if (samp.top_k !== undefined && samp.top_k !== null && samp.top_k !== '') {
        cfgGen.topK = Math.max(1, Math.trunc(Number(samp.top_k)));
      }
    }
    const rawMt = samp.max_tokens !== undefined ? samp.max_tokens : cfg.max_tokens;
    const maxTokens = Math.trunc(Number(rawMt));
    if (Number.isFinite(maxTokens) && maxTokens > 0) cfgGen.maxOutputTokens = Math.max(64, Math.min(1000000, maxTokens));
    if (samp.seed !== undefined && samp.seed !== null && samp.seed !== '') {
      cfgGen.seed = Math.trunc(Number(samp.seed));
    }
    const stopsRaw = samp.stop_strings !== undefined ? samp.stop_strings : samp.stop;
    if (stopsRaw !== undefined && stopsRaw !== null && stopsRaw !== '') {
      const stops = (Array.isArray(stopsRaw) ? stopsRaw : String(stopsRaw).split(/[\r\n,]+/))
        .map((s) => String(s || '').trim()).filter(Boolean).slice(0, 16);
      if (stops.length) cfgGen.stopSequences = stops;
    }
    const mdlLower = mdl.toLowerCase();
    const isThinking = /gemini-2\.5-(flash|pro)/.test(mdlLower) || /gemini-3(?:\.\d+)?-(flash|pro)/.test(mdlLower);
    if (isThinking) {
      const include = samp.include_reasoning !== undefined ? Boolean(samp.include_reasoning) : Boolean(samp.reasoning_effort);
      const thinking = { includeThoughts: include };
      const effort = String(samp.reasoning_effort || '').trim().toLowerCase();
      if (['low', 'medium', 'high'].includes(effort)) {
        let budget = { low: 1024, medium: 2048, high: 8192 }[effort];
        if (cfgGen.maxOutputTokens) budget = Math.max(512, Math.min(budget, Math.max(512, cfgGen.maxOutputTokens - 1)));
        thinking.thinkingBudget = budget;
      }
      cfgGen.thinkingConfig = thinking;
    }
    if (Object.keys(cfgGen).length) body.generationConfig = cfgGen;
    const tools = geminiTools(samp.tools);
    if (tools.length) {
      body.tools = tools;
      const choice = geminiToolChoice(samp.tool_choice);
      if (choice) body.toolConfig = { functionCallingConfig: choice };
    }
    const headers = { 'Content-Type': 'application/json', 'x-goog-api-key': String(apiKey || '') };
    if (stream) headers.Accept = 'text/event-stream';
    return { url: geminiUrl(cfg.base_url, mdl, stream), headers, body };
  }
  function buildRequest(protocol, cfg, apiKey, messages, sampling, stream, model) {
    if (protocol === 'anthropic') return buildAnthropicRequest(cfg, apiKey, messages, sampling, stream, model);
    if (protocol === 'gemini') return buildGeminiRequest(cfg, apiKey, messages, sampling, stream, model);
    throw new Error(`unsupported native protocol: ${protocol}`);
  }

  function parseStreamData(protocol, chunk) {
    const events = [];
    if (!chunk || typeof chunk !== 'object') return events;
    if (protocol === 'anthropic') {
      const typ = String(chunk.type || '');
      const index = Number(chunk.index) || 0;
      if (typ === 'content_block_start') {
        const block = chunk.content_block || {};
        if (block.type === 'tool_use') {
          events.push({ type: 'tool_calls', tool_calls: [{ index, id: String(block.id || ''), type: 'function', function: { name: String(block.name || ''), arguments: '' } }] });
        } else if (block.type === 'text' && block.text) events.push({ type: 'delta', text: String(block.text) });
        else if (block.type === 'thinking' && block.thinking) events.push({ type: 'reasoning', text: String(block.thinking) });
      } else if (typ === 'content_block_delta') {
        const delta = chunk.delta || {};
        if (delta.type === 'text_delta' && delta.text) events.push({ type: 'delta', text: String(delta.text) });
        else if (delta.type === 'thinking_delta' && delta.thinking) events.push({ type: 'reasoning', text: String(delta.thinking) });
        else if (delta.type === 'input_json_delta' && delta.partial_json) {
          events.push({ type: 'tool_calls', tool_calls: [{ index, function: { arguments: String(delta.partial_json) } }] });
        }
      } else if (typ === 'error') {
        events.push({ type: 'error', error: String((chunk.error && chunk.error.message) || 'Claude 返回错误').slice(0, 400) });
      }
      return events;
    }
    if (protocol === 'gemini') {
      if (chunk.error && typeof chunk.error === 'object') {
        return [{ type: 'error', error: String(chunk.error.message || 'Gemini 返回错误').slice(0, 400) }];
      }
      const candidates = Array.isArray(chunk.candidates) ? chunk.candidates : [];
      for (const candidate of candidates) {
        if (!candidate || typeof candidate !== 'object') continue;
        const content = candidate.content || {};
        const parts = Array.isArray(content.parts) ? content.parts : [];
        let toolIndex = 0;
        for (const part of parts) {
          if (!part || typeof part !== 'object') continue;
          if (part.thought === true && part.text) events.push({ type: 'reasoning', text: String(part.text) });
          else if (part.text) events.push({ type: 'delta', text: String(part.text) });
          if (part.functionCall && typeof part.functionCall === 'object') {
            const fc = part.functionCall;
            const args = (fc.args && typeof fc.args === 'object') ? fc.args : {};
            events.push({ type: 'tool_calls', tool_calls: [{ index: toolIndex, id: String(fc.id || `call_${toolIndex}`), type: 'function', function: { name: String(fc.name || ''), arguments: JSON.stringify(args) } }] });
            toolIndex += 1;
          }
        }
      }
      return events;
    }
    return events;
  }
  function parseResponse(protocol, data) {
    if (!data || typeof data !== 'object') return { text: '', reasoning: '', tool_calls: [] };
    if (protocol === 'anthropic') {
      const texts = [], reasoning = [], tools = [];
      for (const block of Array.isArray(data.content) ? data.content : []) {
        if (!block || typeof block !== 'object') continue;
        if (block.type === 'text') texts.push(String(block.text || ''));
        else if (block.type === 'thinking') reasoning.push(String(block.thinking || ''));
        else if (block.type === 'tool_use') {
          tools.push({ id: String(block.id || ''), type: 'function', function: { name: String(block.name || ''), arguments: JSON.stringify(block.input && typeof block.input === 'object' ? block.input : {}) } });
        }
      }
      return { text: texts.filter(Boolean).join('\n'), reasoning: reasoning.join(''), tool_calls: tools };
    }
    if (protocol === 'gemini') {
      const texts = [], reasoning = [], tools = [];
      const candidates = Array.isArray(data.candidates) ? data.candidates : [];
      const first = candidates[0];
      if (first && typeof first === 'object') {
        const content = first.content || {};
        for (const part of Array.isArray(content.parts) ? content.parts : []) {
          if (!part || typeof part !== 'object') continue;
          if (part.thought === true && part.text) reasoning.push(String(part.text));
          else if (part.text) texts.push(String(part.text));
          if (part.functionCall && typeof part.functionCall === 'object') {
            const fc = part.functionCall;
            tools.push({ id: String(fc.id || `call_${tools.length}`), type: 'function', function: { name: String(fc.name || ''), arguments: JSON.stringify(fc.args && typeof fc.args === 'object' ? fc.args : {}) } });
          }
        }
      }
      return { text: texts.join(''), reasoning: reasoning.join(''), tool_calls: tools };
    }
    return { text: '', reasoning: '', tool_calls: [] };
  }
  function modelsRequest(protocol, baseUrl, apiKey) {
    if (protocol === 'anthropic') {
      return { url: anthropicModelsUrl(baseUrl), headers: { 'x-api-key': String(apiKey || ''), 'anthropic-version': ANTHROPIC_VERSION, Accept: 'application/json' } };
    }
    if (protocol === 'gemini') {
      return { url: geminiModelsUrl(baseUrl), headers: { 'x-goog-api-key': String(apiKey || ''), Accept: 'application/json' } };
    }
    return { url: `${cleanBase(baseUrl)}/models`, headers: { Authorization: `Bearer ${apiKey}`, Accept: 'application/json' } };
  }
  function parseModels(protocol, data) {
    let items = [];
    if (Array.isArray(data)) items = data;
    else if (data && typeof data === 'object') {
      for (const key of ['data', 'models', 'result']) if (Array.isArray(data[key])) { items = data[key]; break; }
    }
    const models = [];
    const seen = new Set();
    for (const item of items) {
      let name = '';
      if (protocol === 'gemini') {
        name = String((item && typeof item === 'object' ? item.name : item) || '').trim();
        if (name.startsWith('models/')) name = name.slice(7);
      } else if (protocol === 'anthropic') {
        name = String((item && typeof item === 'object' ? item.id : item) || '').trim();
      } else {
        name = String((item && typeof item === 'object' ? (item.id || item.model || item.name) : item) || '').trim();
      }
      if (name && !seen.has(name)) { seen.add(name); models.push(name); }
    }
    return models.sort((a, b) => a.toLowerCase().localeCompare(b.toLowerCase()));
  }

  return {
    ALLOWED_PROTOCOLS,
    ANTHROPIC_VERSION,
    DEFAULT_ANTHROPIC_MAX_TOKENS,
    normalizeProtocol,
    resolveProtocol,
    anthropicMessagesUrl,
    anthropicModelsUrl,
    geminiUrl,
    geminiModelsUrl,
    convertAnthropicMessages,
    convertGeminiMessages,
    buildAnthropicRequest,
    buildGeminiRequest,
    buildRequest,
    parseStreamData,
    parseResponse,
    modelsRequest,
    parseModels,
  };
});
