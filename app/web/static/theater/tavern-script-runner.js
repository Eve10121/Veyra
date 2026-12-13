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
   * 检测脚本源码是否需要 <script type="module">（含 import/export 或顶层 await）。
   */
  function needsModuleScript(code) {
    const src = String(code || '');
    if (!src.trim()) return false;
    if (/(?:^|\n)\s*(?:import|export)\s+/m.test(src)) return true;
    // 简单检测疑似顶层 await（排除在 async function 内部常见场景时仍允许安全走 module）
    if (/(?:^|[;\n])\s*(?:const|let|var)?\s*[a-zA-Z0-9_${}\[\],\s]*=?\s*await\s+/m.test(src) && !/\basync\s+function\b/.test(src)) {
      return true;
    }
    return false;
  }

  function escapeScriptClose(code) {
    return String(code || '').replace(/<\/script/gi, '<\\/script');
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
      'function report(msg){try{window.parent.postMessage({type:type,id:id,scriptId:sid,scriptName:sname,error:String(msg||"未知脚本错误")},"*");}catch(_){}}' +
      'window.addEventListener("error",function(e){report(e&&(e.message||(e.error&&e.error.message))||"脚本运行异常");});' +
      'window.addEventListener("unhandledrejection",function(e){var r=e&&e.reason;report((r&&r.message)||String(r||"未处理的异步拒绝"));});' +
      '})();' +
      '</script>';

    // 同卡所有启用脚本按顺序注入同一个 iframe：后一条能看到前一条挂到 window 上的东西（如 Mvu）
    const bodyTag = scripts.map((sc) => {
      const one = escapeScriptClose((sc && sc.content) || '');
      if (!one.trim()) return '';
      const label = `<script>try{window.__veyraScriptId=${JSON.stringify(String((sc && sc.id) || ''))};}catch(_){}</script>`;
      return label + (needsModuleScript(one)
        ? `<script type="module">\n${one}\n</script>`
        : `<script>\n${one}\n</script>`);
    }).join('\n');

    return (
      '<!DOCTYPE html><html><head><meta charset="utf-8" />' +
      storageShim +
      jqueryTag +
      vueTag +
      yamlTag +
      bridgeTag +
      errTrap +
      '</head><body>' +
      bodyTag +
      '</body></html>'
    );
  }

  function createRunnerManager(options) {
    const opts = options || {};
    let activeFrames = [];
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
      }
      activeFrames = [];
      currentKey = '';
      scriptErrors.clear();
      const host = getHostEl();
      if (host) host.innerHTML = '';
    }

    function mountForSession(card, session, snapshot, forceReload) {
      const key = `${(card && card.id) || ''}:${(session && session.id) || ''}`;
      if (!forceReload && key && key === currentKey && activeFrames.length > 0) {
        return activeFrames.length;
      }

      destroyAll();
      if (!card) return 0;

      const parser = opts.parseScripts
        || (root && root.VeyraTheater && root.VeyraTheater.variables && root.VeyraTheater.variables.parseTavernHelperExtension);
      const parsed = typeof parser === 'function' ? parser(card) : { scripts: [] };
      const scripts = (parsed.scripts || []).filter((s) => s && s.enabled !== false && String(s.content || '').trim());
      currentKey = key;

      const host = getHostEl();
      if (!host || !scripts.length) return 0;

      const allowSameOrigin = Boolean(card && card.data && card.data.extensions && card.data.extensions.veyra_trusted);
      // 同一张卡的后台脚本共用一个隐藏 iframe：MVU 导出的 window.Mvu 才能被
      // 章节注入器 / 触发清单 / 剧情锚点 等同卡脚本直接读到
      const frameId = `thrun_${++runnerSeq}`;
      const iframe = document.createElement('iframe');
      iframe.className = 'th-script-runner';
      iframe.dataset.frameId = frameId;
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
    };
  }

  return {
    needsModuleScript,
    buildRunnerSrcdoc,
    createRunnerManager,
  };
});
