// 用 Node 自己的 TLS 栈下载文件。
// （这台机器上 curl / PowerShell 的 schannel 拿不到凭证，只有 Node 能连外网。）
//
//   node tools/fetch.mjs <url> <out> [sha256]
//
// 给了 sha256 就校验，不匹配直接删掉退出码 2。
import { createHash } from 'node:crypto';
import { createWriteStream, statSync, unlinkSync } from 'node:fs';
import { Readable } from 'node:stream';
import { pipeline } from 'node:stream/promises';

const [url, out, wantSha] = process.argv.slice(2);
if (!url || !out) {
  console.error('用法：node tools/fetch.mjs <url> <out> [sha256]');
  process.exit(1);
}

const res = await fetch(url, { redirect: 'follow' });
if (!res.ok) {
  console.error(`HTTP ${res.status} ${res.statusText} — ${url}`);
  process.exit(1);
}
const total = Number(res.headers.get('content-length') || 0);

let done = 0;
let lastPrint = 0;
const hash = createHash('sha256');
const source = Readable.fromWeb(res.body);
source.on('data', (chunk) => {
  hash.update(chunk);
  done += chunk.length;
  const now = Date.now();
  if (now - lastPrint > 3000) {
    lastPrint = now;
    const pct = total ? ((done / total) * 100).toFixed(0) + '%' : '';
    console.log(`  ${(done / 1048576).toFixed(1)} MB ${pct}`);
  }
});

await pipeline(source, createWriteStream(out));
console.log(`saved ${out} (${(statSync(out).size / 1048576).toFixed(1)} MB)`);

const got = hash.digest('hex');
if (wantSha) {
  if (got !== wantSha.toLowerCase()) {
    console.error(`sha256 不匹配：\n  期望 ${wantSha}\n  实际 ${got}`);
    unlinkSync(out);
    process.exit(2);
  }
  console.log('sha256 OK');
} else {
  console.log(`sha256 ${got}`);
}
