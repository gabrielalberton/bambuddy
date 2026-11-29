// Executa o mesmo modelo da vista 3D com os snapshots locais do TwinHub.
import { existsSync, readFileSync } from 'node:fs';
import { createInterface } from 'node:readline';
import { gunzipSync } from 'node:zlib';

const packaged = new URL('./motion_engine/', import.meta.url);
const engine = existsSync(packaged) ? packaged : new URL('../../../../frontend/src/custom/twin/engine/', import.meta.url);
const { TwinMotion } = await import(new URL('motion.js', engine));
const { decodeJob } = await import(new URL('program.js', engine));

const motion = new TwinMotion();
let previousFrame = performance.now() / 1000;
let previousSample = -Infinity;
let previousKnown;
let previousStage;
let blocked = false;
process.stdout.on('drain', () => { blocked = false; });

const input = createInterface({ input: process.stdin });
input.on('line', (line) => {
  const { snapshot, program } = JSON.parse(line);
  const now = performance.now() / 1000;
  motion.observe(snapshot, now);
  if (!program || motion.job === snapshot.job.id) return;
  try {
    const buf = gunzipSync(readFileSync(program));
    const job = decodeJob(buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength));
    motion.setProgram(snapshot.job.id, job, performance.now() / 1000);
  } catch (error) {
    console.error('twin: pacote indisponível no gravador', error.code || error.name);
  }
});

const frames = setInterval(() => {
  const now = performance.now() / 1000;
  const dt = Math.min(now - previousFrame, 0.1);
  previousFrame = now;
  if (!motion.msg) return;
  const { sample } = motion.step(now, dt);
  if (blocked || (now - previousSample < 0.095 && sample.known === previousKnown && sample.stage === previousStage)) return;
  previousSample = now;
  previousKnown = sample.known;
  previousStage = sample.stage;
  const rounded = (value) => Math.round(value * 1000) / 1000;
  blocked = !process.stdout.write(JSON.stringify({
    ...sample,
    at: Date.now() / 1000,
    x: rounded(sample.x),
    y: rounded(sample.y),
    z: rounded(sample.z),
    program_time: sample.program_time === null ? null : rounded(sample.program_time),
  }) + '\n');
}, 1000 / 60);
input.on('close', () => clearInterval(frames));
