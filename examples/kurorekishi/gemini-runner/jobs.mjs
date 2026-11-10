import fs from 'node:fs';
import path from 'node:path';
import { parseArgs } from 'node:util';
import { randomUUID } from 'node:crypto';
import { atomicWrite, loadJobs, loadState, planJob, commitImage } from './job-files.mjs';

export async function runJobs({ prompts, out, stateFile, downloads, log, open, generate, diagnose, hasReference, pause }) {
  const { values, positionals } = parseArgs({
    options: { 'dry-run': { type: 'boolean' }, retries: { type: 'string', default: '2' } },
    allowPositionals: true
  });
  if (!/^[0-9]$/.test(values.retries)) throw new Error('--retries must be an integer from 0 to 9');
  const retries = Number(values.retries);
  const jobs = loadJobs(prompts);
  if (!jobs.length) throw new Error('No prompt .txt files in ' + prompts);
  for (const id of positionals) if (!jobs.some(job => job.id === id)) throw new Error('Unknown panel: ' + id);
  const state = loadState(stateFile);
  const plans = jobs.filter(job => !positionals.length || positionals.includes(job.id)).map(job => {
    const dest = path.join(out, job.id + '.jpg');
    return { job, dest, action: planJob(Object.hasOwn(state.jobs, job.id) ? state.jobs[job.id] : undefined, dest) };
  });
  const needsBrowser = ({ action }) => !['skip', 'recover'].includes(action);
  if (values['dry-run']) {
    for (const { job, action } of plans) console.log(`${action} ${job.id} <- ${job.file}`);
    console.log(`jobs=${plans.length} skip=${plans.filter(p => p.action === 'skip').length} recover=${plans.filter(p => p.action === 'recover').length} run=${plans.filter(needsBrowser).length}`);
    return;
  }
  const update = (id, fields) => {
    state.jobs[id] = { ...state.jobs[id], ...fields, updatedAt: Date.now() };
    atomicWrite(stateFile, JSON.stringify(state, null, 2) + '\n');
  };
  const recordEvidence = async (session, id, attempt, error) => {
    const base = path.join(path.dirname(stateFile), `debug_${id}_${attempt}_${randomUUID()}`);
    try {
      const info = await diagnose(session, base);
      atomicWrite(base + '.json', JSON.stringify({ id, attempt, error, time: new Date().toISOString(), ...info }, null, 2));
      log(`${id} evidence -> ${base}.json${info.screenshot ? ' and .jpg' : ' (screenshot unavailable)'}`);
    } catch (e) { log(`${id} evidence failed: ${e.message}`); }
  };
  log(`run start jobs=${plans.length} retries=${retries}`);
  const session = plans.some(needsBrowser) ? await open() : undefined;
  try {
    for (const { job } of plans) if (!Object.hasOwn(state.jobs, job.id)) state.jobs[job.id] = { status: 'pending' };
    for (const [index, { job, dest, action }] of plans.entries()) {
      const { id } = job;
      if (action === 'skip') { log(`${id} skip (done)`); continue; }
      if (action === 'recover') {
        update(id, { status: 'done', error: undefined });
        log(`${id} recovered saved file -> ${dest}`);
        continue;
      }
      for (let attempt = 1; attempt <= retries + 1; attempt++) {
        update(id, { status: 'running', attempt, retryCount: attempt - 1, error: undefined, outputHash: undefined });
        log(`${id} start attempt=${attempt} action=${action} ref=${hasReference(id)}`);
        let dir, source;
        try {
          fs.mkdirSync(downloads, { recursive: true });
          dir = fs.mkdtempSync(path.join(downloads, id + '-'));
          source = await generate(session, job, dir);
        } catch (e) {
          const last = attempt > retries;
          update(id, { status: last ? 'failed' : 'running', error: e.message });
          log(`${id} ${last ? 'failed' : 'retry scheduled'}: ${e.message}`);
          await recordEvidence(session, id, attempt, e.message);
          if (last) throw new Error(`${id}: stopped after ${attempt} attempt(s); rerun to resume`, { cause: e });
          await pause(8000);
          continue;
        }
        let outputHash;
        try {
          outputHash = commitImage(source, dest, outputHash => update(id, { outputHash }));
        } catch (e) {
          update(id, { status: 'failed', error: e.message });
          log(`${id} failed to save: ${e.message}`);
          await recordEvidence(session, id, attempt, e.message);
          throw e;
        }
        update(id, { status: 'done', outputHash, error: undefined });
        log(`${id} saved -> ${dest}`);
        try { fs.unlinkSync(source); fs.rmdirSync(dir); }
        catch (e) { log(`${id} download cleanup: ${e.message}`); }
        if (plans.slice(index + 1).some(needsBrowser)) await pause(8000);
        break;
      }
    }
    log('run finished');
  } finally {
    await session?.close();
  }
}
