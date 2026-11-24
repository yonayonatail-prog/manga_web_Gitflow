import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { once } from 'node:events';
import { setTimeout as pause } from 'node:timers/promises';
import { encodePNG } from '../server/png.mjs';
import { resolvePythonExecutable } from '../server/reference-assets.mjs';

const PYTHON = resolvePythonExecutable();

async function startStudio(t, existingProject = null) {
  const project = existingProject || await mkdtemp(join(tmpdir(), 'manga-worker-e2e-'));
  let child, base;

  async function stop() {
    if (!child || child.exitCode !== null || child.signalCode !== null) return;
    const exited = once(child, 'exit');
    child.kill();
    await exited;
  }

  async function start() {
    base = null;
    child = spawn(process.execPath, ['server/index.mjs'], {
      env: { ...process.env, MANGA_PROJECT_DIR: project, HOST: '127.0.0.1', PORT: '0' },
      stdio: ['ignore', 'pipe', 'pipe'],
      windowsHide: true
    });
    let output = '';
    child.stdout.on('data', chunk => { output += chunk; });
    child.stderr.on('data', chunk => { output += chunk; });

    for (let i = 0; i < 200; i++) {
      const ready = output.match(/Studio: (http:\/\/127\.0\.0\.1:\d+)/);
      if (ready) { base = ready[1]; break; }
      if (child.exitCode !== null) break;
      await pause(100);
    }
    assert.ok(base, 'Studio did not start: ' + output);
  }

  await start();

  if (!existingProject) {
    t.after(async () => {
      await stop();
      await rm(project, { recursive: true, force: true });
    });
  }

  async function api(path, data, expected = 200) {
    const resp = await fetch(base + path, data === undefined ? undefined : {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
    const json = await resp.json();
    assert.equal(resp.status, expected, json.error);
    return json;
  }

  return {
    project,
    get base() { return base; },
    api,
    restart: async () => { await stop(); await start(); return base; }
  };
}

function runWorkerOnce({ project, base, mockSheets, mockDrive }) {
  return new Promise(resolveRun => {
    const child = spawn(
      PYTHON,
      [
        '-m', 'worker.job_runner',
        '--project-dir', project,
        '--mgf-url', base,
        '--mock-sheets', mockSheets,
        '--mock-drive-dir', mockDrive,
        '--once'
      ],
      {
        env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
        stdio: ['ignore', 'pipe', 'pipe'],
        windowsHide: true
      }
    );
    let stdout = '', stderr = '';
    child.stdout.on('data', chunk => { stdout += chunk.toString('utf8'); });
    child.stderr.on('data', chunk => { stderr += chunk.toString('utf8'); });
    child.on('close', code => {
      let parsed = null;
      const lines = (stdout || stderr).trim().split(/\r?\n/).filter(Boolean);
      for (let i = lines.length - 1; i >= 0; i--) {
        try { parsed = JSON.parse(lines[i]); break; } catch {}
      }
      resolveRun({ code, stdout, stderr, parsed });
    });
  });
}

function sampleRgbaPngBytes() {
  const w = 12, h = 12;
  const pixels = new Uint8Array(w * h * 4);
  for (let i = 0; i < w * h; i++) {
    pixels.set([20, 90, 210, 255], i * 4);
  }
  return encodePNG(w, h, pixels);
}

test('E2E: RUN_ENDPOINT commits via Working Draft HTTP API, builds differentially, and honors job_id idempotency', { timeout: 45000 }, async t => {
  const { project, base, api } = await startStudio(t);
  const before = await api('/api/state');
  const firstPanel = before.master.pages[0].panels[0];

  const mockDir = join(project, '_mock_sheets_env');
  const mockDrive = join(mockDir, 'drive');
  const mockSheets = join(mockDir, 'sheets.json');
  await mkdir(join(mockDrive, '1_Queue_Images'), { recursive: true });
  await writeFile(join(mockDrive, '1_Queue_Images', `${firstPanel.id}.previs_charA.png`), sampleRgbaPngBytes());

  await writeFile(mockSheets, JSON.stringify({
    schema_version: 1,
    '1_Queue': [{
      panel_id: firstPanel.id,
      page_id: before.master.pages[0].id,
      needs_previs: true,
      charA_id: firstPanel.visual.character,
      previs_charA: `1_Queue_Images/${firstPanel.id}.previs_charA.png`,
      status: 'Ready'
    }],
    '2_Review': [],
    '3_Skill_Gemma4': [],
    '4_Control': {
      control_id: 'MAIN',
      request_id: 'job_e2e_001',
      action_trigger: 'RUN_ENDPOINT',
      job_status: 'QUEUED',
      error_code: '',
      retry_count: 0,
      error_log: '',
      progress_message: ''
    }
  }, null, 2));

  const res1 = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(res1.code, 0, res1.stderr || res1.stdout);
  assert.equal(res1.parsed?.action, 'completed');

  const after = await api('/api/state');
  assert.equal(after.head.parent, before.head.id);
  const updatedPanel = after.master.pages[0].panels[0];
  assert.equal(updatedPanel.asset.locked, true);
  assert.match(updatedPanel.asset.file, /^\/assets\/worker_/);
  const charRef = (updatedPanel.reference_assets ?? []).find(r => r.role === 'previs_char');
  assert.ok(charRef);
  assert.equal(charRef.character_id, firstPanel.visual.character);
  assert.equal(after.plan.dirty_count, 0);
  assert.deepEqual(await api('/api/draft'), { working_draft: null });

  const sheetsAfter1 = JSON.parse(await readFile(mockSheets, 'utf8'));
  assert.equal(sheetsAfter1['4_Control'].job_status, 'COMPLETED');
  assert.equal(sheetsAfter1['4_Control'].action_trigger, 'IDLE');
  assert.equal(sheetsAfter1['1_Queue'][0].status, 'Done');
  assert.match(sheetsAfter1['2_Review'][0].preview_image, /^2_Review_Images\//);
  const previewFile = await readFile(join(mockDrive, sheetsAfter1['2_Review'][0].preview_image));
  assert.ok(previewFile.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10])));

  // Re-trigger with the SAME request_id -> idempotent skip, no new revision
  sheetsAfter1['4_Control'].action_trigger = 'RUN_ENDPOINT';
  await writeFile(mockSheets, JSON.stringify(sheetsAfter1, null, 2));
  const res2 = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(res2.code, 0, res2.stderr || res2.stdout);
  assert.equal(res2.parsed?.action, 'idempotent_skip');
  const after2 = await api('/api/state');
  assert.equal(after2.head.id, after.head.id);
});

