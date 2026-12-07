#!/usr/bin/env node
// Record one scene of the live site in one shape.
//   node marketing/video/record.js <scene> <vertical|landscape> [--take name]
// Output: marketing/video/out/clips/<scene>-<shape>[-take]/clip.mp4 + clip.json
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { Recorder } = require('./lib/recorder');
const { encodeClip } = require('./lib/encode');

async function main() {
  const [scene, shape] = process.argv.slice(2);
  const take = process.argv.includes('--take') ? process.argv[process.argv.indexOf('--take') + 1] : '';
  const sceneFile = path.join(__dirname, 'scenes', `${scene}.js`);
  if (!scene || !shape || !fs.existsSync(sceneFile)) {
    console.error('usage: record.js <scene> <vertical|landscape>\nscenes: ' + fs.readdirSync(path.join(__dirname, 'scenes')).map(f => f.replace(/\.js$/, '')).join(', '));
    process.exit(2);
  }
  const outDir = path.join(__dirname, 'out', 'clips', `${scene}-${shape}${take ? '-' + take : ''}`);
  fs.mkdirSync(outDir, { recursive: true });
  const rec = new Recorder(shape, outDir);
  await rec.open();
  console.log(`recording ${scene} (${shape})`);
  try {
    await require(sceneFile)(rec, shape);
  } catch (error) {
    await rec.page.screenshot({ path: path.join(outDir, 'failure.png') }).catch(() => {});
    await rec.stop().catch(() => {});
    throw error;
  }
  await rec.stop();
  encodeClip(outDir);
}

main().catch((e) => { console.error(e.stack || e); process.exit(1); });
