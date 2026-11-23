import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { once } from 'node:events';
import { setTimeout as pause } from 'node:timers/promises';
import { encodePNG } from '../server/png.mjs';
import { resolvePythonExecutable } from '../server/reference-assets.mjs';

function resolveGemmaPython() {
  const candidates = [
    process.env.PYTHON,
    process.platform === 'win32' ? 'python' : 'python3',
    resolvePythonExecutable()
  ].filter(Boolean);
  for (const exe of candidates) {
    const chk = spawnSync(exe, ['-c', 'import jsonschema'], { encoding: 'utf8', windowsHide: true });
    if (chk.status === 0) return exe;
  }
  return process.platform === 'win32' ? 'python' : 'python3';
}

const PYTHON = resolveGemmaPython();

async function startStudio(t) {
  const project = await mkdtemp(join(tmpdir(), 'manga-gemma4-e2e-'));
  let child, base;

  async function stop() {
    if (!child || child.exitCode !== null || child.signalCode !== null) return;
    const exited = once(child, 'exit');
    child.kill();
    await exited;
  }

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

  t.after(async () => {
    await stop();
    await rm(project, { recursive: true, force: true });
  });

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

  return { project, base, api };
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
    pixels.set([30, 120, 200, 255], i * 4);
  }
  return encodePNG(w, h, pixels);
}

test('Python Gemma 4 Antigravity bridge unit tests pass', () => {
  const res = spawnSync(PYTHON, ['tests/worker_gemma4_integration_test.py'], {
    encoding: 'utf8',
    env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
    timeout: 120000
  });
  assert.equal(res.status, 0, res.stderr + '\n' + res.stdout);
});