test('E2E: Missing charA_id or missing request_id stops safely with validation error', { timeout: 45000 }, async t => {
  const { project, base, api } = await startStudio(t);
  const before = await api('/api/state');
  const firstPanel = before.master.pages[0].panels[0];

  const mockDir = join(project, '_mock_validation');
  const mockDrive = join(mockDir, 'drive');
  const mockSheets = join(mockDir, 'sheets.json');
  await mkdir(join(mockDrive, '1_Queue_Images'), { recursive: true });
  await writeFile(join(mockDrive, '1_Queue_Images', `${firstPanel.id}.previs_charA.png`), sampleRgbaPngBytes());

  // 1. Missing charA_id with previs_charA -> VALIDATION_ERROR
  await writeFile(mockSheets, JSON.stringify({
    schema_version: 1,
    '1_Queue': [{
      panel_id: firstPanel.id,
      charA_id: '',
      previs_charA: `1_Queue_Images/${firstPanel.id}.previs_charA.png`,
      status: 'Ready'
    }],
    '2_Review': [],
    '3_Skill_Gemma4': [],
    '4_Control': {
      control_id: 'MAIN',
      request_id: 'req_missing_char_e2e',
      action_trigger: 'RUN_ENDPOINT',
      job_status: 'QUEUED'
    }
  }, null, 2));
  const r1 = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(r1.code, 2);
  assert.equal(r1.parsed?.error_code, 'VALIDATION_ERROR');
  assert.equal((await api('/api/state')).head.id, before.head.id);

  // 2. Missing request_id -> MISSING_REQUEST_ID
  await writeFile(mockSheets, JSON.stringify({
    schema_version: 1,
    '1_Queue': [{ panel_id: firstPanel.id, status: 'Ready' }],
    '2_Review': [],
    '3_Skill_Gemma4': [],
    '4_Control': {
      control_id: 'MAIN',
      request_id: '',
      action_trigger: 'RUN_ENDPOINT',
      job_status: 'QUEUED'
    }
  }, null, 2));
  const r2 = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(r2.code, 2);
  assert.equal(r2.parsed?.error_code, 'MISSING_REQUEST_ID');
  assert.equal((await api('/api/state')).head.id, before.head.id);

  // 3. previs_mode='group' without previs_all -> VALIDATION_ERROR
  await writeFile(mockSheets, JSON.stringify({
    schema_version: 1,
    '1_Queue': [{
      panel_id: firstPanel.id,
      requires_previs: true,
      previs_mode: 'group',
      charA_id: firstPanel.visual.character,
      previs_charA: `1_Queue_Images/${firstPanel.id}.previs_charA.png`,
      previs_all: '',
      status: 'Ready'
    }],
    '2_Review': [],
    '3_Skill_Gemma4': [],
    '4_Control': {
      control_id: 'MAIN',
      request_id: 'req_group_missing_all_e2e',
      action_trigger: 'RUN_ENDPOINT',
      job_status: 'QUEUED'
    }
  }, null, 2));
  const r3 = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(r3.code, 2);
  assert.equal(r3.parsed?.error_code, 'VALIDATION_ERROR');
  assert.equal((await api('/api/state')).head.id, before.head.id);
});

