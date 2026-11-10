import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { runJobs } from '../examples/kurorekishi/gemini-runner/jobs.mjs';
import { commitImage, loadState, waitForDownload } from '../examples/kurorekishi/gemini-runner/job-files.mjs';

test('Gemini runner preserves legacy completions, recovers a committed JPG, and resumes failures', async t => {
  const dir = fs.mkdtempSync(path.join(process.cwd(), 'gemini-jobs-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const prompts = path.join(dir, 'prompts');
  fs.mkdirSync(prompts);
  const stateFile = path.join(dir, 'state.json');
  for (const id of ['p1', 'p2', 'p3', 'p4']) fs.writeFileSync(path.join(prompts, id + '.txt'), 'test prompt');
  const jpg = Buffer.from('ffd8ffe000104a46494600010100000100010000ffd9', 'hex');
  const dest = id => path.join(dir, id + '.jpg');
  fs.writeFileSync(dest('p1'), jpg);
  fs.writeFileSync(stateFile, JSON.stringify({ done: { p1: { ok: true, ts: 1 } } }));
  const state = loadState(stateFile);
  commitImage(dest('p1'), dest('p2'), outputHash => {
    state.jobs.p2 = { status: 'running', outputHash };
    fs.writeFileSync(stateFile, JSON.stringify(state));
  });

  const calls = [];
  let fail = true;
  const options = {
    prompts, out: dir, stateFile, downloads: path.join(dir, 'downloads'),
    log() {}, pause: async () => {}, hasReference: () => false,
    open: async () => ({ close: async () => {} }),
    generate: async (_, job, attemptDir) => {
      calls.push(job.id);
      if (fail) throw new Error('download timeout');
      const source = path.join(attemptDir, 'random.jpg');
      fs.writeFileSync(source, jpg);
      return source;
    },
    diagnose: async (_, base) => {
      fs.writeFileSync(base + '.jpg', jpg);
      return { screenshot: base + '.jpg', dom: { responses: 1 } };
    }
  };
  const originalArgv = process.argv;
  t.after(() => { process.argv = originalArgv; });
  process.argv = [...originalArgv.slice(0, 2), '--retries', '1'];
  await assert.rejects(runJobs(options), /p3: stopped after 2 attempt/);
  assert.deepEqual(calls, ['p3', 'p3']);
  assert.equal(loadState(stateFile).jobs.p2.status, 'done');
  assert.equal(loadState(stateFile).jobs.p3.error, 'download timeout');
  assert.equal(loadState(stateFile).jobs.p3.status, 'failed');
  assert.equal(loadState(stateFile).jobs.p4.status, 'pending');
  assert.equal(fs.readdirSync(dir).filter(name => /^debug_.*\.jpg$/.test(name)).length, 2);
  fail = false;
  await runJobs(options);
  assert.deepEqual(calls, ['p3', 'p3', 'p3', 'p4']);
  assert.equal(loadState(stateFile).jobs.p3.status, 'done');
  assert.deepEqual(fs.readFileSync(dest('p3')), jpg);
  assert.equal(loadState(stateFile).done.p1.ok, true);
});

test('download waits for nonzero stable file and ignores partial files', async t => {
  const dir = fs.mkdtempSync(path.join(process.cwd(), 'gemini-download-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const file = path.join(dir, 'random.jpg');
  fs.writeFileSync(file, '');
  fs.writeFileSync(file + '.crdownload', 'partial');
  await assert.rejects(waitForDownload(dir, { timeout: 25, interval: 5 }), /timeout/);
  fs.unlinkSync(file + '.crdownload');
  fs.writeFileSync(file, 'start');
  const sizes = [];
  const result = await waitForDownload(dir, {
    timeout: 500, interval: 5,
    onDetected: (_, size) => {
      sizes.push(size);
      if (sizes.length === 1) fs.appendFileSync(file, ' complete');
    }
  });
  assert.equal(result, file);
  assert.deepEqual(sizes, [5, 14]);
});
