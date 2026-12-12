#!/usr/bin/env node

const fs = require('node:fs/promises');
const path = require('node:path');
const process = require('node:process');
const { spawn, spawnSync } = require('node:child_process');

const OUTPUT_DIR = path.resolve(process.env.PROMO_OUTPUT_DIR || 'promo-output');
const mode = process.argv.includes('--vertical') ? 'vertical' : 'landscape';
const sceneDir = path.join(OUTPUT_DIR, 'scenes', mode);
const output = path.join(OUTPUT_DIR, `activity-radar-promo-${mode}.mp4`);
const ffmpeg = process.env.FFMPEG_PATH || 'ffmpeg';

function run(command, args) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { stdio: 'inherit', windowsHide: true });
    child.on('error', reject);
    child.on('close', (code) => code === 0 ? resolve() : reject(new Error(`${command} exited with ${code}`)));
  });
}

function chooseVideoEncoder() {
  const result = spawnSync(ffmpeg, ['-hide_banner', '-encoders'], { encoding: 'utf8', windowsHide: true });
  const encoders = `${result.stdout || ''}\n${result.stderr || ''}`;
  return /\blibx264\b/.test(encoders) ? 'libx264' : 'mpeg4';
}

async function main() {
  const fullRecording = `full-${mode}.webm`;
  const available = await fs.readdir(sceneDir);
  const names = available.includes(fullRecording)
    ? [fullRecording]
    : available.filter((name) => /^\d{2}-.+\.webm$/i.test(name)).sort();
  if (!names.length) throw new Error(`No captured scenes found in ${sceneDir}`);

  const listPath = path.join(sceneDir, 'concat.txt');
  const list = names.map((name) => `file '${path.join(sceneDir, name).replaceAll('\\', '/')}'`).join('\n');
  await fs.writeFile(listPath, `${list}\n`, 'utf8');
  await fs.mkdir(OUTPUT_DIR, { recursive: true });
  const videoEncoder = chooseVideoEncoder();

  await run(ffmpeg, [
    '-y', '-f', 'concat', '-safe', '0', '-i', listPath,
    '-c:v', videoEncoder,
    ...(videoEncoder === 'libx264' ? ['-preset', 'veryfast', '-crf', '20'] : ['-q:v', '3']),
    '-pix_fmt', 'yuv420p', '-movflags', '+faststart', output,
  ]);
  process.stdout.write(`Created ${output}\n`);
}

main().catch((error) => {
  console.error(error.stack || error);
  process.exitCode = 1;
});