test('E2E: 1_Queue direction_request commits via Working Draft without overwriting direction_note and feeds learning', { timeout: 45000 }, async t => {
  const { project, base, api } = await startStudio(t);
  const before = await api('/api/state');
  const firstPanel = before.master.pages[0].panels[0];

  // Seed canonical direction_note in master via commit
  const seededMaster = structuredClone(before.master);
  seededMaster.pages[0].panels[0].direction = '大ゴマ・煽り・緊張';
  seededMaster.pages[0].panels[0].direction_note = '主人公が相手を見上げる。表情よりも距離感で威圧感を演出する。';
  await api('/api/commit', { master: seededMaster, message: 'Seed panel direction_note' });

  const mockDir = join(project, '_mock_dir_req');
  const mockDrive = join(mockDir, 'drive');
  const mockSheets = join(mockDir, 'sheets.json');
  await mkdir(join(mockDrive, '1_Queue_Images'), { recursive: true });
  await writeFile(join(mockDrive, '1_Queue_Images', `${firstPanel.id}.previs_charA.png`), sampleRgbaPngBytes());

  await writeFile(mockSheets, JSON.stringify({
    schema_version: 1,
    '1_Queue': [{
      panel_id: firstPanel.id,
      page_id: before.master.pages[0].id,
      direction_note: '大ゴマ・煽り・緊張\n主人公が相手を見上げる。表情よりも距離感で威圧感を演出する。',
      direction_request: '相手との距離を少し離し、見上げ角度を強調する',
      requires_previs: true,
      previs_mode: 'single',
      charA_id: firstPanel.visual.character,
      previs_charA: `1_Queue_Images/${firstPanel.id}.previs_charA.png`,
      status: 'Ready'
    }],
    '2_Review': [],
    '3_Skill_Gemma4': [],
    '4_Control': {
      control_id: 'MAIN',
      request_id: 'req_dir_req_e2e_01',
      action_trigger: 'RUN_ENDPOINT',
      job_status: 'QUEUED'
    }
  }, null, 2));

  const res = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(res.code, 0, res.stderr || res.stdout);
  assert.equal(res.parsed?.action, 'completed');

  const after = await api('/api/state');
  const updatedPanel = after.master.pages[0].panels[0];
  assert.equal(updatedPanel.direction_note, '主人公が相手を見上げる。表情よりも距離感で威圧感を演出する。');
  assert.equal(updatedPanel.direction_request, '相手との距離を少し離し、見上げ角度を強調する');

  const edits = await api(`/api/edits?revision=${after.head.id}`);
  assert.equal(edits.length, 1);
  assert.equal(edits[0].reason, '相手との距離を少し離し、見上げ角度を強調する');
  assert.equal(edits[0].direction_intent, '主人公が相手を見上げる。表情よりも距離感で威圧感を演出する。');
  assert.equal(edits[0].include_in_learning, true);

  const learning = await api('/api/learning-candidates');
  assert.ok(learning.total_candidates >= 1);

  const sheetsAfter = JSON.parse(await readFile(mockSheets, 'utf8'));
  assert.equal(sheetsAfter['1_Queue'][0].status, 'Done');
  assert.equal(sheetsAfter['1_Queue'][0].direction_request, '相手との距離を少し離し、見上げ角度を強調する');
  assert.equal(sheetsAfter['1_Queue'][0].preview_image, `1_Queue_Images/${firstPanel.id}.previs_charA.png`);
});

