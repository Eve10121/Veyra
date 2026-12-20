// SillyTavern 预设格式守卫：只分类，不改写输入，也不负责执行模板。
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.VeyraTheater = root.VeyraTheater || {}, root.VeyraTheater.presetTypes = api;
})(typeof globalThis === 'undefined' ? this : globalThis, function () {
  'use strict';

  const SAMPLING_KEYS = new Set([
    'temperature', 'top_p', 'top_k', 'min_p',
    'repetition_penalty', 'frequency_penalty', 'presence_penalty',
    'seed', 'stop_strings', 'stop', 'custom_stopping_strings',
    'max_tokens', 'openai_max_tokens', 'max_context', 'openai_max_context',
    'chat_completion_source', 'prompt_order', 'prompts', 'presets',
  ]);
  const SPRESET_KEYS = new Set(['SPreset', 'spreset', 's_preset']);
  const KIND_FIELDS = ['type', 'preset_type', 'presetType', 'api_type', 'apiType', 'format'];
  const UNSUPPORTED = [
    { kind: 'context', label: 'Text Completion Context 模板', keys: ['story_string', 'example_separator', 'chat_start', 'story_string_position', 'story_string_depth', 'story_string_role'] },
    { kind: 'instruct', label: 'Instruct 模板', keys: ['input_sequence', 'output_sequence', 'last_output_sequence', 'system_sequence', 'first_input_sequence', 'last_input_sequence', 'activation_regex'] },
    { kind: 'textgen', label: 'Text Generation / Kobold / Novel 模板', keys: ['temperature_last', 'tfs', 'epsilon_cutoff', 'eta_cutoff', 'typical_p', 'rep_pen', 'rep_pen_range', 'tail_free_sampling', 'repetition_penalty_range', 'repetition_penalty_slope', 'phrase_rep_pen', 'sampler_order'] },
    { kind: 'sysprompt', label: '独立 System Prompt 预设', keys: ['content', 'post_history'] },
    { kind: 'reasoning', label: 'Reasoning 模板', keys: ['reasoning_template', 'reasoning_prefix', 'reasoning_suffix'] },
    { kind: 'reasoningShape', label: 'Reasoning 模板', keys: [] },
  ];

  function object(value) { return value && typeof value === 'object' && !Array.isArray(value) ? value : null; }
  function text(value) { return String(value == null ? '' : value).trim().toLowerCase(); }

  function unwrap(raw) {
    let current = object(raw);
    let name = '';
    for (let i = 0; i < 4 && current; i += 1) {
      if (object(current.presets)) {
        const keys = Object.keys(current.presets);
        if (!keys.length) break;
        name = name || keys[0];
        current = object(current.presets[keys[0]]);
        continue;
      }
      if (object(current.raw) && current.raw !== current && !current.prompts && !current.prompt_order) {
        current = current.raw;
        continue;
      }
      break;
    }
    return { value: current, name };
  }

  function findSPreset(value) {
    const queue = [object(value)];
    const visited = new Set();
    while (queue.length) {
      const current = queue.shift();
      if (!current || visited.has(current)) continue;
      visited.add(current);
      if (current !== value && markerKind(current)) continue;
      const ext = object(current.extensions);
      if (ext && Object.keys(ext).some(key => SPRESET_KEYS.has(key))) return true;
      if (object(current.raw)) queue.push(current.raw);
      if (object(current.preset)) queue.push(current.preset);
      const presets = object(current.presets);
      if (presets) queue.push(...Object.values(presets).map(object));
      if (queue.length + visited.size > 64) break;
    }
    return false;
  }

  function markerKind(value) {
    const explicit = KIND_FIELDS.map(key => text(value[key])).find(Boolean);
    if (explicit) {
      if (/openai|chat.?completion|chatcompletion/.test(explicit)) return null;
      if (/textgenerationwebui|kobold|novel|text.?generation/.test(explicit)) return UNSUPPORTED[2];
      if (/context/.test(explicit)) return UNSUPPORTED[0];
      if (/instruct/.test(explicit)) return UNSUPPORTED[1];
      if (/text|kobold|novel/.test(explicit)) return UNSUPPORTED[2];
      if (/system.?prompt|sysprompt/.test(explicit)) return UNSUPPORTED[3];
      if (/reason/.test(explicit)) return UNSUPPORTED[4];
      if (/sysprompt|system.?prompt/.test(explicit)) return UNSUPPORTED[3];
    }
    for (const candidate of UNSUPPORTED) {
      const count = candidate.keys.reduce((n, key) => n + (Object.prototype.hasOwnProperty.call(value, key) ? 1 : 0), 0);
      // 一个专有字段已足够判定 context/instruct/system/reasoning；TextGen 使用两个字段，避免误伤普通 temperature/top_k。
      if (candidate.kind === 'reasoningShape' && text(value.name) && (text(value.name) === 'blank' || text(value.name) === 'deepseek')
        && Object.prototype.hasOwnProperty.call(value, 'prefix') && Object.prototype.hasOwnProperty.call(value, 'suffix')
        && Object.prototype.hasOwnProperty.call(value, 'separator')) return UNSUPPORTED[4];
      if (count >= (candidate.kind === 'textgen' ? 2 : 1) || (candidate.kind === 'textgen' && ['temp', 'rep_pen', 'rep_pen_range', 'typical', 'tail_free_sampling', 'repetition_penalty_range', 'phrase_rep_pen'].some(key => Object.prototype.hasOwnProperty.call(value, key)))) return candidate;
    }
    return null;
  }

  function assertSupported(raw) {
    const root = object(raw);
    if (!root) throw new Error('预设格式不受支持：必须是 JSON 对象。');
    const unwrapped = unwrap(root);
    const value = unwrapped.value || root;
    const foreign = markerKind(value) || markerKind(root);
    if (foreign) {
      throw new Error(`预设格式不受支持：检测到${foreign.label}；剧场当前只接受 Chat Completion 采样预设和 SPreset。`);
    }
    const keys = Object.keys(value);
    const isSPreset = findSPreset(root);
    const hasPrompts = Array.isArray(value.prompts) || Array.isArray(root.prompts);
    const hasSampling = keys.some(key => SAMPLING_KEYS.has(key)) || Object.keys(root).some(key => SAMPLING_KEYS.has(key));
    if (!hasPrompts && !hasSampling && !isSPreset) {
      throw new Error('预设格式不受支持：未找到 Chat Completion 的 prompts、prompt_order 或采样字段。');
    }
    return {
      kind: isSPreset ? 'spreset' : 'chat-completion',
      name: String(root.name || unwrapped.name || '').trim(),
      hasPrompts,
      hasSampling,
      spreset: isSPreset,
    };
  }

  return { assertSupported, unwrap, markerKind };
});
