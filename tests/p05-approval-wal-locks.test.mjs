import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { cp, mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash, randomUUID } from 'node:crypto';
import { isLayerAssetLocked, migrateMasterLayerLocks, stableJSON, validateMaster } from '../shared/model.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const hash = value => createHash('sha256').update(typeof value === 'string' ? value : stableJSON(value)).digest('hex');

async function freePort() {
  const { createServer } = await import('node:net');
  return new Promise((res, rej) => {
    const s = createServer();
    s.listen(0, '127.0.0.1', () => {
      const { port } = s.address();
      s.close(() => res(port));
    });
    s.on('error', rej);
  });
}

async function startStudio(project, extraEnv = {}) {
  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const child = spawn(process.execPath, [join(ROOT, 'server/index.mjs')], {
    cwd: ROOT,
    env: { ...process.env, MANGA_PROJECT_DIR: project, HOST: '127.0.0.1', PORT: String(port), ...extraEnv },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let logs = '';
  child.stdout.on('data', d => { logs += d; });
  child.stderr.on('data', d => { logs += d; });
  const deadline = Date.now() + 25_000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) throw new Error(`Studio exited early (${child.exitCode}): ${logs}`);
    try {
      const r = await fetch(base + '/api/state');
      if (r.ok) {
        return {
          base,
          child,
          logs: () => logs,
          async stop() {
            if (child.exitCode !== null) return;
            child.kill();
            await new Promise(resolveExit => child.once('exit', resolveExit));
          },
        };
      }
    } catch {}
    await new Promise(r => setTimeout(r, 120));
  }
  child.kill();
  throw new Error(`Studio startup timed out: ${logs}`);
}

async function setupProject() {
  const project = await mkdtemp(join(tmpdir(), 'mgf-p05-'));
  await mkdir(join(project, 'master'), { recursive: true });
  await mkdir(join(project, 'config'), { recursive: true });
  await cp(join(ROOT, 'examples/master.json'), join(project, 'master/script.json'));
  await cp(join(ROOT, 'config/builder.json'), join(project, 'config/builder.json'));
  return project;
}

async function stagePendingApproval(project, base, mutateFn, trigger = 'RUN_REBUILD') {
  const st = await (await fetch(base + '/api/state')).json();
  const nextMaster = structuredClone(st.master);
  mutateFn(nextMaster);
  const saveRes = await fetch(base + '/api/draft', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      ...st.source_base,
      expected_version: null,
      master: nextMaster,
      panel_reasons: { p001_01: { text: 'P0.5 test edit', source: 'manual' } },
      overall_reason: 'P0.5 test stage',
    }),
  });
  assert.equal(saveRes.status, 200);
  const saved = await saveRes.json();
  const approvalId = `appr_${randomUUID().slice(0, 12)}`;
  const pending = {
    approval_id: approvalId,
    request_id: `req_${randomUUID().slice(0, 8)}`,
    trigger,
    draft_version: saved.version,
    staged_draft_version: saved.version,
    staged_master_hash: hash(nextMaster),
    panel_ids: [nextMaster.pages[0].panels[0].id],
    edits: [{ panel_id: nextMaster.pages[0].panels[0].id, category: '再生成', target_skill: 'none', reason: 'P0.5 test', reason_source: 'manual', include_in_learning: false }],
    commit_message: `P0.5 stage commit (${approvalId})`,
    created_at: new Date().toISOString(),
  };
  await writeFile(join(project, '.manga/pending_approval.json'), JSON.stringify(pending, null, 2));
  return { st, saved, pending, nextMaster };
}