test('E2E: Existing Working Draft triggers DRAFT_CONFLICT safe stop without overwrite or retry', { timeout: 45000 }, async t => {
  const { project, base, api } = await startStudio(t);
  const before = await api('/api/state');
  const firstPanel = before.master.pages[0].panels[0];

  // Browser user creates an uncommitted Working Draft
  const draftMaster = structuredClone(before.master);
  draftMaster.subtitle = 'ブラウザ編集中ドラフト';
  const savedDraft = await api('/api/draft', {
    ...before.source_base,
    expected_version: null,
    master: draftMaster,
    panel_reasons: { [firstPanel.id]: { text: 'ブラウザ調整中', source: 'manual' } },
    overall_reason: 'ブラウザ作業を優先保護'
  });

  const mockDir = join(project, '_mock_conflict');
  const mockDrive = join(mockDir, 'drive');
  const mockSheets = join(mockDir, 'sheets.json');
  await mkdir(mockDrive, { recursive: true });
  await writeFile(mockSheets, JSON.stringify({
    schema_version: 1,
    '1_Queue': [{ panel_id: firstPanel.id, status: 'Ready' }],
    '2_Review': [],
    '3_Skill_Gemma4': [],
    '4_Control': {
      job_id: 'job_e2e_conflict_001',
      action_trigger: 'RUN_ENDPOINT',
      job_status: 'QUEUED',
      error_code: '',
      retry_count: 0,
      error_log: '',
      progress_message: ''
    }
  }, null, 2));

  const res = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(res.code, 2);
  assert.equal(res.parsed?.action, 'failed');
  assert.equal(res.parsed?.error_code, 'DRAFT_CONFLICT');

  // Verify existing Working Draft is 100% preserved
  const { working_draft: currentDraft } = await api('/api/draft');
  assert.equal(currentDraft.version, savedDraft.version);
  assert.equal(currentDraft.overall_reason, 'ブラウザ作業を優先保護');
  assert.equal(currentDraft.master.subtitle, 'ブラウザ編集中ドラフト');

  // Verify canonical HEAD did not change
  const after = await api('/api/state');
  assert.equal(after.head.id, before.head.id);

  const sheetsAfter = JSON.parse(await readFile(mockSheets, 'utf8'));
  assert.equal(sheetsAfter['4_Control'].job_status, 'FAILED');
  assert.equal(sheetsAfter['4_Control'].error_code, 'DRAFT_CONFLICT');
  assert.equal(sheetsAfter['4_Control'].retry_count, 0);
  assert.equal(sheetsAfter['4_Control'].action_trigger, 'IDLE');
});

