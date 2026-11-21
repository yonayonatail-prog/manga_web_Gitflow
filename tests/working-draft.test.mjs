import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { once } from 'node:events';
import { setTimeout as pause } from 'node:timers/promises';

// Fail a selected atomic rename in the child process without changing app code.
const injectRenameFailure = `
  import fs from 'node:fs/promises';
  import { syncBuiltinESMExports } from 'node:module';
  import { basename, dirname, join } from 'node:path';
  import { existsSync } from 'node:fs';
  import { randomUUID } from 'node:crypto';
  const rename = fs.rename;
  fs.rename = async (from, to) => {
    if (dirname(to) === join(process.env.MANGA_PROJECT_DIR, '.manga') &&
        existsSync(join(process.env.MANGA_PROJECT_DIR, 'fail-' + basename(to)))) {
      throw new Error('Injected rename failure: ' + basename(to));
    }
    await rename(from, to);
    if (basename(to) === 'head.json' &&
        existsSync(join(process.env.MANGA_PROJECT_DIR, 'replace-draft-after-head'))) {
      const path = join(dirname(to), 'working-draft.json');
      const saved = JSON.parse(await fs.readFile(path, 'utf8'));
      await fs.writeFile(path, JSON.stringify({ ...saved, version: randomUUID(), overall_reason: '別の作業メモ' }));
    }
  };
  syncBuiltinESMExports();
`;

async function studio(t) {
  const project = await mkdtemp(join(tmpdir(), 'manga-working-draft-'));
  let child, base;
  async function stop() {
    if (!child || child.exitCode !== null || child.signalCode !== null) return;
    const exited = once(child, 'exit');
    child.kill();
    await exited;
  }
  async function start() {
    const preload = 'data:text/javascript;base64,' + Buffer.from(injectRenameFailure).toString('base64');
    child = spawn(process.execPath, ['--import', preload, 'server/index.mjs'], {
      env: { ...process.env, MANGA_PROJECT_DIR: project, HOST: '127.0.0.1', PORT: '0' },
      stdio: ['ignore', 'pipe', 'pipe'],
      windowsHide: true
    });
    let output = '';
    child.stdout.on('data', chunk => { output += chunk; });
    child.stderr.on('data', chunk => { output += chunk; });
    for (let i = 0; i < 150; i++) {
      const ready = output.match(/Studio: (http:\/\/127\.0\.0\.1:\d+)/);
      if (ready) { base = ready[1]; return; }
      if (child.exitCode !== null) break;
      await pause(100);
    }
    assert.fail('Studio did not start: ' + output);
  }
  t.after(async () => { await stop(); await rm(project, { recursive: true, force: true }); });
  await start();
  async function request(path, data, expected = 200) {
    const response = await fetch(base + path, data === undefined ? undefined : {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data)
    });
    const result = await response.json();
    if (Array.isArray(expected)) {
      assert.ok(expected.includes(response.status), result.error);
      return { status: response.status, ...result };
    }
    assert.equal(response.status, expected, result.error);
    return result;
  }
  return { project, request, restart: async () => { await stop(); await start(); } };
}

function draftInput(state) {
  return {
    ...state.source_base, expected_version: null, master: structuredClone(state.master),
    panel_reasons: { p001_03: { text: '間を残す', source: 'manual' } },
    overall_reason: '視線を合わせるまで台詞を短くする'
  };
}

function commitInput(draft, version) {
  const { master, base_revision, base_source_hash } = draft;
  return {
    master, message: '台詞を確定',
    working_draft: { base_revision, base_source_hash, version },
    edits: [{
      panel_id: 'p001_03', reason: draft.panel_reasons.p001_03.text, reason_source: 'manual',
      include_in_learning: true, inferred_classification: { inferred: true, suggested_skill: 'name_layout' }
    }]
  };
}

test('Working Draft survives restart and affects history, learning and build only after commit', { timeout: 30000 }, async t => {
  const { request, restart } = await studio(t);
  const before = await request('/api/state');
  const learning = await request('/api/learning-candidates');
  const edits = await request('/api/edits');
  const input = draftInput(before);
  const first = await request('/api/draft', input); // A reason-only draft is valid.
  input.expected_version = first.version;
  input.master.pages[0].panels[2].dialogue[0].text = '作業中の台詞';
  const saved = await request('/api/draft', input);
  await restart();
  const { working_draft: loaded } = await request('/api/draft');
  assert.equal(loaded.version, saved.version);
  assert.deepEqual(loaded.master, input.master);
  assert.deepEqual(loaded.panel_reasons, input.panel_reasons);
  assert.equal(loaded.overall_reason, input.overall_reason);
  const current = await request('/api/state');
  for (const key of ['master', 'head', 'history', 'manifest', 'plan']) assert.deepEqual(current[key], before[key]);
  assert.deepEqual(await request('/api/learning-candidates'), learning);
  assert.deepEqual(await request('/api/edits'), edits);

  const after = await request('/api/commit', commitInput(input, saved.version));
  assert.equal(after.draft_cleared, true);
  assert.deepEqual(after.master, input.master);
  assert.equal(after.head.parent, before.head.id);
  assert.equal(after.head.source_hash, after.source_base.base_source_hash);
  assert.equal(after.plan.dirty_count, 2);
  assert.deepEqual(await request('/api/draft'), { working_draft: null });
  const [record] = await request('/api/edits?revision=' + after.head.id);
  assert.equal(record.reason, input.panel_reasons.p001_03.text);
  assert.equal(record.reason_source, 'manual');
  assert.equal(record.inferred_classification.inferred, true);
  assert.equal((await request('/api/learning-candidates')).total_candidates, 1);
});

