// Offline only. Use local trusted fixtures; no model/provider calls, save writes or prompt text in output.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
require('../app/web/static/theater/st-compat-shim');
require('../app/web/static/theater/regex-renderer');
const pipeline = require('../app/web/static/theater/prompt-pipeline');
const read = file => JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
function fingerprint(msg) {
  const text = typeof msg.content === 'string' ? msg.content : JSON.stringify(msg.content ?? '');
  return {role:msg.role, length:text.length, sha256:crypto.createHash('sha256').update(text).digest('hex')};
}
async function main([dir, sessionName, floorText, ...args]) {
  if (!dir || !sessionName || !/^\d+$/.test(floorText || '')) {
    throw Error('Usage: node tools/replay_theater_prompt.cjs directory session.json floor [--no-libraries] [--reference=ST.json] [--contains=marker]');
  }
  const floor = Number(floorText);
  const session = read(path.join(dir, 'sessions', path.basename(sessionName)));
  if (!session.messages?.[floor]) throw Error('Invalid floor');
  session.messages = session.messages.slice(0, floor+1);
  const last = [...session.messages].reverse().find(m => Object.keys(m.variables || {}).length);
  if (!last) throw Error('Missing floor snapshot');
  session.chat_metadata = { ...session.chat_metadata, variables: last.variables };
  delete session.chat_metadata.loreState;
  const settings = read(path.join(dir,'config.json'));
  const card = read(path.join(dir,'cards',path.basename(session.card_id)+'.json'));
  const preset = settings.active_preset_id ? read(path.join(dir,'presets',path.basename(settings.active_preset_id)+'.json')) : null;
  const books = path.join(dir, 'lorebooks');
  const lorebooks = fs.existsSync(books) ? fs.readdirSync(books).filter(f=>f.endsWith('.json')).map(f=>read(path.join(books,f))).filter(b=>!b.deleted) : [];
  const libraryStorage = args.includes('--no-libraries') ? {getItem:()=> '0'} : null;
  const req = await pipeline.buildTheaterRequestAsync({
    card, session, settings, preset, lorebooks, dryRun:true, traceTemplates:true, libraryStorage, generationType:'normal'
  });
  const markers = args.filter(x=>x.startsWith('--contains=')).map(x=>x.slice(11));
  const messages = req.messages.map(fingerprint);
  const out = {floor, messages:messages.length, overBudget:req.context.overBudget,
    lore:req.context.lore.map(row=>({id:row.match(/#(\S+)/)?.[1],reason:row.split(' · ').at(-1).split('（')[0]})),
    ejs:req.context.ejs,
    hits:markers.map(term=>req.messages.flatMap((m,i)=>typeof m.content==='string' && m.content.includes(term)?[i]:[]))};
  const file = args.find(x=>x.startsWith('--reference='))?.slice(12);
  if (file) {
    const data = read(file);
    const reference = (Array.isArray(data)?data:data.messages).map(fingerprint);
    const index = Array.from({length:Math.max(reference.length,messages.length)},(_,i)=>i)
      .find(i=>reference[i]?.role!==messages[i]?.role || reference[i]?.sha256!==messages[i]?.sha256);
    out.firstDifference = index === undefined ? null : {index,ST:reference[index],Veyra:messages[index]};
    if (index !== undefined) process.exitCode=1;
  }
  if (out.hits.some(hit=>!hit.length) || out.ejs.failed) process.exitCode=1;
  console.log(JSON.stringify(out));
}
main(process.argv.slice(2)).catch(e=>{
  console.error(e instanceof SyntaxError ? 'Invalid JSON' : String(e.message).slice(0,150));
  process.exitCode=2;
});