test('E2E: RUN_REBUILD layout-only updates dialogue, edits.jsonl, learning candidates, and 3_Skill_Gemma4', { timeout: 45000 }, async t => {
  const { project, base, api } = await startStudio(t);
  const before = await api('/api/state');
  const targetPanel = before.master.pages[0].panels[0];

  const mockDir = join(project, '_mock_rebuild');
  const mockDrive = join(mockDir, 'drive');
  const mockSheets = join(mockDir, 'sheets.json');
  await mkdir(mockDrive, { recursive: true });
  await writeFile(mockSheets, JSON.stringify({
    schema_version: 1,
    '1_Queue': [],
    '2_Review': [{
      panel_id: targetPanel.id,
      page_id: before.master.pages[0].id,
      decision: '組版のみ',
      revision_instruction: '……やっぱり、今じゃなくていい。',
      reason_why: '語頭に三点リーダーを入れてためらいのテンポを作る',
      target_skill: 'Gemma4_Skill',
      applied_revision: ''
    }],
    '3_Skill_Gemma4': [],
    '4_Control': {
      job_id: 'job_e2e_rebuild_001',
      action_trigger: 'RUN_REBUILD',
      job_status: 'QUEUED',
      error_code: '',
      retry_count: 0,
      error_log: '',
      progress_message: ''
    }
  }, null, 2));

  const res = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(res.code, 0, res.stderr || res.stdout);
  assert.equal(res.parsed?.action, 'completed');
  assert.equal(res.parsed?.detail?.awaiting_approval, true);

  // Before approval: HEAD and canonical master dialogue remain untouched
  const stagedState = await api('/api/state');
  assert.equal(stagedState.head.id, before.head.id);
  assert.equal(stagedState.master.pages[0].panels[0].dialogue[0].text, targetPanel.dialogue[0].text);
  const sheetsBeforeApprove = JSON.parse(await readFile(mockSheets, 'utf8'));
  assert.equal(sheetsBeforeApprove['4_Control'].job_status, 'AWAITING_APPROVAL');
  assert.equal(sheetsBeforeApprove['3_Skill_Gemma4'].length, 0);

  // Approve Draft -> commits dialogue, edits.jsonl, learning candidates, and Skill Candidate
  sheetsBeforeApprove['4_Control'].request_id = 'job_e2e_rebuild_001_approve';
  sheetsBeforeApprove['4_Control'].action_trigger = 'APPROVE_DRAFT';
  sheetsBeforeApprove['4_Control'].job_status = 'QUEUED';
  await writeFile(mockSheets, JSON.stringify(sheetsBeforeApprove, null, 2));

  const resApp = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(resApp.code, 0, resApp.stderr || resApp.stdout);
  assert.equal(resApp.parsed?.action, 'completed');
  assert.equal(resApp.parsed?.detail?.approved, true);

  const after = await api('/api/state');
  assert.equal(after.master.pages[0].panels[0].dialogue[0].text, '……やっぱり、今じゃなくていい。');
  assert.equal(after.plan.dirty_count, 0);

  const edits = await api(`/api/edits?revision=${after.head.id}`);
  assert.equal(edits.length, 1);
  assert.equal(edits[0].reason, '語頭に三点リーダーを入れてためらいのテンポを作る');

  const learning = await api('/api/learning-candidates');
  assert.ok(learning.total_candidates >= 1);

  const sheetsBeforeExtract = JSON.parse(await readFile(mockSheets, 'utf8'));
  // P1-02: work approval commits & updates 2_Review without auto-writing 3_Skill_Gemma4
  assert.equal(sheetsBeforeExtract['3_Skill_Gemma4'].length, 0);
  assert.equal(sheetsBeforeExtract['2_Review'][0].applied_revision, after.head.id);

  // Trigger decoupled EXTRACT_SKILLS -> populates 3_Skill_Gemma4 Candidate
  sheetsBeforeExtract['4_Control'].request_id = 'job_e2e_rebuild_001_extract';
  sheetsBeforeExtract['4_Control'].action_trigger = 'EXTRACT_SKILLS';
  sheetsBeforeExtract['4_Control'].job_status = 'QUEUED';
  await writeFile(mockSheets, JSON.stringify(sheetsBeforeExtract, null, 2));

  const resExt = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(resExt.code, 0, resExt.stderr || resExt.stdout);
  assert.equal(resExt.parsed?.action, 'completed');

  const sheetsAfter = JSON.parse(await readFile(mockSheets, 'utf8'));
  assert.ok(sheetsAfter['3_Skill_Gemma4'].length >= 1);
  assert.equal(sheetsAfter['3_Skill_Gemma4'][0].approval_status, 'Candidate');
  assert.equal(sheetsAfter['3_Skill_Gemma4'][0].enabled, false);
  assert.equal(sheetsAfter['2_Review'][0].applied_revision, after.head.id);
});

