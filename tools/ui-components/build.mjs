// Only needed on the build machine. The app and APK never fetch component code.
import { createHash } from 'node:crypto';
import { mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

const root = dirname(fileURLToPath(import.meta.url));
const output = join(root, '../../app/web/static/theater/vendor');
const revision = '7f784bac83b5f029e78b52bed61183758fa0bd4e';
const cache = join(root, '.cache/magicui');
const sources = {
  'dock.tsx': '6455194f89c630c23f9e4f19176a918a72a1ff3e7d15389bb4dcf56de889a891',
  'magic-card.tsx': 'f073e98fca51757f1cbe27008057b412f143e97333d1e78bfc73a204da94cd3c',
  'LICENSE.md': '0147b84235ed916b8b4e89c1f80655351c5afe7d211b629be61f553a227b34ba',
};

await mkdir(cache, { recursive: true });
for (const [name, expected] of Object.entries(sources)) {
  const dest = join(cache, name);
  let bytes;
  try {
    bytes = await readFile(dest);
  } catch (err) {
    if (err.code !== 'ENOENT') throw err;
    const src = name.endsWith('.tsx') ? 'apps/www/registry/magicui/' + name : name;
    const response = await fetch('https://raw.githubusercontent.com/magicuidesign/magicui/' + revision + '/' + src,
      { signal: AbortSignal.timeout(30000) });
    if (!response.ok) throw Error(src + ' HTTP ' + response.status);
    bytes = Buffer.from(await response.arrayBuffer());
  }
  if (createHash('sha256').update(bytes).digest('hex') !== expected) {
    throw Error('Magic UI source checksum mismatch: ' + name);
  }
  await writeFile(dest, bytes);
}

const result = await build({
  absWorkingDir: root,
  entryPoints: ['controls.jsx'],
  format: 'iife',
  platform: 'browser',
  target: 'es2020',
  alias: { '@/lib/utils': './classes.mjs' },
  define: { 'process.env.NODE_ENV': '"production"' },
  bundle: true, minify: true, write: false, metafile: true,
  legalComments: 'inline',
  banner: { js: '/*! Veyra / Magic UI / Radix Primitives. See veyra-controls.LICENSE.txt */' },
});
const pkgDirs = new Set();
for (const file of Object.keys(result.metafile.inputs)) {
  const match = file.replaceAll('\\', '/').match(/^(.*node_modules\/(?:@[^/]+\/)?[^/]+)/);
  if (match) pkgDirs.add(match[1]);
}
const credits = ['Magic UI · https://github.com/magicuidesign/magicui/tree/' + revision,
  await readFile(join(cache, 'LICENSE.md'), 'utf8')];
for (const pkg of [...pkgDirs].sort()) {
  const folder = join(root, pkg);
  const info = JSON.parse(await readFile(join(folder, 'package.json'), 'utf8'));
  const license = (await readdir(folder)).find(entry => /^licen[cs]e(\..*)?$/i.test(entry));
  if (!license) throw Error('License not found for ' + info.name);
  credits.push(info.name + ' ' + info.version, await readFile(join(folder, license), 'utf8'));
}
await mkdir(output, { recursive: true });
await writeFile(join(output, 'veyra-controls.LICENSE.txt'), credits.join('\n\n'));
await writeFile(join(output, 'veyra-controls.min.js'), result.outputFiles[0].contents);
console.log('Veyra controls:', result.outputFiles[0].contents.length, 'bytes,', pkgDirs.size, 'package notices.');