test('P0.5-1: layer.locked (UI position) and layer.asset_locked (AI regen protection) are separated with safe legacy migration', async () => {
  const master = JSON.parse(await readFile(join(ROOT, 'examples/master.json'), 'utf8'));
  const panel = master.pages[0].panels[0];
  panel.asset = { source: 'manual', locked: true, file: '/assets/a.png' };
  panel.layers = [
    { id: 'bg', type: 'background', transform: { x: 0, y: 0, scale: 1, flip: false, z: 0 }, clip: 'panel' },
    // Explicit new format: UI unlocked, AI protected
    { id: 'c_primary', type: 'character', character_id: 'ren', source: 'primary', asset: '/assets/a.png', transform: { x: 0.3, y: 0, scale: 1, flip: false, z: 1 }, clip: 'panel', locked: false, asset_locked: true },
    // Explicit new format: UI locked, AI NOT protected
    { id: 'c_ui_only', type: 'character', character_id: 'yui', source: 'manual', asset: '/assets/b.png', transform: { x: 0.6, y: 0, scale: 1, flip: false, z: 2 }, clip: 'panel', locked: true, asset_locked: false },
    // Legacy format (asset_locked omitted, locked=true with asset) -> MUST remain safely protected
    { id: 'c_legacy', type: 'character', character_id: 'ren', source: 'manual', asset: '/assets/c.png', transform: { x: 0.8, y: 0, scale: 1, flip: false, z: 3 }, clip: 'panel', locked: true },
  ];

  validateMaster(master);
  assert.equal(isLayerAssetLocked(panel, panel.layers[1]), true, 'explicit asset_locked=true stays protected even when UI locked=false');
  assert.equal(isLayerAssetLocked(panel, panel.layers[2]), false, 'explicit asset_locked=false is NOT protected even when UI locked=true');
  assert.equal(isLayerAssetLocked(panel, panel.layers[3]), true, 'legacy layer without asset_locked falls back safely to locked=true');

  // Explicit migration materializes asset_locked on legacy layer without altering UI locked
  const { migratedCount } = migrateMasterLayerLocks(master);
  assert.equal(migratedCount, 1);
  assert.equal(panel.layers[3].asset_locked, true);
  assert.equal(panel.layers[3].locked, true);
  // After migration, unlocking UI position does NOT remove AI regen protection
  panel.layers[3].locked = false;
  assert.equal(isLayerAssetLocked(panel, panel.layers[3]), true);

  // Validation rejects asset_locked=true without backing asset
  const invalid = structuredClone(master);
  invalid.pages[0].panels[0].layers[2].asset = null;
  invalid.pages[0].panels[0].layers[2].asset_locked = true;
  assert.throws(() => validateMaster(invalid), /再生成保護する人物レイヤーには素材ファイルが必要です/);
});

test('P0.5-2: unified approval gate blocks /api/commit bypass, handles PC edit version check, concurrent approve race, and reject conflict', async () => {
  const project = await setupProject();
  const studio = await startStudio(project);
  try {
    // 1. Normal human draft still commits via /api/commit
    const st0 = await (await fetch(studio.base + '/api/state')).json();
    const humanMaster = structuredClone(st0.master);
    humanMaster.pages[0].panels[0].dialogue[0].text = '通常人間編集';
    const d0 = await (await fetch(studio.base + '/api/draft', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...st0.source_base, expected_version: null, master: humanMaster, panel_reasons: {}, overall_reason: 'human edit' }),
    })).json();
    const c0 = await fetch(studio.base + '/api/commit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ master: humanMaster, message: '通常コミット', working_draft: { ...st0.source_base, version: d0.version } }),
    });
    assert.equal(c0.status, 200);

    // 2. Stage Worker pending approval -> direct /api/commit, /api/draft/archive, /api/restore are blocked (409 APPROVAL_REQUIRED)
    const { st, saved: v1, pending, nextMaster } = await stagePendingApproval(project, studio.base, m => {
      m.pages[0].panels[0].dialogue[0].text = 'Worker提案セリフ v1';
    });
    const stPending = await (await fetch(studio.base + '/api/state')).json();
    assert.equal(stPending.pending_approval?.approval_id, pending.approval_id);
    assert.equal(stPending.pending_approval?.edited_after_stage, false);

    const bypassCommit = await fetch(studio.base + '/api/commit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ master: nextMaster, message: '迂回コミット', working_draft: { ...st.source_base, version: v1.version } }),
    });
    assert.equal(bypassCommit.status, 409);
    assert.equal((await bypassCommit.json()).code, 'APPROVAL_REQUIRED');

    const bypassArchive = await fetch(studio.base + '/api/draft/archive', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ version: v1.version, allow_active: true }),
    });
    assert.equal(bypassArchive.status, 409);
    assert.equal((await bypassArchive.json()).code, 'APPROVAL_REQUIRED');

    // 3. PC edits the pending draft (v1 -> v2)
    const pcMaster = structuredClone(nextMaster);
    pcMaster.pages[0].panels[0].dialogue[0].text = 'PC修正後の最終セリフ v2';
    const v2Res = await fetch(studio.base + '/api/draft', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...st.source_base, expected_version: v1.version, master: pcMaster, panel_reasons: {}, overall_reason: 'PC tweak' }),
    });
    assert.equal(v2Res.status, 200);
    const v2 = await v2Res.json();
    assert.notEqual(v2.version, v1.version);

    const stEdited = await (await fetch(studio.base + '/api/state')).json();
    assert.equal(stEdited.pending_approval?.edited_after_stage, true);
    assert.equal(stEdited.pending_approval?.current_draft_version, v2.version);

    // Stale smartphone approval referencing v1 MUST be rejected with 409 DRAFT_CONFLICT
    const staleApp = await fetch(studio.base + '/api/approval/approve', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approval_id: pending.approval_id, expected_version: v1.version, actor: 'appsheet' }),
    });
    assert.equal(staleApp.status, 409);
    assert.equal((await staleApp.json()).code, 'DRAFT_CONFLICT');

    // 4. Simultaneous PC + AppSheet approval on v2 -> exactly ONE commit, second is idempotent!
    const headBefore = stEdited.head.number;
    const [rPc, rPhone] = await Promise.all([
      fetch(studio.base + '/api/approval/approve', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ approval_id: pending.approval_id, expected_version: v2.version, actor: 'studio', allow_edited_draft: true, message: 'PC承認' }),
      }).then(async r => ({ status: r.status, body: await r.json() })),
      fetch(studio.base + '/api/approval/approve', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ approval_id: pending.approval_id, expected_version: v2.version, actor: 'appsheet', allow_edited_draft: true, message: 'スマホ承認' }),
      }).then(async r => ({ status: r.status, body: await r.json() })),
    ]);
    assert.equal(rPc.status, 200);
    assert.equal(rPhone.status, 200);
    assert.equal(rPc.body.revision_id, rPhone.body.revision_id);
    assert.notEqual(Boolean(rPc.body.idempotent), Boolean(rPhone.body.idempotent), 'exactly one winner and one idempotent follower');

    const stAfter = await (await fetch(studio.base + '/api/state')).json();
    assert.equal(stAfter.head.number, headBefore + 1, 'HEAD advanced strictly once');
    assert.equal(stAfter.master.pages[0].panels[0].dialogue[0].text, 'PC修正後の最終セリフ v2');
    assert.equal(stAfter.pending_approval, null);
    assert.equal(stAfter.approval_sync.pending_count, 1);

    // Late reject after approve MUST fail with 409 DRAFT_ALREADY_APPROVED
    const lateReject = await fetch(studio.base + '/api/approval/reject', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approval_id: pending.approval_id, expected_version: v2.version, actor: 'appsheet' }),
    });
    assert.equal(lateReject.status, 409);
    assert.equal((await lateReject.json()).code, 'DRAFT_ALREADY_APPROVED');

    // 5. Reject path -> archives draft, HEAD unchanged, late approve fails with DRAFT_ALREADY_REJECTED
    const rejStage = await stagePendingApproval(project, studio.base, m => {
      m.pages[0].panels[0].dialogue[0].text = '却下される提案';
    });
    const rejRes = await fetch(studio.base + '/api/approval/reject', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approval_id: rejStage.pending.approval_id, expected_version: rejStage.saved.version, actor: 'studio' }),
    });
    assert.equal(rejRes.status, 200);
    const rejBody = await rejRes.json();
    assert.equal(rejBody.rejected, true);
    assert.equal(rejBody.head.number, headBefore + 1, 'reject does not advance HEAD');
    assert.ok(existsSync(join(project, rejBody.archive)));

    const lateApprove = await fetch(studio.base + '/api/approval/approve', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approval_id: rejStage.pending.approval_id, expected_version: rejStage.saved.version, actor: 'appsheet' }),
    });
    assert.equal(lateApprove.status, 409);
    assert.equal((await lateApprove.json()).code, 'DRAFT_ALREADY_REJECTED');
  } finally {
    await studio.stop();
    await rm(project, { recursive: true, force: true });
  }
});