test('E2E: Double-start protection blocks concurrent worker subprocess', { timeout: 30000 }, async t => {
  const { project, base } = await startStudio(t);
  const mockDir = join(project, '_mock_lock');
  const mockDrive = join(mockDir, 'drive');
  const mockSheets = join(mockDir, 'sheets.json');
  await mkdir(mockDrive, { recursive: true });
  await writeFile(mockSheets, JSON.stringify({
    schema_version: 1,
    '1_Queue': [],
    '2_Review': [],
    '3_Skill_Gemma4': [],
    '4_Control': { job_id: '', action_trigger: 'IDLE', job_status: 'IDLE' }
  }, null, 2));

  // Spawn a separate Python process that holds WorkerLock until killed
  const holderScript = `
import sys, time
from pathlib import Path
from worker.state_store import WorkerLock
lock = WorkerLock(Path(sys.argv[1]) / '.manga' / 'worker.lock')
with lock:
    print('LOCK_READY', flush=True)
    time.sleep(20)
`;
  const holder = spawn(PYTHON, ['-c', holderScript, project], {
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true
  });
  let holderOut = '';
  holder.stdout.on('data', c => { holderOut += c.toString('utf8'); });
  t.after(async () => {
    if (holder.exitCode === null) {
      const done = once(holder, 'exit');
      holder.kill();
      await done;
    }
  });

  for (let i = 0; i < 100; i++) {
    if (holderOut.includes('LOCK_READY')) break;
    await pause(50);
  }
  assert.ok(holderOut.includes('LOCK_READY'), 'Lock holder process did not acquire lock');

  const second = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(second.code, 3);
  assert.equal(second.parsed?.action, 'lock_conflict');
});

function runWorkerSyncQueue({ project, base, mockSheets, mockDrive }) {
  return new Promise(resolveRun => {
    const child = spawn(
      PYTHON,
      [
        '-m', 'worker.job_runner',
        '--project-dir', project,
        '--mgf-url', base,
        '--mock-sheets', mockSheets,
        '--mock-drive-dir', mockDrive,
        '--sync-queue'
      ],
      {
        env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
        stdio: ['ignore', 'pipe', 'pipe'],
        windowsHide: true
      }
    );
    let stdout = '', stderr = '';
    child.stdout.on('data', chunk => { stdout += chunk.toString('utf8'); });
    child.stderr.on('data', chunk => { stderr += chunk.toString('utf8'); });
    child.on('close', code => {
      let parsed = null;
      const lines = (stdout || stderr).trim().split(/\r?\n/).filter(Boolean);
      for (let i = lines.length - 1; i >= 0; i--) {
        try { parsed = JSON.parse(lines[i]); break; } catch {}
      }
      resolveRun({ code, stdout, stderr, parsed });
    });
  });
}