test('E2E: RUN_GEMMA4 integrates Gemma 4 intermediate JSON via Working Draft API across 2 chunks', { timeout: 60000 }, async t => {
  const { project, base, api } = await startStudio(t);
  const before = await api('/api/state');
  const firstPage = before.master.pages[0];
  const p1 = firstPage.panels[0];
  const p2 = firstPage.panels[1];
  assert.ok(p1 && p2, 'Expected at least 2 panels in default master');

  const mockDir = join(project, '_mock_gemma4_e2e');
  const mockDrive = join(mockDir, 'drive');
  const mockSheets = join(mockDir, 'sheets.json');
  await mkdir(join(mockDrive, '1_Queue_Images'), { recursive: true });
  await writeFile(join(mockDrive, '1_Queue_Images', `${p1.id}.previs_all.png`), sampleRgbaPngBytes());
  await writeFile(join(mockDrive, '1_Queue_Images', `${p1.id}.previs_charA.png`), sampleRgbaPngBytes());

  // Chunk 1 via RUN_GEMMA4
  await writeFile(mockSheets, JSON.stringify({
    schema_version: 1,
    '1_Queue': [
      {
        panel_id: p1.id,
        page_id: firstPage.id,
        charA_id: p1.visual.character,
        previs_all: `1_Queue_Images/${p1.id}.previs_all.png`,
        previs_charA: `1_Queue_Images/${p1.id}.previs_charA.png`,
        status: 'Ready'
      },
      {
        panel_id: p2.id,
        page_id: firstPage.id,
        status: 'Pending'
      }
    ],
    '2_Review': [],
    '3_Skill_Gemma4': [
      {
        rule_id: 'skill_approved_01',
        enabled: true,
        approval_status: 'Approved',
        category: 'dialogue',
        rule_body: '台詞を短くし視線演出を重視する',
        target_skill: 'Gemma4_Skill',
        added_date: '2026-11-23'
      },
      {
        rule_id: 'skill_candidate_blocked',
        enabled: true,
        approval_status: 'Candidate',
        category: 'acting',
        rule_body: '未採用ルール',
        target_skill: 'Gemma4_Skill'
      }
    ],
    '4_Control': {
      control_id: 'MAIN',
      request_id: 'req_gemma4_e2e_01',
      action_trigger: 'RUN_GEMMA4',
      chunk_id: 'chunk_01',
      job_status: 'QUEUED'
    }
  }, null, 2));

  const r1 = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(r1.code, 0, r1.stderr || r1.stdout);
  assert.equal(r1.parsed?.action, 'completed');
  assert.equal(r1.parsed?.detail?.awaiting_approval, true);
  assert.deepEqual(r1.parsed?.detail?.applied_rule_ids, ['skill_approved_01']);

  // P0: RUN_GEMMA4 stages Working Draft without advancing canonical master HEAD or gemma4_state.json
  const stageState1 = await api('/api/state');
  assert.equal(stageState1.head.id, before.head.id);
  const stageDraft1 = await api('/api/draft');
  assert.ok(stageDraft1.working_draft?.version);
  const sheetsAfterStage1 = JSON.parse(await readFile(mockSheets, 'utf8'));
  assert.equal(sheetsAfterStage1['4_Control'].job_status, 'AWAITING_APPROVAL');
  assert.equal(sheetsAfterStage1['1_Queue'][0].status, 'Ready');

  // Human approves staged draft via APPROVE_DRAFT
  sheetsAfterStage1['4_Control'].request_id = 'req_gemma4_e2e_01_approve';
  sheetsAfterStage1['4_Control'].action_trigger = 'APPROVE_DRAFT';
  await writeFile(mockSheets, JSON.stringify(sheetsAfterStage1, null, 2));

  const r1App = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(r1App.code, 0, r1App.stderr || r1App.stdout);
  assert.equal(r1App.parsed?.action, 'completed');
  assert.equal(r1App.parsed?.detail?.approved, true);

  const after1 = await api('/api/state');
  assert.equal(after1.head.parent, before.head.id);
  const updatedP1 = after1.master.pages[0].panels[0];
  assert.match(updatedP1.direction_note ?? '', /^\[Gemma4\]/);
  assert.ok((updatedP1.reference_assets ?? []).some(r => r.role === 'previs_all'));
  assert.ok((updatedP1.reference_assets ?? []).some(r => r.role === 'previs_char' && r.character_id === p1.visual.character));
  assert.equal(after1.plan.dirty_count, 0);
  assert.deepEqual(await api('/api/draft'), { working_draft: null });

  const gemmaState1 = JSON.parse(await readFile(join(project, '.manga', 'gemma4_state.json'), 'utf8'));
  assert.equal(gemmaState1.scenes[firstPage.scene_id].last_chunk_id, 'chunk_01');
  assert.equal(gemmaState1.scenes[firstPage.scene_id].last_panel_id, p1.id);

  // Chunk 2 via RUN_GEMMA4 (inherits chunk_01 next_state, stages Working Draft)
  const sheetsDoc = JSON.parse(await readFile(mockSheets, 'utf8'));
  sheetsDoc['1_Queue'][1].status = 'Ready';
  sheetsDoc['4_Control'].request_id = 'req_gemma4_e2e_02';
  sheetsDoc['4_Control'].action_trigger = 'RUN_GEMMA4';
  sheetsDoc['4_Control'].chunk_id = 'chunk_02';
  await writeFile(mockSheets, JSON.stringify(sheetsDoc, null, 2));

  const r2 = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(r2.code, 0, r2.stderr || r2.stdout);
  assert.equal(r2.parsed?.action, 'completed');
  assert.equal(r2.parsed?.detail?.awaiting_approval, true);
  assert.deepEqual(r2.parsed?.detail?.processed_panels, [p2.id]);

  // gemma4_state.json stays at chunk_01 until APPROVE_DRAFT
  const gemmaStatePreApprove2 = JSON.parse(await readFile(join(project, '.manga', 'gemma4_state.json'), 'utf8'));
  assert.equal(gemmaStatePreApprove2.scenes[firstPage.scene_id].last_chunk_id, 'chunk_01');

  const sheetsBeforeApp2 = JSON.parse(await readFile(mockSheets, 'utf8'));
  sheetsBeforeApp2['4_Control'].request_id = 'req_gemma4_e2e_02_approve';
  sheetsBeforeApp2['4_Control'].action_trigger = 'APPROVE_DRAFT';
  await writeFile(mockSheets, JSON.stringify(sheetsBeforeApp2, null, 2));

  const r2App = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(r2App.code, 0, r2App.stderr || r2App.stdout);
  assert.equal(r2App.parsed?.action, 'completed');
  assert.equal(r2App.parsed?.detail?.approved, true);

  const gemmaState2 = JSON.parse(await readFile(join(project, '.manga', 'gemma4_state.json'), 'utf8'));
  assert.equal(gemmaState2.scenes[firstPage.scene_id].last_chunk_id, 'chunk_02');
  assert.equal(gemmaState2.scenes[firstPage.scene_id].last_panel_id, p2.id);

  // Verify sanitized QA JSONL logs were recorded cleanly
  const qaLogLines = (await readFile(join(project, '.manga', 'gemma4_qa_logs.jsonl'), 'utf8'))
    .trim()
    .split(/\r?\n/)
    .map(l => JSON.parse(l));
  assert.equal(qaLogLines.length, 2);
  assert.equal(qaLogLines[0].pass_fail, 'PASS');
  assert.equal(qaLogLines[1].pass_fail, 'PASS');

  // Re-trigger with same request_id -> idempotent skip
  const sheetsDoc2 = JSON.parse(await readFile(mockSheets, 'utf8'));
  sheetsDoc2['4_Control'].action_trigger = 'APPROVE_DRAFT';
  await writeFile(mockSheets, JSON.stringify(sheetsDoc2, null, 2));
  const r3 = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(r3.code, 0, r3.stderr || r3.stdout);
  assert.equal(r3.parsed?.action, 'idempotent_skip');
});