test('P0.5-3: WAL crash fault-injection at EVERY pre-HEAD and post-HEAD write boundary recovers cleanly on restart', async () => {
  const preHeadStages = ['after_wal_committing', 'after_revision_master', 'after_master', 'after_history'];
  for (const stage of preHeadStages) {
    const project = await setupProject();
    let studio = await startStudio(project, { MGF_ALLOW_TEST_FAULTS: '1', MGF_TEST_FAULT_STAGE: stage });
    try {
      const { st: before, saved, pending } = await stagePendingApproval(project, studio.base, m => {
        m.pages[0].panels[0].dialogue[0].text = `Crash test ${stage}`;
      });
      const oldMasterRaw = await readFile(join(project, 'master/script.json'), 'utf8');
      const oldHistoryLen = before.history.length;

      // Trigger approval -> process hard-crashes (exit 99) right at `stage`
      let exitedCode = null;
      const exitPromise = new Promise(r => studio.child.once('exit', code => { exitedCode = code; r(code); }));
      await fetch(studio.base + '/api/approval/approve', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ approval_id: pending.approval_id, expected_version: saved.version, actor: 'studio' }),
      }).catch(() => {});
      await exitPromise;
      assert.equal(exitedCode, 99, `expected fault exit 99 at ${stage}`);

      // Restart fresh server -> startup WAL recovery MUST roll back all partial writes before HEAD
      studio = await startStudio(project);
      const after = await (await fetch(studio.base + '/api/state')).json();
      assert.equal(after.head.id, before.head.id, `${stage}: HEAD must stay at oldHead`);
      assert.equal(after.history.length, oldHistoryLen, `${stage}: history must not keep uncommitted entry`);
      assert.equal(hash(after.master), hash(JSON.parse(oldMasterRaw)), `${stage}: master/script.json must be restored byte-for-byte`);
      assert.equal(after.pending_approval?.approval_id, pending.approval_id, `${stage}: AWAITING_APPROVAL must remain intact`);
      assert.equal(after.approval_sync.pending_count, 0, `${stage}: uncommitted WAL must be rolled back`);

      // And retrying approval cleanly succeeds after rollback!
      const retry = await fetch(studio.base + '/api/approval/approve', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ approval_id: pending.approval_id, expected_version: saved.version, actor: 'studio' }),
      });
      assert.equal(retry.status, 200, `${stage}: clean re-approve after rollback must succeed`);
      const retryBody = await retry.json();
      assert.equal(retryBody.master.pages[0].panels[0].dialogue[0].text, `Crash test ${stage}`);
    } finally {
      await studio.stop();
      await rm(project, { recursive: true, force: true });
    }
  }

  const postHeadStages = ['after_head', 'after_wal_committed', 'after_draft_deleted'];
  for (const stage of postHeadStages) {
    const project = await setupProject();
    let studio = await startStudio(project, { MGF_ALLOW_TEST_FAULTS: '1', MGF_TEST_FAULT_STAGE: stage });
    try {
      const { st: before, saved, pending } = await stagePendingApproval(project, studio.base, m => {
        m.pages[0].panels[0].dialogue[0].text = `Post-HEAD crash ${stage}`;
      });
      let exitedCode = null;
      const exitPromise = new Promise(r => studio.child.once('exit', code => { exitedCode = code; r(code); }));
      await fetch(studio.base + '/api/approval/approve', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ approval_id: pending.approval_id, expected_version: saved.version, actor: 'studio' }),
      }).catch(() => {});
      await exitPromise;
      assert.equal(exitedCode, 99, `expected fault exit 99 at ${stage}`);

      // Restart fresh server -> startup WAL recovery MUST roll forward cleanly!
      studio = await startStudio(project);
      const after = await (await fetch(studio.base + '/api/state')).json();
      assert.equal(after.head.number, before.head.number + 1, `${stage}: HEAD must remain committed`);
      assert.equal(after.master.pages[0].panels[0].dialogue[0].text, `Post-HEAD crash ${stage}`);
      assert.equal(after.pending_approval, null, `${stage}: pending_approval must be cleaned up on roll-forward`);
      assert.equal((await (await fetch(studio.base + '/api/draft')).json()).working_draft, null, `${stage}: working draft must be cleaned up`);
      assert.equal(after.approval_sync.pending_count, 1, `${stage}: outbox sync record must be promoted to COMMITTED/PENDING`);
    } finally {
      await studio.stop();
      await rm(project, { recursive: true, force: true });
    }
  }

  // Reject WAL crash boundaries: before archive rename (rollback) vs after archive rename (roll-forward)
  for (const [stage, expectArchived] of [['after_reject_wal_committing', false], ['after_reject_archive', true]]) {
    const project = await setupProject();
    let studio = await startStudio(project, { MGF_ALLOW_TEST_FAULTS: '1', MGF_TEST_FAULT_STAGE: stage });
    try {
      const { st: before, saved, pending } = await stagePendingApproval(project, studio.base, m => {
        m.pages[0].panels[0].dialogue[0].text = `Reject crash ${stage}`;
      });
      let exitedCode = null;
      const exitPromise = new Promise(r => studio.child.once('exit', code => { exitedCode = code; r(code); }));
      await fetch(studio.base + '/api/approval/reject', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ approval_id: pending.approval_id, expected_version: saved.version, actor: 'studio' }),
      }).catch(() => {});
      await exitPromise;
      assert.equal(exitedCode, 99);

      studio = await startStudio(project);
      const after = await (await fetch(studio.base + '/api/state')).json();
      assert.equal(after.head.id, before.head.id);
      if (expectArchived) {
        assert.equal(after.pending_approval, null);
        assert.equal(after.approval_sync.pending_count, 1);
      } else {
        assert.equal(after.pending_approval?.approval_id, pending.approval_id);
        assert.equal(after.approval_sync.pending_count, 0);
      }
    } finally {
      await studio.stop();
      await rm(project, { recursive: true, force: true });
    }
  }
});

test('P0.5-4: Studio UI app.mjs separates layer.asset_locked from layer.locked and wires unified approval actions', async () => {
  const src = await readFile(join(ROOT, 'public/app.mjs'), 'utf8');
  assert.match(src, /data-layer-asset-lock/);
  assert.match(src, /data-layer-lock/);
  assert.match(src, /\/api\/approval\/approve/);
  assert.match(src, /\/api\/approval\/reject/);
  assert.match(src, /reject-approval/);
  assert.match(src, /approvalSyncBadgeHTML/);
});