test('E2E: 1_Queue_Characters supports 3+ characters (エミ・凪・澪) via --sync-queue and RUN_ENDPOINT', { timeout: 45000 }, async t => {
  const { project, base, api } = await startStudio(t);
  const before = await api('/api/state');
  const seeded = structuredClone(before.master);
  seeded.characters = [
    { id: 'emi', name: 'エミ', prompt: 'long dark hair' },
    { id: 'nagi', name: '凪', prompt: 'short silver hair' },
    { id: 'mio', name: '澪', prompt: 'short bob hair' },
    { id: 'unused', name: '未登場キャラ', prompt: 'unused' }
  ];
  const p1 = seeded.pages[0].panels[0];
  for (const p of seeded.pages.flatMap(pg => pg.panels)) {
    p.visual.character = 'emi';
    p.dialogue = p.dialogue.map(d => ({ ...d, speaker: 'emi' }));
  }
  p1.character_ids = ['emi', 'nagi', 'mio'];
  await api('/api/commit', { master: seeded, message: 'Seed 3-char panel' });

  const mockDir = join(project, '_mock_3char_e2e');
  const mockDrive = join(mockDir, 'drive');
  const mockSheets = join(mockDir, 'sheets.json');
  await mkdir(join(mockDrive, '1_Queue_Images'), { recursive: true });
  for (const fname of ['p001_01.all.png', 'p001_01.emi.png', 'p001_01.nagi.png', 'p001_01.mio.png']) {
    await writeFile(join(mockDrive, '1_Queue_Images', fname), sampleRgbaPngBytes());
  }
  await writeFile(mockSheets, JSON.stringify({
    schema_version: 1,
    '1_Queue': [],
    '1_Queue_Characters': [],
    '2_Review': [],
    '3_Skill_Gemma4': [],
    '4_Control': { control_id: 'MAIN', action_trigger: 'IDLE', job_status: 'IDLE' }
  }, null, 2));

  const syncRes = await runWorkerSyncQueue({ project, base, mockSheets, mockDrive });
  assert.equal(syncRes.code, 0, syncRes.stderr || syncRes.stdout);
  assert.equal(syncRes.parsed?.action, 'synced_queue');

  const afterSync = JSON.parse(await readFile(mockSheets, 'utf8'));
  const q1 = afterSync['1_Queue'].find(r => r.panel_id === p1.id);
  assert.equal(q1.character_ids, 'emi,nagi,mio');
  assert.equal(q1.character_names, 'エミ・凪・澪');
  assert.equal(q1.previs_mode, 'group');

  const p1Chars = afterSync['1_Queue_Characters'].filter(r => r.panel_id === p1.id);
  assert.deepEqual(
    p1Chars.map(r => [r.character_id, r.character_name]),
    [['emi', 'エミ'], ['nagi', '凪'], ['mio', '澪']]
  );

  // Attach previs_all + 3 individual character previs images & trigger RUN_ENDPOINT
  q1.previs_all = '1_Queue_Images/p001_01.all.png';
  q1.status = 'Ready';
  for (const cr of p1Chars) {
    cr.previs_image = `1_Queue_Images/p001_01.${cr.character_id}.png`;
  }
  for (const other of afterSync['1_Queue']) {
    if (other.panel_id !== p1.id) other.status = 'Done';
  }
  afterSync['4_Control'] = {
    control_id: 'MAIN',
    request_id: 'req_e2e_3char_01',
    action_trigger: 'RUN_ENDPOINT',
    job_status: 'QUEUED'
  };
  await writeFile(mockSheets, JSON.stringify(afterSync, null, 2));

  const runRes = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(runRes.code, 0, runRes.stderr || runRes.stdout);
  assert.equal(runRes.parsed?.action, 'completed');

  const finalState = await api('/api/state');
  const finalP1 = finalState.master.pages[0].panels[0];
  const refsById = Object.fromEntries((finalP1.reference_assets ?? []).map(r => [r.id, r]));
  assert.equal(refsById[`sheets_previs_all_${p1.id}`]?.role, 'previs_all');
  assert.equal(refsById[`sheets_previs_${p1.id}_emi`]?.character_id, 'emi');
  assert.equal(refsById[`sheets_previs_${p1.id}_nagi`]?.character_id, 'nagi');
  assert.equal(refsById[`sheets_previs_${p1.id}_mio`]?.character_id, 'mio');
});