test('E2E: RUN_GEMMA4 stages Working Draft (AWAITING_APPROVAL), REJECT_DRAFT archives, APPROVE_DRAFT commits to master', { timeout: 45000 }, async t => {
  const { project, base, api } = await startStudio(t);
  const before = await api('/api/state');
  const firstPanel = before.master.pages[0].panels[0];

  const mockDir = join(project, '_mock_gemma4_approval_e2e');
  const mockDrive = join(mockDir, 'drive');
  const mockSheets = join(mockDir, 'sheets.json');
  await mkdir(mockDrive, { recursive: true });
  await writeFile(mockSheets, JSON.stringify({
    schema_version: 1,
    '1_Queue': [{ panel_id: firstPanel.id, status: 'Ready' }],
    '1_Queue_Characters': [],
    '2_Review': [],
    '3_Skill_Gemma4': [],
    '4_Control': {
      control_id: 'MAIN',
      request_id: 'req_g4_stage_e2e_1',
      action_trigger: 'RUN_GEMMA4',
      chunk_id: 'chunk_e2e_1',
      job_status: 'QUEUED'
    }
  }, null, 2));

  // 1. RUN_GEMMA4 must stage Working Draft and pause in AWAITING_APPROVAL without committing
  const r1 = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(r1.code, 0, r1.stderr || r1.stdout);
  assert.equal(r1.parsed?.action, 'completed');
  assert.equal(r1.parsed?.detail?.awaiting_approval, true);

  const stateAfterStage = await api('/api/state');
  assert.equal(stateAfterStage.head.id, before.head.id);
  const draftAfterStage = await api('/api/draft');
  assert.ok(draftAfterStage.working_draft?.version);
  const sheetsAfterStage = JSON.parse(await readFile(mockSheets, 'utf8'));
  assert.equal(sheetsAfterStage['4_Control'].job_status, 'AWAITING_APPROVAL');
  assert.equal(sheetsAfterStage['1_Queue'][0].status, 'Ready');

  // 2. REJECT_DRAFT archives the active Working Draft cleanly without advancing HEAD
  sheetsAfterStage['4_Control'].request_id = 'req_g4_reject_e2e_1';
  sheetsAfterStage['4_Control'].action_trigger = 'REJECT_DRAFT';
  await writeFile(mockSheets, JSON.stringify(sheetsAfterStage, null, 2));

  const rRej = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(rRej.code, 0, rRej.stderr || rRej.stdout);
  assert.equal(rRej.parsed?.detail?.rejected, true);
  assert.equal((await api('/api/draft')).working_draft, null);
  assert.equal((await api('/api/state')).head.id, before.head.id);

  // 3. Re-run RUN_GEMMA4 then APPROVE_DRAFT -> commits to master and updates queue
  const sheetsReRun = JSON.parse(await readFile(mockSheets, 'utf8'));
  sheetsReRun['4_Control'].request_id = 'req_g4_stage_e2e_2';
  sheetsReRun['4_Control'].action_trigger = 'RUN_GEMMA4';
  await writeFile(mockSheets, JSON.stringify(sheetsReRun, null, 2));

  const r2 = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(r2.code, 0, r2.stderr || r2.stdout);
  assert.equal(r2.parsed?.detail?.awaiting_approval, true);

  const sheetsBeforeApprove = JSON.parse(await readFile(mockSheets, 'utf8'));
  sheetsBeforeApprove['4_Control'].request_id = 'req_g4_approve_e2e_2';
  sheetsBeforeApprove['4_Control'].action_trigger = 'APPROVE_DRAFT';
  await writeFile(mockSheets, JSON.stringify(sheetsBeforeApprove, null, 2));

  const rApp = await runWorkerOnce({ project, base, mockSheets, mockDrive });
  assert.equal(rApp.code, 0, rApp.stderr || rApp.stdout);
  assert.equal(rApp.parsed?.detail?.approved, true);
  assert.equal((await api('/api/draft')).working_draft, null);

  const stateFinal = await api('/api/state');
  assert.equal(stateFinal.head.parent, before.head.id);
  const sheetsFinal = JSON.parse(await readFile(mockSheets, 'utf8'));
  assert.equal(sheetsFinal['4_Control'].job_status, 'COMPLETED');
  assert.equal(sheetsFinal['1_Queue'][0].status, 'Done');
});
