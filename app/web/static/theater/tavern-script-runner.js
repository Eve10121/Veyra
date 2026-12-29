// 角色卡内嵌 tavern_helper 隐藏沙盒脚本运行器（零外部依赖，PC 与离线手机共用）
// 每条启用的脚本在独立的 <iframe sandbox="allow-scripts" style="display:none"> 中运行，
// 严禁 allow-same-origin，与前端状态栏共享同一套 TavernHelper 桥接与中央事件总线。
(function (root, factory) {
  const api = factory(root);
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.scriptRunner = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function (root) {
  'use strict';

  const SCRIPT_ERR_MSG_TYPE = 'veyra-theater-script-error';
  let runnerSeq = 0;

  /**
   * 轻量词法扫描：跳过注释、字符串与模板字面量，检测花括号深度 0 处是否存在顶层 await。
   * 避免含 async function 的长脚本被误判为普通脚本，同时在无 await 的大脚本（如数 MB 插画库）上零开销快返。
   */
  function hasTopLevelAwait(src) {
    if (!/\bawait\b/.test(src)) return false;
    const len = src.length;
    let depth = 0;
    let i = 0;
    let prevNonWs = '';
    while (i < len) {
      const ch = src[i];
      const next = i + 1 < len ? src[i + 1] : '';
      // 单行注释
      if (ch === '/' && next === '/') {
        i += 2;
        while (i < len && src[i] !== '\n') i += 1;
        continue;
      }
      // 多行注释
      if (ch === '/' && next === '*') {
        i += 2;
        while (i + 1 < len && !(src[i] === '*' && src[i + 1] === '/')) i += 1;
        i += 2;
        continue;
      }
      // 字符串字面量（单引号 / 双引号）
      if (ch === '\'' || ch === '"') {
        const quote = ch;
        i += 1;
        while (i < len && src[i] !== quote) {
          if (src[i] === '\\') i += 2;
          else i += 1;
        }
        i += 1;
        prevNonWs = quote;
        continue;
      }
      // 模板字面量（粗略跳过主体，保留内部 ${} 之外的字面文本）
      if (ch === '`') {
        i += 1;
        while (i < len && src[i] !== '`') {
          if (src[i] === '\\') i += 2;
          else i += 1;
        }
        i += 1;
        prevNonWs = '`';
        continue;
      }
      if (ch === '{') {
        depth += 1;
        prevNonWs = ch;
        i += 1;
        continue;
      }
      if (ch === '}') {
        if (depth > 0) depth -= 1;
        prevNonWs = ch;
        i += 1;
        continue;
      }
      if (depth === 0 && (ch === 'a') && src.startsWith('await', i)) {
        const before = i > 0 ? src[i - 1] : '';
        const after = i + 5 < len ? src[i + 5] : '';
        const beforeOk = !/[a-zA-Z0-9_$.]/.test(before) && prevNonWs !== '.';
        const afterOk = !/[a-zA-Z0-9_$]/.test(after);
        if (beforeOk && afterOk) {
          // 排除对象字面量键名等 `await:` 形态
          let j = i + 5;
          while (j < len && /\s/.test(src[j])) j += 1;
          if (src[j] !== ':') return true;
        }
      }
      if (!/\s/.test(ch)) prevNonWs = ch;
      i += 1;
    }
    return false;
  }

  /**
   * 检测脚本源码是否需要 <script type="module">（含静态 import/export 或顶层 await）。
   * 兼容压缩写法（如 `import{x}from'...'`、`import'...'`）及同时定义 async function 的顶层 await 脚本。
   */
  function needsModuleScript(code) {
    const src = String(code || '');
    if (!src.trim()) return false;
    if (/(?:^|[;\n])\s*(?:import|export)(?:\s|['"{*])/m.test(src)) return true;
    if (!/\bawait\b/.test(src)) return false;
    // 优先借用宿主 JS 引擎做零执行语法预检（只编译不运行），彻底避免正则字面量/大文件导致的手写词法误判
    try {
      // eslint-disable-next-line no-new-func
      new Function(src);
      return false;
    } catch (err) {
      if (err && err.name === 'SyntaxError') {
        if (/\b(?:await|import|export)\b/i.test(String(err.message || ''))) return true;
      }
    }
    return hasTopLevelAwait(src);
  }

  function escapeScriptClose(code) {
    return String(code || '').replace(/<\/script/gi, '<\\/script');
  }

  function isPlainObj(v) {
    return Boolean(v && typeof v === 'object' && !Array.isArray(v));
  }

  function makeScriptId(prefix) {
    const p = String(prefix || 'th_sc').replace(/[^a-zA-Z0-9_-]/g, '');
    return `${p}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
  }

  function normalizeScriptItem(raw, fallbackIdx, idPrefix) {
    if (!isPlainObj(raw)) return null;
    const idx = Number.isFinite(Number(fallbackIdx)) ? Number(fallbackIdx) : 0;
    const id = String(raw.id || `${idPrefix || 'th_script'}_${idx}`).trim();
    const name = String(raw.name || `脚本 ${idx + 1}`).trim() || `脚本 ${idx + 1}`;
    return {
      type: 'script',
      id,
      name,
      content: typeof raw.content === 'string' ? raw.content : '',
      enabled: raw.enabled !== false,
      info: typeof raw.info === 'string' ? raw.info : '',
      button: isPlainObj(raw.button) ? raw.button : null,
      data: isPlainObj(raw.data) ? raw.data : {},
    };
  }

  /**
   * 展开 JS-Slash-Runner 的 ScriptTree（兼容 Script 与 ScriptFolder 嵌套文件夹）。
   */
  function flattenScriptTree(rawList, idPrefix, parentEnabled) {
    if (!Array.isArray(rawList)) return [];
    const inheritedEnabled = parentEnabled !== false;
    const out = [];
    for (let i = 0; i < rawList.length; i++) {
      const item = rawList[i];
      if (!isPlainObj(item)) continue;
      if (item.type === 'folder' && Array.isArray(item.scripts)) {
        const folderEnabled = inheritedEnabled && item.enabled !== false;
        const children = flattenScriptTree(item.scripts, idPrefix || 'th_sc', folderEnabled);
        for (const child of children) {
          if (item.name && !child.folderName) child.folderName = String(item.name);
          out.push(child);
        }
        continue;
      }
      if (typeof item.content === 'string' || item.type === 'script' || 'name' in item) {
        const norm = normalizeScriptItem(item, out.length, idPrefix);
        if (norm) {
          if (!inheritedEnabled) norm.enabled = false;
          out.push(norm);
        }
      }
    }
    return out;
  }

  function locateTavernHelperNode(container) {
    if (!container || typeof container !== 'object') return null;
    if (Array.isArray(container)) return container;
    if (container.data && isPlainObj(container.data.extensions)) {
      const ext = container.data.extensions;
      if ('tavern_helper' in ext) return ext.tavern_helper;
      if ('TavernHelper' in ext) return ext.TavernHelper;
    }
    if (container.raw && isPlainObj(container.raw.extensions)) {
      const ext = container.raw.extensions;
      if ('tavern_helper' in ext) return ext.tavern_helper;
      if ('TavernHelper' in ext) return ext.TavernHelper;
    }
    if (isPlainObj(container.extensions)) {
      const ext = container.extensions;
      if ('tavern_helper' in ext) return ext.tavern_helper;
      if ('TavernHelper' in ext) return ext.TavernHelper;
    }
    if ('tavern_helper' in container) return container.tavern_helper;
    if ('TavernHelper' in container) return container.TavernHelper;
    if (Array.isArray(container.scripts)) return container;
    return null;
  }

  /**
   * 从角色卡 / 预设 / 世界书 / 原始 tavern_helper 结构中提取脚本列表。
   * 同时兼容元组数组 [["scripts", [...]]]、对象 { scripts: [...] } 与 ScriptFolder。
   */
  function extractScriptsFromContainer(container, idPrefix) {
    const rawTh = locateTavernHelperNode(container);
    let rawScripts = [];
    if (Array.isArray(rawTh)) {
      let matchedTuple = false;
      for (const entry of rawTh) {
        if (!Array.isArray(entry) || entry.length < 2) continue;
        const key = String(entry[0] || '').trim().toLowerCase();
        if (key === 'scripts' && Array.isArray(entry[1])) {
          rawScripts = entry[1];
          matchedTuple = true;
          break;
        }
      }
      if (!matchedTuple && rawTh.every((x) => isPlainObj(x))) {
        rawScripts = rawTh;
      }
    } else if (isPlainObj(rawTh)) {
      if (Array.isArray(rawTh.scripts)) rawScripts = rawTh.scripts;
    }
    return {
      scripts: flattenScriptTree(rawScripts, idPrefix || 'th_script', true),
      rawTh,
    };
  }

  /**
   * 将脚本列表写回角色卡 / 预设 / 世界书，保留原有元组数组或对象格式及其他键（如 variables）。
   */
  function writeScriptsToContainer(container, scripts, targetKind) {
    if (!isPlainObj(container)) return false;
    const list = (Array.isArray(scripts) ? scripts : [])
      .map((s, i) => normalizeScriptItem(s, i, 'th_script'))
      .filter(Boolean);

    let extHost = null;
    if (targetKind === 'card' || (container.data && typeof container.data === 'object')) {
      container.data = isPlainObj(container.data) ? container.data : {};
      container.data.extensions = isPlainObj(container.data.extensions) ? container.data.extensions : {};
      extHost = container.data.extensions;
    } else {
      container.raw = isPlainObj(container.raw) ? container.raw : {};
      container.raw.extensions = isPlainObj(container.raw.extensions) ? container.raw.extensions : {};
      extHost = container.raw.extensions;
    }

    const thKey = ('TavernHelper' in extHost && !('tavern_helper' in extHost)) ? 'TavernHelper' : 'tavern_helper';
    const cur = extHost[thKey];
    if (Array.isArray(cur)) {
      const entry = cur.find((e) => Array.isArray(e) && String(e[0] || '').trim().toLowerCase() === 'scripts');
      if (entry) {
        entry[1] = list;
      } else {
        cur.push(['scripts', list]);
      }
    } else if (isPlainObj(cur)) {
      cur.scripts = list;
    } else {
      extHost[thKey] = { scripts: list };
    }
    return true;
  }

  /**
   * 解析酒馆助手导出的 JSON（支持单条 Script、ScriptFolder、ScriptTree 数组、{ scripts }、元组数组）。
   */
  function parseImportedScripts(input, idPrefix) {
    let data = input;
    if (typeof data === 'string') {
      data = JSON.parse(data);
    }
    if (!data || typeof data !== 'object') return [];
    const prefix = idPrefix || 'th_imp';
    if (Array.isArray(data)) {
      const tupleEntry = data.find((e) => Array.isArray(e) && String(e[0] || '').trim().toLowerCase() === 'scripts');
      if (tupleEntry && Array.isArray(tupleEntry[1])) {
        return flattenScriptTree(tupleEntry[1], prefix, true);
      }
      return flattenScriptTree(data, prefix, true);
    }
    if (data.type === 'folder' && Array.isArray(data.scripts)) {
      return flattenScriptTree([data], prefix, true);
    }
    if (data.type === 'script' || typeof data.content === 'string') {
      const single = normalizeScriptItem(data, 0, prefix);
      return single ? [single] : [];
    }
    if (Array.isArray(data.scripts)) {
      return flattenScriptTree(data.scripts, prefix, true);
    }
    if (data.tavern_helper || data.TavernHelper || data.extensions || data.data || data.raw) {
      return extractScriptsFromContainer(data, prefix).scripts;
    }
    return [];
  }

  /**
   * 识别已被 Veyra 原生接管的预设引导脚本（例如 SPreset 的父窗口 injectScript 注入壳）。
   * 这类脚本只负责在 SillyTavern 主窗口插入外部脚本，在隔离沙盒 iframe 中运行会因 frameElement 为 null 报错；
   * 其核心能力（ChatSquash / ToolBindings / FinalRequestProcessing / toolCallFormatter）已由 preset-engine.js 原生执行。
   */
  function isNativelyHandledPresetScript(script) {
    if (!isPlainObj(script)) return false;
    const name = String(script.name || '').trim().toLowerCase();
    const src = String(script.content || '');
    if (name === 'spreset' && /injectScript|frameElement|parentElement/i.test(src)) {
      return true;
    }
    return false;
  }

  /**
   * 识别已被 Veyra 原生接管的 MagVarUpdate 远程引导脚本（例如 `import 'https://testingcf.jsdelivr.net/gh/MagicalAstrogy/MagVarUpdate/artifact/bundle.js'`）。
   * 避免依赖远程 CDN（离线手机端与弱网环境必失败），同时规避其依赖酒馆宿主 DOM（#tavern_helper div[data-script-id]）导致的启用判定失败。
   */
  function isNativelyHandledMvuScript(script) {
    if (!isPlainObj(script)) return false;
    const raw = String(script.content || '');
    if (!raw.trim()) return false;
    const stripped = raw
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/^\s*\/\/.*$/gm, '')
      .trim();
    if (!stripped) return false;
    const statements = stripped.split(/[;\n]+/).map((s) => s.trim()).filter(Boolean);
    if (!statements.length) return false;
    const mvuImportRe = /^import\s+(?:['"]https?:\/\/[^'"]*\/MagVarUpdate(?:@[^/'"]+)?\/artifact\/bundle\.js(?:\?[^'"]*)?['"])$/i;
    return statements.every((stmt) => mvuImportRe.test(stmt));
  }

  /**
   * 生成沙盒侧零依赖的原生 MVU 兼容引导脚本：
   * - 暴露兼容的 window.Mvu 并立即完成 initializeGlobal('Mvu', ...)，解除其余脚本 waitGlobalInitialized('Mvu') 等待；
   * - 绕过酒馆 #tavern_helper DOM 启用检查，直接绑定 MVU 修复按钮（重新处理变量 / 重试额外模型解析 / 重新读取初始变量）；
   * - 实际解析、额外模型请求与变量结算通过 RPC 交给父页面复用 Veyra 原生管线执行，不向沙盒暴露任何 API 密钥。
   */
  function buildNativeMvuBootstrapCode() {
    return (
      '(function(){' +
      'if(window.__veyraMvuNativeBound)return;' +
      'window.__veyraMvuNativeBound=true;' +
      'var rt=window.TavernHelper;' +
      'if(!rt)return;' +
      'window.__veyraMvuExtraAnalysis=false;' +
      'var events=(window.Mvu&&window.Mvu.events)||{' +
        'COMMAND_PARSED:"mag_command_parsed",' +
        'VARIABLE_INITIALIZED:"mag_variable_initialized",' +
        'VARIABLE_UPDATE_STARTED:"mag_variable_update_started",' +
        'VARIABLE_UPDATE_ENDED:"mag_variable_update_ended",' +
        'BEFORE_MESSAGE_UPDATE:"mag_before_message_update",' +
        'SINGLE_VARIABLE_UPDATED:"mag_single_variable_updated"' +
      '};' +
      'var mvuApi={' +
        'events:events,' +
        'shouldEnable:true,' +
        'parseMessage:function(text,previous){return rt._invokeMvuAction("mvuParseMessage",{text:text,previous:previous});},' +
        'getMvuData:function(opt){return rt.getVariables(opt||{type:"message"});},' +
        'replaceMvuData:function(data,opt){return rt.replaceVariables(data,opt||{type:"message"});},' +
        'getRecordFromMvuData:function(data,kind){if(!data||typeof data!=="object")return undefined;if(kind==="display")return data.display_data;if(kind==="delta")return data.delta_data;return data.stat_data;},' +
        'isDuringExtraAnalysis:function(){return Boolean(window.__veyraMvuExtraAnalysis);}' +
      '};' +
      'window.Mvu=mvuApi;' +
      'try{if(typeof rt.initializeGlobal==="function")rt.initializeGlobal("Mvu",mvuApi);}catch(_){}' +
      'try{if(typeof rt.eventEmit==="function")rt.eventEmit("global_Mvu_initialized");}catch(_){}' +
      'function notify(level,msg){try{if(window.toastr&&typeof window.toastr[level]==="function")window.toastr[level](msg);else if(rt.triggerSlash)rt.triggerSlash("/echo "+String(msg||""));}catch(_){}}' +
      'function bindBtn(name,handler){' +
        'if(typeof rt.eventOn!=="function"||typeof rt.getButtonEvent!=="function")return;' +
        'rt.eventOn(rt.getButtonEvent(name),function(){' +
          'Promise.resolve().then(handler).catch(function(err){' +
            'notify("error","[MVU] "+(err&&err.message?err.message:String(err||"执行失败")));' +
          '});' +
        '});' +
      '}' +
      'bindBtn("重新处理变量",async function(){' +
        'if(typeof rt._invokeMvuAction!=="function"){notify("warning","[MVU] 当前环境不支持重新处理变量");return;}' +
        'var res=await rt._invokeMvuAction("mvuReprocessVariables",{});' +
        'if(res&&res.message&&!res.notified)notify(res.ok?"success":"warning","[MVU] "+res.message);' +
      '});' +
      'bindBtn("重试额外模型解析",async function(){' +
        'var cfg={};' +
        'try{cfg=rt.getVariables({type:"extension",extension_id:"mvu_settings"})||{};}catch(_){}' +
        'if(cfg&&cfg["更新方式"]==="随AI输出"){' +
          'notify("info","[MVU] 当前更新方式为「随AI输出」，未启用额外模型解析。如需启用，请在主世界书停用的 [config_override] 条目中设置 {\\"更新方式\\":\\"额外模型解析\\"}。");' +
          'return;' +
        '}' +
        'if(typeof rt._invokeMvuAction!=="function"){notify("warning","[MVU] 当前环境不支持额外模型解析");return;}' +
        'window.__veyraMvuExtraAnalysis=true;' +
        'try{' +
          'var res=await rt._invokeMvuAction("mvuRetryExtraModel",{});' +
          'if(res&&res.message&&!res.notified)notify(res.ok?"success":(res.reason==="disabled"?"info":"warning"),"[MVU] "+res.message);' +
        '}finally{window.__veyraMvuExtraAnalysis=false;}' +
      '});' +
      'bindBtn("重新读取初始变量",async function(){' +
        'if(typeof rt._invokeMvuAction!=="function"){notify("warning","[MVU] 当前环境不支持重新读取初始变量");return;}' +
        'var res=await rt._invokeMvuAction("mvuReloadInitVar",{});' +
        'if(res&&res.message&&!res.notified)notify(res.ok?"success":"warning","[MVU] "+res.message);' +
      '});' +
      '})();'
    );
  }

  /**
   * 匹配脚本搜索词：支持普通子串（不区分大小写）和 `/正则/flags` 写法。
   */
  function matchesScriptSearch(script, query) {
    const q = String(query || '').trim();
    if (!q) return true;
    const hay = `${(script && script.name) || ''}\n${(script && script.info) || ''}\n${(script && script.id) || ''}`;
    const m = q.match(/^\/(.+)\/([a-z]*)$/i);
    if (m) {
      try {
        const re = new RegExp(m[1], m[2] || 'i');
        return re.test(hay);
      } catch (_) {
        // 非法正则退回普通包含匹配
      }
    }
    return hay.toLowerCase().includes(q.toLowerCase());
  }

  // 仅在脚本 iframe 内注册真实 Schema，转换函数不跨窗口传输。
  function installMvuSchema(expectRegistration) {
    const providers = [];
    const registerOther = window.registerVariableSchema;
    const own = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);
    const schemas = () => providers.map(get => get()).map(schema => {
      if (!schema?.safeParseAsync) throw new Error('注册的 MVU Schema 无法解析');
      return schema;
    });
    window.registerMvuSchema = input => {
      if (!window.z?.core?.version) throw new Error('本地 Zod 资源未加载，无法校验 MVU 变量');
      providers.push(typeof input === 'function' ? input : () => input);
    };
    window.registerVariableSchema = (schema, options) => {
      if (options?.type === 'message' && schema?.shape?.stat_data) return window.registerMvuSchema(schema.shape.stat_data);
      return registerOther?.(schema, options);
    };
    window.TavernHelper.registerVariableSchema = window.registerVariableSchema;
    const unwrap = schema => {
      for (let n = 0; n < 16; n++) {
        const def = schema?._zod?.def;
        if (!def) return null;
        if (def.type === 'pipe') schema = def.in?._zod?.def?.type === 'transform' ? def.out : def.in;
        else if (def.innerType) schema = def.innerType;
        else return def;
      }
      return null;
    };
    // 逐字段读取显式默认值。旧档其他分支校验失败时也能恢复缺失的叶子。
    eventOn('veyra_mvu_schema_paths', async request => {
      if (expectRegistration && !providers.length) throw new Error('角色卡的 MVU 结构脚本尚未注册，请检查脚本日志后重试');
      if (!providers.length) return;
      request.registered = true;
      for (const schema of schemas()) {
        for (const entry of request.paths) {
          let def = unwrap(schema);
          let field, parent;
          for (const key of entry.keys) {
            parent = def;
            if (def?.type === 'object' && def.shape && own(def.shape, key)) field = def.shape[key];
            else if (def?.type === 'record') field = def.valueType;
            else { field = def = null; break; }
            def = unwrap(field);
          }
          if (parent?.type === 'object' && field) entry.declared = true;
          if (entry.missing) {
            // 明确声明的字段或字典条目才可补写，不让预处理把未知对象变成空值。
            if (own(entry, 'candidate') && field && ['object','record'].includes(parent?.type)) {
              const object = entry.candidate !== null && typeof entry.candidate === 'object';
              const fields = object ? Object.keys(entry.candidate) : [];
              const known = object ? def?.type === 'object' && fields.length > 0 &&
                fields.every(k => own(def.shape, k)) : ['string','number','boolean','enum','literal'].includes(def?.type);
              const name = entry.keys.at(-1);
              const key = parent.type === 'record' ? await parent.keyType.safeParseAsync(name) : null;
              const valid = known && (!key || (key.success && key.data === name)) &&
                (await field.safeParseAsync(entry.candidate)).success;
              entry.acceptedField = entry.acceptedField !== false && valid;
            }
            const type = field?._zod?.def?.type;
            if (parent?.type === 'object' && (type === 'default' || type === 'prefault')) {
              const result = await field.safeParseAsync(undefined);
              if (result.success && result.data !== undefined) {
                if (own(entry, 'initial') && JSON.stringify(entry.initial) !== JSON.stringify(result.data)) {
                  throw Error('多个结构声明的默认值不一致');
                }
                entry.initial = result.data;
              }
            }
            continue;
          }
          // any / unknown 没有限定容器类型，保留世界书或其他作用域的明确声明。
          if (def && def.type !== 'any' && def.type !== 'unknown') {
            entry.record = entry.record !== false && def.type === 'record';
          }
        }
      }
    });
    // MVU 字典声明不是 record 的一条业务数据。仅在校验副本中跳过，
    // 避免把模板当成联系人或物品，校验成功后仍由 mergeParsed 保留原声明。
    function schemaInput(value) {
      if (!value || typeof value !== 'object') return value;
      let out = value;
      for (const key of Object.keys(value)) {
        if (key === '$meta' && typeof value[key]?.extensible === 'boolean') {
          if (out === value) out = { ...value };
          delete out[key];
          continue;
        }
        const child = schemaInput(value[key]);
        if (child === value[key]) continue;
        if (out === value) out = Array.isArray(value) ? value.slice() : { ...value };
        out[key] = child;
      }
      return out;
    }
    // 结构之外的脚本账本不应因 Zod 默认剔除未知键而消失。
    function mergeParsed(old, parsed) {
      if (!parsed || typeof parsed !== 'object' || !old || typeof old !== 'object') return parsed;
      if (Array.isArray(parsed)) return parsed.map((v, i) => mergeParsed(old[i], v));
      const result = Array.isArray(old) ? {} : { ...old };
      for (const [key, value] of Object.entries(parsed)) {
        if (key !== '__proto__') result[key] = mergeParsed(old[key], value);
      }
      return result;
    }
    eventOn('veyra_mvu_validate', async (request, before) => {
      if (expectRegistration && !providers.length) throw new Error('角色卡的 MVU 结构脚本尚未注册，请检查脚本日志后重试');
      for (const schema of schemas()) {
        request.checked++;
        const parsed = await schema.safeParseAsync(schemaInput(request.data || {}));
        if (parsed.success) {
          request.data = mergeParsed(request.data, parsed.data);
          continue;
        }
        const baseline = await schema.safeParseAsync(schemaInput(before || {}));
        const existing = new Set((baseline.error?.issues || []).map(i => JSON.stringify([i.path, i.code, i.message])));
        for (const issue of parsed.error.issues) {
          const path = issue.path.map(String);
          const read = obj => path.reduce((v, key) => v?.[key], obj);
          const prior = existing.has(JSON.stringify([issue.path, issue.code, issue.message])) &&
            JSON.stringify(read(before)) === JSON.stringify(read(request.data));
          request.issues.push({ path, prior, message: issue.message });
        }
      }
    });
  }

  // 将明确的 registerMvuSchema 具名导入绑定到本地适配器，其他模块沿用原加载方式。
  function bindLocalMvuSchema(source) {
    return source.replace(/\bimport\s*\{\s*registerMvuSchema(?:\s+as\s+([$\w]+))?\s*,?\s*\}\s*from\s*(['"])https:\/\/(?:[\w-]+\.)?jsdelivr\.net\/gh\/StageDog\/tavern_resource(?:@[^/'"]+)?\/dist\/util\/mvu_zod\.js(?:\?[^'"]*)?\2\s*;?/gi,
      (_, alias) => 'const ' + (alias || 'registerMvuSchema') + ' = window.registerMvuSchema;\n');
  }

  function buildRunnerSrcdoc(script, options) {
    const opts = options || {};
    // 兼容两种入参：单个脚本对象，或「同卡所有脚本」的数组（共用一个 iframe，window.Mvu 等可互通）
    const scripts = Array.isArray(script) ? script.filter(Boolean) : (script ? [script] : []);
    const primary = scripts[0] || {};
    const frameId = String(opts.frameId || `thrun_${++runnerSeq}`);
    const regexRenderer = (root && root.VeyraTheater && root.VeyraTheater.regexRenderer) || null;
    const buildInlineBridge = opts.buildInlineBridge
      || (regexRenderer && regexRenderer.buildTavernHelperInlineScript);

    const snap = Object.assign({}, opts.snapshot || {}, {
      scriptId: String((primary && primary.id) || ''),
      scriptName: String((primary && primary.name) || ''),
      scriptIds: scripts.map((sc) => String((sc && sc.id) || '')),
      scriptButtons: scripts.flatMap(sc => sc.button?.enabled !== false && Array.isArray(sc.button?.buttons)
        ? sc.button.buttons : []),
    });
    const bridgeTag = typeof buildInlineBridge === 'function'
      ? buildInlineBridge(frameId, snap)
      : '';

    // 每条脚本的内容在 bodyTag 里逐条处理；这里不再单独取 code

    // 脚本里可能通过动态 import / <script src> 用到全局 Vue，正文探测会漏：
    // 只要有缓存就直接给（和酒馆一致），显式 opts.vue === false 才跳过
    let vueTag = '';
    if (opts.vue !== false && regexRenderer && typeof regexRenderer.buildVueScriptTag === 'function') {
      vueTag = regexRenderer.buildVueScriptTag();
    }
    let yamlTag = '';
    if (opts.yaml !== false && regexRenderer && typeof regexRenderer.buildYamlScriptTag === 'function') {
      yamlTag = regexRenderer.buildYamlScriptTag();
    }
    let lodashTag = '';
    if (opts.lodash !== false && regexRenderer && typeof regexRenderer.buildLodashScriptTag === 'function') {
      lodashTag = regexRenderer.buildLodashScriptTag();
    }
    // 真 localStorage 会抛 SecurityError。垫片必须在桥接与卡脚本之前。
    let storageShim = '';
    if (opts.virtualStorage !== false && regexRenderer
      && typeof regexRenderer.buildVirtualStorageShimScript === 'function') {
      const cardId = String(opts.cardId
        || (opts.snapshot && opts.snapshot.cardId)
        || 'default');
      const seed = typeof regexRenderer.loadCardVirtualStorage === 'function'
        ? regexRenderer.loadCardVirtualStorage(cardId)
        : {};
      storageShim = regexRenderer.buildVirtualStorageShimScript(cardId, seed);
    }

    // 卡里的 tavern_helper 脚本常用 `$` / `jQuery`：命中才在桥接脚本之前内联注入本地 3.7.1，
    // 保证脚本首次执行时 window.$ 就是真 jQuery，而不是桥接里的兜底桩。
    // （沙盒 iframe 取不到同源 <script src>，所以内联；见 jquery-loader.js 注释。）
    let jqueryTag = '';
    if (opts.jquery !== false) {
      const allCode = scripts.map((sc) => String((sc && sc.content) || '')).join('\n');
      const hasRef = typeof opts.referencesJQuery === 'function'
        ? Boolean(opts.referencesJQuery(allCode))
        : Boolean(regexRenderer && typeof regexRenderer.referencesJQuery === 'function'
          && regexRenderer.referencesJQuery(allCode));
      if (hasRef) {
        jqueryTag = typeof opts.buildJQueryTag === 'function'
          ? opts.buildJQueryTag({ source: opts.jquerySource })
          : (regexRenderer && typeof regexRenderer.buildJQueryScriptTag === 'function'
            ? regexRenderer.buildJQueryScriptTag({ source: opts.jquerySource })
            : '');
      }
    }

    const errTrap =
      '<script data-veyra-err-trap>' +
      '(function(){' +
      `var id=${JSON.stringify(frameId)};` +
      `var sid=${JSON.stringify(snap.scriptId)};` +
      `var sname=${JSON.stringify(snap.scriptName)};` +
      `var type=${JSON.stringify(SCRIPT_ERR_MSG_TYPE)};` +
      'function report(msg){try{var curId=window.__veyraScriptId||sid;var curName=window.__veyraScriptName||sname;window.parent.postMessage({type:type,id:id,scriptId:curId,scriptName:curName,error:String(msg||"未知脚本错误")},"*");}catch(_){}}' +
      'window.addEventListener("error",function(e){report(e&&(e.message||(e.error&&e.error.message))||"脚本运行异常");});' +
      'window.addEventListener("unhandledrejection",function(e){var r=e&&e.reason;report((r&&r.message)||String(r||"未处理的异步拒绝"));});' +
      '})();' +
      '</script>';

    // 同卡所有启用脚本按顺序注入同一个 iframe：后一条能看到前一条挂到 window 上的东西（如 Mvu）
    let expectRegistration = false;
    const bodyTag = scripts.map((sc) => {
      const label = `<script>try{window.__veyraScriptId=${JSON.stringify(String((sc && sc.id) || ''))};window.__veyraScriptName=${JSON.stringify(String((sc && sc.name) || ''))};}catch(_){}</script>`;
      if (opts.nativeMvu !== false && isNativelyHandledMvuScript(sc)) {
        return label + `<script data-veyra-mvu-native>\n${buildNativeMvuBootstrapCode()}\n</script>`;
      }
      const raw = String(sc?.content || '');
      const bound = bindLocalMvuSchema(raw);
      if (bound !== raw) expectRegistration = true;
      const one = escapeScriptClose(bound);
      if (!one.trim()) return '';
      return label + (needsModuleScript(raw)
        ? `<script type="module">\n${one}\n</script>`
        : `<script>\n${one}\n</script>`);
    }).join('\n');

    return (
      '<!DOCTYPE html><html><head><meta charset="utf-8" />' +
      storageShim +
      jqueryTag +
      lodashTag +
      vueTag +
      yamlTag +
      (regexRenderer?.buildZodScriptTag?.() || '') +
      bridgeTag +
      '<script>(' + installMvuSchema.toString() + ')(' + expectRegistration + ');</script>' +
      errTrap +
      '</head><body>' +
      bodyTag +
      '</body></html>'
    );
  }

    function createRunnerManager(options) {
    const opts = options || {};
    let activeFrames = [];
    let activeScriptTotal = 0;
    let currentKey = '';
    const scriptErrors = new Map();

    function getHostEl() {
      if (typeof opts.getContainer === 'function') return opts.getContainer();
      if (typeof document === 'undefined') return null;
      let el = document.getElementById('thScriptRunnerHost');
      if (!el) {
        el = document.createElement('div');
        el.id = 'thScriptRunnerHost';
        el.style.display = 'none';
        el.setAttribute('aria-hidden', 'true');
        document.body.appendChild(el);
      }
      return el;
    }

    function destroyAll() {
      for (const frame of activeFrames) {
        try { frame.remove(); } catch (_) { /* 忽略 */ }
        root.VeyraTheater?.regexRenderer?.releaseScriptFrame?.(frame);
      }
      activeFrames = [];
      activeScriptTotal = 0;
      currentKey = '';
      scriptErrors.clear();
      const host = getHostEl();
      if (host) host.innerHTML = '';
    }

    function filterRunnable(list) {
      return (Array.isArray(list) ? list : [])
        .filter((s) => s && s.enabled !== false && String(s.content || '').trim());
    }

    function mountScopeGroup(host, scope, scripts, snapshot, allowSameOrigin) {
      if (!scripts.length) return;
      const frameId = `thrun_${++runnerSeq}`;
      const iframe = document.createElement('iframe');
      iframe.className = 'th-script-runner';
      iframe.dataset.frameId = frameId;
      iframe.dataset.scope = scope;
      iframe.dataset.scriptIds = scripts.map((sc) => sc.id).join(',');
      iframe.setAttribute('sandbox', allowSameOrigin ? 'allow-scripts allow-same-origin' : 'allow-scripts');
      iframe.style.display = 'none';
      iframe.srcdoc = buildRunnerSrcdoc(scripts, {
        frameId,
        snapshot,
        buildInlineBridge: opts.buildInlineBridge,
      });
      host.appendChild(iframe);
      activeFrames.push(iframe);
      activeScriptTotal += scripts.length;
    }

    function mountForSession(card, session, snapshot, forceReload, extraOpts) {
      const extra = isPlainObj(extraOpts) ? extraOpts : {};
      const globalEnabled = extra.globalEnabled !== false;
      const presetEnabled = extra.presetEnabled !== false;
      const globalScripts = globalEnabled ? filterRunnable(extra.globalScripts) : [];
      const presetScripts = presetEnabled
        ? filterRunnable(extra.presetScripts).filter((s) => !isNativelyHandledPresetScript(s))
        : [];
      const worldbookScripts = filterRunnable(extra.worldbookScripts);

      const parser = opts.parseScripts
        || (root && root.VeyraTheater && root.VeyraTheater.variables && root.VeyraTheater.variables.parseTavernHelperExtension);
      const parsedCard = (card && typeof parser === 'function')
        ? parser(card)
        : (card ? extractScriptsFromContainer(card, 'th_card') : { scripts: [] });
      const cardScripts = filterRunnable(parsedCard.scripts);

      // 同长度的脚本改动、声明式按钮或信任开关变化也要销毁旧沙盒。
      const sig = JSON.stringify([card?.id, session?.id, !!card?.data?.extensions?.veyra_trusted,
        ...[globalScripts, presetScripts, worldbookScripts, cardScripts].map(group =>
          group.map(s => [s.id, s.name, s.content, s.button]))]);

      if (!forceReload && sig && sig === currentKey && activeFrames.length > 0) {
        return activeFrames.length;
      }

      destroyAll();
      currentKey = sig;

      const host = getHostEl();
      if (!host) return 0;

      // 全局 / 预设 / 世界书脚本分别跑在各自隔离的隐藏沙盒 iframe 中，避免第三方全局脚本异常污染角色卡 MVU；
      // 同一张角色卡的内嵌脚本仍共用一个 iframe，确保 window.Mvu 与同卡脚本直接互通。
      mountScopeGroup(host, 'global', globalScripts, snapshot, false);
      mountScopeGroup(host, 'preset', presetScripts, snapshot, false);
      mountScopeGroup(host, 'worldbook', worldbookScripts, snapshot, false);
      const allowSameOrigin = Boolean(card && card.data && card.data.extensions && card.data.extensions.veyra_trusted);
      mountScopeGroup(host, 'card', cardScripts, snapshot, allowSameOrigin);
      return activeFrames.length;
    }

    return {
      mountForSession,
      destroyAll,
      recordError(scriptId, error) {
        if (scriptId) scriptErrors.set(String(scriptId), String(error || ''));
      },
      getError(scriptId) {
        return scriptErrors.get(String(scriptId || '')) || '';
      },
      getActiveCount: () => activeFrames.length,
      getActiveScriptCount: () => activeScriptTotal,
    };
  }

  return {
    needsModuleScript,
    buildRunnerSrcdoc,
    createRunnerManager,
    makeScriptId,
    normalizeScriptItem,
    flattenScriptTree,
    extractScriptsFromContainer,
    extractTavernHelper: extractScriptsFromContainer,
    writeScriptsToContainer,
    parseImportedScripts,
    matchesScriptSearch,
    isNativelyHandledPresetScript,
    isNativelyHandledMvuScript,
    buildNativeMvuBootstrapCode,
  };
});
