// npm run build: a minified copy of every script and style of the site, in app/static/min.
//
// The server sends the copy only while the file it was made from is unchanged
// (app/static_files.py checks the fingerprints written here), so a forgotten
// build costs size, never correctness.
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { transform } from 'esbuild';

const from = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../app/static');
const to = path.join(from, 'min');
fs.mkdirSync(to, { recursive: true });

const made = {};
let before = 0, after = 0;
for (const name of fs.readdirSync(from).sort()) {
  const loader = { '.js': 'js', '.css': 'css' }[path.extname(name)];
  if (!loader || name === 'service-worker.js') continue;      // the worker has a route of its own
  const source = fs.readFileSync(path.join(from, name));
  const { code, warnings } = await transform(source.toString(), { loader, minify: true, legalComments: 'none', target: 'es2021' });
  for (const warning of warnings) console.warn(`${name}:${warning.location?.line}: ${warning.text}`);
  fs.writeFileSync(path.join(to, name), code);
  made[name] = createHash('sha256').update(source).digest('hex');
  before += source.length; after += code.length;
}
for (const name of fs.readdirSync(to)) if (name !== 'manifest.json' && !made[name]) fs.unlinkSync(path.join(to, name));
fs.writeFileSync(path.join(to, 'manifest.json'), `${JSON.stringify(made, null, 1)}\n`);
console.log(`${Object.keys(made).length} files, ${Math.round(before / 1024)} KB to ${Math.round(after / 1024)} KB`);
