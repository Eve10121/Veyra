// MVU host transaction. All card code stays inside the script runner.
(function (root) {
  'use strict';
  const T = root.VeyraTheater = root.VeyraTheater || {};

  function commandPath(parts) {
    return parts.map((s, i) => /[.[\]"\\]/.test(s) ? '[' + JSON.stringify(s) + ']' : (i ? '.' : '') + s).join('');
  }

  function toCommand(op, id, vars) {
    const keys = vars.mvuKeys(op?.path)?.slice(1);
    if (!keys) return null;
    const value = JSON.stringify(op.value);
    const path = commandPath(keys);
    const info = { full_match: JSON.stringify(op), reason: 'json_patch', veyraId: id };
    switch (op.op) {
      case 'replace': return { ...info, type: 'set', args: [path, value] };
      case 'delta': return { ...info, type: 'add', args: [path, value] };
      case 'add':
      case 'insert': {
        const key = keys.pop();
        return { ...info, type: 'insert', args: [commandPath(keys), /^\d+$/.test(key) ? key : JSON.stringify(key), value] };
      }
      case 'remove': return { ...info, type: 'delete', args: [path] };
      case 'move': {
        const from = vars.mvuKeys(op.from);
        return from && { ...info, type: 'move', args: [commandPath(from.slice(1)), path] };
      }
      default: return null;
    }
  }

  function decodePath(path) {
    if (typeof path !== 'string') throw new Error('脚本返回的变量路径无效');
    if (!path) return [];
    const out = [];
    const token = /(?:^|\.)([^.[\]]+)|\[("(?:\\.|[^"\\])*"|\d+)\]/gy;
    let pos = 0;
    while (pos < path.length) {
      const match = token.exec(path);
      if (!match) throw new Error('无法解析脚本修改的路径 ' + path);
      out.push(match[1] ?? (match[2].startsWith('"') ? JSON.parse(match[2]) : match[2]));
      pos = token.lastIndex;
    }
    return out;
  }

  function translateChange(source, command, vars) {
    const { type, args } = command;
    const original = source.command;
    if (type !== original.type || !Array.isArray(args) || args.length !== original.args.length) {
      throw new Error('脚本改变了命令的操作类型或参数数量');
    }
    if (JSON.stringify(args) === JSON.stringify(original.args)) return source.op;
    const op = { ...source.op };
    const literal = v => {
      if (typeof v !== 'string') return v;
      try { return JSON.parse(v); } catch (_) { return v; }
    };
    const keys = decodePath(args[0]);
    if (type === 'insert') keys.push(String(literal(args[1])));
    if (type === 'move') {
      op.from = vars.pointer(keys);
      op.path = vars.pointer(decodePath(args[1]));
    } else {
      op.path = vars.pointer(keys);
      if (type !== 'delete') op.value = literal(args[args.length - 1]);
    }
    return op;
  }

  async function initialize(initial, swipe, phase) {
    const vars = T.variables;
    const seed = vars.cloneDeep(initial);
    const [variables] = (await phase('mag_variable_initialized', [seed, swipe], seed)).args;
    if (!vars.isPlainObject(variables?.stat_data)) throw new Error('卡片初始化返回了无效变量');
    const [result] = (await phase('veyra_mvu_validate', [
      { data: variables.stat_data, checked: 0, issues: [] }, null,
    ], variables)).args;
    if (result.issues.length) {
      throw new Error('初始变量校验失败 ' + result.issues.slice(0, 3).map(i => vars.pointer(i.path) + ' ' + i.message).join('、'));
    }
    variables.stat_data = result.data;
    return { variables };
  }

  // 只提交候选编号和路径。唯一性以整棵变量树为准，不能只统计可见列表。
  function repairRows(vars, data, parsed, commands) {
    const failed = parsed.diagnostics.filter(d => d.reason);
    if (!failed.length || failed.length > 8) return [];
    const rows = [];
    const used = [];
    const corrected = new Map(parsed.diagnostics.filter(d=>d.corrected).map(d=>[d.block+':'+d.index,d.corrected]));
    for (const [id,op] of commands) {
      if (!op) continue;
      if (op.op === 'move' || op.op === 'remove') return [];
      used.push(vars.pointer(vars.mvuKeys(corrected.get(id) || op.path)));
    }
    const visible = keys => keys && keys.length >= 4 &&
      !keys.some(k => /^[_$]|^\d+$|[<>{}\x00-\x1f]/.test(k));
    for (const d of failed) {
      const id = d.block + ':' + d.index;
      const op = commands.get(id);
      const keys = vars.mvuKeys(op?.path);
      if (d.reason !== '目标不存在' || !visible(keys) || op.op !== 'replace' ||
          op.path !== d.path || op.path.length > 180 || !['string','boolean'].includes(typeof op.value) ||
          vars.lookup(data, keys) !== undefined || vars.lookup(parsed.variables, keys) !== undefined) return [];
      let hit;
      const complete = vars.visitMvuTargets(data, path => {
        if (path.at(-1) !== keys.at(-1) || path.at(-2) !== keys.at(-2)) return;
        if (hit) return false;
        hit = path;
      });
      if (!complete || !visible(hit) || !vars.isPlainObject(vars.lookup(data, hit.slice(0,-1)))) return [];
      const target = vars.pointer(hit);
      if (target.length > 180 || !vars.mvuChange(data,op,target) ||
          vars.lookup(data,hit) !== vars.lookup(parsed.variables,hit) ||
          used.some(p => p === target || p.startsWith(target+'/') || target.startsWith(p+'/'))) return [];
      used.push(target);
      rows.push({id, op:d.op, path:d.path, reason:d.reason, target});
    }
    return rows;
  }

  async function confirmRows(rows, options) {
    if (!rows.length) return false;
    if (JSON.stringify(options.confirmedPaths) === JSON.stringify(rows)) return true;
    if (!options.confirmPaths) return false;
    const controller = new AbortController();
    let timer;
    try {
      const input = JSON.stringify(rows);
      const response = await Promise.race([
        options.confirmPaths(input, controller.signal),
        new Promise(resolve => { timer = setTimeout(() => { controller.abort(); resolve(null); }, options.timeoutMs ?? 12000); }),
      ]);
      if (typeof response !== 'string' || response.length > 512) return false;
      const ids = JSON.parse(response);
      return Array.isArray(ids) && ids.length === rows.length && ids.every((id,i) => id === rows[i].id);
    } catch (_) {
      return false;
    } finally {
      clearTimeout(timer);
    }
  }

  async function settle(options) {
    const { previous, text, index, swipe, mode, entries, phase, validatePreview } = options;
    const vars = T.variables;
    const before = vars.cloneDeep(previous);
    let data = vars.cloneDeep(previous);
    let commands = [];
    const source = new Map();
    const hooks = { maps: new Map(), commands: new Map(), defaults: new Map() };
    const incremental = mode === 'smart' || mode === 'tavern';
    const events = [];
    async function emit(event, args) {
      const response = await phase(event, args, data);
      events.push({ event, listeners: response.listeners });
      return response.args;
    }

    [data] = await emit('mag_variable_update_started', [data]);
    hooks.protectedPaths = new Set();
    hooks.display = vars.mvuDisplayBindings(data.stat_data, entries, hooks.protectedPaths);
    hooks.declared = new Set();
    vars.mapMvuPatches(text, (op, id) => {
      if (incremental && op?.op === 'set') op = { ...op, op: 'replace' };
      const command = toCommand(op, id, vars);
      if (!command) return;
      source.set(id, { op, command: vars.cloneDeep(command) });
      commands.push(command);
    });
    for (const event of ['mag_command_parsed', 'mag_command_parsed_for_zod', 'mag_command_parsed_ended_for_zod']) {
      [data, commands] = await emit(event, [data, commands, text]);
    }
    const paths = [];
    const ids = [...source.keys()];
    let last = -1;
    // 过滤和改参沿用模型原始序号。新增或重排失败时保留原文，不套错操作。
    for (const id of ids) hooks.commands.set(id, null);
    for (const command of commands) {
      const id = command.veyraId;
      const position = ids.indexOf(id);
      if (position <= last) throw new Error('卡片新增或重排了无法定位的命令');
      last = position;
      const op = translateChange(source.get(id), command, vars);
      hooks.commands.set(id, op);
      const keys = vars.mvuKeys(op.path);
      if (mode === 'smart' && op.op === 'remove' && keys && options.removed?.has(vars.pointer(keys)) &&
          vars.lookup(data, keys) === undefined && vars.isPlainObject(vars.lookup(data, keys.slice(0,-1))) &&
          ![...hooks.commands.values()].some(other => other && other !== op && other.path === op.path)) {
        // Only acknowledge deletions proven by an earlier floor in this replay.
        hooks.commands.set(id, null);
        continue;
      }
      if (op.op === 'add' || op.op === 'insert') {
        if (keys && hooks.display.has(vars.pointer(keys))) paths.push({keys:keys.slice(1), id, checkField:true});
        if (keys?.length >= 3) paths.push({ keys: keys.slice(1, -1) });
      } else if (keys && (op.op === 'replace' || op.op === 'delta') &&
          vars.lookup(data, keys) === undefined && vars.isPlainObject(vars.lookup(data, keys.slice(0, -1)))) {
        const entry = { keys: keys.slice(1), missing: true, id };
        if (incremental && op.op === 'replace' && op.value !== undefined) {
          entry.candidate = vars.cloneDeep(op.value);
        }
        paths.push(entry);
      }
    }
    let registered = false;
    if (paths.length || (incremental && commands.length)) {
      const [answer] = await emit('veyra_mvu_schema_paths', [{ paths }]);
      registered = answer.registered === true;
      for (const [i, entry] of answer.paths.entries()) {
        if (!paths[i] || JSON.stringify(paths[i].keys) !== JSON.stringify(entry.keys)) throw Error('结构查询路径发生变化');
        if (entry.declared && paths[i].id) hooks.declared.add(paths[i].id);
        if (paths[i].checkField) continue;
        if (paths[i].missing) {
          const keys = ['stat_data', ...paths[i].keys];
          if (entry.initial !== undefined) {
            hooks.defaults.set(paths[i].id, {keys, value:entry.initial});
          } else if (incremental && entry.acceptedField === true) {
            const op = hooks.commands.get(paths[i].id);
            hooks.commands.set(paths[i].id, { ...op, op: 'insert' });
          }
          continue;
        }
        if (typeof entry.record === 'boolean') hooks.maps.set(vars.pointer(['stat_data', ...entry.keys]), entry.record);
      }
    }

    // 每次仅提交通过校验的副本。事件和卡片业务脚本仍只在整轮结束时执行一次。
    const validate = async (value, baseline) => {
      const [result] = await emit('veyra_mvu_validate', [{ data:value, checked:0, issues:[] }, baseline]);
      return result;
    };
    const describe = problems => '变量校验失败 ' + problems.slice(0, 3)
      .map(i => vars.pointer(i.path) + ' ' + i.message).join('、');
    async function runSteps(commands) {
      let validation, validatedText;
      const steps = vars.updateVariableSteps(data, text, mode, entries, {...hooks, commands});
      let step = steps.next();
      while (!step.done) {
        const {draft, previous} = step.value;
        let reason;
        if (registered) {
          const candidate = await validate(draft.stat_data, previous.stat_data);
          const problems = candidate.issues.filter(issue => !issue.prior);
          if (problems.length) reason = describe(problems);
          else {
            validation = candidate;
            draft.stat_data = candidate.data;
            validatedText = JSON.stringify(candidate.data);
          }
        }
        step = steps.next(reason);
      }
      return {parsed:step.value, validation, validatedText};
    }
    let {parsed, validation, validatedText} = incremental ? await runSteps(hooks.commands)
      : {parsed:vars.applyUpdateVariableBlock(data, text, mode, entries, hooks)};
    let confirmedPaths;
    if (mode === 'smart' && (options.confirmPaths || options.confirmedPaths)) {
      const rows = repairRows(vars, data, parsed, hooks.commands);
      const accepted = await confirmRows(rows, options);
      if (options.current && !options.current()) throw Error('本轮变量基线已变化');
      if (accepted) {
        const revised = new Map(hooks.commands);
        for (const row of rows) revised.set(row.id, {...revised.get(row.id),path:row.target});
        const retry = await runSteps(revised);
        if (retry.parsed.applied && !retry.parsed.diagnostics.some(d=>d.reason) &&
            rows.every(r=>vars.lookup(retry.parsed.variables,vars.mvuKeys(r.target)) === revised.get(r.id).value)) {
          ({parsed, validation, validatedText} = retry);
          confirmedPaths = rows;
          for (const row of rows) {
            const [block,index] = row.id.split(':').map(Number);
            parsed.diagnostics.push({block,index,op:row.op,path:row.path,corrected:row.target,modelConfirmed:true});
          }
        }
      }
    }
    for (const [id, op] of hooks.commands) {
      if (op?.op !== 'insert' || source.get(id)?.op.op !== 'replace') continue;
      const [block, index] = id.split(':').map(Number);
      if (!parsed.diagnostics.some(d => d.block === block && d.index === index)) {
        parsed.diagnostics.push({block, index, op:'replace', path:op.path, corrected:op.path, inserted:true});
      }
    }
    data = parsed.variables;
    const rejected = parsed.diagnostics.filter(issue => issue.reason);
    const partial = rejected.length > 0 && parsed.applied && rejected.every(d => Number.isInteger(d.index)) &&
      (mode === 'tavern' || (mode === 'smart' && canSkipIndependent(rejected, hooks.commands, vars, parsed.diagnostics)));
    if (mode !== 'compat' && rejected.length && !partial) {
      const error = new Error('仍有 ' + rejected.length + ' 条补丁无法执行。' + rejected[0].reason);
      error.mvuDiagnostics = parsed.diagnostics;
      throw error;
    }
    if (validatePreview) validatePreview(parsed);
    let checked = 0;
    const warnings = [];
    if (data.stat_data) {
      if (!validation || validatedText !== JSON.stringify(data.stat_data)) {
        validation = await validate(data.stat_data, before.stat_data);
      }
      checked = validation.checked;
      const problems = validation.issues.filter(issue => !issue.prior);
      if (problems.length) {
        throw new Error(describe(problems));
      }
      warnings.push(...validation.issues.map(i => vars.pointer(i.path) + ' ' + i.message));
      data.stat_data = validation.data;
    }

    [data] = await emit('mag_variable_update_ended', [data, vars.cloneDeep(before)]);
    const listeners = events[events.length - 1].listeners;
    [data] = await emit('mag_variable_update_ended_for_zod', [data, vars.cloneDeep(before)]);
    const [context] = await emit('mag_before_message_update', [{
      variables: data, message_id: index, swipe_id: swipe, message_content: text,
    }]);
    if (!vars.isPlainObject(context?.variables) || typeof context.message_content !== 'string') {
      throw new Error('卡片返回的楼层数据格式无效');
    }
    return {
      ...parsed, variables: context.variables, content: context.message_content, before,
      events, checked, listeners, warnings, partial, confirmedPaths,
      removed: [...hooks.commands.values()].filter(op => op?.op === 'remove')
        .map(op => vars.mvuKeys(op.path)).filter(keys => keys && vars.lookup(before, keys) !== undefined &&
          vars.lookup(context.variables, keys) === undefined).map(keys => vars.pointer(keys)),
    };
  }

  // 关联判断只根据路径和操作类型。纠正后的实际目标也参与比较。
  function canSkipIndependent(rejected, commands, vars, diagnostics) {
    const entries = [...commands.entries()].filter(([,op]) => op);
    if (entries.some(([,op]) => !['replace','add','insert'].includes(op.op))) return false;
    const corrected = new Map(diagnostics.filter(d => d.corrected)
      .map(d => [d.block + ':' + d.index, d.corrected]));
    return rejected.every(issue => {
      const id = issue.block + ':' + issue.index;
      const op = commands.get(id);
      const keys = vars.mvuKeys(op?.path);
      if (!keys || keys.length < 3 || issue.candidates?.length) return false;
      return entries.every(([otherId, other]) => {
        if (otherId === id) return true;
        const dest = vars.mvuKeys(corrected.get(otherId) || other.path);
        return dest && (dest[1] !== keys[1] || (keys.length > 2 && dest.length > 2 && dest[2] !== keys[2]));
      });
    });
  }

  function blockedTail(messages) {
    const indices = [];
    let base = -1;
    for (let i = messages.length - 1; i >= 0; i--) {
      const m = messages[i];
      if (m.role !== 'assistant') continue;
      const status = m.extra?.mvuRuns?.[m.swipe_id || 0]?.status;
      if (status === 'blocked') indices.push(i);
      else {
        if (m.variables?.stat_data && !['pending','failed'].includes(status)) base = i;
        break;
      }
    }
    return { base, indices: indices.reverse() };
  }

  async function recoverBlocked(session, run) {
    const vars = T.variables;
    const { base, indices } = blockedTail(session.messages);
    if (base < 0 || !indices.length) throw Error('没有可恢复的连续未提交楼层');
    const draft = vars.cloneDeep(session);
    draft.chat_metadata ||= {};
    const removed = new Set();
    let previous = draft.messages[base].variables;
    const skipped = [];
    for (const idx of indices) {
      const m = draft.messages[idx];
      const key = m.swipe_id || 0;
      draft.chat_metadata.variables = vars.syncMessageVarsIntoChat(draft.chat_metadata.variables, previous);
      let result;
      try {
        result = await run(draft, idx, vars.cloneDeep(previous), removed);
        if (!result?.variables?.stat_data || !result.applied) throw Error('缺少可执行的变量更新');
      } catch (error) { throw Error('第 ' + idx + ' 楼未恢复，' + error.message); }
      for (const path of result.removed || []) removed.add(path);
      for (const path of removed) if (vars.lookup(result.variables, vars.mvuKeys(path)) !== undefined) removed.delete(path);
      const issues = result.diagnostics || [];
      for (const issue of issues) if (issue.reason) skipped.push({idx, path:issue.path});
      vars.writeMessageVariables(m, result.variables);
      m.extra.mvuIssues = { ...m.extra.mvuIssues, [key]:issues };
      m.extra.mvuRuns[key] = { source:'replay', status:result.partial ? 'partial' : 'settled',
        consistency:result.consistency, confirmedPaths:result.confirmedPaths,
        schemas:result.checked, warnings:result.warnings?.slice(0,5), events:result.events?.filter(e=>e.listeners).map(e=>e.event) };
      previous = m.variables;
    }
    draft.chat_metadata.variables = vars.syncMessageVarsIntoChat(draft.chat_metadata.variables, previous);
    draft.chat_metadata.branched_from = { session_id:session.id, floor:base, at:Date.now() };
    draft.title = (session.title || '剧场').slice(0,95) + ' · 变量恢复 ' + indices.join('/');
    delete draft.id;
    delete draft.created_at;
    delete draft.updated_at;
    return { draft, indices, skipped };
  }

  T.mvuRuntime = { settle, initialize, blockedTail, recoverBlocked };
  if (typeof module === 'object' && module.exports) module.exports = T.mvuRuntime;
})(typeof globalThis !== 'undefined' ? globalThis : this);