test('Working Draft rejects a stale tab or base and preserves the saved version on write failure', { timeout: 30000 }, async t => {
  const { request, project } = await studio(t);
  const before = await request('/api/state');
  const input = draftInput(before);
  input.master.pages[0].panels[2].dialogue[0].text = '最初の作業';
  const first = await request('/api/draft', input);
  const sameVersion = { ...input, expected_version: first.version };
  const saves = await Promise.all(['左の画面', '右の画面'].map(overall_reason =>
    request('/api/draft', { ...sameVersion, overall_reason }, [200, 409])));
  assert.deepEqual(saves.map(save => save.status).sort(), [200, 409]);
  const { working_draft: winner } = await request('/api/draft');
  assert.equal(winner.version, saves.find(save => save.status === 200).version);
  assert.equal((await request('/api/commit', commitInput(input, first.version), 409)).code, 'DRAFT_CONFLICT');

  const marker = join(project, 'fail-working-draft.json');
  await writeFile(marker, '');
  const diskBefore = await readFile(join(project, '.manga/working-draft.json'), 'utf8');
  const failure = await request('/api/draft', { ...sameVersion, expected_version: winner.version }, 400);
  assert.match(failure.error, /Injected rename failure/);
  assert.equal(await readFile(join(project, '.manga/working-draft.json'), 'utf8'), diskBefore);
  assert.equal((await request('/api/state')).head.id, before.head.id);
  await rm(marker);

  // A legacy caller can still commit. That leaves the Working Draft stale and intact.
  const updated = structuredClone(before.master);
  updated.subtitle = '別の更新';
  const other = await request('/api/commit', { master: updated });
  assert.notEqual(other.head.id, before.head.id);
  assert.equal((await request('/api/draft', { ...sameVersion, expected_version: winner.version }, 409)).code, 'DRAFT_CONFLICT');
  assert.equal((await request('/api/draft', { ...sameVersion, ...other.source_base, expected_version: winner.version }, 409)).code, 'DRAFT_CONFLICT');
  const restored = await request('/api/restore', { id: before.head.id });
  assert.deepEqual(restored.master, before.master);
  assert.equal((await request('/api/draft')).working_draft.version, winner.version);
  await request('/api/draft/archive', { version: first.version }, 409);
  const { archive } = await request('/api/draft/archive', { version: winner.version });
  assert.equal(await readFile(join(project, archive), 'utf8'), diskBefore);
  assert.deepEqual(await request('/api/draft'), { working_draft: null });
});

test('Working Draft survives a partial commit after master changes but HEAD cannot be written', { timeout: 30000 }, async t => {
  const { request, project, restart } = await studio(t);
  const before = await request('/api/state');
  const input = draftInput(before);
  input.master.pages[0].panels[2].dialogue[0].text = '書き込み途中の台詞';
  const saved = await request('/api/draft', input);
  const marker = join(project, 'fail-head.json');
  await writeFile(marker, '');
  const failed = await request('/api/commit', commitInput(input, saved.version), 400);
  assert.match(failed.error, /Injected rename failure: head\.json/);
  const partial = await request('/api/state');
  assert.equal(partial.head.id, before.head.id);
  assert.deepEqual(partial.master, input.master);
  assert.notEqual(partial.source_base.base_source_hash, before.source_base.base_source_hash);
  assert.equal((await request('/api/draft')).working_draft.version, saved.version);
  await rm(marker);
  await restart();
  assert.equal((await request('/api/draft')).working_draft.version, saved.version);
  assert.equal((await request('/api/commit', commitInput(input, saved.version), 409)).code, 'DRAFT_CONFLICT');
});

test('Commit keeps a Working Draft whose version changed before cleanup', { timeout: 30000 }, async t => {
  const { request, project } = await studio(t);
  const before = await request('/api/state');
  const input = draftInput(before);
  input.master.pages[0].panels[2].dialogue[0].text = '確定する台詞';
  const saved = await request('/api/draft', input);
  await writeFile(join(project, 'replace-draft-after-head'), '');
  const result = await request('/api/commit', commitInput(input, saved.version));
  assert.notEqual(result.head.id, before.head.id);
  assert.deepEqual(result.master, input.master);
  assert.equal(result.draft_cleared, false);
  const { working_draft: retained } = await request('/api/draft');
  assert.notEqual(retained.version, saved.version);
  assert.equal(retained.overall_reason, '別の作業メモ');
});
