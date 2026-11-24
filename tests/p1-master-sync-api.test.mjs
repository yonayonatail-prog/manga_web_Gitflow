import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, rm, readFile, mkdir, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawn } from 'node:child_process';

const ROOT = process.cwd();

async function startStudio(projectDir) {
  const child = spawn(process.execPath, [join(ROOT, 'server/index.mjs')], {
    cwd: ROOT,
    env: { ...process.env, HOST: '127.0.0.1', PORT: '0', MANGA_PROJECT_DIR: projectDir },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  const baseUrl = await new Promise((resolve, reject) => {
    let out = '';
    let err = '';
    const timer = setTimeout(() => reject(new Error(`Studio start timeout. stdout=${out} stderr=${err}`)), 10000);
    child.stdout.on('data', chunk => {
      out += chunk.toString();
      const m = out.match(/Manga Gitflow Studio:\s*(http:\/\/127\.0\.0\.1:\d+)/);
      if (m) {
        clearTimeout(timer);
        resolve(m[1]);
      }
    });
    child.stderr.on('data', chunk => { err += chunk.toString(); });
    child.on('exit', code => {
      clearTimeout(timer);
      reject(new Error(`Studio exited early code=${code}. stderr=${err}`));
    });
  });
  return {
    baseUrl,
    async stop() {
      child.kill('SIGTERM');
      await new Promise(r => child.once('exit', r));
    },
  };
}

test('P1-01/P1-02: Studio enqueues durable SYNC_MASTER and EXTRACT_SKILLS requests and reports sheets_sync in /api/state', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'mgf-p1-studio-'));
  await mkdir(join(dir, 'master'), { recursive: true });
  const example = await readFile(join(ROOT, 'examples/master.json'), 'utf8');
  await writeFile(join(dir, 'master/script.json'), example, 'utf8');

  const studio = await startStudio(dir);
  try {
    const masterBefore = await readFile(join(dir, 'master/script.json'), 'utf8');
    const initState = await (await fetch(`${studio.baseUrl}/api/state`)).json();
    assert.equal(initState.sheets_sync.pending_count, 0);
    assert.equal(initState.sheets_sync.failed_count, 0);

    // 1. Enqueue SYNC_MASTER
    const syncRes = await fetch(`${studio.baseUrl}/api/sheets/sync-master`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    });
    assert.equal(syncRes.status, 202);
    const syncBody = await syncRes.json();
    assert.equal(syncBody.queued, true);
    assert.equal(syncBody.request.action, 'SYNC_MASTER');
    assert.equal(syncBody.request.status, 'PENDING');
    assert.equal(syncBody.sheets_sync.pending_count, 1);

    // 2. Enqueue EXTRACT_SKILLS
    const extRes = await fetch(`${studio.baseUrl}/api/sheets/extract-skills`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ include_studio_edits: true, include_ok_reflections: true }),
    });
    assert.equal(extRes.status, 202);
    const extBody = await extRes.json();
    assert.equal(extBody.queued, true);
    assert.equal(extBody.request.action, 'EXTRACT_SKILLS');
    assert.equal(extBody.sheets_sync.pending_count, 2);

    // 3. Verify durable request files & /api/sheets/requests listing
    const listBody = await (await fetch(`${studio.baseUrl}/api/sheets/requests`)).json();
    assert.equal(listBody.requests.length, 2);
    assert.deepEqual(listBody.summary.pending_actions, ['SYNC_MASTER', 'EXTRACT_SKILLS']);

    // 4. Verify /api/state reflects sheets_sync cleanly and master/script.json is untouched
    const stateAfter = await (await fetch(`${studio.baseUrl}/api/state`)).json();
    assert.equal(stateAfter.sheets_sync.pending_count, 2);
    assert.equal(await readFile(join(dir, 'master/script.json'), 'utf8'), masterBefore);
  } finally {
    await studio.stop();
    await rm(dir, { recursive: true, force: true });
  }
});
