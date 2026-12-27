// Read-only comparison of selected swipes. Do not print message bodies or values.
'use strict';
const fs = require('node:fs');
const read = path => fs.readFileSync(path, 'utf8').replace(/^\uFEFF/, '');
const own = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);
const kind = value => Array.isArray(value) ? 'array' : value === null ? 'null' : typeof value;
const normalize = value => String(value ?? '').replace(/\r\n?/g, '\n')
  .replace(/<StatusPlaceHolderImpl\s*\/>/gi, '').trim();
function selected(row, st) {
  const id = Number(row.swipe_id || 0);
  const vars = st ? (Array.isArray(row.variables) ? row.variables[id] : row.variables)
    : row.extra?.swipeVariables?.[id] ?? row.variables ?? row.extra?.variables;
  const role = st ? (row.is_user ? 'user' : row.is_system ? 'system' : 'assistant') : row.role;
  return { id, role, text: normalize(row.swipes?.[id] ?? (st ? row.mes : row.content)), data: vars?.stat_data };
}
function compare(a, b, path, out) {
  if (Object.is(a, b) || out.length >= 20) return;
  if (kind(a) === kind(b) && ['object', 'array'].includes(kind(a))) {
    for (const key of new Set([...Object.keys(a), ...Object.keys(b)])) {
      compare(own(a, key) ? a[key] : undefined, own(b, key) ? b[key] : undefined,
        path + '/' + key.replace(/~/g, '~0').replace(/\//g, '~1'), out);
      if (out.length >= 20) break;
    }
  } else {
    out.push({ path, ST: kind(a), Veyra: kind(b), difference: kind(a) === kind(b) ? '值不同' : '缺失或类型不同' });
  }
}
function main([left, right]) {
  if (!left || !right) throw Error('用法 node tools/compare_mvu_snapshots.cjs 酒馆.jsonl 剧场.json');
  const st = read(left).split(/\r?\n/).filter(line => line.trim()).map(line => JSON.parse(line))
    .filter(row => own(row, 'mes'));
  const theater = JSON.parse(read(right)).messages;
  if (!st.length || !Array.isArray(theater)) throw Error('缺少聊天消息');
  let snapshots = 0;
  for (let i = 0; i < Math.max(st.length, theater.length); i++) {
    if (!st[i] || !theater[i]) {
      console.log('楼层数量不同，首次缺少消息的楼层', i);
      return 2;
    }
    const a = selected(st[i], true), b = selected(theater[i], false);
    if (a.role !== b.role || a.text !== b.text) {
      console.log('角色或原文从此楼开始不同，无法直接对照', i);
      return 2;
    }
    if (a.data === undefined && b.data === undefined) continue;
    const differences = [];
    compare(a.data, b.data, '/stat_data', differences);
    if (differences.length) {
      console.log(JSON.stringify({ floor: i, stSwipe: a.id, veyraSwipe: b.id, differences }, null, 2));
      return 1;
    }
    snapshots++;
  }
  if (!snapshots) throw Error('没有可对照的 stat_data 快照');
  console.log('所选候选的 stat_data 一致，快照数', snapshots);
  return 0;
}
try { process.exitCode = main(process.argv.slice(2)); }
catch (error) {
  console.error(error instanceof SyntaxError ? '存档 JSON 格式无效' : error.message);
  process.exitCode = 2;
}