test('E2E: Awaiting approval blocks competing trigger & Blender pose commit, survives Studio restart, and blocks duplicate APPROVE_DRAFT', { timeout: 60000 }, async t => {
  const studio = await startStudio(t);
  const { project, api } = studio;
  const before = await api('/api/state');
  const p1 = before.master.pages[0].panels[0];

  const mockDir = join(project, '_mock_p0_resilience');
  const mockDrive = join(mockDir, 'drive');
  const mockSheets = join(mockDir, 'sheets.json');
  await mkdir(mockDrive, { recursive: true });
  await writeFile(mockSheets, JSON.stringify({
    schema_version: 1,
    '1_Queue': [{ panel_id: p1.id, page_id: before.master.pages[0].id, status: 'Ready' }],
    '2_Review': [{
      panel_id: p1.id,
      page_id: before.master.pages[0].id,
      decision: '組版のみ',
      revision_instruction: '再起動後も承認確定されるセリフ',
      reason_why: '',
      target_skill: '今回のみ',
      applied_revision: ''
    }],
    '3_Skill_Gemma4': [],
    '4_Control': {
      control_id: 'MAIN',
      request_id: 'req_resilience_stage_1',
      action_trigger: 'RUN_REBUILD',
      job_status: 'QUEUED'
    }
  }, null, 2));

  // 1. Stage via RUN_REBUILD -> AWAITING_APPROVAL
  const rStage = await runWorkerOnce({ project, base: studio.base, mockSheets, mockDrive });
  assert.equal(rStage.code, 0, rStage.stderr || rStage.stdout);
  assert.equal(rStage.parsed?.detail?.awaiting_approval, true);
  const stagedDraftVersion = rStage.parsed?.detail?.draft_version;
  assert.ok(stagedDraftVersion);

  // 2a. Competing RUN_ENDPOINT while awaiting approval -> DRAFT_CONFLICT, Working Draft preserved
  const sComp = JSON.parse(await readFile(mockSheets, 'utf8'));
  sComp['4_Control'].request_id = 'req_compete_during_wait';
  sComp['4_Control'].action_trigger = 'RUN_ENDPOINT';
  await writeFile(mockSheets, JSON.stringify(sComp, null, 2));
  const rComp = await runWorkerOnce({ project, base: studio.base, mockSheets, mockDrive });
  assert.equal(rComp.code, 2);
  assert.equal(rComp.parsed?.error_code, 'DRAFT_CONFLICT');
  assert.equal((await api('/api/draft')).working_draft?.version, stagedDraftVersion);

  // 2b. Blender /api/poses/commit while Working Draft awaits approval -> 409 DRAFT_CONFLICT
  const poseConflict = await api('/api/poses/commit', {
    commit_id: 'pose_conflict_check_1',
    panel_id: p1.id,
    source_revision: before.head.number,
    characters: [{ character_id: p1.visual.character, assets: { pose: 'p.png', keypoints: 'k.json', mask: 'm.png' } }],
    bundle_sha256: '0'.repeat(64)
  }, 409);
  assert.equal(poseConflict.code, 'DRAFT_CONFLICT');

  // 3. Full Studio server process restart (PC restart simulation) -> same Working Draft remains active
  const restartedBase = await studio.restart();
  const draftAfterRestart = await api('/api/draft');
  assert.equal(draftAfterRestart.working_draft?.version, stagedDraftVersion);
  assert.equal((await api('/api/state')).head.id, before.head.id);

  // 4. Approve after restart -> commits once
  const sApp1 = JSON.parse(await readFile(mockSheets, 'utf8'));
  sApp1['4_Control'].request_id = 'req_restart_approve_1';
  sApp1['4_Control'].action_trigger = 'APPROVE_DRAFT';
  await writeFile(mockSheets, JSON.stringify(sApp1, null, 2));
  const rApp1 = await runWorkerOnce({ project, base: restartedBase, mockSheets, mockDrive });
  assert.equal(rApp1.code, 0, rApp1.stderr || rApp1.stdout);
  assert.equal(rApp1.parsed?.detail?.approved, true);
  const stateCommitted = await api('/api/state');
  assert.equal(stateCommitted.head.parent, before.head.id);
  assert.equal(stateCommitted.master.pages[0].panels[0].dialogue[0].text, '再起動後も承認確定されるセリフ');

  // 5a. Duplicate APPROVE_DRAFT resend with SAME request_id -> idempotent_skip, zero extra commit
  const sDupSame = JSON.parse(await readFile(mockSheets, 'utf8'));
  sDupSame['4_Control'].action_trigger = 'APPROVE_DRAFT';
  await writeFile(mockSheets, JSON.stringify(sDupSame, null, 2));
  const rDup1 = await runWorkerOnce({ project, base: restartedBase, mockSheets, mockDrive });
  assert.equal(rDup1.code, 0, rDup1.stderr || rDup1.stdout);
  assert.equal(rDup1.parsed?.action, 'idempotent_skip');
  assert.equal((await api('/api/state')).head.id, stateCommitted.head.id);

  // 5b. Duplicate APPROVE_DRAFT resend with NEW request_id (mobile double-tap) -> clean already_approved, zero extra commit
  const sDupNew = JSON.parse(await readFile(mockSheets, 'utf8'));
  sDupNew['4_Control'].request_id = 'req_restart_approve_2_double_tap';
  sDupNew['4_Control'].action_trigger = 'APPROVE_DRAFT';
  await writeFile(mockSheets, JSON.stringify(sDupNew, null, 2));
  const rDup2 = await runWorkerOnce({ project, base: restartedBase, mockSheets, mockDrive });
  assert.equal(rDup2.code, 0, rDup2.stderr || rDup2.stdout);
  assert.equal(rDup2.parsed?.detail?.already_approved, true);
  assert.equal(rDup2.parsed?.detail?.idempotent, true);
  assert.equal((await api('/api/state')).head.id, stateCommitted.head.id);
});
