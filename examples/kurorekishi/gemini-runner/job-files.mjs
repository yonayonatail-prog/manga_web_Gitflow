import fs from 'node:fs';
import path from 'node:path';
import { createHash, randomUUID } from 'node:crypto';
import { execFileSync } from 'node:child_process';

export function atomicWrite(file, data) {
  const tmp = file + '.' + randomUUID() + '.tmp';
  try {
    fs.writeFileSync(tmp, data, { flag: 'wx', flush: true });
    fs.renameSync(tmp, file);
  } finally {
    fs.rmSync(tmp, { force: true });
  }
}

export function loadJobs(dir) {
  return fs.readdirSync(dir, { withFileTypes: true })
    .filter(entry => entry.isFile() && entry.name.endsWith('.txt'))
    .sort((a, b) => a.name.localeCompare(b.name))
    .map(entry => {
      const id = entry.name.slice(0, -4);
      if (!/^[a-z0-9][a-z0-9_-]*$/.test(id)) throw new Error('Invalid panel id: ' + id);
      const prompt = fs.readFileSync(path.join(dir, entry.name), 'utf8').replace(/^\uFEFF/, '').trim();
      if (!prompt) throw new Error('Empty prompt: ' + entry.name);
      return { id, file: entry.name, prompt };
    });
}

export function loadState(file) {
  if (!fs.existsSync(file)) return { version: 1, jobs: {} };
  const state = JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
  const map = value => value && typeof value === 'object' && !Array.isArray(value);
  if (state?.version === 1 && map(state.jobs) && Object.values(state.jobs).every(
    job => map(job) && ['pending', 'running', 'done', 'failed'].includes(job.status))) return state;
  if (state?.version === undefined && map(state?.done) && Object.values(state.done).every(
    job => map(job) && typeof job.ok === 'boolean')) {
    return { ...state, version: 1, jobs: Object.fromEntries(Object.entries(state.done).map(
      ([id, job]) => [id, { status: job.ok ? 'done' : 'failed', error: job.error, updatedAt: job.ts }])) };
  }
  throw new Error('Unsupported state format: ' + file);
}

export function isJpeg(data) {
  return data.length > 4 && data[0] === 255 && data[1] === 216 &&
    data.at(-2) === 255 && data.at(-1) === 217;
}

const digest = data => createHash('sha256').update(data).digest('hex');

export function planJob(record, dest) {
  if (!record) return 'pending';
  if (record.status === 'done' || (record.status === 'running' && record.outputHash)) {
    try {
      const bytes = fs.readFileSync(dest);
      if (isJpeg(bytes) && (!record.outputHash || digest(bytes) === record.outputHash)) {
        return record.status === 'done' ? 'skip' : 'recover';
      }
    } catch (e) {
      if (e.code !== 'ENOENT') throw e;
    }
  }
  return record.status === 'done' ? 'repair' : record.status === 'running' ? 'resume' : record.status;
}

export function commitImage(source, dest, checkpoint) {
  let bytes = fs.readFileSync(source);
  if (!isJpeg(bytes)) {
    const png = bytes.subarray(0, 8).equals(Buffer.from('89504e470d0a1a0a', 'hex'));
    const webp = bytes.toString('ascii', 0, 4) === 'RIFF' && bytes.toString('ascii', 8, 12) === 'WEBP';
    if (!png && !webp) throw new Error('Download is not a complete JPEG, PNG or WebP');
    bytes = execFileSync('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-nostdin',
      '-i', source, '-frames:v', '1', '-f', 'image2pipe', '-c:v', 'mjpeg', '-q:v', '2', 'pipe:1'],
      { timeout: 45000, maxBuffer: 64 * 1024 * 1024 });
    if (!isJpeg(bytes)) throw new Error('JPEG conversion did not produce a complete file');
  }
  const outputHash = digest(bytes);
  checkpoint(outputHash);
  atomicWrite(dest, bytes);
  return outputHash;
}

export async function waitForDownload(dir, { timeout = 90000, interval = 1000, onDetected = () => {} } = {}) {
  const until = Date.now() + timeout;
  let previous, stable = 0;
  while (Date.now() < until) {
    const names = fs.readdirSync(dir, { withFileTypes: true }).filter(e => e.isFile()).map(e => e.name);
    const complete = names.filter(name => !/\.(crdownload|tmp|part)$/i.test(name));
    if (complete.length > 1) throw new Error('Multiple downloads detected; cannot identify result');
    if (complete.length === 1 && names.length === 1) {
      const file = path.join(dir, complete[0]);
      let stat;
      try { stat = fs.statSync(file); } catch (e) { if (e.code !== 'ENOENT') throw e; }
      const fingerprint = stat?.size > 0 ? JSON.stringify([file, stat.size, stat.mtimeMs]) : undefined;
      if (fingerprint) {
        if (fingerprint === previous) stable++;
        else { onDetected(file, stat.size); stable = 1; }
        if (stable >= 3) return file;
      } else stable = 0;
      previous = fingerprint;
    } else { previous = undefined; stable = 0; }
    await new Promise(resolve => setTimeout(resolve, interval));
  }
  throw new Error('Download did not complete before timeout');
}
